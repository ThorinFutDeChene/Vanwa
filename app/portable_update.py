"""Activate a complete versioned Manager alongside the running version."""
import ast
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile
from update_service import (STATE, Candidate, MARKER, _directory, _regular, _mkdir,
                            _rename_new, _fsync_dir, file_digest, usb_identity, version_key,
                            asset_name)
ENTRIES={'Manager','Runtime','LICENSE','NOTICE','Vanwa-Manager-Linux.sh','Vanwa-Manager-Windows.cmd'}
REQUIRED={'Manager/manager.py','Manager/identity.py','Manager/portable_launcher.py',
          'Manager/update_service.py','Manager/portable_update.py','Manager/native_update_ticket.py','Manager/native_iso_apply.py','Manager/update_view.py','Manager/requirements-manager.txt',
          'Runtime/Windows/python.exe','Vanwa-Manager-Linux.sh','Vanwa-Manager-Windows.cmd','LICENSE','NOTICE'}
MAX_FILES=30000
MAX_EXTRACTED=2*1024**3

def _version_from_identity(path):
    if not _regular(path) or path.stat().st_size>10000:
        raise ValueError('Identite Manager invalide')
    module=ast.parse(path.read_text(encoding='utf-8'))
    values=[n.value.value for n in module.body if isinstance(n,ast.Assign)
            and len(n.targets)==1 and isinstance(n.targets[0],ast.Name)
            and n.targets[0].id=='VERSION' and isinstance(n.value,ast.Constant)
            and isinstance(n.value.value,str)]
    if len(values)!=1:
        raise ValueError('Version du Manager invalide')
    version_key(values[0])
    return values[0]

def _zip_entries(z):
    infos=z.infolist()
    if not 0<len(infos)<=MAX_FILES or sum(x.file_size for x in infos)>MAX_EXTRACTED:
        raise ValueError('Charge utile trop grande')
    seen=set(); prefixes={}; files=set(); entries=[]
    for info in infos:
        n=info.filename.rstrip('/')
        parts=n.split('/')
        if not n or any(not p or p in ('.','..') or p.endswith(('.', ' ')) or
                        re.search(r'[\\:*?"<>|\x00-\x1f]',p) for p in parts):
            raise ValueError('Chemin ZIP invalide')
        if any(p.split('.')[0].casefold() in {'con','prn','aux','nul',*(f'com{i}' for i in range(1,10)),*(f'lpt{i}' for i in range(1,10))} for p in parts):
            raise ValueError('Nom Windows interdit')
        if n.casefold() in seen:
            raise ValueError('Collision ZIP')
        seen.add(n.casefold())
        for i in range(1,len(parts)+1):
            prefix='/'.join(parts[:i]);key=prefix.casefold()
            if key in prefixes and prefixes[key]!=prefix:
                raise ValueError('Collision de repertoires ZIP')
            prefixes[key]=prefix
        mode=(info.external_attr>>16)&0xffff
        if stat.S_IFMT(mode) not in (0,stat.S_IFREG,stat.S_IFDIR):
            raise ValueError('Lien ou fichier special ZIP interdit')
        if parts[0]=='certificat':
            if len(parts)!=1 or not info.is_dir():
                raise ValueError('Donnees utilisateur dans le paquet interdites')
            continue
        if parts[0] not in ENTRIES or (len(parts)>1 and parts[0] not in {'Manager','Runtime'}):
            raise ValueError('Contenu hors Manager interdit')
        if not info.is_dir():
            files.add(n)
        entries.append((info,PurePosixPath(n)))
    if not REQUIRED<=files:
        raise ValueError('Manager Windows/Linux complet requis')
    if not any(n.startswith('Runtime/Linux/wheels/') and n.endswith('.whl') for n in files):
        raise ValueError('Runtime Linux hors ligne manquant')
    return entries

def _state_file(root):
    return Path(root)/STATE/'active-manager.json'

def active_payload(root):
    """Return a previously verified payload, or None; never follow arbitrary paths."""
    root=Path(root)
    pointer=_state_file(root)
    if not _directory(root/STATE) or not _regular(pointer) or pointer.stat().st_size>16384:
        return None
    try:
        meta=json.loads(pointer.read_bytes());version=meta['version'];version_key(version)
        if meta['schema']!=1:
            return None
        manager=root/STATE/'manager'
        payload=manager/version
        if not _directory(manager) or not _directory(payload):
            return None
        ready=payload/'.ready.json'
        if not _regular(ready) or ready.stat().st_size>16384:
            return None
        info=json.loads(ready.read_bytes())
        if info['version']!=version or info['archive_sha256']!=meta['archive_sha256']:
            return None
        if set(info['critical'])!=REQUIRED:
            return None
        for name,digest in info['critical'].items():
            p=payload/name
            if (not _regular(p) or any(x.is_symlink() for x in p.parents if x.is_relative_to(payload))
                    or file_digest(p)!=digest):
                return None
        if _version_from_identity(payload/'Manager/identity.py')!=version:
            return None
        return payload
    except (OSError,ValueError,TypeError,KeyError,AttributeError,SyntaxError):
        return None

