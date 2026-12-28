"""Read-only host-side progress monitor for a native ISO update.

No block-device access, privilege escalation, cancellation signal or restart.
The native helper owns all update decisions and records its durable result.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
from pathlib import Path
import stat
import tempfile
import time
import uuid
from queue import Queue, Empty, Full
from threading import Event, Thread

SCHEMA = 1
TOTAL_STEPS = 15  # 14 technical phases and the verified terminal result
MAX_RECORD = 64 * 1024
MAX_JOURNAL = 32 * 1024 * 1024
MAX_POLL = 256 * 1024
TERMINAL = {'success', 'failed', 'cancelled', 'interrupted'}
UNKNOWN = 'INTERROMPU / RÉSULTAT NON CONFIRMÉ'


def state_directory():
    return Path.home() / '.local/state/vanwa/native-updates'


def _regular_reader(path):
    """Refuse symlinks/non-regular files (including if swapped before open)."""
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise OSError('Fichier de preuve non régulier')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError('Fichier de preuve non régulier')
        f = os.fdopen(fd, 'rb')
        fd = None
        return f
    finally:
        if fd is not None:
            os.close(fd)


def _valid_event(event, update_id):
    return (isinstance(event, dict) and type(event.get('schema')) is int
            and event['schema'] == SCHEMA and event.get('update_id') == update_id
            and type(event.get('phase')) is int and 0 <= event['phase'] <= TOTAL_STEPS
            and type(event.get('completed')) is int and 0 <= event['completed'] <= TOTAL_STEPS
            and isinstance(event.get('label'), str)
            and event.get('event') in {'start', 'phase_start', 'phase_end', 'progress',
                                       'heartbeat', 'context', 'command', 'command_end', 'terminal'})


def _valid_duration(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _counter(event):
    done, total = event.get('bytes_done'), event.get('bytes_total')
    if type(done) is int and type(total) is int and 0 <= done <= total and total > 0:
        return done, total
    return None


def _format_duration(value):
    if not _valid_duration(value):
        return 'indisponible'
    seconds = int(value)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    return f'{hours:d} h {minutes:02d} min {seconds:02d} s' if hours else f'{minutes:d} min {seconds:02d} s'


def terminal_status(event):
    """Never infer success from completed steps or exit code alone."""
    if not event or event.get('event') != 'terminal':
        return None
    status = event.get('status')
    if status == 'success':
        if (event.get('verified') is True and type(event.get('exit_code')) is int
                and event['exit_code'] == 0 and event.get('traceability') is True
                and event.get('completed') == 14 and event.get('phase') == 14
                and event.get('marker') == 'VANWA_NATIVE_ISO_UPDATE_OK=1'
                and all(event.get(key) is True for key in
                        ('write_started', 'backup_verified', 'readback_verified', 'data_verified'))):
            return 'SUCCÈS'
        return UNKNOWN
    if status == 'failed' and type(event.get('exit_code')) is int and event['exit_code'] != 0:
        return 'ÉCHEC'
    if status == 'cancelled' and event.get('write_started') is False:
        return 'ANNULÉ'
    return UNKNOWN


class ProgressModel:
    """Only measured steps/bytes affect the bars; heartbeat is not I/O."""
    def __init__(self):
        self.event = {}
        self.completed = 0
        self.counter = None
        self.metric = None
        self.speed = None
        self.last_sample = None
        self.last_signal = None
        self.last_progress = None
        self.terminal = None

    def apply(self, event, now=None, *, terminal_confirmed=False):
        now = time.monotonic() if now is None else now
        if self.terminal:
            return
        phase_changed = (self.event.get('phase') != event.get('phase')
                         or event.get('event') == 'phase_start')
        if phase_changed:
            self.metric = None
            self.counter = self.last_sample = self.speed = self.last_progress = None
        self.completed = min(TOTAL_STEPS - 1, max(self.completed, event['completed']))
        self.event.update(event)
        self.last_signal = now
        counter = _counter(event) if event.get('event') in ('phase_start', 'progress', 'phase_end') else None
        if counter is not None:
            done, total = counter
            elapsed = event.get('elapsed')
            metric = event.get('metric')
            if self.counter and (done < self.counter[0] or total != self.counter[1] or metric != self.metric):
                # New measured suboperation in the same phase: no transfer rate
                # until a second consistent sample is available.
                self.speed = self.last_sample = self.last_progress = None
            if _valid_duration(elapsed):
                if self.last_sample is not None:
                    old_done, old_elapsed = self.last_sample
                    if done > old_done and elapsed > old_elapsed:
                        self.speed = (done - old_done) / (elapsed - old_elapsed)
                        self.last_progress = now
                    elif elapsed > old_elapsed and done == old_done:
                        self.speed = None
                self.last_sample = (done, elapsed)
            self.counter = (done, total)
            self.metric = metric
        elif event.get('event') in ('phase_start', 'phase_end', 'command'):
            self.metric = None
            self.counter = self.last_sample = self.speed = self.last_progress = None
        state = terminal_status(event)
        if state is not None and terminal_confirmed:
            self.terminal = state
            if state == 'SUCCÈS':
                self.completed = TOTAL_STEPS

    def transfer_text(self, now=None):
        now = time.monotonic() if now is None else now
        if (not self.counter or not self.speed or self.last_progress is None
                or now-self.last_progress > 5 or self.terminal):
            return 'Débit et estimation indisponibles'
        remaining = self.counter[1] - self.counter[0]
        if remaining <= 0:
            return 'Mesure de transfert terminée'
        return (f'Débit mesuré : {self.speed/1024**2:.1f} Mio/s  |  '
                f'Estimation de cette phase : {_format_duration(remaining/self.speed)}')


class JournalReader:
    """Read incrementally from the user-host journal, not from VANWA_DATA."""
    def __init__(self, path):
        self.path = Path(path)
        self.update_id = self.path.parent.name
        self.offset = 0
        self.identity = None
        self.invalid = False
        self.model = ProgressModel()
        self.terminal_event = None

    def poll(self, *, accept_result=True):
        if self.model.terminal or self.invalid:
            return self.model
        try:
            with _regular_reader(self.path) as f:
                s = os.fstat(f.fileno())
                ident = (s.st_dev, s.st_ino)
                if self.identity not in (None, ident) or s.st_size < self.offset or s.st_size > MAX_JOURNAL:
                    raise ValueError('Journal remplacé, tronqué ou trop grand')
                self.identity = ident
                f.seek(self.offset)
                data = f.read(MAX_POLL)
                end = data.rfind(b'\n')
                if end < 0 and len(data) >= MAX_RECORD:
                    raise ValueError('Événement trop grand')
                if end >= 0:
                    for raw in data[:end+1].splitlines():
                        if len(raw) > MAX_RECORD:
                            raise ValueError('Événement trop grand')
                        event = json.loads(raw)
                        if not _valid_event(event, self.update_id):
                            raise ValueError('Événement non conforme')
                        if self.terminal_event is not None:
                            raise ValueError('Événement après le résultat terminal')
                        self.model.apply(event)
                        if event['event'] == 'terminal':
                            self.terminal_event = event
                    self.offset += end + 1
            path = self.path.with_name('result.json')
            # The terminal result can appear concurrently with the append of a
            # terminal event; finish reading the journal first.
            if accept_result and (path.exists() or path.is_symlink()) and self.offset >= self.path.stat().st_size:
                with _regular_reader(path) as f:
                    data = f.read(MAX_RECORD + 1)
                if len(data) > MAX_RECORD:
                    raise ValueError('Résultat trop grand')
                result = json.loads(data)
                if not _valid_event(result, self.update_id) or terminal_status(result) is None:
                    raise ValueError('Résultat non conforme')
                # A result written separately must be consistent with a terminal
                # event when both are available. An interrupted writer is never
                # turned into a verified success by an exit code.
                if self.terminal_event != result:
                    raise ValueError('Résultat durable absent ou incohérent')
                self.model.apply(result, terminal_confirmed=True)
        except (OSError, ValueError, UnicodeError):
            self.invalid = True
            self.model.terminal = UNKNOWN
            self.model.completed = min(TOTAL_STEPS-1, self.model.completed)
        return self.model


def latest_update(base=None):
    """Last local attempt, including one without a verified final event."""
    base = state_directory() if base is None else Path(base)
    if base.is_symlink() or not base.is_dir():
        return None
    entries = []
    for item in base.iterdir():
        try:
            if item.is_symlink() or not item.is_dir():
                continue
            # Only helper-generated UUID directories. Avoid inspecting arbitrary
            # files in this private state directory.
            if uuid.UUID(item.name).hex != item.name.replace('-', '').lower():
                continue
            journal = item/'events.jsonl'
            if not journal.is_symlink() and journal.is_file():
                stat_result = journal.stat()
                entries.append((stat_result.st_mtime_ns, journal))
        except (ValueError, OSError):
            continue
    return max(entries, default=(0, None))[1]


def recover_result(journal):
    reader = JournalReader(journal)
    # Finite, bounded read: do not chase an actively growing file forever.
    for _ in range(MAX_JOURNAL // MAX_POLL + 2):
        before = reader.offset
        model = reader.poll()
        if model.terminal or before == reader.offset:
            break
    return reader


def export_journal(journal, directory):
    """Explicit local snapshot export, unique private file; no network."""
    journal, directory = Path(journal), Path(directory).resolve(strict=True)
    target = None
    try:
        with _regular_reader(journal) as src:
            count = os.fstat(src.fileno()).st_size
            if count > MAX_JOURNAL:
                raise ValueError('Journal trop grand')
            with tempfile.NamedTemporaryFile(mode='wb', dir=directory,
                    prefix=f'Vanwa-ISO-{journal.parent.name}-', suffix='.jsonl', delete=False) as out:
                target = Path(out.name)
                left = count
                while left:
                    chunk = src.read(min(left, 1024*1024))
                    if not chunk:
                        raise OSError('Journal modifié pendant la lecture')
                    out.write(chunk)
                    left -= len(chunk)
                out.flush()
                os.fsync(out.fileno())
        return target
    except (OSError, ValueError):
        if target is not None:
            target.unlink(missing_ok=True)
        raise


def privileged_journal_path(journal, model):
    """Only the fixed ACL-readable evidence of this exact graphical attempt."""
    if os.name!='posix' or not hasattr(os,'getuid'):
        return None
    if not model or model.event.get('interaction')!='graphical':
        return None
    try:
        ident=uuid.UUID(Path(journal).parent.name).hex
        backup=Path('/var/lib/vanwa-native-update')/str(os.getuid())/ident
        if model.event.get('backup_path')!=str(backup):
            return None
        path=backup/'events.jsonl'
        for parent in path.parents:
            info=parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022:
                return None
        info=path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022
                or info.st_size>MAX_JOURNAL):
            return None
        with _regular_reader(path):pass
        return path
    except (OSError,ValueError,TypeError):
        return None

def result_summary(model):
    event = model.event
    state = model.terminal or UNKNOWN
    versions = f"{event.get('source_version') or '?'} → {event.get('target_version') or '?'}"
    written = event.get('write_started')
    detail = [state, f'ISO : {versions}', f"Support : {event.get('serial') or 'non identifié'}",
              f"Dernière phase : {event.get('label') or 'inconnue'}",
              f"Écriture commencée : {'oui' if written is True else 'non' if written is False else 'inconnu'}",
              f"Durée : {_format_duration(event.get('elapsed'))}",
              f"Sauvegarde : {event.get('backup_path') or 'non confirmée'}"]
    if event.get('interaction')=='graphical':
        detail.append(f"Attente utilisateur/système : {_format_duration(event.get('user_wait_seconds'))}")
        if event.get('helper_cause'):
            cause=str(event['helper_cause'])[:80]
            explanation={
                'volume_busy':'Volume occupé : fermer les applications qui utilisent la clé ; aucun démontage forcé.',
                'update_busy':'Une autre mise à jour utilise ce support.',
                'space_insufficient':'Espace de sauvegarde externe insuffisant.',
                'remount_failed':'Remontage normal impossible ; conserver les preuves.',
                'device_changed':'Identité du support modifiée ; opération refusée.',
                'device_identity':'Identité du support non conforme à la confirmation.',
                'readback_mismatch':'La relecture diffère de l’image attendue.',
                'journal_unavailable':'Journal privilégié durable indisponible.',
                'AUTH_CANCELLED':'Authentification système annulée.',
                'AUTH_UNAVAILABLE_OR_DENIED':'Authentification système refusée ou agent graphique indisponible.',
                'AUTH_TIMEOUT':'Délai d’authentification système expiré.',
            }.get(cause)
            detail.append(f"Cause assistant privilégié : {cause}"+(f" — {explanation}" if explanation else ""))
        if type(event.get('helper_exit_code')) is int:
            detail.append(f"Code assistant privilégié : {event['helper_exit_code']}")
        if event.get('backup_path'):
            detail.append(f"Journal privilégié possible : {event['backup_path']}/events.jsonl")
    if state == 'SUCCÈS':
        detail.append('Relecture et comparaison des données vérifiées ; finalisation terminée.')
    else:
        if state == UNKNOWN:
            detail.append('Aucun succès durable confirmé. Une opération peut être en cours ou interrompue.')
        if event.get('error'):
            detail.append(f"Cause signalée : {str(event['error'])[:500]}")
        detail.append('Conserver les sauvegardes. Ne pas relancer automatiquement ni reformater.')
    if type(event.get('exit_code')) is int:
        detail.append(f"Code de sortie enregistré : {event['exit_code']}")
    return '\n'.join(detail)


class ProgressWindow:
    def __init__(self, root, reader, parent_pid=None):
        import tkinter as tk
        from tkinter import ttk
        self.root, self.reader, self.parent_pid = root, reader, parent_pid
        self.root.title('Vanwa – Mise à jour ISO native')
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        frame = ttk.Frame(root, padding=16)
        frame.pack(fill='both', expand=True)
        self.versions = tk.StringVar(value='ISO : vérification en cours')
        self.phase = tk.StringVar(value='Lecture du journal…')
        self.steps = tk.StringVar(value='0 / 15 étapes terminées')
        self.duration = tk.StringVar(value='Temps écoulé : indisponible')
        self.counter_text = tk.StringVar(value='Compteur : indisponible pour cette phase')
        self.transfer = tk.StringVar(value='Débit et estimation indisponibles')
        self.backup = tk.StringVar(value='Sauvegarde : non confirmée')
        self.activity = tk.StringVar(value='Suivi actif (aucune mesure du périphérique)')
        for variable in (self.versions, self.phase, self.steps):
            ttk.Label(frame, textvariable=variable, wraplength=560).pack(fill='x', pady=4)
        self.global_bar = ttk.Progressbar(frame, maximum=TOTAL_STEPS, mode='determinate')
        self.global_bar.pack(fill='x')
        self.phase_bar = ttk.Progressbar(frame, maximum=100, mode='indeterminate')
        self.phase_bar.pack(fill='x', pady=8)
        self.phase_bar.start(80)
        for variable in (self.duration, self.counter_text, self.transfer, self.backup, self.activity):
            ttk.Label(frame, textvariable=variable, wraplength=560).pack(fill='x', pady=4)
        self.result = tk.StringVar(value=f'Journal local : {reader.path}')
        ttk.Label(frame, textvariable=self.result, wraplength=560).pack(fill='x', pady=8)
        self.close_button = ttk.Button(frame, text='Fermer', command=self.close, state='disabled')
        self.close_button.pack(anchor='e')
        self.done = False
        self.snapshots = Queue(maxsize=1)
        self.stop = Event()
        Thread(target=self._follow, daemon=True, name='vanwa-native-follow').start()
        self.root.after(0, self.poll)

    def close(self):
        if self.done:
            self.stop.set()
            self.root.destroy()

    def _follow(self):
        # Local reads and JSON decoding do not run in the Tk event loop.
        while not self.stop.is_set():
            parent_ended = self.parent_pid is not None and os.getppid() != self.parent_pid
            # A matching terminal record/result can appear just before the
            # helper fsyncs its host result directory. Wait for the parent to
            # finish before presenting a terminal state in this window.
            model = self.reader.poll(accept_result=self.parent_pid is None or parent_ended)
            if not model.terminal and parent_ended:
                # The helper is our direct parent. A lost parent can never
                # establish success. Drain any last durable result first.
                for _ in range(MAX_JOURNAL // MAX_POLL + 2):
                    before = self.reader.offset
                    model = self.reader.poll()
                    if model.terminal or self.reader.offset == before:
                        break
                if not model.terminal:
                    model.terminal = UNKNOWN
            snapshot = copy.deepcopy(model)
            try:
                self.snapshots.put_nowait(snapshot)
            except Full:
                try:
                    self.snapshots.get_nowait()
                except Empty:
                    pass
                self.snapshots.put_nowait(snapshot)
            if snapshot.terminal:
                return
            self.stop.wait(.25)

    def poll(self):
        if self.done:
            return
        try:
            model = self.snapshots.get_nowait()
        except Empty:
            self.root.after(100, self.poll)
            return
        event = model.event
        self.versions.set(f"ISO : {event.get('source_version') or '?'} → {event.get('target_version') or '?'}"
                          f"  |  USB : {event.get('serial') or 'en cours d’identification'}")
        self.phase.set(f"Phase {event.get('phase', 0)} : {event.get('label', 'Initialisation')}")
        self.steps.set(f'{model.completed} / {TOTAL_STEPS} étapes terminées (pas une estimation de durée)')
        self.global_bar['value'] = model.completed
        self.duration.set(f"Temps écoulé : {_format_duration(event.get('elapsed'))}")
        self.transfer.set(model.transfer_text())
        self.counter_text.set(f"{model.metric or 'Compteur mesuré'} : {model.counter[0]:,} / {model.counter[1]:,} octets"
                              if model.counter else 'Compteur : indisponible pour cette phase')
        backup = event.get('backup_path')
        self.backup.set('Sauvegarde : ' + ('comparaison initiale terminée – ' if backup and event.get('backup_verified') is True else 'en préparation – ' if backup else 'non confirmée') + (backup or ''))
        self.activity.set('Suivi actif : le signal du journal ne prouve pas une progression du périphérique.'
                          if model.last_signal is not None and time.monotonic()-model.last_signal < 5
                          else 'Aucun signal récent. Ne pas interrompre ni relancer. Consulter le terminal.')
        if model.terminal:
            self.done = True
            self.phase_bar.stop()
            self.phase_bar.configure(mode='determinate', value=100 if model.terminal == 'SUCCÈS' else 0)
            self.result.set(result_summary(model) + f'\nJournal : {self.reader.path}')
            self.activity.set('Résultat final enregistré.' if model.terminal != UNKNOWN else 'Résultat non confirmé.')
            self.close_button.configure(state='normal')
            return
        if model.counter:
            done, total = model.counter
            if str(self.phase_bar['mode']) != 'determinate':
                self.phase_bar.stop()
                self.phase_bar.configure(mode='determinate')
            # Full phase bytes are not a completed migration.
            self.phase_bar['value'] = min(99.9, done/total*100)
        elif str(self.phase_bar['mode']) != 'indeterminate':
            self.phase_bar.configure(mode='indeterminate', value=0)
            self.phase_bar.start(80)
        if event.get('phase') == 3:
            self.activity.set('Une confirmation ou une authentification peut être attendue dans le terminal.')
        self.root.after(250, self.poll)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('journal', type=Path)
    parser.add_argument('--pid', type=int)
    args = parser.parse_args(argv)
    if hasattr(os, 'geteuid') and os.geteuid() == 0:
        print('Suivi graphique refusé en root ; consulter le terminal/journal.')
        return 2
    try:
        import tkinter as tk
        root = tk.Tk()
    except (ImportError, RuntimeError) as exc:
        print(f'Suivi graphique indisponible ; consulter le terminal/journal ({type(exc).__name__}).')
        return 0
    except Exception as exc:
        # TclError if no display, no loop and no effect on the helper.
        print(f'Suivi graphique indisponible ; consulter le terminal/journal ({type(exc).__name__}).')
        return 0
    ProgressWindow(root, JournalReader(args.journal), args.pid)
    root.mainloop()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
