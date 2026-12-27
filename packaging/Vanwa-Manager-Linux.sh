#!/bin/sh
# No sudo, no global pip installation, no writes to the USB runtime.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PYTHON=${VANWA_PYTHON:-python3}
export PYTHONDONTWRITEBYTECODE=1
if [ "${VANWA_LAUNCH_DISPATCHED:-0}" != 1 ]; then
    exec "$PYTHON" -B "$ROOT/Manager/portable_launcher.py" "$@"
fi
if ! "$PYTHON" -c 'import tkinter' >/dev/null 2>&1; then
    echo 'Python 3 et Tkinter sont requis (Ubuntu : python3-tk).' >&2
    exit 1
fi
if "$PYTHON" -c 'import PIL.ImageTk, reportlab' >/dev/null 2>&1; then
    exec "$PYTHON" -B "$ROOT/Manager/manager.py" "$@"
fi
WORK=$(mktemp -d "${TMPDIR:-/tmp}/vanwa-manager.XXXXXXXX")
trap 'rm -rf -- "$WORK"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
"$PYTHON" -m venv "$WORK/venv"
if [ -d "$ROOT/Runtime/Linux/wheels" ]; then
    "$WORK/venv/bin/python" -m pip --disable-pip-version-check install --no-index --find-links "$ROOT/Runtime/Linux/wheels" -r "$ROOT/Manager/requirements-manager.txt"
elif [ "${VANWA_ALLOW_NETWORK:-0}" = 1 ]; then
    "$WORK/venv/bin/python" -m pip --disable-pip-version-check install -r "$ROOT/Manager/requirements-manager.txt"
else
    echo 'Dependances absentes. Fournir Runtime/Linux/wheels ou autoriser explicitement VANWA_ALLOW_NETWORK=1.' >&2
    exit 1
fi
"$WORK/venv/bin/python" -B "$ROOT/Manager/manager.py" "$@"
