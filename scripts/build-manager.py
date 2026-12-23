"""Build the portable Manager on the target operating system."""
import os
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
name = 'Vanwa-Manager' if os.name == 'nt' else 'Vanwa-Manager-linux'
separator = ';' if os.name == 'nt' else ':'
subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
                '--onefile', '--windowed', '--name', name,
                '--distpath', str(root / 'dist'),
                '--workpath', str(root / 'build' / 'manager'),
                '--specpath', str(root / 'build'),
                '--add-data', str(root / 'app' / 'assets') + separator + 'assets',
                str(root / 'app' / 'manager.py')], check=True)
