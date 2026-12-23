"""Install the combined Manager on an already prepared USB data partition.

Fresh installation only; never format, mount, overwrite or modify user data.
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


def usb_identity(root):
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
    if marker.is_symlink() or not marker.is_file():
        raise ValueError('Prepared Vanwa partition required')
    return (mount['maj:min'], str(device), root.stat().st_dev, root.stat().st_ino)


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


def install(payload, root, *, guard=usb_identity):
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
    if existing.intersection(name.casefold() for name in ENTRIES):
        raise FileExistsError('Manager already present or name collision; update not supported')
    entries = [item for name in ENTRIES for item in inventory(payload / name)]
    files = {p.relative_to(payload).as_posix() for p, directory in entries if not directory}
    required = {'Manager/manager.py', 'Runtime/Windows/python.exe',
                'Vanwa-Manager-Linux.sh', 'Vanwa-Manager-Windows.cmd'}
    if not required <= files:
        raise ValueError('Combined Windows/Linux payload required')
    if b'\r' in (payload / 'Vanwa-Manager-Linux.sh').read_bytes():
        raise ValueError('Linux launcher must use LF')
    if shutil.disk_usage(root).free < sum(p.stat().st_size for p, d in entries if not d):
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
    return len(files)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('payload', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    print(f'VANWA_MANAGER_INSTALLED_FILES={install(args.payload, args.destination)}')
    print('VANWA_MANAGER_USB_INSTALL_OK=1')
