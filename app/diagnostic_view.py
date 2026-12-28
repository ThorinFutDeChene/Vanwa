"""Portable read-only diagnostics viewer and byte-exact export."""
import json
import hashlib
import os
import stat
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from export_destination import downloads_directory


def cleanup_completed_journals(base):
    """Remove only fully valid, explicitly successful journals left by a crash during cleanup."""
    root = Path(base) / 'diagnostics'
    if not root.is_dir() or root.is_symlink():
        return 0
    if not all(hasattr(os, name) for name in ('O_DIRECTORY', 'O_NOFOLLOW', 'O_CLOEXEC')):
        return 0  # Read-only listing remains portable on Windows.
    dirfd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    removed = 0
    try:
        for path in sorted(root.glob('VANWA-DIAG-*.jsonl')):
            name = path.name
            try:
                before = os.stat(name, dir_fd=dirfd, follow_symlinks=False)
                if not stat.S_ISREG(before.st_mode):
                    continue
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dirfd)
                try:
                    opened = os.fstat(fd)
                    if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino) or not stat.S_ISREG(opened.st_mode):
                        continue
                    complete = True
                    anomaly = False
                    first = last = None
                    expected_sequence = 1
                    with os.fdopen(fd, 'rb', closefd=False) as stream:
                        for raw in stream:
                            try:
                                row = json.loads(raw)
                                if (not isinstance(row, dict) or row.get('schema') != 1
                                        or row.get('sequence') != expected_sequence
                                        or not isinstance(row.get('event'), str)
                                        or not isinstance(row.get('severity'), str)
                                        or not isinstance(row.get('data'), dict)
                                        or not isinstance(row.get('utc'), str)):
                                    complete = False
                                    break
                                expected_sequence += 1
                                if first is None:
                                    first = row
                                last = row
                                if row.get('severity') not in ('INFO', 'DEBUG'):
                                    anomaly = True
                            except (ValueError, UnicodeError, TypeError):
                                complete = False
                                break
                    if not complete or anomaly or first is None or last is None:
                        continue
                    if first.get('event') != 'intervention.start' or last.get('event') != 'intervention.end':
                        continue
                    final_data = last.get('data')
                    if not isinstance(final_data, dict) or final_data.get('retained') is not False:
                        continue
                    current = os.stat(name, dir_fd=dirfd, follow_symlinks=False)
                    if (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino):
                        continue
                    os.unlink(name, dir_fd=dirfd)
                    os.fsync(dirfd)
                    removed += 1
                finally:
                    os.close(fd)
            except OSError:
                continue
    finally:
        os.close(dirfd)
    return removed


def entries(base):
    root = Path(base) / 'diagnostics'
    if not root.is_dir() or root.is_symlink():
        return []
    cleanup_completed_journals(base)
    return sorted((p for p in root.glob('VANWA-DIAG-*.jsonl') if p.is_file() and not p.is_symlink()), reverse=True)


def summary(path, *, detailed=False):
    first = last = {}
    errors = 0
    warnings = 0
    invalid = 0
    count = 0
    with path.open('rb') as stream:
        for line in stream:
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError('not an event')
                if not first:
                    first = row
                last = row
                count += 1
                errors += row.get('severity') in ('ERROR', 'CRITICAL')
                warnings += row.get('severity') == 'WARNING'
            except (ValueError, UnicodeError):
                invalid += 1
    disk = first.get('data', {}).get('disk', {})
    final_data = last.get('data', {})
    journal_kind = first.get('data', {}).get('environment', {}).get('journal_kind')
    shutdown = journal_kind == 'manual_shutdown'
    power_label = 'Redémarrage' if first.get('data', {}).get('environment', {}).get('power_action') == 'reboot' else 'Arrêt'
    recheck = journal_kind == 'ata_recheck'
    if last.get('event') != 'intervention.end':
        state = (f'{power_label} : journal incomplet' if shutdown else
                 'Contrôle ATA incomplet (non certifié)' if recheck else 'Interrompu / incomplet')
    elif shutdown:
        state = {
            'SHUTDOWN_REQUEST_ACCEPTED': f'{power_label} demandé, accepté (non confirmé)',
            'SHUTDOWN_FAILED': f'{power_label} : échec',
            'SHUTDOWN_CANCELLED': f'{power_label} annulé',
        }.get(final_data.get('status'), f'{power_label} : résultat inconnu')
    elif recheck:
        state = {
            'ATA_RECHECK_READY': 'Contrôle ATA favorable (aucun effacement)',
            'ATA_RECHECK_BLOCKED': 'Contrôle ATA bloqué (aucun effacement)',
            'ATA_RECHECK_CANCELLED': 'Contrôle ATA annulé',
            'ATA_RECHECK_REFUSED': 'Contrôle ATA non confirmé',
        }.get(final_data.get('status'), 'Contrôle ATA : résultat inconnu')
    elif final_data.get('retained') or last.get('severity') in ('WARNING', 'ERROR', 'CRITICAL'):
        state = 'Anomalie conservee'
    else:
        state = 'A verifier'
    if invalid:
        state += f' ({invalid} lignes invalides)'
    return (first.get('utc', path.name), disk.get('model', '?'), disk.get('serial', '?'),
            state, (f'{errors} E / {warnings} W / {count} evt'
                    if detailed else errors + warnings))


