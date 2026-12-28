"""Qualify a relocated Manager payload, using only synthetic reports."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def qualify(payload, work, gui=False, expected_version=None):
    payload = Path(payload).resolve(strict=True)
    work = Path(work).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='Vanwa recette ', dir=work) as folder:
        folder = Path(folder)
        moved = folder / 'Vanwa portable avec espaces'
        shutil.copytree(payload, moved, ignore=shutil.ignore_patterns('certificat', 'configuration'))
        (moved / 'certificat').mkdir()
        shutil.copy2(moved / 'Manager/Vanwa-Manager.py', moved / 'Vanwa-Manager.py')
        # Prove interpretation works even without executable permission (FAT/noexec analogue).
        if os.name != 'nt':
            (moved/'Vanwa-Manager.py').chmod(0o600)
        env = os.environ.copy()
        env.update(PYTHONHOME=str(folder / 'absent'), PYTHONPATH=str(folder / 'absent'),
                   PYTHONNOUSERSITE='1', PIP_NO_INDEX='1')
        if os.name == 'nt':
            env['PATH'] = str(Path(env['SYSTEMROOT']) / 'System32')
            launcher = [env['COMSPEC'], '/d', '/c', str(moved / 'Vanwa-Manager-Windows.cmd')]
            python_launcher = [str(moved/'Runtime/Windows/python.exe'),'-B',str(moved/'Vanwa-Manager.py')]
        else:
            env.pop('PYTHONHOME')
            env.pop('PYTHONPATH')
            # La recette ne dépend pas des droits du HOME du runner (sandbox CI).
            # Simuler un poste hôte distinct de la clé avec un XDG Downloads redirigé.
            home = folder/'Home hôte'; downloads = home/'Fichiers reçus'
            downloads.mkdir(parents=True)
            config=home/'.config'; config.mkdir()
            (config/'user-dirs.dirs').write_text('XDG_DOWNLOAD_DIR="$HOME/Fichiers reçus"\n',encoding='utf-8')
            env.pop('XDG_DOWNLOAD_DIR',None)
            env.update(HOME=str(home),XDG_CONFIG_HOME=str(config))
            launcher = ['sh', str(moved / 'Vanwa-Manager-Linux.sh')]
            python_launcher = [sys.executable,'-B',str(moved/'Vanwa-Manager.py')]
        if expected_version is not None:
            for cmd in (launcher, python_launcher):
                result=subprocess.run(cmd + ['--version'],cwd=folder,env=env,check=True,
                                      text=True,stdout=subprocess.PIPE,timeout=120)
                if expected_version not in result.stdout.splitlines():
                    raise RuntimeError('Version du Manager portable différente')
        args = ['--qualification-gui' if gui else '--qualification']
        subprocess.run(launcher + args, cwd=folder, env=env, check=True, timeout=120)
        subprocess.run(python_launcher + args, cwd=folder, env=env, check=True, timeout=120)
    print('VANWA_PORTABLE_RELOCATION_OK=1')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('payload', type=Path)
    parser.add_argument('--work', type=Path, default=Path(tempfile.gettempdir()))
    parser.add_argument('--gui', action='store_true')
    parser.add_argument('--expected-version')
    args = parser.parse_args()
    qualify(args.payload, args.work, args.gui, args.expected_version)
