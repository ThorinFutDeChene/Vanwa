"""Public release discovery and verified, non-destructive staging on VANWA_DATA."""
from dataclasses import dataclass
import hashlib
from http.client import HTTPResponse
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

REPO = 'ThorinFutDeChene/Vanwa'
API = f'https://api.github.com/repos/{REPO}/releases?per_page=30'
VERSION_RE = re.compile(r'(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})(?:-dev\.?([1-9]\d{0,5}))?\Z')
ISO_LIMIT = 4 * 1024**3 - 1
MANAGER_LIMIT = 768 * 1024**2
STATE = '.vanwa-updates'
NATIVE = '.vanwa-native.json'
MARKER = '.vanwa-recette'
CHUNK = 1024 * 1024

def version_key(version):
    if not isinstance(version, str):
        raise ValueError('Version Vanwa invalide')
    m = VERSION_RE.fullmatch(version)
    if not m:
        raise ValueError('Version Vanwa invalide')
    return tuple(map(int, m.groups()[:3])) + (int(m[4] is None), int(m[4] or 0))

def asset_name(version, component):
    if component == 'iso':
        return f'Vanwa-v{version}-amd64.iso'
    if component == 'manager':
        return f'Vanwa-Manager-{version}-portable.zip'
    raise ValueError('Composant inconnu')

@dataclass(frozen=True)
class Candidate:
    component: str
    version: str
    tag: str
    name: str
    size: int
    digest: str
    url: str

