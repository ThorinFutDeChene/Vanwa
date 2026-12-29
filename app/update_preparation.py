"""Measured, cancellable preparation with private host-side evidence.

Only plain data crosses from the worker to Tk. The commit boundary protects
atomic selection of a verified Manager (for the next launch), or ISO ticket.
This module never writes a block device or starts the native installer.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from threading import RLock
import time
from urllib.error import HTTPError, URLError
import uuid


SCHEMA = 1
PHASES = {
    'initial': 'Initialisation locale',
    'discovery': 'Recherche des versions GitHub — requête réseau',
    'selection': 'Contrôle des versions proposées',
    'preflight': 'Identité de la clé et espace libre',
    'connect': 'Connexion au serveur de téléchargement',
    'download': 'Téléchargement de l’asset',
    'sync_download': 'Synchronisation du fichier téléchargé',
    'sha_download': 'Vérification SHA-256 du téléchargement',
    'sha_existing': 'Vérification SHA-256 du fichier déjà présent',
    'publish_download': 'Publication du fichier vérifié dans la zone de préparation',
    'sha_final': 'Relecture SHA-256 finale du fichier publié',
    'sha_archive': 'Vérification SHA-256 de l’archive Manager',
    'sha_archive_after': 'Contrôle SHA-256 de l’archive effectivement extraite',
    'zip_index': 'Contrôle des chemins et de l’espace pour l’archive',
    'extract': 'Décompression des fichiers Manager',
    'verify_files': 'Vérification des fichiers Manager extraits',
    'smoke': 'Autotest local de la nouvelle version Manager',
    'verify_critical': 'Relecture des fichiers critiques après autotest',
    'manager_ready': 'Préparation durable de la version Manager',
    'manager_commit': 'Sélection atomique pour le prochain lancement',
    'iso_verify': 'Vérification SHA-256 de l’ISO pour le ticket',
    'iso_commit': 'Enregistrement atomique du ticket ISO',
    'final': 'Contrôles de préparation terminés',
}
TERMINAL = {'prepared_manager', 'prepared_iso', 'checked', 'cancelled', 'failed', 'unconfirmed'}


class PreparationCancelled(RuntimeError):
    pass


class PreparationBusy(RuntimeError):
    pass


class PreparationJournalError(OSError):
    pass


def format_duration(seconds):
    h, rem=divmod(max(0,int(seconds)),3600);m,s=divmod(rem,60)
    return f'{h:02d}:{m:02d}:{s:02d}'


def state_base():
    home = Path.home()
    if os.name == 'nt':
        return home/'AppData'/'Local'/'Vanwa'/'preparations'
    return home/'.local'/'state'/'vanwa'/'preparations'


def _sync_dir(path):
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try: os.fsync(fd)
        finally: os.close(fd)


def _safe_base(root, base):
    base = Path(base).absolute()
    target = Path(root).resolve()
    if base.resolve().is_relative_to(target):
        raise PreparationJournalError('Journal de préparation hors de la clé requis')
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = base.lstat()
    if not stat.S_ISDIR(st.st_mode) or base.is_symlink():
        raise PreparationJournalError('Dossier local de journal non conforme')
    if os.name != 'nt' and (st.st_uid != os.getuid() or st.st_mode & 0o077):
        raise PreparationJournalError('Dossier privé de journal requis')
    if (base.resolve().is_relative_to(target) or
            (target.is_mount() and target.stat().st_dev == st.st_dev)):
        raise PreparationJournalError('Journal de préparation sur le PC hôte requis')
    return base


def error_info(exc):
    """Fixed labels, never an exception string, URL, file path, or output."""
    kind = type(exc).__name__
    data = {'type': kind if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,80}', kind) else 'Error'}
    if isinstance(exc, PreparationCancelled):
        data['category'] = 'cancelled'
    elif isinstance(exc, PreparationBusy):
        data['category'] = 'busy'
    elif isinstance(exc, PreparationJournalError):
        data['category'] = 'journal'
    elif isinstance(exc, HTTPError):
        data['category'] = 'http'; data['http_status'] = exc.code
    elif isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)) or (isinstance(exc,URLError) and isinstance(exc.reason,TimeoutError)):
        data['category'] = 'timeout'
    elif isinstance(exc, FileExistsError):
        data['category'] = 'existing'
    elif isinstance(exc, OSError):
        if type(exc.errno) is int: data['errno'] = exc.errno
        data['category'] = ('space' if exc.errno == errno.ENOSPC or
                            exc.args == ('Espace libre insuffisant',) else 'io')
    elif isinstance(exc, (ValueError, RuntimeError)):
        # Only known static product diagnostics may enter the journal.
        causes = {'Integrite du telechargement incorrecte': 'integrity',
                  'Taille de telechargement depassee': 'size',
                  'Taille de telechargement incomplete': 'truncated',
                  'Taille de reponse incoherente': 'size',
                  'Relecture finale incorrecte': 'integrity',
                  'Archive exacte telechargee requise': 'integrity',
                  'ISO telechargee invalide': 'integrity',
                  'Relecture fichier extrait incorrecte': 'integrity',
                  'Fichiers critiques modifies apres autotest': 'integrity',
                  'Support Vanwa change, arret sans nettoyage sur un autre disque': 'removed',
                  'Support Vanwa change, arret': 'removed',
                  'Support Vanwa change': 'removed'}
        if len(exc.args)==1 and isinstance(exc.args[0], str):
            data['category'] = causes.get(exc.args[0], 'refused')
        else: data['category'] = 'refused'
    else:
        data['category'] = 'failure'
    return data


ERRORS = {
    'cancelled': 'Préparation annulée avant sélection de la nouvelle version.',
    'busy': 'Une autre préparation utilise cette clé. Ferme l’autre Manager ou attends sa fin.',
    'journal': 'Journal local indisponible ; préparation non confirmée.',
    'http': 'Réponse HTTP refusée.', 'timeout': 'Délai réseau ou contrôle dépassé.',
    'space': 'Espace libre insuffisant.', 'io': 'Erreur réseau, fichier ou clé indisponible.',
    'existing': 'Un fichier ou candidat différent existe déjà ; aucun écrasement.',
    'size': 'Taille reçue incohérente avec l’asset attendu.',
    'truncated': 'Téléchargement tronqué avant la taille attendue.',
    'integrity': 'Contrôle d’intégrité refusé.', 'removed': 'Support Vanwa changé ou débranché.',
    'refused': 'Précondition ou contrôle technique refusé.', 'failure': 'Préparation interrompue par une erreur technique.',
}


class Preparation:
    def __init__(self, component, version=None, *, clock=time.monotonic):
        if component not in ('manager','iso','discovery'):
            raise ValueError('Composant de préparation invalide')
        if version is not None and not re.fullmatch(r'[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}(?:-dev\.?[0-9]{1,6})?', version):
            raise ValueError('Version de préparation invalide')
        self.component, self.version, self.clock = component, version, clock
        self.id = uuid.uuid4().hex; self.lock = RLock()
        self.started = self.phase_started = self.last_change = clock()
        self.phase_name = 'initial'; self.total = self.done = self.rate = None
        self.last_record = self.started; self.anchor = (self.started, 0)
        self.cancelled = self.committed = self.finishing = False
        self.outcome = self.error = self.ended = None
        self.folder = self.path = self.stream = None
        self.journal_ready=False

    def start(self, root, *, base=None):
        base = _safe_base(root, base if base is not None else state_base())
        try:
            self.folder = base/self.id; self.folder.mkdir(mode=0o700)
            self.path = self.folder/'events.jsonl'; self.stream = self.path.open('x', encoding='utf-8')
            if os.name != 'nt': os.chmod(self.path, 0o600)
            self._record('start', sync=True); _sync_dir(self.folder); _sync_dir(base)
            self.journal_ready=True
        except OSError as exc:
            if self.stream is not None: self.stream.close(); self.stream = None
            raise PreparationJournalError('Création du journal impossible') from exc

    def _record(self, event, *, sync=False, result=None):
        if self.stream is None:
            raise PreparationJournalError('Journal indisponible')
        r = {'schema': SCHEMA, 'preparation_id': self.id, 'timestamp': datetime.now(timezone.utc).isoformat(),
             'event': event, **self.snapshot(), **(result or {})}
        try:
            if sync:
                current, opened = self.path.lstat(), os.fstat(self.stream.fileno())
                if (current.st_dev,current.st_ino)!=(opened.st_dev,opened.st_ino) or not opened.st_nlink:
                    raise OSError('Journal remplacé')
            self.stream.write(json.dumps(r, ensure_ascii=False, separators=(',',':'))+'\n')
            self.stream.flush()
            if sync: os.fsync(self.stream.fileno())
        except OSError as exc:
            raise PreparationJournalError('Écriture du journal impossible') from exc
        return r

    def check(self):
        with self.lock:
            if self.cancelled and not self.committed: raise PreparationCancelled('Annulée')

    def cancel(self):
        with self.lock:
            if self.committed or self.finishing or self.outcome: return False
            self.cancelled=True
            return True

    def phase(self, name, total=None):
        with self.lock:
            self.check()
            if name not in PHASES or (total is not None and (type(total) is not int or total<0)):
                raise ValueError('Phase ou total invalide')
            self.phase_name=name; self.total=total; self.done=0 if total is not None else None
            self.phase_started=self.last_change=self.last_record=self.clock()
            self.rate=None; self.anchor=(self.last_change,0)
        self._record('phase', sync=True)

    def advance(self, done):
        with self.lock:
            self.check()
            if self.total is None or type(done) is not int or not self.done<=done<=self.total:
                raise ValueError('Compteurs non monotones')
            now=self.clock()
            changed=done>self.done
            if changed: self.last_change=now
            self.done=done
            elapsed=now-self.anchor[0]
            if elapsed>=1 and done>self.anchor[1]:
                instant=(done-self.anchor[1])/elapsed
                self.rate=instant if self.rate is None else .3*instant+.7*self.rate
                self.anchor=(now,done)
            record=now-self.last_record>=1 or (changed and done==self.total)
            if record: self.last_record=now
        if record: self._record('progress', sync=True)

    def begin_commit(self, name):
        self.phase(name)
        with self.lock:
            self.check()
            # UI cannot cancel between this boundary and atomic selection.
            self.committed=True
        try: self._record('commit_intent', sync=True)
        except Exception:
            with self.lock: self.committed=False
            raise

    def snapshot(self):
        with self.lock:
            now = self.ended if self.ended is not None else self.clock()
            delay=now-self.last_change
            rate = self.rate if delay < 15 and not self.outcome else None
            eta = ((self.total-self.done)/rate if rate and self.total is not None and
                   self.done < self.total and now-self.phase_started >= 3 else None)
            return {'component':self.component,'version':self.version,'phase':self.phase_name,
                    'done':self.done,'total':self.total,'rate':rate,'eta':eta,
                    'elapsed':round(now-self.started,3),'phase_elapsed':round(now-self.phase_started,3),
                    'idle':round(delay,3),'commit':self.committed,'finishing':self.finishing,'cancel_requested':self.cancelled,
                    'journal_ready':self.journal_ready,
                    'outcome':self.outcome,'error':self.error}

    def finish(self, outcome, error=None):
        with self.lock:
            if outcome not in TERMINAL: raise ValueError('Résultat invalide')
            if outcome in ('prepared_manager','prepared_iso','checked'): self.check()
            self.finishing=True
            details=error_info(error) if error is not None else None
            ended=self.clock()
        try:
            record=self._record('result',sync=True,result={'outcome':outcome,'error':details,'rate':None,
                         'eta':None,'elapsed':round(ended-self.started,3),
                         'phase_elapsed':round(ended-self.phase_started,3)})
            # Atomic terminal proof after the matching JSONL record is synced.
            pending=self.folder/'result.pending'
            final=self.folder/'result.json'
            try:
                with pending.open('x',encoding='utf-8') as out:
                    json.dump(record,out,ensure_ascii=False,separators=(',',':'))
                    out.write('\n');out.flush();os.fsync(out.fileno())
                os.replace(pending,final);_sync_dir(self.folder)
            except OSError:
                # Best effort removal; on recovery only a matching complete
                # marker together with the synced event may confirm a result.
                pending.unlink(missing_ok=True)
                final.unlink(missing_ok=True)
                raise
        except (OSError,ValueError):
            with self.lock:
                self.outcome='unconfirmed';self.error={'type':'PreparationJournalError','category':'journal'}
                self.ended=ended
            if outcome in ('prepared_manager','prepared_iso','checked'):
                raise PreparationJournalError('Résultat durable non confirmé')
        else:
            with self.lock:
                self.outcome=outcome;self.error=details;self.ended=ended
        finally:
            if self.stream is not None: self.stream.close(); self.stream=None



@contextmanager
def volume_lock(root, guard):
    """One ordinary preparation per mounted key; kernel releases on exit.

    Existing lock file is never removed (an unlink permits split locking).
    It contains no identity or secrets. No stale marker prevents retry.
    """
    from update_service import STATE, _mkdir, _regular
    root=Path(root).resolve(strict=True); identity=guard(root)
    state=root/STATE
    if guard(root)!=identity: raise RuntimeError('Support Vanwa change')
    _mkdir(state)
    if guard(root)!=identity: raise RuntimeError('Support Vanwa change')
    path=state/'.preparation.lock'
    flags=os.O_CREAT|os.O_RDWR|getattr(os,'O_BINARY',0)|getattr(os,'O_NOFOLLOW',0)
    if (path.exists() or path.is_symlink()) and not _regular(path): raise ValueError('Verrou non conforme')
    fd=os.open(path,flags,0o600)
    try:
        st=os.fstat(fd); current=path.lstat()
        if (not stat.S_ISREG(st.st_mode) or path.is_symlink() or
                (current.st_dev,current.st_ino)!=(st.st_dev,st.st_ino) or st.st_nlink!=1):
            raise ValueError('Verrou non conforme')
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(fd,msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc: raise PreparationBusy('Préparation concurrente') from exc
        if guard(root)!=identity: raise RuntimeError('Support Vanwa change')
        def locked_guard(current_root):
            now=guard(current_root)
            if now!=identity: raise RuntimeError('Support Vanwa change')
            fresh=path.lstat()
            if path.is_symlink() or (fresh.st_dev,fresh.st_ino)!=(st.st_dev,st.st_ino):
                raise RuntimeError('Support Vanwa change')
            return now
        yield locked_guard
    finally: os.close(fd)


@contextmanager
def native_host_lock(root, base=None):
    """Use the same per-account local lock as the native updater on Linux.

    The preparation releases it BEFORE the graphical handoff. The assistant
    independently acquires it for the physical operation; no lock is passed
    across the handoff or retained on VANWA_DATA.
    """
    if os.name=='nt':
        yield
        return
    import fcntl
    from native_update_journal import state_base as native_state_base
    base=_safe_base(root,base if base is not None else native_state_base())
    fd=os.open(base/'.update.lock',os.O_CREAT|os.O_RDWR|os.O_CLOEXEC|os.O_NOFOLLOW,0o600)
    try:
        st=os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077:
            raise ValueError('Verrou local non conforme')
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:raise PreparationBusy('Assistant de mise à jour concurrent') from exc
        yield
    finally:os.close(fd)



def execute_preparation(candidate, root, current_version, progress, *, guard=None, opener=None, smoke=None, base=None):
    from update_service import download_asset, usb_identity
    from portable_update import activate
    from native_update_ticket import save_ticket
    return _execute(progress,root,base,lambda:_prepare(candidate,root,current_version,progress,
                    guard or usb_identity,opener,smoke,download_asset,activate,save_ticket,
                    native_base=(Path(base)/'native-lock' if base is not None else None)),
                    'prepared_'+candidate.component)


def _prepare(candidate,root,current,progress,guard,opener,smoke,download,activate,ticket,*,native_base=None):
    progress.phase('preflight')
    with native_host_lock(root,native_base), volume_lock(root,guard) as check:
        path=download(candidate,root,guard=check,opener=opener,progress=progress)
        if candidate.component=='manager':
            path=activate(candidate,path,root,current,guard=check,progress=progress,
                          **({'smoke':smoke} if smoke is not None else {}))
        else: ticket(candidate,path,root,guard=check,progress=progress)
        return candidate.component,path


def execute_discovery(root,current_version,progress,*,base=None,fetch=None):
    from update_service import check_updates
    return _execute(progress,root,base,lambda:check_updates(root,current_version,progress=progress,
                            **({'fetch':fetch} if fetch is not None else {})),'checked')


def _execute(progress,root,base,action,outcome):
    try:
        progress.start(root,base=base)
        progress.check()
        result=action()
        progress.phase('final')
        progress.finish(outcome)
        return result
    except BaseException as exc:
        if progress.outcome is None:
            progress.finish('cancelled' if isinstance(exc,PreparationCancelled) else
                            'unconfirmed' if progress.committed else 'failed', exc)
        raise


def _read_preparation(p):
    if p.stat().st_size>16*1024**2: raise ValueError('Journal trop grand')
    last=None
    with p.open(encoding='utf-8') as stream:
        for line in stream:
            if not line.endswith('\n'): break
            row=json.loads(line)
            if (row.get('schema')!=SCHEMA or row.get('preparation_id')!=p.parent.name or
                    row.get('phase') not in PHASES or row.get('component') not in ('manager','iso','discovery')):
                raise ValueError('Journal de préparation invalide')
            last=row
    if last is None: return None
    marker=p.parent/'result.json'
    outcome='unconfirmed'
    if (last.get('event')=='result' and marker.is_file() and not marker.is_symlink() and
            marker.stat().st_size<=16384):
        try:
            if json.loads(marker.read_bytes())==last:outcome=last.get('outcome')
        except (OSError,ValueError):pass
    return p,{**last,'outcome':outcome if outcome in TERMINAL else 'unconfirmed'}


def latest_preparation(base=None):
    """Read bounded structured events; EOF without result is unconfirmed."""
    base=Path(base if base is not None else state_base())
    if not base.is_dir() or base.is_symlink(): return None
    paths=[]
    for folder in base.iterdir():
        if not re.fullmatch(r'[a-f0-9]{32}',folder.name) or folder.is_symlink() or not folder.is_dir(): continue
        p=folder/'events.jsonl'
        if p.is_file() and not p.is_symlink(): paths.append((p.stat().st_mtime,p))
    discovery=None
    for _,p in sorted(paths,reverse=True):
        result=_read_preparation(p)
        if result is None: continue
        if result[1]['component']!='discovery':return result
        if discovery is None:discovery=result
    return discovery


def export_preparation(source,directory,root):
    source=Path(source);directory=Path(directory).resolve(strict=True); root=Path(root).resolve(strict=True)
    if (directory.is_relative_to(root) or (root.is_mount() and directory.stat().st_dev==root.stat().st_dev)):
        raise ValueError('Choisir un dossier sur le PC hôte')
    if source.is_symlink() or not source.is_file() or source.parent.is_symlink():
        raise ValueError('Journal local non conforme')
    target=None
    try:
        # A regular, bounded snapshot; never copy arbitrary data after validation.
        fd=os.open(source,os.O_RDONLY|getattr(os,'O_BINARY',0)|getattr(os,'O_NOFOLLOW',0))
        with os.fdopen(fd,'rb') as inp:
            st=os.fstat(inp.fileno()); current=source.lstat()
            if (not stat.S_ISREG(st.st_mode) or (st.st_dev,st.st_ino)!=(current.st_dev,current.st_ino)
                    or st.st_size>16*1024**2): raise ValueError('Journal non conforme')
            with tempfile.NamedTemporaryFile(mode='wb',dir=directory,prefix='Vanwa-preparation-',suffix='.jsonl',delete=False) as out:
                target=Path(out.name);left=st.st_size
                while left:
                    data=inp.read(min(left,1024**2))
                    if not data: raise OSError('Journal modifié')
                    out.write(data);left-=len(data)
                out.flush();os.fsync(out.fileno())
        return target
    except (OSError,ValueError):
        if target is not None: target.unlink(missing_ok=True)
        raise


def outcome_text(snapshot):
    outcome=snapshot.get('outcome')
    message={'prepared_manager':'Manager préparé, sélectionné pour le prochain lancement (pas encore lancé).',
             'prepared_iso':'ISO vérifiée et ticket prêt (aucune écriture de l’amorçage).',
             'checked':'Recherche des versions terminée.',
             'cancelled':'Annulé avant sélection : version active inchangée.',
             'failed':'Préparation échouée avant sélection.',
             'unconfirmed':'Interrompu ou résultat non confirmé ; vérifier l’état avant toute nouvelle préparation.'}.get(outcome,'Préparation en cours.')
    error=snapshot.get('error') or {}
    if error.get('category') in ERRORS: message+=' '+ERRORS[error['category']]
    return message
