"""Read only fixed DMI identity fields from a trusted Live boot snapshot.

No privilege elevation by the GUI; the root-owned Live service publishes
only the two ordinarily restricted SMBIOS values once per boot.
"""
import json
import os
import stat
import tempfile
from pathlib import Path

FIELDS = ('product_serial', 'product_uuid')
DMI = Path('/sys/class/dmi/id')
LIVE_FILE = Path('/run/vanwa-host-identity.json')
MAX_BYTES = 8192


def live_boot():
    try:
        return 'boot=live' in Path('/proc/cmdline').read_text().split()
    except OSError:
        return False


def safe_value(value):
    return (isinstance(value, str) and 0 < len(value) <= 256
            and all(c.isprintable() for c in value) and bool(value.strip()))


def collect(base=DMI):
    result = {}
    unavailable = {}
    for field in FIELDS:
        try:
            with (base / field).open('r', encoding='utf-8', errors='strict') as stream:
                value = stream.read(1024).strip()
            if safe_value(value):
                result[field] = value
            else:
                unavailable[field] = 'INVALID_OR_EMPTY'
        except FileNotFoundError:
            unavailable[field] = 'NOT_EXPOSED'
        except (OSError, UnicodeError) as exc:
            unavailable[field] = type(exc).__name__
    return {'schema': 1, 'values': result, 'unavailable': unavailable}


def parse_snapshot(raw):
    record = json.loads(raw)
    if not isinstance(record, dict) or set(record) != {'schema', 'values', 'unavailable'} or type(record['schema']) is not int or record['schema'] != 1:
        raise ValueError('Snapshot SMBIOS invalide')
    values, unavailable = record['values'], record['unavailable']
    if (not isinstance(values, dict) or not isinstance(unavailable, dict)
            or set(values) & set(unavailable) or set(values) | set(unavailable) != set(FIELDS)
            or any(not safe_value(v) for v in values.values())
            or any(not safe_value(v) for v in unavailable.values())):
        raise ValueError('Champs SMBIOS invalides')
    return record


def read_live_snapshot(path=LIVE_FILE, *, is_live=live_boot):
    """Return no values on other systems or malformed/untrusted snapshots."""
    if os.name != 'posix' or not is_live() or not hasattr(os, 'O_NOFOLLOW'):
        return {}
    try:
        # Reject symlinks, non-regular objects and any group/other writable file.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                    or info.st_mode & 0o022 or not 0 < info.st_size <= MAX_BYTES):
                return {}
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                raw = stream.read(MAX_BYTES + 1)
        finally:
            os.close(fd)
        if len(raw) > MAX_BYTES:
            return {}
        return parse_snapshot(raw)
    except (OSError, ValueError, UnicodeError, TypeError):
        return {}


def capture_live():
    if os.name != 'posix' or os.geteuid() != 0 or not live_boot():
        raise PermissionError('Capture SMBIOS réservée au service Live')
    # Fixed output directory /run (root-owned); no arguments allow arbitrary
    # privileged reads or writes. Atomic replacement, owner root, Live gid.
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8',
                                         dir=LIVE_FILE.parent, prefix='.vanwa-host-', delete=False) as out:
            temp = Path(out.name)
            json.dump(collect(), out, ensure_ascii=False)
            out.write('\n')
            out.flush()
            os.fchown(out.fileno(), 0, 1000)
            os.fchmod(out.fileno(), 0o640)
            os.fsync(out.fileno())
        os.replace(temp, LIVE_FILE)
        temp = None
        fd = os.open(LIVE_FILE.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


if __name__ == '__main__':
    import sys
    if sys.argv[1:] != ['--capture-live']:
        raise SystemExit('Action non reconnue')
    capture_live()