def candidate_from_asset(raw, component, version, tag):
    name = asset_name(version, component)
    if not isinstance(raw, dict) or raw.get('name') != name or raw.get('state') != 'uploaded':
        return None
    size = raw.get('size')
    digest = raw.get('digest')
    url = f'https://github.com/{REPO}/releases/download/{tag}/{name}'
    if (type(size) is not int or not 0 < size <= (ISO_LIMIT if component == 'iso' else MANAGER_LIMIT)
            or not isinstance(digest, str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', digest)
            or raw.get('browser_download_url') != url):
        return None
    return Candidate(component, version, tag, name, size, digest[7:], url)

def select(releases, installed, channel):
    """Choose newest compatible release independently for each component."""
    if channel not in ('development','stable') or not isinstance(releases, list):
        raise ValueError('Canal ou index invalide')
    results = {}
    for raw in releases:
        if not isinstance(raw, dict) or raw.get('draft') is not False:
            continue
        tag = raw.get('tag_name')
        if not isinstance(tag, str) or not tag.startswith('v'):
            continue
        version = tag[1:]
        try:
            key = version_key(version)
        except ValueError:
            continue
        dev = key[3] == 0
        if raw.get('prerelease') is not dev or (dev and channel == 'stable'):
            continue
        assets = raw.get('assets')
        if not isinstance(assets, list):
            continue
        for component, current in installed.items():
            if current is None or key <= version_key(current):
                continue
            matches = [a for a in assets if isinstance(a, dict) and a.get('name') == asset_name(version, component)]
            if len(matches) != 1:
                continue
            candidate = candidate_from_asset(matches[0], component, version, tag)
            if candidate and (component not in results or key > version_key(results[component].version)):
                results[component] = candidate
    return results

def _https(url, allowed):
    u = urlsplit(url)
    return (u.scheme == 'https' and u.hostname in allowed and not u.username
            and not u.password and u.port in (None, 443))

class _Redirect(HTTPRedirectHandler):
    def __init__(self, allowed):
        self.allowed = allowed
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _https(newurl, self.allowed):
            raise ValueError('Redirection hors GitHub refusee')
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def _open(url, allowed, timeout, accept):
    if not _https(url, allowed):
        raise ValueError('Source HTTPS GitHub requise')
    return build_opener(_Redirect(allowed)).open(Request(url, headers={
        'User-Agent':'Vanwa-Manager', 'Accept': accept}), timeout=timeout)

def _response_length(response):
    status=getattr(response,'status',None)
    if status is not None and status!=200:
        raise ValueError('Reponse HTTP partielle ou inattendue')
    headers=getattr(response,'headers',{})
    value=headers.get('Content-Length')
    if value is None:return None
    if not isinstance(value,str) or not re.fullmatch(r'[0-9]{1,20}',value):
        raise ValueError('Taille de reponse incoherente')
    if hasattr(headers,'get_all') and len(headers.get_all('Content-Length'))!=1:
        raise ValueError('Taille de reponse incoherente')
    return int(value)



def fetch_releases(*, progress=None):
    if progress is not None: progress.phase('discovery')
    raw=bytearray(); deadline=time.monotonic()+60
    with _open(API, {'api.github.com'}, 5, 'application/vnd.github+json') as response:
        length=_response_length(response)
        if length is not None and length>2*1024**2:raise ValueError('Index de versions trop grand')
        while True:
            if progress is not None: progress.check()
            if time.monotonic()>deadline: raise TimeoutError('Requete trop longue')
            block=response.read1(CHUNK) if isinstance(response,HTTPResponse) else response.read(CHUNK)
            if time.monotonic()>deadline: raise TimeoutError('Requete trop longue')
            if not block: break
            raw.extend(block)
            if len(raw)>2*1024**2: raise ValueError('Index de versions trop grand')
    if length is not None and len(raw)!=length: raise ValueError('Taille de telechargement incomplete')
    if progress is not None: progress.phase('selection')
    return json.loads(raw)

def native_metadata(root):
    p=Path(root)/NATIVE
    if not p.exists() or p.is_symlink() or not p.is_file():
        return None
    try:
        if p.stat().st_size>8192:
            return None
        raw=json.loads(p.read_bytes())
        if raw.get('schema')!=1 or raw.get('layout')!='native-mbr':
            return None
        version_key(raw['iso_version'])
        if not re.fullmatch(r'[0-9a-f]{64}', raw['iso_sha256']):
            return None
        size, start, capacity = (raw[name] for name in ('iso_bytes','data_start_sector','capacity_bytes'))
        if (any(type(n) is not int for n in (size,start,capacity))
                or not 0 < size <= start*512 or size%512 or start%2048 or capacity%512
                or not 0 < start < capacity//512 <= 0xffffffff):
            return None
        return raw
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None

def iso_state(root):
    meta=native_metadata(root)
    return meta['iso_version'] if meta is not None else None

def validate_iso_candidate(candidate,root):
    meta=native_metadata(root)
    if meta is None:
        raise ValueError('Geometrie native non identifiee, telechargement ISO refuse')
    if version_key(candidate.version)<=version_key(meta['iso_version']):
        raise ValueError('ISO identique ou ancienne')
    if not 0<candidate.size<=min(ISO_LIMIT,meta['data_start_sector']*512) or candidate.size%512:
        raise ValueError('ISO trop grande pour la zone reservee/FAT32 ou longueur non alignee')
    return meta

def check_updates(root, manager_version, *, fetch=fetch_releases, progress=None):
    current={'manager':manager_version,'iso':iso_state(root)}
    channel='stable' if version_key(manager_version)[3] else 'development'
    if progress is not None:
        progress.phase('discovery')
        releases=fetch(progress=progress) if fetch is fetch_releases else fetch()
        progress.phase('selection')
    else: releases=fetch()
    return current, select(releases, current, channel)

def _regular(p):
    return not p.is_symlink() and p.is_file()

def _directory(p):
    return not p.is_symlink() and p.is_dir()

def usb_identity(root):
    root=Path(root).resolve(strict=True)
    if not _regular(root/MARKER) or not _directory(root/'certificat'):
        raise ValueError('Partition Vanwa preparee requise')
    if os.name=='nt':
        import ctypes
        from ctypes import wintypes
        if str(root)!=root.anchor:
            raise ValueError('Racine du volume requise')
        kernel=ctypes.windll.kernel32
        if kernel.GetDriveTypeW(str(root))!=2:
            raise ValueError('Support amovible Windows non confirme')
        label=ctypes.create_unicode_buffer(256)
        fstype=ctypes.create_unicode_buffer(64)
        serial=wintypes.DWORD()
        if not kernel.GetVolumeInformationW(str(root),label,len(label),ctypes.byref(serial),None,None,fstype,len(fstype)):
            raise OSError('Volume indisponible')
        if label.value!='VANWA_DATA' or fstype.value not in ('FAT32','exFAT'):
            raise ValueError('VANWA_DATA FAT32/exFAT requis')
        return ('windows',str(root),serial.value)
    mount=json.loads(subprocess.check_output(['findmnt','--json','--mountpoint',str(root),'--output','TARGET,SOURCE,FSTYPE,OPTIONS,MAJ:MIN'],text=True,timeout=3))['filesystems']
    if len(mount)!=1 or mount[0]['fstype'] not in ('vfat','exfat') or 'rw' not in mount[0]['options'].split(','):
        raise ValueError('Partition FAT32/exFAT montee en ecriture requise')
    source=Path(mount[0]['source'])
    if not stat.S_ISBLK(source.stat().st_mode):
        raise ValueError('Partition bloc requise')
    label=subprocess.check_output(['lsblk','-ndo','LABEL',str(source)],text=True,timeout=3).strip()
    parent=subprocess.check_output(['lsblk','-ndo','PKNAME',str(source)],text=True,timeout=3).strip()
    if label!='VANWA_DATA' or not parent or not any(p.startswith('usb') and p[3:].isdigit() for p in Path('/sys/class/block',parent).resolve(strict=True).parts):
        raise ValueError('VANWA_DATA USB requis')
    return ('linux',mount[0]['maj:min'],str(source),root.stat().st_dev,root.stat().st_ino)

def _fsync_dir(p):
    if os.name!='nt':
        fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try: os.fsync(fd)
        finally: os.close(fd)

def _mkdir(p):
    p.mkdir(exist_ok=True)
    if not _directory(p):
        raise ValueError('Repertoire de mise a jour non valide')

def _rename_new(source,destination):
    """Atomic no-clobber; fail closed if the filesystem cannot guarantee it."""
    if os.name=='nt':
        os.rename(source,destination)
        return
    import ctypes
    libc=ctypes.CDLL(None,use_errno=True)
    fn=getattr(libc,'renameat2',None)
    if fn is None:
        raise OSError('Renommage atomique exclusif indisponible')
    fn.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint)
    fn.restype=ctypes.c_int
    if fn(-100,os.fsencode(source),-100,os.fsencode(destination),1)!=0:
        n=ctypes.get_errno()
        raise OSError(n,os.strerror(n),str(destination))

def digest_stream(path, *, progress=None, metric=None, check=None):
    h=hashlib.sha256(); count=0; total=Path(path).stat().st_size
    if progress is not None and metric is not None: progress.phase(metric,total)
    checked=0
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(CHUNK),b''):
            if progress is not None: progress.check()
            count+=len(b)
            if count>total: raise ValueError('Taille de reponse incoherente')
            h.update(b)
            if check is not None and count-checked>=16*CHUNK: check();checked=count
            if progress is not None and metric is not None: progress.advance(count)
    if count!=total: raise ValueError('Taille de reponse incoherente')
    if check is not None: check()
    return h.hexdigest()


