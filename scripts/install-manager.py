"""Install the combined Manager on an already prepared USB data partition.

Fresh installation or explicit update; never format, mount or modify user data.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess

ENTRIES = ('Manager', 'Runtime', 'LICENSE', 'NOTICE',
           'Vanwa-Manager-Linux.sh', 'Vanwa-Manager-Windows.cmd')


TRANSACTION = ".vanwa-manager-update"


def usb_identity(root, *, require_marker=True):
    info = json.loads(subprocess.check_output([
        'findmnt', '--json', '--mountpoint', str(root),
        '--output', 'TARGET,SOURCE,FSTYPE,OPTIONS,MAJ:MIN'], text=True))['filesystems']
    if len(info) != 1:
        raise ValueError('Unique mount point required')
    mount = info[0]
    if mount['fstype'] not in ('vfat', 'exfat') or 'rw' not in mount['options'].split(','):
        raise ValueError('Writable FAT32/exFAT required')
    device = Path(mount['source'])
    if not stat.S_ISBLK(device.stat().st_mode):
        raise ValueError('Block partition required')
    label = subprocess.check_output(['lsblk', '-ndo', 'LABEL', str(device)], text=True).strip()
    if label not in ('VANWA_DATA', 'TDE_DATA'):
        raise ValueError('VANWA_DATA or TDE_DATA label required')
    parent = subprocess.check_output(['lsblk', '-ndo', 'PKNAME', str(device)], text=True).strip()
    if not parent or not any(p.startswith('usb') and p[3:].isdigit() for p in
                             Path('/sys/class/block', parent).resolve(strict=True).parts):
        raise ValueError('USB partition required')
    marker = root / ('.vanwa-recette' if label == 'VANWA_DATA' else '.thorinux-recette')
    if marker.is_symlink() or (marker.exists() and not marker.is_file()) or (require_marker and not marker.is_file()):
        raise ValueError('Prepared Vanwa partition required')
    return (mount['maj:min'], str(device), root.stat().st_dev, root.stat().st_ino, marker.name)


def digest(path):
    with path.open('rb') as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.digest()


def inventory(path):
    mode = path.lstat().st_mode
    if stat.S_ISDIR(mode):
        yield path, True
        names = set()
        for child in sorted(path.iterdir()):
            key = child.name.casefold()
            if key in names:
                raise ValueError(f'Case-insensitive collision: {child}')
            names.add(key)
            yield from inventory(child)
    elif stat.S_ISREG(mode):
        yield path, False
    else:
        raise ValueError(f'Unsupported entry: {path}')


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def install(payload, root, *, guard=usb_identity, create_python_launcher=True):
    payload = Path(payload).resolve(strict=True)
    root = Path(root).resolve(strict=True)
    if payload == root or payload in root.parents or root in payload.parents:
        raise ValueError('Source and destination must be separate')
    identity = guard(root)
    initial_stat = root.stat()
    def check(full=True):
        current = root.stat()
        if (current.st_dev, current.st_ino) != (initial_stat.st_dev, initial_stat.st_ino) or (full and guard(root) != identity):
            raise RuntimeError('Destination identity changed')
    for name in ('certificat', 'configuration'):
        p = root / name
        if p.is_symlink() or (p.exists() and not p.is_dir()):
            raise ValueError(f'Invalid user directory: {p}')
    if not (root / 'certificat').is_dir():
        raise ValueError('Existing certificat directory required; use prepare-data first')
    existing = {p.name.casefold() for p in root.iterdir()}
    if TRANSACTION.casefold() in existing:
        raise FileExistsError("Pending update: use --recover first")
    if existing.intersection(name.casefold() for name in ENTRIES):
        raise FileExistsError('Manager already present or name collision; update not supported')
    launcher = payload/'Manager/Vanwa-Manager.py'
    add_launcher = create_python_launcher and launcher.is_file()
    if add_launcher:
        if launcher.is_symlink() or launcher.stat().st_size > 64*1024 or launcher.stat().st_size == 0:
            raise ValueError('Invalid Python launcher template')
        if 'vanwa-manager.py' in existing:
            raise FileExistsError('Existing Python launcher; no overwrite')
    entries = [item for name in ENTRIES for item in inventory(payload / name)]
    files = {p.relative_to(payload).as_posix() for p, directory in entries if not directory}
    required = {'Manager/manager.py', 'Runtime/Windows/python.exe',
                'Vanwa-Manager-Linux.sh', 'Vanwa-Manager-Windows.cmd'}
    if not required <= files:
        raise ValueError('Combined Windows/Linux payload required')
    if b'\r' in (payload / 'Vanwa-Manager-Linux.sh').read_bytes():
        raise ValueError('Linux launcher must use LF')
    if shutil.disk_usage(root).free < sum(p.stat().st_size for p, d in entries if not d) + (launcher.stat().st_size if add_launcher else 0):
        raise OSError('Insufficient free space')
    # Exclusive creation works on FAT/exFAT. Launchers are published last.
    created = []
    try:
        for source, directory in entries:
            relative = source.relative_to(payload)
            check(full=len(relative.parts) == 1)
            target = root / relative
            if directory:
                target.mkdir()
                created.append((target, True))
            else:
                with source.open('rb') as inp, target.open('xb') as out:
                    created.append((target, False))
                    shutil.copyfileobj(inp, out, length=1024 * 1024)
                    out.flush()
                    os.fsync(out.fileno())
                if digest(source) != digest(target):
                    raise OSError(f'Copy verification failed: {target}')
        if add_launcher:
            check()
            target = root/'Vanwa-Manager.py'
            with launcher.open('rb') as src, target.open('xb') as out:
                created.append((target, False))
                shutil.copyfileobj(src,out)
                out.flush()
                os.fsync(out.fileno())
            if digest(launcher) != digest(target):
                raise OSError('Python launcher copy verification failed')
        check()
        for target, directory in reversed(created):
            if directory:
                check(full=False)
                sync_directory(target)
        check()
        sync_directory(root)
        check()
    except BaseException:
        # Never clean up a different/remounted volume.
        check()
        for target, directory in reversed(created):
            if directory:
                target.rmdir()
            else:
                target.unlink()
        raise
    return len(files) + int(add_launcher)



def manifest(root):
    """Inventory only the six owned entries; reject special files and links."""
    result = {}
    for name in ENTRIES:
        for path, directory in inventory(root / name):
            result[path.relative_to(root).as_posix()] = None if directory else digest(path).hex()
    return result


def checked_root(root, guard):
    root = Path(root).resolve(strict=True)
    identity = guard(root)
    initial = root.stat()

    def check():
        current = root.stat()
        if ((current.st_dev, current.st_ino) != (initial.st_dev, initial.st_ino)
                or guard(root) != identity):
            raise RuntimeError('Destination identity changed; preserve transaction')
    return root, check


def mark(path):
    with path.open('xb') as stream:
        stream.write(b'vanwa-manager-update-v1\n')
        stream.flush()
        os.fsync(stream.fileno())
    sync_directory(path.parent)


def transaction_layout(tx):
    if tx.is_symlink() or not tx.is_dir():
        raise ValueError('Invalid update transaction')
    allowed = {'stage', 'backup', 'prepared', 'committed', 'manifest.json'}
    if any(p.name not in allowed or p.is_symlink() for p in tx.iterdir()):
        raise ValueError('Unexpected transaction content; manual inspection required')
    for name in ('stage', 'backup'):
        p = tx / name
        if p.exists():
            if not p.is_dir():
                raise ValueError('Invalid transaction directory')
            permitted = set(ENTRIES) | ({'certificat'} if name == 'stage' else set())
            if any(child.name not in permitted for child in p.iterdir()):
                raise ValueError('Unexpected transaction entries')
            list(inventory(p))
            if name == 'stage' and (p / 'certificat').exists():
                if not (p / 'certificat').is_dir() or any((p / 'certificat').iterdir()):
                    raise ValueError('Unexpected data in staging certificate directory')
    record = tx / 'manifest.json'
    if record.exists() and not stat.S_ISREG(record.lstat().st_mode):
        raise ValueError('Invalid transaction manifest')
    for name in ('prepared', 'committed'):
        p = tx / name
        if p.exists() and (not stat.S_ISREG(p.lstat().st_mode) or p.read_bytes() != b'vanwa-manager-update-v1\n'):
            raise ValueError('Invalid transaction marker')


def move_entry(source, target, check):
    check()
    if target.exists() or target.is_symlink():
        raise FileExistsError(f'Refusing to overwrite {target}')
    source.rename(target)
    sync_directory(source.parent)
    sync_directory(target.parent)
    check()


def recover(root, *, guard=usb_identity):
    root, check = checked_root(root, guard)
    tx = root / TRANSACTION
    check()
    transaction_layout(tx)
    stage, backup = tx / 'stage', tx / 'backup'
    committed = (tx / 'committed').exists()
    prepared = (tx / 'prepared').exists()
    if committed or prepared:
        record = json.loads((tx / 'manifest.json').read_text(encoding='ascii'))
    if committed:
        # Never roll back after a committed transaction, even if cleanup failed.
        if manifest(root) != record['new']:
            raise OSError('Committed Manager integrity failure; preserve transaction')
    elif prepared:
        if not stage.is_dir() or not backup.is_dir():
            raise ValueError('Incomplete transaction layout; manual inspection required')
        for name in reversed(ENTRIES):
            old, current, staged = backup / name, root / name, stage / name
            if old.exists():
                if current.exists() or current.is_symlink():
                    move_entry(current, staged, check)
            elif not current.exists():
                raise ValueError(f'Missing original entry: {name}')
        for name in ENTRIES:
            old = backup / name
            if old.exists():
                move_entry(old, root / name, check)
        if manifest(root) != record['old']:
            raise OSError('Restored Manager integrity failure; preserve transaction')
        (tx / 'prepared').unlink()
        sync_directory(tx)
    elif backup.exists() and any(backup.iterdir()):
        raise ValueError('Backup exists without prepared marker; manual inspection required')
    # Remove transaction data only after restoration or commit has been checked.
    # For committed updates, keep the commit marker until cleanup is complete.
    check()
    for directory in (stage, backup):
        if directory.exists():
            shutil.rmtree(directory)
            sync_directory(tx)
            check()
    for name in ('prepared', 'committed', 'manifest.json'):
        marker = tx / name
        if marker.exists():
            marker.unlink()
            sync_directory(tx)
    check()
    tx.rmdir()
    sync_directory(root)
    return 'committed' if committed else 'restored'


def update(payload, root, *, guard=usb_identity):
    root, check = checked_root(root, guard)
    payload = Path(payload).resolve(strict=True)
    if payload == root or payload in root.parents or root in payload.parents:
        raise ValueError('Source and destination must be separate')
    tx = root / TRANSACTION
    names = [p.name for p in root.iterdir()]
    existing = {name.casefold(): name for name in names}
    if len(existing) != len(names):
        raise ValueError('Case-insensitive destination collision')
    if TRANSACTION.casefold() in existing:
        raise FileExistsError('Pending update: use --recover first')
    if any(existing.get(name.casefold()) != name for name in ENTRIES):
        raise ValueError('Complete existing Manager with canonical names required')
    for name in ('certificat', 'configuration'):
        p = root / name
        if p.is_symlink() or (p.exists() and not p.is_dir()):
            raise ValueError(f'Invalid user directory: {p}')
    if not (root / 'certificat').is_dir():
        raise ValueError('Existing certificat directory required')
    for base in (root, payload):
        if any(not (base / name).is_dir() for name in ('Manager', 'Runtime')) or any(
                not (base / name).is_file() for name in ENTRIES[2:]):
            raise ValueError('Invalid Manager component type')
    old_manifest, new_manifest = manifest(root), manifest(payload)
    required = {'Manager/manager.py', 'Runtime/Windows/python.exe',
                'Vanwa-Manager-Linux.sh', 'Vanwa-Manager-Windows.cmd'}
    if any(snapshot.get(name) is None for snapshot in (old_manifest, new_manifest) for name in required):
        raise ValueError('Combined Windows/Linux payload required')
    if b'\r' in (payload / 'Vanwa-Manager-Linux.sh').read_bytes():
        raise ValueError('Linux launcher must use LF')
    if old_manifest == new_manifest:
        return 0
    check()
    tx.mkdir()
    try:
        sync_directory(root)
        stage, backup = tx / 'stage', tx / 'backup'
        stage.mkdir()
        backup.mkdir()
        (stage / 'certificat').mkdir()
        sync_directory(tx)
        def stage_guard(_):
            check()
            return 'staging'
        count = install(payload, stage, guard=stage_guard, create_python_launcher=False)
        if manifest(stage) != new_manifest or manifest(root) != old_manifest:
            raise OSError('Manifest changed during preparation')
        check()
        with (tx / 'manifest.json').open('x', encoding='ascii') as stream:
            json.dump({'old': old_manifest, 'new': new_manifest}, stream, ensure_ascii=True)
            stream.flush()
            os.fsync(stream.fileno())
        sync_directory(tx)
        mark(tx / 'prepared')
        # Remove launchers first, publish new launchers last.
        for name in reversed(ENTRIES):
            move_entry(root / name, backup / name, check)
        for name in ENTRIES:
            move_entry(stage / name, root / name, check)
        if manifest(root) != new_manifest or manifest(backup) != old_manifest:
            raise OSError('Update verification failed')
        check()
        mark(tx / 'committed')
    except BaseException:
        # If identity changed or rollback fails, leave backup/stage for --recover.
        check()
        recover(root, guard=guard)
        raise
    recover(root, guard=guard)
    return count


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--update', action='store_true')
    mode.add_argument('--recover', action='store_true')
    parser.add_argument('paths', nargs='+', type=Path, metavar='PATH')
    args = parser.parse_args()
    if args.recover:
        if len(args.paths) != 1:
            parser.error('--recover requires the destination only')
        print(f'VANWA_MANAGER_RECOVERY={recover(args.paths[0])}')
    else:
        if len(args.paths) != 2:
            parser.error('payload and destination required')
        action = update if args.update else install
        print(f'VANWA_MANAGER_INSTALLED_FILES={action(*args.paths)}')
        print('VANWA_MANAGER_USB_UPDATE_OK=1' if args.update else 'VANWA_MANAGER_USB_INSTALL_OK=1')
