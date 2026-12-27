"""Read-only qualification of physical HDD targets; no destructive entry point."""
import os
import stat
import struct
import fcntl
import re
import subprocess
from contextlib import contextmanager
from execution_guard import authorize_execution
from core import fixtures, live_environment
from hdd_capacity import validate_capacity

BLKGETSIZE64 = 0x80081272
BLKSSZGET = 0x1268

def parse_hpa(output):
    match = re.search(r"max sectors\s*=\s*(\d+)\s*/\s*(\d+)", output)
    if not match:
        raise ValueError("HPA indetermine")
    visible, native = map(int, match.groups())
    if not 0 < visible <= native:
        raise ValueError("Capacite HPA incoherente")
    return visible, native

def parse_dco(output):
    match = re.search(r"Real max sectors:\s*(\d+)", output)
    if not match or int(match.group(1)) <= 0:
        raise ValueError("DCO indetermine")
    return int(match.group(1))

def query(fd, option):
    from diagnostic_journal import trace_command
    return trace_command(subprocess.check_output,
        ["hdparm", option, f"/proc/self/fd/{fd}"], text=True, timeout=20, pass_fds=(fd,),
        env={**os.environ, "LC_ALL": "C"}, stderr=subprocess.STDOUT)

@contextmanager
def inspect_exclusive(disk, *, writable=False):
    if not live_environment() or disk in fixtures():
        raise PermissionError("Session Live physique obligatoire")
    if disk.kind != "HDD" or disk.transport.lower() not in ("ata", "sata"):
        raise PermissionError("HDD ATA uniquement")
    authorize_execution(disk)
    access = os.O_RDWR if writable else os.O_RDONLY
    fd = os.open(disk.path, access | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if not stat.S_ISBLK(info.st_mode):
            raise PermissionError("Support non physique")
        identity = f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
        if identity != disk.major_minor:
            raise PermissionError("Identite modifiee")
        capacity = struct.unpack("=Q", fcntl.ioctl(fd, BLKGETSIZE64, bytes(8)))[0]
        if capacity != disk.size:
            raise PermissionError("Capacite modifiee")
        visible, native = parse_hpa(query(fd, "-N"))
        real = parse_dco(query(fd, "--dco-identify"))
        if not visible <= native <= real:
            raise ValueError("Capacites natives incoherentes")
        authorize_execution(disk)
        evidence = {"capacity": capacity, "visible_sectors": visible,
               "native_sectors": native, "real_sectors": real,
               "hpa_present": visible < native, "dco_present": native < real}
        sector = struct.unpack("=I", fcntl.ioctl(fd, BLKSSZGET, bytes(4)))[0]
        validate_capacity(evidence, sector)
        evidence["logical_sector_size"] = sector
        if writable:
            yield fd, evidence
        else:
            yield evidence
    finally:
        os.close(fd)
