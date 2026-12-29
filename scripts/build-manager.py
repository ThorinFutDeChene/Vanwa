"""Assemble a portable Manager directory; never install on the target PC."""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULES = (
    'manager', 'report_index', 'report_storage', 'recap_storage',
    'report_detail', 'recap_detail', 'signature_storage', 'certificates',
    'document_storage', 'report_schema', 'recap_schema', 'core', 'identity',
    'boot_protection', 'hdd_measurements', 'history_view', 'report_search',
    'recap_search',
    'native_report', 'physical_result', 'native_methods', 'diagnostic_view', 'computer_identity', 'host_identity', 'export_destination', 'update_service', 'portable_update', 'portable_launcher', 'update_view', 'update_preparation', 'native_update_ticket', 'native_iso_apply', 'native_update_progress', 'native_update_journal', 'native_graphical_update',
)


def download_linux_wheels(destination):
    wheels = destination / 'Runtime/Linux/wheels'
    wheels.mkdir(parents=True, exist_ok=True)
    for version in ('310', '311', '312', '313', '314'):
        subprocess.run([
            sys.executable, '-m', 'pip', 'download',
            '--disable-pip-version-check',
            '--only-binary=:all:',
            '--platform', 'manylinux_2_28_x86_64',
            '--platform', 'manylinux2014_x86_64',
            '--implementation', 'cp',
            '--python-version', version,
            '--abi', 'cp' + version,
            '--dest', str(wheels),
            '-r', str(destination / 'Manager/requirements-manager.txt'),
        ], check=True)


def assemble(destination, windows=False):
    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(f'Refusing to overwrite {destination}')
    if windows and os.name != 'nt':
        raise RuntimeError('Build the Windows runtime on Windows')
    destination.mkdir(parents=True)
    manager = destination / 'Manager'
    manager.mkdir()
    for module in MODULES:
        shutil.copy2(ROOT / 'app' / (module + '.py'), manager)
    shutil.copytree(ROOT / 'app/assets', manager / 'assets')
    # Garder le ZIP lisible par l'activateur DEV5 : launcher dans Manager.
    shutil.copy2(ROOT / 'packaging/Vanwa-Manager.py', manager / 'Vanwa-Manager.py')
    for name in ('Vanwa-Manager-Linux.sh', 'Vanwa-Manager-Windows.cmd'):
        shutil.copy2(ROOT / 'packaging' / name, destination)
    shutil.copy2(ROOT / 'packaging/requirements-manager.txt', manager)
    for name in ('LICENSE', 'NOTICE'):
        shutil.copy2(ROOT / name, destination)
    (destination / 'certificat').mkdir()
    if windows:
        runtime = destination / 'Runtime/Windows'
        runtime.mkdir(parents=True)
        base = Path(sys.base_prefix)
        for name in ('Lib', 'DLLs', 'tcl'):
            shutil.copytree(base / name, runtime / name,
                            ignore=shutil.ignore_patterns('site-packages', '__pycache__', 'test', 'tests'))
        for pattern in ('*.dll', 'python.exe', 'pythonw.exe', 'LICENSE*'):
            for source in base.glob(pattern):
                if source.is_file():
                    shutil.copy2(source, runtime)
        target = runtime / 'Lib/site-packages'
        subprocess.run([sys.executable, '-m', 'pip', 'install', '--only-binary=:all:',
                        '--target', str(target), '-r', str(manager / 'requirements-manager.txt')], check=True)
        # Isolate from host PYTHONPATH, registry and user site packages.
        paths = '.\nLib\nDLLs\nLib/site-packages\n../../Manager\n'
        version = f'{sys.version_info.major}{sys.version_info.minor}'
        (runtime / f'python{version}._pth').write_text(paths, encoding='ascii')
        subprocess.run([str(runtime / 'python.exe'), '-B', str(manager / 'manager.py'), '--self-test'],
                       cwd=destination.parent, check=True)
    if windows:
        download_linux_wheels(destination)
    return destination


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--windows', action='store_true')
    parser.add_argument('--output', type=Path, default=ROOT / 'dist/Vanwa-Portable')
    args = parser.parse_args()
    print(assemble(args.output, args.windows))
