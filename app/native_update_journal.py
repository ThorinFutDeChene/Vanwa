"""Private host-only evidence and observable phases for an ISO update.

This observer never controls, kills or retries an I/O command. Heartbeat means
only that the observer is alive, not that the device has made progress.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid

SCHEMA = 1
MAX_EVENTS = 12000
LABELS = (
    'Initialisation', 'Compatibilité, ticket et empreinte ISO',
    'Vérification GitHub et identité USB', 'Espace, confirmation et authentification (terminal)',
    'Copie locale et empreinte nouvelle ISO', 'Lecture et sauvegarde ancien amorçage',
    'Contrôle ancien amorçage et préparation MBR', 'Sauvegarde externe VANWA_DATA',
    'Comparaison et durabilité de la sauvegarde', 'Synchronisation et démontage',
    'Écriture bornée et synchronisation', 'Relecture et comparaison de l’image',
    'Table de partitions, udev et remontage', 'Comparaison intégrale VANWA_DATA',
    'Métadonnées et synchronisation finale',
)

class JournalUnavailable(OSError):
    pass

class Cancelled(RuntimeError):
    pass


def state_base():
    return Path.home()/'.local/state/vanwa/native-updates'


def sync_directory(path):
    fd=os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)


_SAFE_CAUSES = frozenset({
    'Amorcage present non conforme a la version enregistree',
    'Ancien amorcage invalide',
    'Compteur hors total',
    'Compteurs non monotones',
    'Contrôles techniques terminés, preuve durable incomplète ; résultat non confirmé',
    'Copie ISO alteree',
    'Copie ISO incomplète',
    'Copier le programme sur le PC et quitter VANWA_DATA avant de lancer',
    'Des volumes USB sont encore montes',
    'Dossier privé de journal requis',
    'Empreinte officielle GitHub differente',
    'Entree de donnees invalide',
    'Espace insuffisant pour sauvegarder les donnees et les deux ISO',
    'Geometrie de donnees differente',
    'ISO stagee non conforme au ticket',
    'Identite USB differente',
    'Identite USB invalide',
    'Image hybride inattendue',
    'Image reguliere bornee requise',
    'Index GitHub trop grand',
    'Journal de mise à jour indisponible avant écriture',
    'Journal externe obligatoire',
    'Journal incomplet',
    'Journal indisponible ; écriture refusée',
    'Journal sur le PC hôte requis',
    'Lancer depuis un Linux installe, en utilisateur normal',
    'Metadonnees invalides',
    'Mise a jour ancienne ou ticket obsolete',
    'Mise a jour annulee',
    'Montage different ; conserver backup et controler',
    'Nom ISO different',
    'Ordre des phases invalide',
    'Partition de donnees differente',
    'Partition native 3 requise',
    'Partitions de demarrage hors image',
    'Peripherique absent',
    'Redirection du manifeste GitHub refusee',
    'Repertoire protege absent',
    'SHA-256 invalide',
    'Sauvegarde externe obligatoire',
    'Structure native inconnue',
    'Support Vanwa non prepare',
    'Table MBR inconnue',
    'Taille de copie différente',
    'Ticket ISO non canonique',
    'VANWA_DATA FAT32 montee requise',
    'Version GitHub non conforme',
    'Version invalide',
    'Zone amorcage insuffisante ou geometrie invalide',
})

def safe_exception(exc):
    # Do not log paths from OS exceptions, tar output, command arguments or
    # arbitrary strings from the filesystem/network. Only structured causes.
    data={'type':type(exc).__name__}
    if len(exc.args)==1 and isinstance(exc.args[0],str) and exc.args[0] in _SAFE_CAUSES:
        data['cause']=exc.args[0]
    if isinstance(exc, subprocess.CalledProcessError):
        data['returncode']=exc.returncode
    elif isinstance(exc, OSError) and exc.errno is not None:
        data['errno']=exc.errno
    return data


class Journal:
    def __init__(self, base=None, *, root=None, interval=1.5, terminal=True):
        base=Path(base if base is not None else state_base())
        if root is not None and base.resolve().is_relative_to(Path(root).resolve()):
            raise JournalUnavailable('Journal externe obligatoire')
        base.mkdir(mode=0o700,parents=True,exist_ok=True)
        st=base.lstat()
        if base.is_symlink() or st.st_uid!=os.getuid() or st.st_mode & 0o077:
            raise JournalUnavailable('Dossier privé de journal requis')
        if root is not None and Path(root).is_mount() and base.stat().st_dev==Path(root).stat().st_dev:
            raise JournalUnavailable('Journal sur le PC hôte requis')
        # Actual host updates through either GUI or terminal share this
        # per-user lock. Independent journal-only fixtures remain possible.
        self._update_lock_fd = None
        if root is not None:
            import fcntl
            import stat
            fd = os.open(base/'.update.lock', os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_CLOEXEC, 0o600)
            try:
                opened=os.fstat(fd)
                if (not stat.S_ISREG(opened.st_mode) or opened.st_uid!=os.getuid()
                        or opened.st_mode & 0o077):
                    raise JournalUnavailable('Verrou privé de mise à jour requis')
                fcntl.flock(fd, fcntl.LOCK_EX|fcntl.LOCK_NB)
                self._update_lock_fd=fd
            except (OSError,ValueError) as exc:
                os.close(fd)
                raise JournalUnavailable('Une autre mise à jour Vanwa est en cours sur ce compte') from exc
        try:
            self.update_id=str(uuid.uuid4()); self.folder=base/self.update_id
            self.folder.mkdir(mode=0o700); self.path=self.folder/'events.jsonl'
            self._file=self.path.open('x',encoding='utf-8'); os.chmod(self.path,0o600)
            self._lock=threading.RLock();self._stop=threading.Event()
            self.start=time.monotonic();self.phase_started=self.start;self.phase=0;self.completed=0
            self.context={'write_started':False,'backup_verified':False,'readback_verified':False,'data_verified':False}
            self.loss=False;self.count=0;self.last_progress=0.;self.current_metric=None;self.terminal=terminal
            self.interval=interval
            self.emit('start',durable=True)
            sync_directory(self.folder);sync_directory(base)
            self._thread=threading.Thread(target=self._heartbeat,name='vanwa-iso-observer',daemon=True)
            self._thread.start()
            self.say(f'Journal de mise à jour : {self.path}')
        except BaseException:
            self.release_update_lock()
            raise

    def release_update_lock(self):
        fd = self._update_lock_fd
        if fd is not None:
            self._update_lock_fd = None
            os.close(fd)

    def say(self, message):
        # Failure of a display (closed terminal, pipe) must not abort I/O.
        if self.terminal:
            try: print(message,flush=True)
            except (OSError,ValueError): pass

    def _record(self,event,**details):
        now=time.monotonic()
        record={'schema':SCHEMA,'update_id':self.update_id,
                'timestamp':datetime.now(timezone.utc).isoformat(),
                'elapsed':round(now-self.start,3),'phase_elapsed':round(now-self.phase_started,3),
                'event':event,'phase':self.phase,'label':(({1:'Compatibilité et ticket (SHA-256 différée à la copie)',3:'Espace, confirmation et authentification (graphique)'}.get(self.phase,LABELS[self.phase])) if self.context.get('interaction')=='graphical' else LABELS[self.phase]),
                'completed':self.completed,'status':'running',**self.context,**details}
        return record

    def emit(self,event,*,durable=False,**details):
        with self._lock:
            if self.loss:
                if not self.context['write_started']:
                    raise JournalUnavailable('Journal de mise à jour indisponible avant écriture')
                return None
            record=self._record(event,**details)
            # Bound routine events without dropping critical evidence.
            if self.count>=MAX_EVENTS and event in ('heartbeat','progress'):
                return record
            try:
                if durable:
                    current=self.path.lstat();opened=os.fstat(self._file.fileno())
                    if (current.st_dev,current.st_ino)!=(opened.st_dev,opened.st_ino) or not opened.st_nlink:
                        raise OSError('Journal remplacé ou supprimé')
                self._file.write(json.dumps(record,ensure_ascii=False,separators=(',',':'))+'\n')
                self._file.flush()
                if durable:os.fsync(self._file.fileno())
                self.count+=1
            except (OSError,ValueError) as exc:
                self.loss=True;self.say('ATTENTION : journal indisponible ; conserver les sauvegardes.')
                if not self.context['write_started']:
                    raise JournalUnavailable('Journal de mise à jour indisponible avant écriture') from exc
                return None
            return record

    def set_context(self,**details):
        with self._lock:
            self.context.update(details);self.emit('context',durable=True)

    def begin_write(self):
        # Durable intent must exist BEFORE any privileged write. A subsequent
        # loss of evidence is not permission to stop an already started write.
        with self._lock:
            if self.loss:raise JournalUnavailable('Journal indisponible ; écriture refusée')
            self.emit('context',durable=True,write_started=True)
            self.context['write_started']=True

    def _heartbeat(self):
        while not self._stop.wait(self.interval):
            with self._lock:
                if self.phase==0:continue
                try:self.emit('heartbeat',heartbeat_only=True)
                except JournalUnavailable:pass # next boundary fails closed
                if self.phase!=3:
                    self.say(f'  Suivi actif : étape {self.phase}/14, {time.monotonic()-self.phase_started:.0f} s ; progression disque non déduite.')

    @contextmanager
    def step(self,number):
        with self._lock:
            if number!=self.completed+1:raise RuntimeError('Ordre des phases invalide')
            self.phase=number;self.phase_started=time.monotonic();self.current_metric=None;self.last_progress=0.
            self.say(f'[{number}/14] {LABELS[number]}')
            self.emit('phase_start',durable=True)
        try:yield
        except BaseException as exc:
            try:self.emit('phase_end',durable=True,status='failed',error=safe_exception(exc))
            except JournalUnavailable:pass
            raise
        else:
            with self._lock:
                self.completed=number;self.emit('phase_end',durable=True,status='success')
                self.say(f'  Étape {number} terminée ({time.monotonic()-self.phase_started:.1f} s)')

    def progress(self,metric,done,total):
        with self._lock:
            if self.current_metric is not None and self.current_metric[0]==metric and done<self.current_metric[1]:
                raise ValueError('Compteurs non monotones')
            if not (0<=done<=total):raise ValueError('Compteur hors total')
            if self.current_metric is None or self.current_metric[0]!=metric:
                self.last_progress=0.
                self.current_metric=(metric,done,time.monotonic())
            started=self.current_metric[2];self.current_metric=(metric,done,started)
            now=time.monotonic()
            if done!=total and now-self.last_progress<.5:return
            self.last_progress=now
            speed=done/(now-started) if done and now-started>.1 else None
            eta=(total-done)/speed if speed else None
            self.emit('progress',metric=metric,bytes_done=done,bytes_total=total,rate=speed,eta=eta)
            self.say(f'  {metric} : {done:,} / {total:,} octets')

    def command(self,args,**kwargs):
        # Journal executable, operation and return code only, not filesystem
        # names or command output. Original stdout/stderr and status remain.
        name=' '.join(str(x) for x in args[:2]) if args[0]=='sudo' else str(args[0])
        flags=[]
        for arg in map(str,args[2 if args[0]=='sudo' else 1:]):
            if arg.startswith(('if=','of=')):flags.append(arg[:3]+'<chemin>')
            elif re.fullmatch(r'(?:count=)?[0-9]+|bs=4M|iflag=count_bytes|status=progress|conv=fsync|--?[A-Za-z][A-Za-z0-9-]*',arg):flags.append(arg)
        self.emit('command',command=name,options=flags)
        try:
            result=subprocess.run(args,**kwargs)
        except BaseException as exc:
            try:self.emit('command_end',command=name,error=safe_exception(exc))
            except JournalUnavailable:pass
            raise
        self.emit('command_end',command=name,returncode=result.returncode)
        return result

    def finish(self,status,exit_code,*,verified=False,error=None):
        self._stop.set();self._thread.join()
        with self._lock:
            if status=='success' and (not verified or self.completed!=14 or not all(self.context[k] for k in ('write_started','backup_verified','readback_verified','data_verified'))):
                self.loss=True;self.say('RÉSULTAT NON CONFIRMÉ : contrôles finaux incomplets.')
            details={'status':status,'exit_code':exit_code,'verified':verified,'traceability':not self.loss}
            if status=='success' and not self.loss:details['marker']='VANWA_NATIVE_ISO_UPDATE_OK=1'
            if error is not None:details['error']=safe_exception(error)
            record=self._record('terminal',**details)
            target=self.folder/'result.json'
            try:
                # Result becomes success only after durable journal terminal.
                if self.loss:raise JournalUnavailable('Journal incomplet')
                record=self.emit('terminal',durable=True,**details)
                if self.loss or record is None:raise JournalUnavailable('Journal incomplet')
                tmp=self.folder/'result.tmp'
                with tmp.open('x',encoding='utf-8') as out:
                    os.chmod(tmp,0o600);json.dump(record,out,ensure_ascii=False);out.write('\n');out.flush();os.fsync(out.fileno())
                os.replace(tmp,target);sync_directory(self.folder)
            except OSError:
                self.loss=True
                # If replacement succeeded but directory sync failed, invalidate
                # both visible forms where possible, rather than leave a false
                # positive. A reader refuses any event following terminal.
                try:target.unlink(missing_ok=True);sync_directory(self.folder)
                except OSError:pass
                try:
                    invalid=self._record('context',status='interrupted',traceability=False,verified=False)
                    self._file.write(json.dumps(invalid,ensure_ascii=False)+'\n');self._file.flush();os.fsync(self._file.fileno())
                except OSError:pass
                self.say('RÉSULTAT NON CONFIRMÉ : preuve durable incomplète. Ne pas relancer.');return False
            finally:
                try:self._file.close()
                except OSError:self.loss=True
                self.release_update_lock()
            return not self.loss
