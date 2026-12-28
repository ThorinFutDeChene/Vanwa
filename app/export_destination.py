"""Resolve a writable host Downloads folder independently of the USB drive."""
import os
from pathlib import Path
import shlex
import subprocess
import uuid


def _windows_downloads():
    import ctypes
    from ctypes import wintypes
    folder_id = (ctypes.c_ubyte * 16).from_buffer_copy(
        uuid.UUID('374DE290-123F-4565-9164-39C4925E467B').bytes_le)
    result = ctypes.c_void_p()
    get_folder = ctypes.windll.shell32.SHGetKnownFolderPath
    get_folder.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE,
                           ctypes.POINTER(ctypes.c_void_p)]
    get_folder.restype = ctypes.c_long
    free = ctypes.windll.ole32.CoTaskMemFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = None
    try:
        if get_folder(ctypes.byref(folder_id), 0, None, ctypes.byref(result)) == 0 and result.value:
            return Path(ctypes.wstring_at(result.value))
    finally:
        if result.value:
            free(result)


def _linux_downloads(home):
    explicit = os.environ.get('XDG_DOWNLOAD_DIR')
    if explicit and Path(explicit).is_absolute():
        return Path(explicit)
    # xdg-user-dir respects localization and redirected XDG configuration.
    try:
        value = subprocess.check_output(['xdg-user-dir', 'DOWNLOAD'], text=True, timeout=3).strip()
        if value and Path(value).is_absolute():
            return Path(value)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        pass
    # If the utility is missing, parse the data file, never source/eval it.
    config = os.environ.get('XDG_CONFIG_HOME')
    config_home = Path(config) if config and Path(config).is_absolute() else home / '.config'
    try:
        path = config_home / 'user-dirs.dirs'
        if path.stat().st_size > 64*1024:
            return None
        for line in path.read_text(encoding='utf-8').splitlines():
            if not line.startswith('XDG_DOWNLOAD_DIR='):
                continue
            values = shlex.split(line.split('=', 1)[1], comments=True, posix=True)
            if len(values) != 1:
                return None
            value = values[0]
            if value == '$HOME':
                return home
            if value.startswith('$HOME/'):
                return home / value[6:]
            if value == '${HOME}':
                return home
            if value.startswith('${HOME}/'):
                return home / value[8:]
            if Path(value).is_absolute():
                return Path(value)
            return None
    except (OSError, UnicodeError, ValueError):
        return None


def downloads_directory(*, home=None):
    """No folder is created and no environment code executed."""
    home = Path.home() if home is None else Path(home)
    try:
        candidate = _windows_downloads() if os.name == 'nt' else _linux_downloads(home)
    except (OSError, AttributeError, ValueError):
        candidate = None
    for folder in (candidate, home/'Downloads', home/'Téléchargements', home):
        try:
            if folder is not None and folder.is_absolute() and folder.is_dir() and os.access(folder, os.W_OK | os.X_OK):
                return folder
        except OSError:
            pass
    raise OSError('Aucun dossier de téléchargement personnel accessible.')