def file_digest(path):
    return digest_stream(path)


def _download(candidate, destination, check, opener, progress=None):
    h=hashlib.sha256(); count=0; checked=0; deadline=time.monotonic()+3600
    if progress is not None: progress.phase('connect')
    with opener(candidate.url) as inp, destination.open('xb') as out:
        length=_response_length(inp)
        if length is not None and length!=candidate.size:
            raise ValueError('Taille de reponse incoherente')
        if progress is not None: progress.phase('download',candidate.size)
        while True:
            if progress is not None: progress.check()
            if time.monotonic()>deadline:
                raise TimeoutError('Telechargement trop long')
            b=inp.read1(CHUNK) if isinstance(inp,HTTPResponse) else inp.read(CHUNK)
            if time.monotonic()>deadline: raise TimeoutError('Telechargement trop long')
            if not b: break
            count+=len(b)
            if count>candidate.size: raise ValueError('Taille de telechargement depassee')
            h.update(b);out.write(b)
            if count-checked>=16*CHUNK: check();checked=count
            if progress is not None: progress.advance(count)
        if progress is not None: progress.phase('sync_download')
        out.flush();os.fsync(out.fileno())
    check()
    if count!=candidate.size: raise ValueError('Taille de telechargement incomplete')
    if h.hexdigest()!=candidate.digest:
        raise ValueError('Integrite du telechargement incorrecte')
    if digest_stream(destination,progress=progress,metric='sha_download',check=check)!=candidate.digest:
        raise ValueError('Integrite du telechargement incorrecte')

def download_asset(candidate, root, *, guard=usb_identity, opener=None, progress=None):
    """Publish only a verified file in staging, never rewrite the boot device."""
    if not isinstance(candidate,Candidate):
        raise ValueError('Candidat invalide')
    version_key(candidate.version)
    raw={'name':candidate.name,'state':'uploaded','size':candidate.size,'digest':'sha256:'+candidate.digest,'browser_download_url':candidate.url}
    if candidate_from_asset(raw,candidate.component,candidate.version,candidate.tag)!=candidate or candidate.tag!='v'+candidate.version:
        raise ValueError('Candidat non canonique')
    root=Path(root).resolve(strict=True); identity=guard(root)
    def check():
        if guard(root)!=identity:
            raise RuntimeError('Support Vanwa change, arret sans nettoyage sur un autre disque')
    if opener is None:
        opener=lambda url:_open(url,{'github.com','release-assets.githubusercontent.com','objects.githubusercontent.com'},15,'application/octet-stream')
    check()
    if candidate.component=='iso':
        validate_iso_candidate(candidate,root)
    state=root/STATE;directory=state/'downloads'
    for parent in (state,directory):
        if (parent.exists() or parent.is_symlink()) and not _directory(parent):
            raise ValueError('Repertoire de mise a jour non valide')
    target=directory/candidate.name
    if target.exists() or target.is_symlink():
        if _regular(target) and target.stat().st_size==candidate.size and digest_stream(target,progress=progress,metric='sha_existing',check=check)==candidate.digest:
            return target
        raise FileExistsError('Telechargement existant different, aucun ecrasement')
    if shutil.disk_usage(root).free<candidate.size+16*CHUNK:
        raise OSError('Espace libre insuffisant')
    check();_mkdir(state);_mkdir(directory);check()
    temp=Path(tempfile.mkdtemp(prefix='stage-',dir=directory));partial=temp/'download.part'
    try:
        _download(candidate,partial,check,opener,progress=progress)
        if progress is not None: progress.phase('publish_download')
        check();_rename_new(partial,target);_fsync_dir(directory);check()
        if digest_stream(target,progress=progress,metric='sha_final',check=check)!=candidate.digest:
            raise ValueError('Relecture finale incorrecte')
        return target
    finally:
        check()
        if partial.exists() and _regular(partial):
            partial.unlink()
        temp.rmdir()
        _fsync_dir(directory)
