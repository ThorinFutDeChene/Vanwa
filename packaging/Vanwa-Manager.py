#!/usr/bin/env python3
"""Point d'entrée portable : ouvrir ce fichier avec Python 3."""
import os
from pathlib import Path
import subprocess
import sys


def main(args):
    # Ce fichier est destiné à la racine de VANWA_DATA. Ne jamais travailler
    # depuis le répertoire courant (lecteur réseau, Bureau, etc.).
    root = Path(__file__).resolve().parent
    if root.name == 'Manager':  # archive non encore préparée
        root = root.parent
    dispatcher = root / 'Manager' / 'portable_launcher.py'
    if dispatcher.is_symlink() or dispatcher.parent.is_symlink() or not dispatcher.is_file():
        raise FileNotFoundError('Manager de base absent : utiliser la clé Vanwa préparée.')
    env = os.environ.copy()
    for key in ('PYTHONHOME', 'PYTHONPATH', 'VANWA_DATA_ROOT', 'VANWA_LAUNCH_DISPATCHED',
                'VANWA_ALLOW_NETWORK'):
        env.pop(key, None)
    env.update(PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', PIP_NO_INDEX='1')
    if os.name == 'nt':
        # Même si Windows ouvre ce .py via Python installé, utiliser notre
        # runtime isolé : aucune installation globale n'est nécessaire.
        runtime = root / 'Runtime' / 'Windows' / 'python.exe'
        if not runtime.is_file() or runtime.is_symlink():
            raise FileNotFoundError('Runtime Windows Vanwa absent.')
        interpreter = runtime
    else:
        interpreter = Path(sys.executable)
        env['VANWA_PYTHON'] = str(interpreter)
    return subprocess.run([str(interpreter), '-B', str(dispatcher), *args],
                          env=env, cwd=root, check=False).returncode


if __name__ == '__main__':
    try:
        rc = main(sys.argv[1:])
    except (OSError, ValueError) as exc:
        rc = 1
        if sys.stderr is not None:
            print(f'Vanwa Manager : {exc}', file=sys.stderr)
        if os.name == 'nt':
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(exc), 'Vanwa Manager', 0x10)
    sys.exit(rc)