def export_file(source, destination):
    destination = Path(destination)
    # Exclusive publication, including same-name/source collisions. If a
    # failed manual export left a partial file, remove only the file we made.
    created = None
    expected = hashlib.sha256()
    try:
        with source.open('rb') as src, destination.open('xb') as dst:
            info = os.fstat(dst.fileno())
            created = (info.st_dev, info.st_ino)
            for block in iter(lambda: src.read(1024*1024), b''):
                expected.update(block)
                dst.write(block)
            dst.flush()
            os.fsync(dst.fileno())
        actual = hashlib.sha256()
        with destination.open('rb') as dst:
            for block in iter(lambda: dst.read(1024*1024), b''):
                actual.update(block)
        if actual.digest() != expected.digest():
            raise OSError('Relecture export non conforme')
        return destination
    except BaseException:
        if created is not None:
            try:
                info = destination.lstat()
                if (info.st_dev,info.st_ino)==created and stat.S_ISREG(info.st_mode):
                    destination.unlink()
            except OSError:
                pass
        raise


def show_diagnostics(parent, base):
    window = tk.Toplevel(parent)
    window.title('Vanwa - Journaux de diagnostic IA')
    window.geometry('1000x520')
    tree = ttk.Treeview(window, columns=('date','model','serial','state','errors'), show='headings', selectmode='browse')
    for key, label, width in [('date','Date UTC',225),('model','Support',190),('serial','Serie',150),('state','Etat',220),('errors','Anomalies',180)]:
        tree.heading(key, text=label); tree.column(key, width=width)
    tree.pack(fill='both', expand=True, padx=10, pady=10)
    paths = {}
    status = tk.StringVar()
    ttk.Label(window, textvariable=status).pack(fill='x', padx=10)
    def refresh():
        tree.delete(*tree.get_children()); paths.clear()
        try:
            for path in entries(base):
                try:
                    values = summary(path, detailed=True)
                except (OSError, ValueError, AttributeError, TypeError):
                    values = (path.name, '?', '?', 'Illisible / incomplet', '?')
                paths[tree.insert('', 'end', values=values)] = path
            status.set(f'{len(paths)} journal(aux) sur le support Vanwa')
        except OSError as exc:
            status.set(str(exc))
    def selected():
        keys = tree.selection()
        return paths.get(keys[0]) if keys else None
    def view():
        path = selected()
        if path is None:
            return
        panel = tk.Toplevel(window); panel.title(path.name); panel.geometry('900x600')
        text = tk.Text(panel, wrap='none'); scrollbar = ttk.Scrollbar(panel, command=text.yview)
        text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y'); text.pack(fill='both', expand=True)
        try:
            with path.open('rb') as stream:
                excerpt = stream.read(1024*1024+1)
            text.insert('end', excerpt[:1024*1024].decode('utf-8', errors='replace'))
            if len(excerpt)>1024*1024:
                text.insert('end','\n[Apercu limite: exporter le journal integral pour analyse IA]')
        except OSError as exc:
            text.insert('end', str(exc))
        text.configure(state='disabled')
    def export():
        path = selected()
        if path is None:
            return
        try:
            folder = filedialog.askdirectory(parent=window, initialdir=str(downloads_directory()), mustexist=True)
            if folder:
                dest = export_file(path, Path(folder)/path.name)
                messagebox.showinfo('Diagnostic', f'Journal integral exporte :\n{dest}', parent=window)
        except OSError as exc:
            messagebox.showerror('Diagnostic', str(exc), parent=window)
    buttons = ttk.Frame(window); buttons.pack(fill='x', padx=10, pady=10)
    for label, fn in [('Actualiser',refresh),('Consulter',view),('Exporter pour analyse IA',export)]:
        ttk.Button(buttons,text=label,command=fn).pack(side='left',padx=4)
    refresh()
