"""Qualify a relocated Manager payload, using only synthetic reports."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def qualify(payload, work, gui=False):
    payload = Path(payload).resolve(strict=True)
    work = Path(work).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='Vanwa recette ', dir=work) as folder:
        folder = Path(folder)
        moved = folder / 'Vanwa portable avec espaces'
        shutil.copytree(payload, moved, ignore=shutil.ignore_patterns('certificat', 'configuration'))
        (moved / 'certificat').mkdir()
        env = os.environ.copy()
        env.update(PYTHONHOME=str(folder / 'absent'), PYTHONPATH=str(folder / 'absent'),
                   PYTHONNOUSERSITE='1', PIP_NO_INDEX='1')
        if os.name == 'nt':
            env['PATH'] = str(Path(env['SYSTEMROOT']) / 'System32')
            launcher = [env['ComSpec'], '/d', '/c', str(moved / 'Vanwa-Manager-Windows.cmd')]
        else:
            env.pop('PYTHONHOME')
            env.pop('PYTHONPATH')
            launcher = ['sh', str(moved / 'Vanwa-Manager-Linux.sh')]
        args = ['--qualification-gui' if gui else '--qualification']
        subprocess.run(launcher + args, cwd=folder, env=env, check=True, timeout=120)
    print('VANWA_PORTABLE_RELOCATION_OK=1')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('payload', type=Path)
    parser.add_argument('--work', type=Path, default=Path(tempfile.gettempdir()))
    parser.add_argument('--gui', action='store_true')
    args = parser.parse_args()
    qualify(args.payload, args.work, args.gui)