def _save_json(path, data, check):
    temp=None
    check()
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,prefix='.pending-',delete=False) as out:
            temp=Path(out.name);json.dump(data,out,sort_keys=True);out.write('\n');out.flush();os.fsync(out.fileno())
        check()
        if (path.exists() or path.is_symlink()) and not _regular(path):
            raise ValueError('Fichier etat non regulier')
        os.replace(temp,path);_fsync_dir(path.parent);check()
    finally:
        if temp is not None:
            check()
            if temp.exists(): temp.unlink()

def qualify_payload(payload):
    env=os.environ.copy()
    for key in ('VANWA_DATA_ROOT','PYTHONHOME','PYTHONPATH','VANWA_ALLOW_NETWORK'):
        env.pop(key,None)
    env.update(VANWA_LAUNCH_DISPATCHED='1',PYTHONDONTWRITEBYTECODE='1',PIP_NO_INDEX='1')
    if os.name=='nt':
        command=[str(payload/'Runtime/Windows/python.exe'),'-B',str(payload/'Manager/manager.py'),'--self-test']
    else:
        command=['sh',str(payload/'Vanwa-Manager-Linux.sh'),'--self-test']
    result=subprocess.run(command,cwd=payload,env=env,check=True,timeout=180,
                          stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    if 'VANWA_MANAGER_SELF_TEST_OK=1' not in result.stdout.splitlines():
        raise ValueError('Autotest de la nouvelle version non confirme')

def activate(candidate, archive, root, current_version, *, guard=usb_identity, smoke=qualify_payload):
    """Do not replace currently running files; select new version after full extraction."""
    if not isinstance(candidate,Candidate) or candidate.component!='manager' or candidate.name!=asset_name(candidate.version,'manager'):
        raise ValueError('Candidat Manager invalide')
    if version_key(candidate.version)<=version_key(current_version):
        raise ValueError('Version identique ou ancienne interdite')
    root=Path(root).resolve(strict=True);identity=guard(root)
    initial=root.stat()
    def check(full=True):
        current=root.stat()
        if (current.st_dev,current.st_ino)!=(initial.st_dev,initial.st_ino) or (full and guard(root)!=identity):
            raise RuntimeError('Support Vanwa change, arret')
    state=root/STATE
    downloads=state/'downloads'
    archive=Path(archive)
    if (archive!=downloads/candidate.name or not _directory(state) or not _directory(downloads)
            or not _regular(archive) or archive.stat().st_size!=candidate.size or file_digest(archive)!=candidate.digest):
        raise ValueError('Archive exacte telechargee requise')
    check();manager=state/'manager';_mkdir(manager);check()
    target=manager/candidate.version
    if target.exists() or target.is_symlink():
        raise FileExistsError('Candidat Manager deja present; aucun ecrasement')
    previous=active_payload(root)
    if previous and version_key(candidate.version)<=version_key(previous.name):
        raise ValueError('Une version plus recente est deja active')
    with zipfile.ZipFile(archive) as z:
        entries=_zip_entries(z)
        if shutil.disk_usage(root).free<sum(x.file_size for x,_ in entries)+16*1024**2:
            raise OSError('Espace libre insuffisant')
        stage=Path(tempfile.mkdtemp(prefix='stage-',dir=manager))
        try:
            for index,(info,relative) in enumerate(entries):
                check(full=index%64==0)
                p=stage.joinpath(*relative.parts)
                if info.is_dir():
                    p.mkdir(parents=True,exist_ok=True)
                    continue
                p.parent.mkdir(parents=True,exist_ok=True)
                with z.open(info) as inp,p.open('xb') as out:
                    shutil.copyfileobj(inp,out,length=1024**2);out.flush();os.fsync(out.fileno())
                if p.stat().st_size!=info.file_size:
                    raise ValueError('Taille de fichier extrait incorrecte')
            if _version_from_identity(stage/'Manager/identity.py')!=candidate.version:
                raise ValueError('Version embarquee differente')
            with (stage/'Runtime/Windows/python.exe').open('rb') as exe:
                if exe.read(2)!=b'MZ':
                    raise ValueError('Runtime Windows invalide')
            critical={n:file_digest(stage/n) for n in sorted(REQUIRED)}
            # Include every staged regular file in durable read-back qualification.
            for info,relative in entries:
                if info.is_dir():
                    continue
                h=__import__('hashlib').sha256()
                with z.open(info) as inp:
                    for part in iter(lambda:inp.read(1024**2),b''):h.update(part)
                if file_digest(stage.joinpath(*relative.parts))!=h.hexdigest():
                    raise ValueError('Relecture fichier extrait incorrecte')
            check()
            smoke(stage)
            if any(file_digest(stage/n)!=h for n,h in critical.items()):
                raise ValueError('Fichiers critiques modifies apres autotest')
            check()
            _save_json(stage/'.ready.json',{'version':candidate.version,'archive_sha256':candidate.digest,'critical':critical},check)
            _rename_new(stage,target);_fsync_dir(manager);check()
            # Existing root / previous version remains entirely intact.
            _save_json(_state_file(root),{'schema':1,'version':candidate.version,'archive_sha256':candidate.digest,
                'previous':previous.name if previous else None},check)
            if active_payload(root)!=target:
                raise ValueError('Activation non verifiee')
        finally:
            check()
            if stage.exists() and _directory(stage):
                shutil.rmtree(stage)
                _fsync_dir(manager)
    return target

ROOT_LAUNCHER = 'Vanwa-Manager.py'
LAUNCHER_MEMBER = 'Manager/' + ROOT_LAUNCHER


def install_root_launcher(root, running_payload, *, guard=usb_identity):
    """Explicit DEV5→DEV6 bootstrap migration; never replace the base launcher.

    DEV5's ZIP validator does not allow a new root path. The current Manager
    must have been activated through its normal verified versioned archive.
    Read the new launcher from that archive and compare the extracted copy,
    before publishing a single new file at the USB root.
    """
    root = Path(root).resolve(strict=True)
    identity = guard(root)
    initial = root.stat()
    def check():
        current = root.stat()
        if (current.st_dev, current.st_ino) != (initial.st_dev, initial.st_ino) or guard(root) != identity:
            raise RuntimeError('Support Vanwa change, arret')
    running_payload = Path(running_payload).resolve(strict=True)
    active = active_payload(root)
    if active is None or running_payload != active:
        raise ValueError('Relancer le Manager mis a jour avant de creer le lanceur.')
    check()
    meta = json.loads(_state_file(root).read_bytes())
    version_key(meta['version'])
    archive = root/STATE/'downloads'/asset_name(meta['version'], 'manager')
    if (not _directory(archive.parent) or not _regular(archive)
            or not re.fullmatch(r'[0-9a-f]{64}', meta['archive_sha256'])
            or file_digest(archive) != meta['archive_sha256']):
        raise ValueError('Archive de mise a jour verifiee introuvable.')
    source = active/LAUNCHER_MEMBER
    with zipfile.ZipFile(archive) as z:
        names = {path.as_posix(): info for info,path in _zip_entries(z)}
        member = names.get(LAUNCHER_MEMBER)
        if member is None or member.is_dir() or not 1 <= member.file_size <= 64*1024:
            raise ValueError('Lanceur Python absent ou invalide dans cette version.')
        data = z.read(member)
    if (not _regular(source) or source.parent.is_symlink() or source.stat().st_size != len(data)
            or source.read_bytes() != data):
        raise ValueError('Lanceur Python extrait non conforme.')
    check()
    target = root/ROOT_LAUNCHER
    matches = [p for p in root.iterdir() if p.name.casefold() == ROOT_LAUNCHER.casefold()]
    if matches:
        if len(matches) == 1 and matches[0].name == ROOT_LAUNCHER and _regular(target) and target.stat().st_size == len(data) and target.read_bytes() == data:
            return target
        raise FileExistsError('Un lanceur Python existe deja ; aucun ecrasement.')
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=root, prefix='.vanwa-launcher-', delete=False) as out:
            tmp = Path(out.name)
            out.write(data); out.flush(); os.fsync(out.fileno())
        check()
        if active_payload(root) != active or json.loads(_state_file(root).read_bytes()) != meta:
            raise RuntimeError('Version active changee ; relancer le Manager.')
        _rename_new(tmp, target)
        _fsync_dir(root)
        check()
        if not _regular(target) or target.read_bytes() != data:
            raise OSError('Relecture du lanceur Python incorrecte.')
        return target
    finally:
        if tmp is not None:
            check()
            if tmp.exists():
                tmp.unlink()
