"""Prepare ISO and combined Manager on an existing Vanwa USB data partition.

No formatting, mounting, partitioning, raw device writes or automatic update.
An identical ISO can be reused after a failed Manager installation.
"""
import argparse
import importlib.util
import os
from pathlib import Path
import shutil
import stat

_SPEC = importlib.util.spec_from_file_location(
    'install_manager', Path(__file__).with_name('install-manager.py'))
installer = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(installer)


def prepare(iso, root, payload, *, guard=installer.usb_identity):
    iso = Path(iso).resolve(strict=True)
    root = Path(root).resolve(strict=True)
    payload = Path(payload).resolve(strict=True)
    if not iso.is_file() or iso.suffix.lower() != '.iso' or not iso.stat().st_size:
        raise ValueError('Non-empty ISO required')
    if root in iso.parents or root == payload or root in payload.parents or payload in root.parents:
        raise ValueError('Sources must be outside the destination')
    identity = guard(root, require_marker=False)
    marker_name = identity[-1]
    if marker_name not in ('.vanwa-recette', '.thorinux-recette'):
        raise ValueError('Unknown partition marker')
    initial = root.stat()

    def check(require_marker=False):
        current = root.stat()
        if ((current.st_dev, current.st_ino) != (initial.st_dev, initial.st_ino)
                or guard(root, require_marker=require_marker) != identity):
            raise RuntimeError('Destination identity changed; stop without touching another volume')

    existing = {}
    for child in root.iterdir():
        key = child.name.casefold()
        if key in existing:
            raise ValueError('Case-insensitive destination collision')
        existing[key] = child.name
    for name in (*installer.ENTRIES, installer.TRANSACTION):
        if name.casefold() in existing:
            raise FileExistsError('Manager present or pending transaction; use explicit update/recovery')
    for name in ('certificat', 'configuration', marker_name, iso.name):
        if name.casefold() in existing and existing[name.casefold()] != name:
            raise ValueError(f'Case-insensitive collision: {name}')
    for name in ('certificat', 'configuration'):
        path = root / name
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise ValueError(f'Invalid user directory: {path}')
    marker = root / marker_name
    if marker.is_symlink() or (marker.exists() and not marker.is_file()):
        raise ValueError('Invalid partition marker')
    entries = [item for name in installer.ENTRIES for item in installer.inventory(payload / name)]
    files = {path.relative_to(payload).as_posix() for path, directory in entries if not directory}
    required = {'Manager/manager.py', 'Runtime/Windows/python.exe',
                'Vanwa-Manager-Linux.sh', 'Vanwa-Manager-Windows.cmd'}
    if not required <= files:
        raise ValueError('Combined Windows/Linux payload required')
    if any(not (payload / name).is_dir() for name in ('Manager', 'Runtime')) or any(
            not (payload / name).is_file() for name in installer.ENTRIES[2:]):
        raise ValueError('Invalid Manager component type')
    if b'\r' in (payload / 'Vanwa-Manager-Linux.sh').read_bytes():
        raise ValueError('Linux launcher must use LF')
    wheels = {Path(name).name for name in files if name.startswith('Runtime/Linux/wheels/')}
    if not any(name.startswith('reportlab-') and name.endswith('.whl') for name in wheels):
        raise ValueError('Offline Linux ReportLab wheel missing')
    for version in ('310', '311', '312', '313', '314'):
        for package in ('pillow-', 'charset_normalizer-'):
            if not any(name.lower().startswith(package) and f'-cp{version}-cp{version}-' in name
                       and name.endswith('.whl') for name in wheels):
                raise ValueError(f'Offline Linux wheel missing: {package} cp{version}')
    iso_hash = installer.digest(iso)
    target = root / iso.name
    present = target.exists() or target.is_symlink()
    if present and (not stat.S_ISREG(target.lstat().st_mode) or installer.digest(target) != iso_hash):
        raise FileExistsError('Existing ISO differs; no overwrite')
    space = sum(path.stat().st_size for path, directory in entries if not directory)
    if not present:
        space += iso.stat().st_size
    if shutil.disk_usage(root).free < space:
        raise OSError('Insufficient free space for ISO and Manager')
    check()
    if not present:
        created = None
        try:
            with iso.open('rb') as source, target.open('xb') as out:
                created = os.fstat(out.fileno())
                shutil.copyfileobj(source, out, length=1024 * 1024)
                out.flush()
                os.fsync(out.fileno())
            check()
            if installer.digest(target) != iso_hash:
                raise OSError('ISO copy verification failed')
            installer.sync_directory(root)
            check()
        except BaseException:
            if created is not None:
                check()
                current = target.lstat()
                if (current.st_dev, current.st_ino) == (created.st_dev, created.st_ino):
                    target.unlink()
                    installer.sync_directory(root)
            raise
    check()
    (root / 'certificat').mkdir(exist_ok=True)
    check()
    if not marker.exists():
        with marker.open('xb') as stream:
            stream.flush()
            os.fsync(stream.fileno())
    installer.sync_directory(root)
    check(require_marker=True)
    # The ISO and marker remain valid if installation fails. Retrying with the
    # identical ISO is safe; collisions in an interrupted Manager are refused.
    def install_guard(path):
        if path != root:
            raise RuntimeError('Unexpected destination')
        check(require_marker=True)
        return identity

    count = installer.install(payload, root, guard=install_guard)
    check(require_marker=True)
    return count


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('iso', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('payload', type=Path)
    args = parser.parse_args()
    print(f'VANWA_MANAGER_INSTALLED_FILES={prepare(args.iso, args.destination, args.payload)}')
    print('VANWA_DATA_PREPARE_OK=1')
