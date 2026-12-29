"""User-host ISO assistant and controlled handoff. No privileged Python here.

The sole elevation is a fixed, independently installed root-owned helper.
Its protocol binds the operator-confirmed USB, source/target version and hashes,
and waits for a second bounded write/cancel message. No shell, sudo, arbitrary
root paths, password handling, or fallback execution.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from queue import Queue, Empty, Full

HELPER = Path('/usr/libexec/vanwa-native-update-helper')
PKEXEC = Path('/usr/bin/pkexec')
HOST_PYTHON = Path('/usr/bin/python3')
BACKUP_ROOT = Path('/var/lib/vanwa-native-update')
HELPER_VERSION = '0.1.0~dev12'
HELPER_PACKAGE = 'vanwa-native-update-helper'
HELPER_DEB = 'vanwa-native-update-helper_0.1.0~dev12_all.deb'
MODULES = (
    'native_graphical_update.py', 'native_iso_apply.py',
    'native_update_journal.py', 'native_update_progress.py',
    'export_destination.py',
)
MAX_MESSAGE = 8192
MAX_MODULE = 512*1024
HEX = re.compile(r'[a-f0-9]{64}\Z')
SESSION = re.compile(r'[a-f0-9]{32}\Z')
TICKET = re.compile(r'Vanwa-v[0-9][0-9.dev-]*-amd64\.ticket\.json\Z')
HANDOFF_TIMEOUT = 20
AUTH_TIMEOUT = 180
FLAGS = ('backup_verified', 'write_started', 'readback_verified', 'data_verified')


class GraphicalUnavailable(RuntimeError):
    pass


class ProtocolError(RuntimeError):
    pass


class HelperFailure(RuntimeError):
    def __init__(self,message,code=1):
        super().__init__(message)
        self.code=code


def _trusted_executable(path):
    """Fixed system installation boundary; every path component root-owned."""
    path = Path(path)
    if not path.is_absolute():
        return False
    try:
        for parent in path.parents:
            info=parent.lstat()
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0
                    or info.st_mode & 0o022):
                return False
        info=path.lstat()
        return (stat.S_ISREG(info.st_mode) and info.st_uid == 0
                and not info.st_mode & 0o022 and bool(info.st_mode & 0o111))
    except OSError:
        return False


def require_graphical():
    if os.name != 'posix' or not hasattr(os,'geteuid') or os.geteuid()==0:
        raise GraphicalUnavailable('Assistant ISO : Linux installé, utilisateur normal requis.')
    if not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        raise GraphicalUnavailable('Aucune session graphique locale détectée.')
    if not _trusted_executable(HELPER):
        raise GraphicalUnavailable(
            'Assistant privilégié Vanwa absent ou installation non fiable. '
            f'Installer une fois le paquet officiel {HELPER_DEB}, avec vérification SHA-256 selon la notice ; '
            'le Manager n’installe ni n’élève un script depuis la clé.')
    if not _trusted_executable(PKEXEC):
        raise GraphicalUnavailable('PolicyKit/pkexec système indisponible ou installation non fiable.')
    try:
        version=subprocess.run(['/usr/bin/dpkg-query','-W','-f=${Status} ${Version}',HELPER_PACKAGE],
                               stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                               text=True,check=True,timeout=5).stdout.strip()
    except (OSError,subprocess.SubprocessError) as exc:
        raise GraphicalUnavailable(f'Paquet hôte {HELPER_DEB} non confirmé.') from exc
    if version!=f'install ok installed {HELPER_VERSION}':
        raise GraphicalUnavailable(f'Version du paquet hôte incompatible ; installer {HELPER_DEB}.')


def _read_regular(path, max_size=MAX_MODULE):
    path=Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError('Fichier assistant non régulier')
    fd=os.open(path, os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_NONBLOCK',0))
    with os.fdopen(fd,'rb') as source:
        before=os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode) or not 1<=before.st_size<=max_size:
            raise ValueError('Taille de fichier assistant invalide')
        data=source.read(max_size+1)
        after=os.fstat(source.fileno())
        if len(data)!=before.st_size or (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
            raise ValueError('Fichier assistant modifié pendant la copie')
        return data


def _write_private(path, data):
    fd=os.open(path, os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
    with os.fdopen(fd,'wb') as target:
        target.write(data);target.flush();os.fsync(target.fileno())


def _sync_directory(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)


def _verified_modules(root, source):
    """Check current active version against its exact previously verified ZIP.

    Fresh/base portable layouts have no active ZIP; they are copied/read-back
    as ordinary unprivileged application code only, never elevated.
    """
    from portable_update import active_payload
    from update_service import STATE, asset_name, file_digest, _regular
    import zipfile
    source=Path(source).resolve(strict=True)
    data={name:_read_regular(source/name) for name in MODULES}
    expected=root/STATE/'manager'
    if source.is_relative_to(expected):
        active=active_payload(root)
        if active is None or source != active/'Manager':
            raise ValueError('Version Manager active non conforme ; relancer le Manager.')
        pointer=json.loads(_read_regular(root/STATE/'active-manager.json',16384))
        archive=root/STATE/'downloads'/asset_name(pointer['version'],'manager')
        if (not _regular(archive) or not HEX.fullmatch(pointer['archive_sha256'])
                or file_digest(archive)!=pointer['archive_sha256']):
            raise ValueError('Archive Manager vérifiée introuvable ou altérée.')
        with zipfile.ZipFile(archive) as zip_file:
            for name,content in data.items():
                member='Manager/'+name
                matches=[item for item in zip_file.infolist() if item.filename==member]
                if (len(matches)!=1 or matches[0].file_size!=len(content)
                        or zip_file.read(matches[0])!=content):
                    raise ValueError('Module assistant non conforme à l’archive Manager.')
        if active_payload(root)!=active:
            raise ValueError('Version Manager active modifiée.')
    elif source != root/'Manager':
        raise ValueError('Emplacement Manager non reconnu.')
    return data


def stage_graphical(root, source, ticket_name, *, host=None, check=None, load=None):
    """Private host snapshot. The root helper will never import these files."""
    from update_service import usb_identity
    root=Path(root).resolve(strict=True)
    if not isinstance(ticket_name,str) or not TICKET.fullmatch(ticket_name):
        raise ValueError('Ticket ISO non canonique')
    check=check or usb_identity
    load=load or _verified_modules
    identity=check(root)
    host=Path.home() if host is None else Path(host)
    host=host.resolve(strict=True)
    if (host.is_relative_to(root) or (root.is_mount() and host.stat().st_dev==root.stat().st_dev)):
        raise ValueError('Stockage assistant sur le PC hôte requis.')
    folder=Path(tempfile.mkdtemp(prefix='Vanwa-ISO-graphique-',dir=host))
    data=load(root,source)
    if set(data)!=set(MODULES):
        raise ValueError('Assistant incomplet')
    hashes={}
    for name in MODULES:
        content=data[name]
        if not isinstance(content,bytes) or not 1<=len(content)<=MAX_MODULE:
            raise ValueError('Module assistant invalide')
        _write_private(folder/name,content)
        digest=hashlib.sha256(content).hexdigest()
        if hashlib.sha256(_read_regular(folder/name)).hexdigest()!=digest:
            raise ValueError('Copie assistant non conforme')
        hashes[name]=digest
    if check(root)!=identity:
        raise RuntimeError('Support Vanwa changé pendant le transfert.')
    config={'schema':1,'session':uuid.uuid4().hex,'root':str(root),'ticket':ticket_name,
            'parent_pid':os.getpid(),'hashes':hashes}
    _write_private(folder/'handoff.json',json.dumps(config,sort_keys=True).encode()+b'\n')
    _sync_directory(folder)
    return folder,config


def validate_stage(folder):
    folder=Path(folder).resolve(strict=True)
    if folder!=Path.cwd().resolve():
        raise ValueError('Répertoire hôte assistant invalide')
    info=folder.stat()
    if info.st_uid!=os.getuid() or info.st_mode&0o077:
        raise ValueError('Dossier assistant privé requis')
    cfg=json.loads(_read_regular(folder/'handoff.json',MAX_MESSAGE))
    if (not isinstance(cfg,dict) or set(cfg)!={'schema','session','root','ticket','parent_pid','hashes'}
            or cfg['schema']!=1 or not SESSION.fullmatch(cfg['session']) or not TICKET.fullmatch(cfg['ticket'])
            or type(cfg['parent_pid']) is not int or cfg['parent_pid']<=0
            or set(cfg['hashes'])!=set(MODULES)):
        raise ValueError('Transfert assistant invalide')
    root=Path(cfg['root']).resolve(strict=True)
    if root!=Path(cfg['root']) or folder.is_relative_to(root) or (root.is_mount() and folder.stat().st_dev==root.stat().st_dev):
        raise ValueError('Exécution depuis le PC hôte requise')
    for name in MODULES:
        if hashlib.sha256(_read_regular(folder/name)).hexdigest()!=cfg['hashes'][name]:
            raise ValueError('Intégrité assistant non confirmée')
    return cfg


def _write_message(stream, value):
    data=json.dumps(value,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()+b'\n'
    if len(data)>MAX_MESSAGE:
        raise ProtocolError('Message assistant trop grand')
    stream.write(data);stream.flush()


def _read_message(stream):
    line=stream.readline(MAX_MESSAGE+1)
    if not line:
        return None
    if len(line)>MAX_MESSAGE or not line.endswith(b'\n'):
        raise ProtocolError('Message privilégié incomplet ou trop grand')
    obj=json.loads(line)
    if not isinstance(obj,dict):
        raise ProtocolError('Message privilégié invalide')
    return obj


def _read_ready(proc, session, timeout=HANDOFF_TIMEOUT):
    deadline=time.monotonic()+timeout
    buffer=b''
    while len(buffer)<MAX_MESSAGE and time.monotonic()<deadline:
        if proc.poll() is not None:
            break
        readable,_,_=select.select([proc.stdout],[],[],min(.2,max(0,deadline-time.monotonic())))
        if readable:
            part=os.read(proc.stdout.fileno(),MAX_MESSAGE-len(buffer))
            if not part:break
            buffer+=part
            if b'\n' in buffer:
                try:
                    if json.loads(buffer)=={'type':'ready','session':session}:
                        return
                except (ValueError,UnicodeError):
                    pass
                break
    raise GraphicalUnavailable('L’assistant hôte n’a pas confirmé le transfert ; Manager conservé.')


class Handoff:
    def __init__(self, process, session):
        self.process,self.session=process,session
        self.released=False

    def release(self):
        if self.released or self.process.poll() is not None:
            raise GraphicalUnavailable('Assistant indisponible avant fermeture du Manager.')
        _write_message(self.process.stdin,{'type':'go','session':self.session})
        self.process.stdin.close()
        self.process.stdout.close()
        self.released=True

    def abort(self):
        if not self.released:
            for stream in (self.process.stdin,self.process.stdout):
                try:stream.close()
                except OSError:pass


def start_handoff(root, source, ticket_name):
    require_graphical()
    folder,cfg=stage_graphical(root,source,ticket_name)
    # The Manager can run in a temporary venv that its launcher deletes when
    # it exits. Use the installed Ubuntu Python/Tk, not that disposable venv.
    env=os.environ.copy()
    for key in ('PYTHONPATH','PYTHONHOME','VANWA_DATA_ROOT','VANWA_LAUNCH_DISPATCHED',
                'VANWA_PYTHON','VANWA_ALLOW_NETWORK','VIRTUAL_ENV'):
        env.pop(key,None)
    bootstrap="import runpy,sys; p=sys.argv.pop(1); sys.path.insert(0,p); runpy.run_module('native_graphical_update',run_name='__main__')"
    proc=subprocess.Popen([str(HOST_PYTHON),'-I','-B','-c',bootstrap,str(folder),'--host'],
                          cwd=folder,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,start_new_session=True)
    handoff=Handoff(proc,cfg['session'])
    try:_read_ready(proc,cfg['session'])
    except BaseException:
        handoff.abort()
        raise
    return handoff


def await_handoff(config, stream, *, timeout=HANDOFF_TIMEOUT):
    # A Manager crash without the explicit GO is not consent. The assistant
    # does not begin preflight until the owning Manager process has exited.
    if not select.select([stream],[],[],timeout)[0]:
        raise GraphicalUnavailable('Transfert non confirmé ; aucune opération lancée.')
    message=_read_message(stream)
    if message!={'type':'go','session':config['session']}:
        raise GraphicalUnavailable('Transfert non confirmé ; aucune opération lancée.')
    deadline=time.monotonic()+timeout
    while os.getppid()==config['parent_pid'] and time.monotonic()<deadline:
        time.sleep(.1)
    if os.getppid()==config['parent_pid']:
        raise GraphicalUnavailable('Manager toujours actif ; aucune opération lancée.')
    # Give the ordinary portable launcher chain time to release its cwd.
    # A busy mount is still refused by the installed helper, never forced.
    time.sleep(.4)


def prepare_request(root,ticket_name,journal):
    """Validate structure without a long read; helper verifies SHA in phase 4.
    This keeps privileged busy preflight ahead of long hashing/saving."""
    import native_iso_apply as native
    token=native._OBSERVER.set(journal)
    try:
        with journal.step(1):
            if (not str(root).startswith(('/run/media/','/media/')) or len(str(root))>512
                    or any(not c.isprintable() for c in str(root))):
                raise ValueError('Le mode graphique exige un montage natif sous /run/media ou /media.')
            meta,ticket,_=native.validate(root,ticket_name,verify_digest=False)
        with journal.step(2):
            native.verify_public_asset(ticket)
            dev,part,check=native.identify(root,meta)
            major=native.lscol(dev,'MAJ:MIN')
            model=native.lscol(dev,'MODEL')
            seq_path=Path('/sys/class/block',dev.name,'diskseq')
            diskseq=int(seq_path.read_text())
            if (not re.fullmatch(r'[0-9]{1,6}:[0-9]{1,6}',major) or not model or len(model)>128
                    or any(not c.isprintable() for c in model) or diskseq<=0):
                raise ValueError('Identité du support incomplète')
            check()
            journal.set_context(device=dev.name,boot_reserved_bytes=meta['data_start_sector']*512,
                                model=model,capacity=meta['capacity_bytes'],diskseq=diskseq)
        request={'schema':1,'transaction_id':uuid.UUID(journal.update_id).hex,'root':str(root),
                 'ticket_name':ticket_name,'serial':meta['usb_serial'],'capacity':meta['capacity_bytes'],
                 'major_minor':major,'model':model,'diskseq':diskseq,'old_version':meta['iso_version'],
                 'old_size':meta['iso_bytes'],'old_sha256':meta['iso_sha256'],
                 'data_start_sector':meta['data_start_sector'],'new_version':ticket['version'],
                 'new_size':ticket['size'],'new_sha256':ticket['sha256']}
        def check_again():
            check()
            if (int(seq_path.read_text())!=diskseq or native.lscol(dev,'MAJ:MIN')!=major
                    or native.lscol(dev,'MODEL')!=model
                    or native.read_json(root/'.vanwa-native.json')!=meta
                    or native.read_json(root/'.vanwa-updates'/'downloads'/ticket_name)!=ticket):
                raise RuntimeError('Support ou ticket modifié après le récapitulatif.')
            check()
        return request,check_again
    finally:
        native._OBSERVER.reset(token)


def backup_path(request):
    return str(BACKUP_ROOT/str(os.getuid())/request['transaction_id'])


def confirmation_text(request):
    return (f"{request['model']} — {request['serial']}\n"
            f"Capacité : {request['capacity']:,} octets   |   Identité : {request['major_minor']}\n"
            f"Séquence d’identification : {request['diskseq']}\n"
            f"ISO : {request['old_version']} → {request['new_version']}\n"
            f"Sauvegarde externe : {backup_path(request)}\n\n"
            "La zone d’amorçage sera remplacée, sans formatage de VANWA_DATA. "
            "Les données, rapports et journaux seront sauvegardés et comparés.\n"
            "Après authentification : contrôle des applications bloquantes, puis vérification SHA-256 réelle. "
            "Une authentification système sécurisée sera demandée. "
            "Aucun mot de passe n’est recueilli par Vanwa.\n\n"
            "Confirmer la mise à jour de ce seul support ?")


def read_authentication(proc,cancelled,timeout=AUTH_TIMEOUT):
    """Bounded first hello, without sending any privileged request."""
    from native_update_journal import Cancelled
    deadline=time.monotonic()+timeout
    raw=bytearray()
    while len(raw)<=MAX_MESSAGE:
        if cancelled():
            raise Cancelled('Authentification annulée avant toute demande privilégiée.')
        remaining=deadline-time.monotonic()
        if remaining<=0:
            raise HelperFailure('Authentification système expirée ; fermer le dialogue natif s’il est encore ouvert.',124)
        if not select.select([proc.stdout],[],[],min(.2,remaining))[0]:
            continue
        chunk=os.read(proc.stdout.fileno(),1)
        if not chunk:return None
        raw.extend(chunk)
        if chunk==b'\n':
            hello=json.loads(raw)
            if hello!={'schema':1,'event':'authenticated'} or type(hello.get('schema')) is not int:
                raise ProtocolError('Protocole d’authentification incompatible')
            return hello
    raise ProtocolError('Réponse d’authentification trop grande')

def _remote_event(event):
    fields={'phase_start':{'status'}, 'phase_end':{'status'},
            'progress':{'metric','bytes_done','bytes_total'}, 'context':set(),
            'ready':set(), 'result':{'status','code','cause','backup_path'},
            'busy_scan':{'scan_id','stage','state','blockers','incomplete','waiting'},
            'busy_decision':{'scan_id','stage','action'},
            'unmount_attempt':{'partition'}, 'unmount_result':{'partition','returncode'},
            'archive_progress':{'metric','bytes_done','bytes_total','finished'}}
    if (not isinstance(event,dict) or event.get('schema')!=1
            or type(event.get('schema')) is not int or event.get('event') not in fields
            or type(event.get('phase')) is not int or event['phase'] not in range(0,15)
            or set(event)!={'schema','event','phase',*FLAGS}|fields[event['event']]
            or any(type(event[k]) is not bool for k in FLAGS)
            or event['phase']==0 and event['event'] not in ('result','busy_scan','busy_decision')):
        raise ProtocolError('Événement privilégié invalide')
    kind=event['event']
    def invalid():raise ProtocolError('Diagnostic de démontage invalide')
    if kind in ('busy_scan','busy_decision'):
        if (type(event['scan_id']) is not int or not 1<=event['scan_id']<=20
                or (event['stage'],event['phase']) not in (('before_backup',0),('before_unmount',9))):invalid()
    if kind=='busy_scan':
        if (event['state'] not in ('clear','busy','unknown') or type(event['waiting']) is not bool
                or type(event['incomplete']) is not bool or not isinstance(event['blockers'],list)
                or len(event['blockers'])>10):invalid()
        for row in event['blockers']:
            if (not isinstance(row,dict) or set(row)!={'pid','uid','program','user','partition','access'}
                    or type(row['pid']) is not int or not 1<=row['pid']<=2**31
                    or type(row['uid']) is not int or not 0<=row['uid']<=2**32-1
                    or any(not isinstance(row[k],str) or not re.fullmatch(r'[A-Za-z0-9_.+ ?-]{1,64}',row[k]) for k in ('program','user'))
                    or not isinstance(row['partition'],str) or not re.fullmatch(r'/dev/sd[a-z]+[123]?',row['partition'])
                    or not isinstance(row['access'],list) or not row['access']
                    or row['access']!=[a for a in ('cwd','root','exe','fd','mmap','namespace') if a in row['access']]):invalid()
        expected='busy' if event['blockers'] else 'unknown' if event['incomplete'] else 'clear'
        if event['state']!=expected or expected!='clear' and not event['waiting']:invalid()
    if kind=='busy_decision' and event['action'] not in ('retry','continue','cancel'):invalid()
    if kind in ('unmount_attempt','unmount_result'):
        if event['phase']!=9 or not isinstance(event['partition'],str) or not re.fullmatch(r'/dev/sd[a-z]+[123]',event['partition']):invalid()
        if kind=='unmount_result' and (type(event['returncode']) is not int or not -255<=event['returncode']<=255):invalid()
    if kind=='archive_progress':
        expected={7:'Sauvegarde données (archive)',8:'Lecture archive pour comparaison',9:'Lecture archive pour comparaison',13:'Lecture archive pour comparaison'}
        total=event['bytes_total'];done=event['bytes_done']
        if (event['phase'] not in expected or event['metric']!=expected[event['phase']] or type(done) is not int or not 0<=done<2**64
                or type(event['finished']) is not bool
                or total is None and (event['phase']!=7 or event['finished'])
                or total is not None and (type(total) is not int or not 0<total<2**64 or not done<=total)
                or event['phase']==7 and (event['finished']!=(total is not None) or event['finished'] and done!=total)
                or event['finished'] and done==0):invalid()
    return event


class BusyTrace:
    """Check busy-dialog and ordinary-unmount protocol in live and durable proof."""
    def __init__(self):
        self.scan_id=0;self.waiting=None;self.next_scan=None;self.next_wait=False;self.clear=set();self.attempt=None
        self.cancelled=False;self.unmount_failed=False;self.unmounted=set()
    def add(self,e):
        kind=e['event']
        def invalid():raise ProtocolError('Séquence de démontage incohérente')
        if kind=='busy_scan':
            stage=e['stage']
            if (self.cancelled or self.waiting or self.attempt or e['scan_id']!=self.scan_id+1
                    or self.next_scan is not None and self.next_scan!=stage
                    or self.next_wait and not e['waiting']):invalid()
            self.scan_id=e['scan_id'];self.next_scan=None;self.next_wait=False;self.clear.discard(stage)
            if e['waiting']:self.waiting=e
            elif e['state']=='clear':
                self.clear.add(stage)
                if stage=='before_unmount':self.unmount_failed=False;self.unmounted.clear()
            else:invalid()
        elif kind=='busy_decision':
            if (self.waiting is None or self.waiting['scan_id']!=e['scan_id'] or self.waiting['stage']!=e['stage']
                    or e['action']=='continue' and self.waiting['state']!='clear'):invalid()
            self.waiting=None
            if e['action']=='cancel':self.cancelled=True
            else:self.next_scan=e['stage'];self.next_wait=e['action']=='retry'
        elif kind=='unmount_attempt':
            if self.attempt or self.waiting or self.next_scan or self.unmount_failed or 'before_unmount' not in self.clear:invalid()
            self.attempt=e['partition']
        elif kind=='unmount_result':
            if self.attempt!=e['partition']:invalid()
            self.attempt=None
            if e['returncode']!=0:
                self.unmount_failed=True;self.clear.discard('before_unmount')
            else:self.unmounted.add(e['partition'])
        elif kind=='phase_start' and e['phase']==4:
            if self.waiting or self.next_scan or 'before_backup' not in self.clear:invalid()
        elif kind in ('phase_end','ready') and e['phase']==9:
            if self.cancelled or self.waiting or self.next_scan or self.attempt or self.unmount_failed or 'before_unmount' not in self.clear or not any(p.endswith('3') for p in self.unmounted):invalid()


class ArchiveTrace:
    """Track actual archive transfer and its successful return, never infer comparison success from offset."""
    def __init__(self):
        self.samples={}

    def add(self,e):
        phase=e['phase'];kind=e['event']
        def invalid():raise ProtocolError('Séquence de mesure d’archive incohérente')
        if kind=='archive_progress':
            previous=self.samples.get(phase)
            if previous is None or previous['finished']:
                # A second phase-9 comparison is possible after a new hold.
                if previous is not None and phase!=9:invalid()
                if e['finished'] or e['bytes_done']!=0:invalid()
            else:
                if e['bytes_done']<previous['bytes_done']:invalid()
                if phase!=7 and previous['bytes_total']!=e['bytes_total']:invalid()
                if phase==7 and not e['finished'] and e['bytes_total'] is not None:invalid()
            self.samples[phase]=e
        elif kind=='phase_end':
            if phase in (7,8,13) and not self.samples.get(phase,{}).get('finished',False):invalid()
            if phase==9 and phase in self.samples and not self.samples[phase]['finished']:invalid()


def _root_proof_file(path, limit):
    """Read an exact UID-specific ACL evidence file, never user-owned data."""
    path=Path(path)
    for parent in path.parents:
        info=parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022:
            raise ProtocolError('Répertoire de preuve privilégiée non fiable')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,'rb') as f:
        info=os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022
                or not 1<=info.st_size<=limit):
            raise ProtocolError('Preuve privilégiée non fiable')
        data=f.read(limit+1)
        after=os.fstat(f.fileno())
        named=path.lstat()
        if (len(data)!=info.st_size or (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)!=
                (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns)
                or (named.st_dev,named.st_ino)!=(info.st_dev,info.st_ino)):
            raise ProtocolError('Preuve privilégiée modifiée pendant la lecture')
        return data


def verify_privileged_result(request, *, reader=_root_proof_file):
    """Independent root proof; no trust in exit status or a single marker."""
    if not isinstance(request,dict) or not SESSION.fullmatch(str(request.get('transaction_id',''))):
        raise ProtocolError('Identifiant de preuve privilégiée invalide')
    base=Path(backup_path(request))
    confirmed=json.loads(reader(base/'request.json',MAX_MESSAGE))
    if confirmed!=request:
        raise ProtocolError('Preuve privilégiée liée à une autre demande')
    data=reader(base/'events.jsonl',32*1024**2)
    result=json.loads(reader(base/'result.json',MAX_MESSAGE))
    if not data.endswith(b'\n'):
        raise ProtocolError('Journal privilégié incomplet')
    current=3;active=False;ready=False
    busy=BusyTrace();archive=ArchiveTrace()
    flags=dict.fromkeys(FLAGS,False)
    final=None
    counters={}
    measurable={4:('Copie ISO',request['new_size']),5:('Lecture ancien amorçage',request['old_size']),6:('SHA-256 ancien amorçage',request['old_size']),
                9:('Contrôle ancien amorçage exclusif',request['old_size']),10:('Écriture ISO',request['new_size']),
                11:('Relecture ISO',request['new_size'])}
    for line in data.splitlines():
        if len(line)>MAX_MESSAGE or final is not None:
            raise ProtocolError('Journal privilégié non canonique')
        e=_remote_event(json.loads(line));kind=e['event'];phase=e['phase']
        busy.add(e);archive.add(e)
        if kind in ('busy_scan','busy_decision') and (phase==0 and (active or current!=3) or phase==9 and (not active or current!=9)):
            raise ProtocolError('Diagnostic de démontage hors phase')
        if kind=='archive_progress' and (not active or current!=phase):
            raise ProtocolError('Mesure archive hors phase')
        if kind in ('unmount_attempt','unmount_result') and (not active or current!=9):
            raise ProtocolError('Démontage hors phase')
        if kind!='context' and any(e[k]!=flags[k] for k in FLAGS):
            raise ProtocolError('Preuves privilégiées incohérentes')
        if kind=='phase_start':
            if active or phase!=current+1 or phase<4 or e['status']!='running' or (phase>=10 and not ready):
                raise ProtocolError('Séquence privilégiée incomplète')
            current=phase;active=True
        elif kind=='phase_end':
            if not active or phase!=current or e['status']!='success':
                raise ProtocolError('Séquence privilégiée incomplète')
            if phase in measurable and counters.get(phase)!=measurable[phase][1]:
                raise ProtocolError('Couverture mesurée privilégiée incomplète')
            active=False
        elif kind=='context':
            if not active or phase!=current:
                raise ProtocolError('Preuve privilégiée hors phase')
            changed=[k for k in FLAGS if e[k]!=flags[k]]
            expected={8:'backup_verified',10:'write_started',11:'readback_verified',13:'data_verified'}
            if changed!=[expected.get(phase)] or not all(e[k] is True for k in changed):
                raise ProtocolError('Preuve privilégiée contradictoire')
            flags.update({k:e[k] for k in changed})
        elif kind=='ready':
            if ready or active or phase!=9 or current!=9 or not flags['backup_verified']:
                raise ProtocolError('Séquence d’autorisation privilégiée incohérente')
            ready=True
        elif kind=='progress':
            if (not active or phase!=current or type(e['bytes_done']) is not int
                    or type(e['bytes_total']) is not int
                    or measurable.get(phase)!=(e['metric'],e['bytes_total'])
                    or not counters.get(phase,0)<=e['bytes_done']<=e['bytes_total']):
                raise ProtocolError('Mesure privilégiée invalide')
            counters[phase]=e['bytes_done']
        elif kind=='result':
            final=e
    if (final!=result or not final or final['status']!='success' or type(final['code']) is not int
            or final['code']!=0 or final['phase']!=14 or current!=14 or active or not ready
            or final['backup_path']!=str(base) or final['cause']!='verified' or not all(flags.values())):
        raise ProtocolError('Résultat privilégié vérifié absent')
    return final


def recovered_privileged_success(journal,model):
    """A complete independent root result can be shown separately, never
    silently turn an incomplete local mirror into a local success marker."""
    if not model or model.event.get('interaction')!='graphical':
        return False
    request=model.event.get('confirmed_request')
    if not isinstance(request,dict) or model.event.get('confirmation') is not True:
        return False
    try:
        if (uuid.UUID(Path(journal).parent.name).hex!=request['transaction_id']
                or model.event.get('backup_path')!=backup_path(request)
                or model.event.get('serial')!=request['serial']
                or model.event.get('source_version')!=request['old_version']
                or model.event.get('target_version')!=request['new_version']
                or model.event.get('model')!=request['model']
                or model.event.get('capacity')!=request['capacity']):
            return False
        verify_privileged_result(request)
        return True
    except (OSError,ValueError,TypeError,KeyError,ProtocolError):
        return False

class GraphicalController:
    """Worker-owned transaction and journal. UI only grants genuine consent."""
    def __init__(self, config, *, prepare=prepare_request, process=subprocess.Popen,
                 journal_factory=None, availability=require_graphical, auth_reader=read_authentication,
                 privileged_proof=verify_privileged_result):
        self.config=config
        self.root=Path(config['root'])
        self.prepare=prepare
        self.process=process
        self.availability=availability
        self.auth_reader=auth_reader
        self.privileged_proof=privileged_proof
        if journal_factory is None:
            from native_update_journal import Journal
            journal_factory=Journal
        self.journal_factory=journal_factory
        self.lock=threading.RLock()
        self.decision=threading.Event()
        self.cancelled=threading.Event()
        self.state='handoff'
        self.request=None
        self.journal=None
        self.write_authorized=False
        self.accepted=False
        self.done=False
        self.error=''
        self.result=None
        self.wait_total=0.
        self.wait_started=None
        self.space_required=None
        self.space_available=None
        self.busy_scan=None
        self.busy_action=None
        self.busy_signal=threading.Event()
        self.archive_sample=None

    def busy_reply(self,action):
        with self.lock:
            if (self.state!='blocked' or self.busy_scan is None or self.busy_action is not None
                    or self.cancelled.is_set() or action not in ('retry','continue')
                    or action=='continue' and self.busy_scan['state']!='clear'):
                return False
            self.busy_action=action;self.busy_signal.set();return True

    def confirm(self):
        with self.lock:
            if self.state!='confirmation' or self.cancelled.is_set() or self.request is None or self.decision.is_set():
                return False
            self.accepted=True
            self.decision.set()
            return True

    def cancel(self):
        with self.lock:
            if self.done or self.write_authorized:
                return False
            self.cancelled.set();self.decision.set();self.busy_signal.set()
            return True

    def snapshot(self):
        with self.lock:
            return dict(state=self.state,request=copy.deepcopy(self.request),
                        cancel_requested=self.cancelled.is_set(),accepted=self.accepted,
                        write_authorized=self.write_authorized,done=self.done,
                        journal_path=self.journal.path if self.journal is not None else None,
                        error=self.error,result=self.result,wait_total=self.wait_total,
                        wait_started=self.wait_started,space_required=self.space_required,space_available=self.space_available,
                        busy_scan=copy.deepcopy(self.busy_scan),busy_action=self.busy_action,
                        archive_sample=copy.deepcopy(self.archive_sample))

    def state_change(self,state, *, waiting=False):
        with self.lock:
            now=time.monotonic()
            if self.wait_started is not None:
                self.wait_total+=now-self.wait_started
            self.wait_started=now if waiting else None
            self.state=state
            wait_total=self.wait_total
        if self.journal is not None:
            self.journal.set_context(wait_state=state if waiting else None,
                                     user_wait_seconds=round(wait_total,3))

    def _abandon_auth(self,proc):
        # No request was sent. A late successful system authentication can
        # only encounter EOF; no backup, unmount or write can occur.
        for stream in (proc.stdin,proc.stdout):
            try:stream.close()
            except (OSError,ValueError):pass
        Thread=threading.Thread
        Thread(target=proc.wait,daemon=True,name='vanwa-auth-reaper').start()

    def _authenticate(self):
        from native_update_journal import Cancelled
        self.availability()
        proc=self.process([str(PKEXEC),'--disable-internal-agent',str(HELPER)],
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,start_new_session=True)
        try:
            hello=self.auth_reader(proc,self.cancelled.is_set)
            if hello is None:
                try:code=proc.wait(timeout=2)
                except subprocess.TimeoutExpired:code=124
                self.journal.set_context(helper_exit_code=code,
                                         helper_cause='AUTH_CANCELLED' if code==126 else 'AUTH_UNAVAILABLE_OR_DENIED')
                if code==126 or self.cancelled.is_set():
                    raise Cancelled('Mise a jour annulee')
                raise HelperFailure('Authentification refusée ou agent système indisponible.',code if code!=0 else 127)
            if hello!={'schema':1,'event':'authenticated'} or type(hello.get('schema')) is not int:
                raise ProtocolError('Protocole d’authentification incompatible')
            if self.cancelled.is_set():
                raise Cancelled('Mise a jour annulee')
            return proc
        except BaseException as exc:
            self._abandon_auth(proc)
            if isinstance(exc,HelperFailure) and exc.code==124:
                self.journal.set_context(helper_cause='AUTH_TIMEOUT',helper_exit_code=124)
            raise

    def _safe_drain(self,proc):
        # Never kill a potentially writing helper. Before authorization EOF
        # makes write impossible; afterwards let the helper finish its own
        # guarded transaction even if the UI protocol/journal is lost.
        try:proc.stdin.close()
        except (OSError,ValueError):pass
        try:
            while proc.stdout.read(MAX_MESSAGE):pass
        except (OSError,ValueError):pass
        try:return proc.wait()
        finally:
            try:proc.stdout.close()
            except (OSError,ValueError):pass

    def _stream(self,proc,first):
        journal=self.journal
        active=None
        flags={key:False for key in FLAGS}
        ready_seen=False
        busy=BusyTrace();archive=ArchiveTrace()
        sent_cancel=False
        terminal=None
        event=first
        try:
            while event is not None:
                e=_remote_event(event)
                kind,phase=e['event'],e['phase']
                busy.add(e);archive.add(e)
                if terminal is not None:
                    raise ProtocolError('Événement après résultat privilégié')
                if kind!='context' and any(e[k]!=flags[k] for k in FLAGS):
                    raise ProtocolError('Changement de preuve hors contexte')
                if kind=='phase_start':
                    if (active is not None or not 4<=phase<=14 or phase!=journal.completed+1
                            or e.get('status')!='running'
                            or (phase>=10 and not self.write_authorized)):
                        raise ProtocolError('Ordre des phases privilégiées incohérent')
                    active=journal.step(phase);active.__enter__()
                    with self.lock:self.archive_sample=None
                elif kind=='phase_end':
                    if (active is None or phase!=journal.phase or e.get('status')!='success'):
                        raise ProtocolError('Fin de phase privilégiée incohérente')
                    current=active;active=None;current.__exit__(None,None,None)
                elif kind=='progress':
                    metric=e.get('metric');done=e.get('bytes_done');total=e.get('bytes_total')
                    if (active is None or phase!=journal.phase or not isinstance(metric,str)
                            or (metric,total) != {
                                4:('Copie ISO',self.request['new_size']),
                                5:('Lecture ancien amorçage',self.request['old_size']),
                                6:('SHA-256 ancien amorçage',self.request['old_size']),
                                9:('Contrôle ancien amorçage exclusif',self.request['old_size']),
                                10:('Écriture ISO',self.request['new_size']),
                                11:('Relecture ISO',self.request['new_size']),
                            }.get(phase)
                            or type(done) is not int or type(total) is not int or not 0<=done<=total):
                        raise ProtocolError('Compteurs privilégiés invalides')
                    with self.lock:self.archive_sample=None
                    journal.progress(metric,done,total)
                elif kind=='context':
                    if active is None or phase!=journal.phase:
                        raise ProtocolError('Contexte privilégié hors phase')
                    changes={k:e[k] for k in FLAGS if e[k]!=flags[k]}
                    if not changes:
                        raise ProtocolError('Contexte privilégié vide')
                    allowed_phase={'backup_verified':8,'write_started':10,'readback_verified':11,'data_verified':13}
                    for key,value in changes.items():
                        if (type(value) is not bool or (flags[key] and not value)
                                or (value and not flags[key] and phase!=allowed_phase[key])
                                or (key=='write_started' and value and not self.write_authorized)):
                            raise ProtocolError('Preuve privilégiée contradictoire')
                        flags[key]=value
                    # Local write intent remains set even if a later helper
                    # fails before its first byte; never downgrade uncertainty.
                    journal.set_context(**{k:v for k,v in changes.items() if k!='write_started'})
                elif kind=='archive_progress':
                    if active is None or journal.phase!=phase:
                        raise ProtocolError('Mesure archive hors phase')
                    journal.emit('context',durable=e['finished'],archive_record=e)
                    now=time.monotonic()
                    with self.lock:
                        previous=self.archive_sample
                        if previous and not previous['finished']:
                            if e['bytes_done']<previous['bytes_done'] or e['metric']!=previous['metric']:
                                raise ProtocolError('Compteurs archive non monotones')
                        rate=None
                        if (previous and previous['metric']==e['metric'] and not previous['finished']
                                and e['bytes_done']>previous['bytes_done'] and now>previous['sample_time']):
                            rate=(e['bytes_done']-previous['bytes_done'])/(now-previous['sample_time'])
                        self.archive_sample={**e,'rate':rate,'sample_time':now}
                elif kind=='busy_scan':
                    if (phase==0 and (journal.completed!=3 or active is not None)
                            or phase==9 and (active is None or journal.phase!=9)):
                        raise ProtocolError('Diagnostic de démontage hors phase')
                    journal.emit('context',durable=True,busy_record=e)
                    if e['waiting']:
                        with self.lock:
                            self.busy_scan=e;self.busy_action=None;self.busy_signal.clear()
                            if self.cancelled.is_set():self.busy_signal.set()
                        self.state_change('blocked',waiting=True)
                        # Helper timeout is bounded at 300 s. End our waiting
                        # slightly earlier, offering a safe explicit cancel.
                        signalled=self.busy_signal.wait(295)
                        with self.lock:
                            action='cancel' if self.cancelled.is_set() or not signalled else self.busy_action
                            self.busy_action=action
                        if action not in ('cancel','retry','continue'):
                            raise ProtocolError('Décision de démontage invalide')
                        _write_message(proc.stdin,{'action':action,'scan_id':e['scan_id']})
                        self.state_change('cancelling' if action=='cancel' else 'processing')
                elif kind=='busy_decision':
                    if self.busy_scan is None or e['scan_id']!=self.busy_scan['scan_id'] or e['action']!=self.busy_action:
                        raise ProtocolError('Décision de démontage non confirmée')
                    journal.emit('context',durable=True,busy_record=e)
                    with self.lock:self.busy_scan=None;self.busy_action=None
                elif kind in ('unmount_attempt','unmount_result'):
                    if active is None or journal.phase!=9:
                        raise ProtocolError('Démontage hors phase')
                    journal.emit('context',durable=True,busy_record=e)
                elif kind=='ready':
                    if (ready_seen or active is not None or phase!=9 or journal.completed!=9
                            or not flags['backup_verified'] or flags['write_started']):
                        raise ProtocolError('Autorisation d’écriture hors séquence')
                    ready_seen=True
                    with self.lock:
                        sent_cancel=self.cancelled.is_set()
                        if sent_cancel:
                            self.state='cancelling'
                        else:
                            # Atomically close the cancellation gate before
                            # durable authorization. No UI lock during fsync.
                            self.write_authorized=True
                            self.state='authorizing'
                    if sent_cancel:
                        _write_message(proc.stdin,{'action':'cancel'})
                    else:
                        journal.begin_write()
                        _write_message(proc.stdin,{'action':'write'})
                        with self.lock:self.state='writing'
                    proc.stdin.close()

                elif kind=='result':
                    terminal=e
                    if active is not None:
                        current=active;active=None
                        if e.get('status')=='success':
                            raise ProtocolError('Résultat réussi avant fin de phase')
                        error=HelperFailure('Privileged operation not completed')
                        current.__exit__(type(error),error,None)
                event=_read_message(proc.stdout)
            code=proc.wait()
            if terminal is None:
                raise ProtocolError('Résultat privilégié absent')
            status=terminal.get('status')
            cause=terminal.get('cause')
            if (status not in ('success','cancelled','failed','interrupted')
                    or type(terminal.get('code')) is not int or terminal['code']!=code
                    or not isinstance(cause,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',cause)
                    or (terminal.get('backup_path')!=backup_path(self.request)
                        and not (terminal.get('backup_path')=='' and terminal['phase']==0
                                 and status!='success' and not any(flags.values())))
                    or any(type(terminal.get(k)) is not bool for k in FLAGS)
                    or any(terminal[k]!=flags[k] for k in FLAGS)):
                raise ProtocolError('Résultat privilégié incohérent')
            journal.set_context(helper_cause=cause,helper_exit_code=code,
                                privileged_evidence=bool(terminal.get('backup_path')))
            if status=='success':
                if (code!=0 or journal.completed!=14 or terminal['phase']!=14
                        or not ready_seen or not self.write_authorized or not all(flags.values())):
                    raise ProtocolError('Preuves de réussite incomplètes')
                if self.privileged_proof(self.request)!=terminal:
                    raise ProtocolError('Résultat privilégié durable différent')
                return 'success',0
            if status=='cancelled' and (self.write_authorized or flags['write_started']):
                raise ProtocolError('Annulation privilégiée incohérente')
            if code==0:
                raise ProtocolError('Code de sortie privilégié incohérent')
            return status,code
        except BaseException as exc:
            if active is not None:
                try:active.__exit__(type(exc),exc,None)
                except BaseException:pass
            self._safe_drain(proc)
            raise
        finally:
            try:proc.stdin.close()
            except (OSError,ValueError):pass
            try:proc.stdout.close()
            except (OSError,ValueError):pass

    def run(self):
        from native_update_journal import Cancelled
        status='failed';code=1;error=None;proc=None;stream_finished=False
        try:
            self.availability()
            self.journal=self.journal_factory(root=self.root,terminal=False)
            self.journal.set_context(interaction='graphical')
            self.state_change('preflight')
            if self.cancelled.is_set():raise Cancelled('Mise a jour annulee')
            request,check=self.prepare(self.root,self.config['ticket'],self.journal)
            with self.journal.step(3):
                with self.lock:self.request=request
                self.journal.set_context(source_version=request['old_version'],target_version=request['new_version'],
                                         serial=request['serial'],model=request['model'],capacity=request['capacity'],
                                         backup_path=backup_path(request))
                # Check the expected host filesystem where visible without
                # privilege. The helper independently checks actual staging.
                used=shutil.disk_usage(self.root).used
                required=used+request['old_size']+request['new_size']+256*1024**2
                estimate_path=BACKUP_ROOT if BACKUP_ROOT.exists() else BACKUP_ROOT.parent
                try:available=shutil.disk_usage(estimate_path).free
                except OSError:available=None
                with self.lock:
                    self.space_required=required
                    self.space_available=available
                if available is not None and available<required:
                    raise OSError('Espace hôte estimé insuffisant pour les sauvegardes et les ISO.')
                self.state_change('confirmation',waiting=True)
                self.decision.wait()
                if not self.accepted or self.cancelled.is_set():
                    raise Cancelled('Mise a jour annulee')
                self.state_change('preflight')
                check()
                if self.cancelled.is_set():raise Cancelled('Mise a jour annulee')
                self.journal.set_context(confirmation=True,confirmed_request=request)
                self.state_change('authentication',waiting=True)
                proc=self._authenticate()
                # Authenticated hello arrives before the helper receives any
                # request. System auth does not establish migration success.
                self.journal.set_context(helper_authenticated=True)
                self.state_change('processing')
            if self.cancelled.is_set():
                self._abandon_auth(proc);stream_finished=True
                raise Cancelled('Mise a jour annulee')
            _write_message(proc.stdin,request)
            first=_read_message(proc.stdout)
            status,code=self._stream(proc,first);stream_finished=True
        except Cancelled as exc:
            status='cancelled';code=126;error=exc
        except BaseException as exc:
            status='interrupted' if self.write_authorized or isinstance(exc,(ProtocolError,KeyboardInterrupt,EOFError)) else 'failed'
            code=getattr(exc,'code',1);error=exc
        finally:
            if proc is not None and not stream_finished:self._safe_drain(proc)
            self.error='' if error is None else str(error)[:350]
            if self.journal is not None:
                try:
                    try:self.state_change('finalizing')
                    except BaseException:pass
                    durable=self.journal.finish(status,code,verified=status=='success',error=error)
                except BaseException:
                    durable=False
                    self.journal._stop.set()
                    self.journal._thread.join()
                    try:self.journal._file.close()
                    except OSError:pass
                    self.journal.release_update_lock()
                if not durable:status='interrupted'
            with self.lock:
                self.result=status
                self.state='done'
                self.done=True


def can_reopen(request, *, previous=False):
    """Read-only check immediately before a new ordinary Manager launch."""
    import native_iso_apply as native
    try:
        root=Path(request['root']).resolve(strict=True)
        meta=native.read_json(root/'.vanwa-native.json')
        prefix='old' if previous else 'new'
        if (meta.get('iso_version')!=request[prefix+'_version']
                or meta.get('iso_sha256')!=request[prefix+'_sha256']
                or meta.get('iso_bytes')!=request[prefix+'_size']
                or meta.get('usb_serial')!=request['serial']
                or meta.get('capacity_bytes')!=request['capacity']
                or not (root/'.vanwa-recette').is_file()):
            return False
        dev,_,check=native.identify(root,meta)
        if (native.lscol(dev,'MAJ:MIN')!=request['major_minor']
                or int(Path('/sys/class/block',dev.name,'diskseq').read_text())!=request['diskseq']
                or native.lscol(dev,'MODEL')!=request['model']):
            return False
        check()
        launcher=root/'Vanwa-Manager.py'
        return launcher.is_file() and not launcher.is_symlink()
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError):
        return False


def reopen_manager(request, *, previous=False):
    if not can_reopen(request,previous=previous):
        raise RuntimeError('Clé non remontée, modifiée ou lanceur indisponible ; réouverture refusée.')
    root=Path(request['root'])
    env=os.environ.copy()
    for key in ('PYTHONPATH','PYTHONHOME','VANWA_DATA_ROOT','VANWA_LAUNCH_DISPATCHED',
                'VANWA_PYTHON','VANWA_ALLOW_NETWORK','VIRTUAL_ENV'):
        env.pop(key,None)
    return subprocess.Popen([str(HOST_PYTHON),'-B',str(root/'Vanwa-Manager.py')],
                            cwd=Path.home(),env=env,stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)


class GraphicalWindow:
    """Reactive host-only window; every disk/network operation is in a worker."""
    def __init__(self, window, controller, *, reopen_check=can_reopen):
        import tkinter as tk
        from tkinter import ttk
        self.window,self.controller=window,controller
        self.reopen_check=reopen_check
        self.queue=Queue(maxsize=1)
        self.stop=threading.Event()
        self.final=False
        self.journal_path=None
        self.privileged_path=None
        self.independent_verified=False
        self.request=None
        self.rendered_busy_scan=None
        self.actions=Queue()
        self.window.title('Vanwa — Assistant graphique de mise à jour ISO')
        self.window.configure(bg='#171B22')
        self.window.protocol('WM_DELETE_WINDOW',self.close)
        self.window.minsize(580,450)
        style=ttk.Style(window)
        style.theme_use('clam')
        style.configure('Vanwa.TFrame',background='#171B22')
        style.configure('Vanwa.TLabel',background='#171B22',foreground='#F2F1EE',font=('Sans',11))
        style.configure('VanwaHeading.TLabel',background='#171B22',foreground='#C47A2C',font=('Sans',15,'bold'))
        style.configure('Vanwa.TButton',background='#303844',foreground='#F2F1EE',padding=8)
        style.map('Vanwa.TButton',background=[('active','#C47A2C')],foreground=[('disabled','#ACB3BE')])
        style.configure('Vanwa.Horizontal.TProgressbar',background='#C47A2C',troughcolor='#303844')
        frame=ttk.Frame(window,padding=18,style='Vanwa.TFrame')
        frame.pack(fill='both',expand=True)
        self.heading=tk.StringVar(master=window,value='TRANSFERT DE L’ASSISTANT')
        self.summary=tk.StringVar(master=window,value='Préparation de la fenêtre hors de la clé. Aucun accès privilégié.')
        self.steps=tk.StringVar(master=window,value='0 / 15 étapes terminées')
        self.phase=tk.StringVar(master=window,value='Initialisation')
        self.counter=tk.StringVar(master=window,value='Aucun compteur mesuré')
        self.duration=tk.StringVar(master=window,value='Durée : indisponible')
        self.activity=tk.StringVar(master=window,value='Aucune écriture lancée.')
        self.journal_label=tk.StringVar(master=window,value='Journal : préparation')
        ttk.Label(frame,textvariable=self.heading,style='VanwaHeading.TLabel',wraplength=650).pack(fill='x',pady=4)
        ttk.Label(frame,textvariable=self.summary,style='Vanwa.TLabel',wraplength=650,justify='left').pack(fill='x',pady=5)
        ttk.Label(frame,textvariable=self.steps,style='Vanwa.TLabel').pack(fill='x')
        self.global_bar=ttk.Progressbar(frame,maximum=15,mode='determinate',style='Vanwa.Horizontal.TProgressbar')
        self.global_bar.pack(fill='x',pady=4)
        ttk.Label(frame,textvariable=self.phase,style='Vanwa.TLabel',wraplength=650).pack(fill='x')
        self.phase_bar=ttk.Progressbar(frame,maximum=100,mode='determinate',style='Vanwa.Horizontal.TProgressbar')
        self.phase_bar.pack(fill='x',pady=4)
        for variable in (self.counter,self.duration,self.activity,self.journal_label):
            ttk.Label(frame,textvariable=variable,style='Vanwa.TLabel',wraplength=650,justify='left').pack(fill='x',pady=3)
        buttons=ttk.Frame(frame,style='Vanwa.TFrame');buttons.pack(fill='x',pady=8)
        self.confirm_button=ttk.Button(buttons,text='Confirmer la mise à jour',style='Vanwa.TButton',state='disabled',command=self.confirm)
        self.confirm_button.pack(side='left',padx=4)
        self.retry_busy_button=ttk.Button(buttons,text='Vérifier à nouveau',style='Vanwa.TButton',state='disabled',
                                          command=lambda:self.controller.busy_reply('retry'))
        self.continue_busy_button=ttk.Button(buttons,text='Continuer',style='Vanwa.TButton',state='disabled',
                                             command=lambda:self.controller.busy_reply('continue'))
        self.cancel_button=ttk.Button(buttons,text='Annuler la mise à jour',style='Vanwa.TButton',command=self.cancel)
        self.cancel_button.pack(side='left',padx=4)
        self.close_button=ttk.Button(buttons,text='Fermer',style='Vanwa.TButton',state='disabled',command=self.close)
        self.close_button.pack(side='right',padx=4)
        self.busy_frame=ttk.Frame(frame,style='Vanwa.TFrame')
        self.busy_text=tk.Text(self.busy_frame,height=6,wrap='word',bg='#303844',fg='#F2F1EE',state='disabled')
        scroll=ttk.Scrollbar(self.busy_frame,orient='vertical',command=self.busy_text.yview)
        self.busy_text.configure(yscrollcommand=scroll.set)
        self.busy_text.pack(side='left',fill='both',expand=True);scroll.pack(side='right',fill='y')
        outputs=ttk.Frame(frame,style='Vanwa.TFrame');outputs.pack(fill='x')
        self.view_button=ttk.Button(outputs,text='Consulter le journal',style='Vanwa.TButton',state='disabled',command=self.view_journal)
        self.view_button.pack(side='left',padx=4)
        self.export_button=ttk.Button(outputs,text='Exporter le journal',style='Vanwa.TButton',state='disabled',command=self.export)
        self.export_button.pack(side='left',padx=4)
        self.root_export_button=ttk.Button(outputs,text='Exporter preuve privilégiée',style='Vanwa.TButton',state='disabled',command=lambda:self.export(privileged=True))
        self.root_export_button.pack(side='left',padx=4)
        self.reopen_button=ttk.Button(outputs,text='Rouvrir Vanwa Manager',style='Vanwa.TButton',state='disabled',command=self.reopen)
        self.reopen_button.pack(side='right',padx=4)
        self.cancel_button.focus_set()
        threading.Thread(target=self._follow,daemon=True,name='vanwa-graphical-monitor').start()
        self.window.after(100,self.poll)

    def confirm(self):
        if self.controller.confirm():
            self.confirm_button.configure(state='disabled')
            self.activity.set('Confirmation enregistrée ; authentification système à suivre.')

    def cancel(self):
        if self.controller.cancel():
            self.cancel_button.configure(state='disabled')
            self.confirm_button.configure(state='disabled')
            self.activity.set('Annulation demandée ; attendre le retour sûr. Annuler aussi la fenêtre système si elle est ouverte.')

    def close(self):
        if self.final:
            self.stop.set();self.window.destroy()
        elif self.controller.snapshot()['write_authorized']:
            self.activity.set('Écriture autorisée : ne pas fermer, débrancher ou interrompre le traitement.')
        else:
            self.cancel()

    def _follow(self):
        from native_update_progress import JournalReader, recover_result, privileged_journal_path
        reader=None
        while not self.stop.is_set():
            state=self.controller.snapshot()
            if state['journal_path'] is not None and reader is None:
                reader=JournalReader(state['journal_path'])
            if reader is not None:
                # Result becomes eligible only after controller has drained and
                # reaped helper, and persisted our own terminal journal record.
                model=copy.deepcopy(recover_result(reader.path).model if state['done']
                                    else reader.poll(accept_result=False))
            else:model=None
            usable=False
            state['independent_verified']=bool(state['done'] and reader and model and
                                                recovered_privileged_success(reader.path,model))
            previous=bool(state['done'] and state['result']=='cancelled'
                          and not state['write_authorized'] and model is not None
                          and model.terminal=='ANNULÉ')
            state['previous_reopen']=previous
            if (state['done'] and model is not None and state['request']
                    and (state['result']=='success' and model.terminal=='SUCCÈS' or state['independent_verified'] or previous)):
                usable=self.reopen_check(state['request'],previous=True) if previous else self.reopen_check(state['request'])
            state['privileged_path']=privileged_journal_path(reader.path,model) if state['done'] and reader else None
            value=(state,model,usable)
            try:self.queue.put_nowait(value)
            except Full:
                try:self.queue.get_nowait()
                except Empty:pass
                self.queue.put_nowait(value)
            if state['done']:return
            self.stop.wait(.2)

    def _waiting_bar(self):
        self.phase_bar.stop();self.phase_bar.configure(mode='determinate',value=0)

    def _render(self,state,model,usable):
        from native_update_progress import UNKNOWN, result_summary, _format_duration
        self.retry_busy_button.configure(state='disabled');self.continue_busy_button.configure(state='disabled')
        if state['state']!='blocked':
            self.retry_busy_button.pack_forget();self.continue_busy_button.pack_forget()
            self.busy_frame.pack_forget()
            self.rendered_busy_scan=None
        self.request=state['request'];self.journal_path=state['journal_path'];self.privileged_path=state.get('privileged_path');self.independent_verified=state.get('independent_verified',False);self.previous_reopen=state.get('previous_reopen',False)
        event=model.event if model else {}
        now=time.monotonic()
        waiting=state['wait_total']+(max(0,now-state['wait_started']) if state['wait_started'] is not None else 0)
        elapsed=event.get('elapsed')
        self.duration.set(f"Attente utilisateur/système : {_format_duration(waiting)}  |  "
                          f"Traitement (hors attente) : {_format_duration(max(0,elapsed-waiting)) if isinstance(elapsed,(int,float)) else 'indisponible'}")
        self.journal_label.set(f"Journal hôte : {self.journal_path or 'non disponible'}")
        completed=model.completed if model else 0
        self.global_bar['value']=min(14,completed)
        self.steps.set(f'{min(14,completed)} / 15 étapes terminées (pas une estimation de durée)')
        self.phase.set(f"Phase {event.get('phase',0)} : {event.get('label','Initialisation')}")
        self.confirm_button.configure(state='normal' if state['state']=='confirmation' and not state['cancel_requested'] and not state['accepted'] else 'disabled')
        self.cancel_button.configure(state='disabled' if state['write_authorized'] or state['cancel_requested'] or state['done'] else 'normal')
        if self.request:
            req=self.request
            self.summary.set(f"{req['model']} — {req['serial']} ({req['capacity']:,} octets)\n"
                             f"ISO : {req['old_version']} → {req['new_version']}\n"
                             f"Sauvegarde externe : {backup_path(req)}")
        if state['done']:
            self.final=True
            self._waiting_bar()
            confirmed_success=(state['result']=='success' and model is not None and model.terminal=='SUCCÈS')
            if confirmed_success:
                title='RÉUSSI — migration vérifiée'
                self.global_bar['value']=15;self.phase_bar['value']=100
                self.steps.set('15 / 15 étapes terminées')
            elif state['result']=='cancelled' and not state['write_authorized']:
                title='ANNULÉ AVANT ÉCRITURE'
            elif state['result']=='failed':
                title='ÉCHEC'
            else:
                title=UNKNOWN
            self.heading.set(title)
            if model is not None:
                if not confirmed_success and model.terminal=='SUCCÈS':
                    model.terminal=UNKNOWN
                summary=result_summary(model)
                if self.independent_verified and not confirmed_success:
                    summary+='\nPreuve indépendante privilégiée : migration vérifiée. Le résultat local reste non confirmé.'
                self.summary.set(summary)
            if state['error']:
                self.activity.set(state['error']+'\nConserver les sauvegardes. Aucun rejeu automatique.')
            else:
                self.activity.set('Résultat final durable.' if model and model.terminal else 'Preuves locales incomplètes ; aucun succès confirmé.')
            self.counter.set('Fin du suivi. La fenêtre reste ouverte.')
            self.close_button.configure(state='normal')
            if self.journal_path:
                self.export_button.configure(state='normal')
                self.view_button.configure(state='normal')
            if self.privileged_path:
                self.root_export_button.configure(state='normal')
            if (confirmed_success or self.independent_verified or self.previous_reopen) and usable:
                self.reopen_button.configure(state='normal')
            return
        phase=state['state']
        if phase=='confirmation':
            self.heading.set('EN ATTENTE DE CONFIRMATION')
            self.summary.set(confirmation_text(self.request))
            required=state['space_required'];available=state['space_available']
            self.counter.set(f"Espace estimé nécessaire : {required:,} octets  |  disponible : {available:,} octets"
                             if required is not None and available is not None else 'Espace hôte à vérifier par l’assistant privilégié.')
            self._waiting_bar()
            self.activity.set('Aucune opération privilégiée ; choisir Confirmer ou Annuler.')
        elif phase=='blocked':
            scan=state['busy_scan']
            self.heading.set('MISE À JOUR EN PAUSE — contrôle du démontage')
            self._waiting_bar()
            self.counter.set('Aucune écriture lancée. Fermez normalement les applications concernées, puis vérifiez à nouveau.')
            text=[]
            access_names={'cwd':'répertoire de travail','root':'racine du processus','exe':'exécutable',
                          'fd':'fichier ouvert','mmap':'fichier en mémoire','namespace':'autre espace de montage'}
            for row in scan['blockers']:
                text.append(f"{row['program']} (PID {row['pid']}, {row['user']} / UID {row['uid']}) — {row['partition']} : "+', '.join(access_names[a] for a in row['access']))
            if scan['incomplete']:text.append('Diagnostic incomplet : autres accès potentiels ; aucun passage en écriture possible.')
            if not text:text.append('Aucun processus bloquant observé. Continuer déclenchera une nouvelle vérification.')
            if self.rendered_busy_scan!=scan['scan_id']:
                self.busy_text.configure(state='normal');self.busy_text.delete('1.0','end')
                self.busy_text.insert('1.0','\n'.join(text));self.busy_text.configure(state='disabled')
                self.rendered_busy_scan=scan['scan_id']
            if not self.busy_frame.winfo_manager():self.busy_frame.pack(fill='x',pady=4)
            self.activity.set('Pour un terminal, quittez le dossier de la clé ou fermez le terminal. Pour un gestionnaire de fichiers ou un document, fermez la fenêtre ou le document concerné. N’interrompez aucun processus système.')
            enabled=not state['cancel_requested'] and state['busy_action'] is None
            if not self.retry_busy_button.winfo_manager():
                self.retry_busy_button.pack(side='left',padx=4);self.continue_busy_button.pack(side='left',padx=4)
            self.retry_busy_button.configure(state='normal' if enabled else 'disabled')
            self.continue_busy_button.configure(state='normal' if enabled and scan['state']=='clear' else 'disabled')
        elif phase=='authentication':
            self.heading.set('EN ATTENTE D’AUTHENTIFICATION SYSTÈME')
            self.counter.set('Aucun octet écrit. Le dialogue natif du système demande éventuellement un mot de passe.')
            self._waiting_bar();self.activity.set('Vanwa ne recueille aucun mot de passe ; utiliser la fenêtre système.')
        elif phase in ('handoff','preflight'):
            self.heading.set('TRANSFERT DE L’ASSISTANT' if phase=='handoff' else 'VÉRIFICATIONS AVANT ÉCRITURE')
            self.activity.set('Aucune écriture lancée.')
            self._show_measured(model,state.get('archive_sample'))
        else:
            self.heading.set('EN COURS — aucune fermeture dangereuse' if state['write_authorized'] else 'EN COURS — sauvegardes et contrôles')
            self._show_measured(model,state.get('archive_sample'))
            self.activity.set('Écriture autorisée : annulation indisponible ; ne pas interrompre.'
                              if state['write_authorized'] else 'Annulation possible avant l’autorisation d’écriture.')
        if state['cancel_requested']:
            self.activity.set('Annulation demandée ; attendre le retour sûr. Annuler aussi le dialogue système si présent.')

    def _show_measured(self,model,archive_sample=None):
        if archive_sample and model and model.event.get('phase')==archive_sample['phase']:
            sample=archive_sample
            done,total=sample['bytes_done'],sample['bytes_total']
            rate=sample['rate'] if time.monotonic()-sample['sample_time']<=5 else None
            if sample['finished']:
                self.phase_bar.configure(mode='indeterminate');self.phase_bar.start(70)
                self.counter.set(f"{sample['metric']} : {done:,} octets. Transfert terminé ; contrôles restants (activité non quantifiable).")
            elif total:
                self.phase_bar.stop();self.phase_bar.configure(mode='determinate',value=min(99.9,100*done/total))
                detail=f"Débit mesuré : {rate/1024**2:.1f} Mio/s | Estimation lecture : {max(0,(total-done)/rate):.0f} s" if rate else 'Débit/estimation indisponibles'
                self.counter.set(f"{sample['metric']} : {done:,} / {total:,} octets — {detail}")
            else:
                self.phase_bar.configure(mode='indeterminate')
                self.phase_bar.start(70)
                detail=f"Débit mesuré : {rate/1024**2:.1f} Mio/s" if rate else 'Débit indisponible'
                self.counter.set(f"{sample['metric']} : {done:,} octets — total inconnu avant création — {detail}")
        elif model and model.counter:
            done,total=model.counter
            self.phase_bar.stop();self.phase_bar.configure(mode='determinate',value=min(99.9,done/total*100))
            self.counter.set(f"{model.metric or 'Compteur mesuré'} : {done:,} / {total:,} octets\n{model.transfer_text()}")
        else:
            # Unknown length is not presented as any percentage. The phase and
            # journal heartbeat are evidence of activity, not an I/O measure.
            self.phase_bar.configure(mode='indeterminate');self.phase_bar.start(70)
            self.counter.set('Activité en cours ; compteur indisponible pour cette phase (aucune estimation inventée).')

    def poll(self):
        try:
            state,model,usable=self.queue.get_nowait()
            self._render(state,model,usable)
        except Empty:pass
        while True:
            try:callback,value,error=self.actions.get_nowait()
            except Empty:break
            callback(value,error)
        if self.window.winfo_exists():
            self.window.after(100,self.poll)

    def _background(self,action,finish):
        def work():
            try:self.actions.put((finish,action(),None))
            except Exception as exc:self.actions.put((finish,None,str(exc)[:350]))
        threading.Thread(target=work,daemon=True,name='vanwa-graphical-action').start()

    def view_journal(self):
        import tkinter as tk
        from tkinter import ttk,messagebox
        if not self.final or self.journal_path is None:return
        def read():
            from native_update_progress import _regular_reader
            with _regular_reader(self.journal_path) as f:
                size=os.fstat(f.fileno()).st_size
                f.seek(max(0,size-256*1024))
                return ('[Aperçu de la fin ; exporter pour le journal complet]\n' if size>256*1024 else '')+f.read(256*1024).decode('utf-8','replace')
        def done(value,error):
            if error:messagebox.showerror('Journal',error,parent=self.window);return
            pop=tk.Toplevel(self.window);pop.title('Journal technique hôte')
            content=tk.Text(pop,width=90,height=25,wrap='word');content.insert('1.0',value);content.configure(state='disabled');content.pack(fill='both',expand=True)
            ttk.Button(pop,text='Fermer',command=pop.destroy).pack()
        self._background(read,done)

    def export(self, *, privileged=False):
        from tkinter import filedialog,messagebox
        from export_destination import downloads_directory
        from native_update_progress import export_journal
        source=self.privileged_path if privileged else self.journal_path
        if not self.final or source is None:return
        try:
            folder=filedialog.askdirectory(parent=self.window,initialdir=str(downloads_directory()),mustexist=True)
            if not folder:return
            destination=Path(folder).resolve(strict=True)
            root=self.controller.root
            if destination.is_relative_to(root) or (root.is_mount() and destination.stat().st_dev==root.stat().st_dev):
                raise ValueError('Exporter le journal sur le PC hôte, hors clé.')
        except (OSError,ValueError) as exc:
            messagebox.showerror('Journal',str(exc),parent=self.window);return
        button=self.root_export_button if privileged else self.export_button
        button.configure(state='disabled')
        def done(value,error):
            button.configure(state='normal')
            if error:messagebox.showerror('Journal',error,parent=self.window)
            else:messagebox.showinfo('Journal',f'Journal exporté : {value}',parent=self.window)
        self._background(lambda:export_journal(source,destination),done)

    def reopen(self):
        from tkinter import messagebox
        if not self.final or self.request is None or not (self.controller.snapshot()['result']=='success' or self.independent_verified or self.previous_reopen):return
        if str(self.reopen_button['state'])!='normal':return
        self.reopen_button.configure(state='disabled')
        def done(value,error):
            if error:
                messagebox.showerror('Vanwa Manager',error,parent=self.window)
            else:self.activity.set('Vanwa Manager rouvert. Aucun rejeu de mise à jour.')
        self._background(lambda:reopen_manager(self.request,previous=self.previous_reopen),done)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host',action='store_true',required=True)
    parser.parse_args(argv)
    require_graphical()
    config=validate_stage(Path.cwd())
    if os.getppid()!=config['parent_pid']:
        raise GraphicalUnavailable('Parent du transfert non reconnu.')
    import tkinter as tk
    window=tk.Tk()
    controller=GraphicalController(config)
    view=GraphicalWindow(window,controller)
    window.update_idletasks()
    window.deiconify()
    # Ready only when host modules, private context and Tk are all established.
    _write_message(sys.stdout.buffer,{'type':'ready','session':config['session']})
    def launch():
        try:
            await_handoff(config,sys.stdin.buffer)
            controller.run()
        except BaseException as exc:
            with controller.lock:
                controller.error=str(exc)[:350]
                controller.result='failed'
                controller.state='done'
                controller.done=True
    threading.Thread(target=launch,daemon=True,name='vanwa-graphical-worker').start()
    window.mainloop()
    return 0


if __name__=='__main__':
    raise SystemExit(main())
