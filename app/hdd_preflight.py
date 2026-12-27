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

def power_command(fd, *options):
    """Fixed ATA power operations on the already opened exclusive target."""
    from diagnostic_journal import trace_command
    return trace_command(subprocess.check_output,
        ["hdparm", *options, f"/proc/self/fd/{fd}"], text=True, timeout=20,
        pass_fds=(fd,), env={**os.environ, "LC_ALL": "C"}, stderr=subprocess.STDOUT)


@contextmanager
def hold_hdd_awake(fd):
    """Disable ATA inactivity standby; if low APM is reported, raise it during I/O.

    No operation on other drives, no password/security changes, no firmware sleep
    disabling on an SSD/NVMe. Standby timer cannot be read back portably; record
    acceptance, not proof. Restore an original APM value when possible.
    """
    from diagnostic_journal import wire, exception_data
    restore_apm = None
    try:
        power_command(fd, "-S", "0")
        wire("hdd.power.standby_timer_disabled", verification="command_accepted_not_readback")
        try:
            apm_output = power_command(fd, "-B")
        except (OSError, subprocess.SubprocessError) as exc:
            wire("hdd.power.apm_unknown", "WARNING", exception=exception_data(exc))
        else:
            match = re.search(r"APM_level\s*=\s*(\d+)", apm_output)
            if match and 1 <= int(match.group(1)) <= 127:
                restore_apm = int(match.group(1))
                power_command(fd, "-B", "254")
                output = power_command(fd, "-B")
                verified = re.search(r"APM_level\s*=\s*(\d+|off)\b", output, re.I)
                value = verified.group(1).lower() if verified else None
                if value != "off" and (value is None or not 128 <= int(value) <= 255):
                    raise OSError("APM antiveille non confirmee")
                wire("hdd.power.apm_no_spindown", prior=restore_apm, current=value)
            elif match and 128 <= int(match.group(1)) <= 255:
                wire("hdd.power.apm_already_no_spindown", current=int(match.group(1)))
            elif "not supported" in apm_output.casefold() or "off" in apm_output.casefold():
                wire("hdd.power.apm_unavailable_or_disabled", evidence=apm_output.strip())
            else:
                wire("hdd.power.apm_unknown", "WARNING", evidence=apm_output.strip())
        yield
    finally:
        if restore_apm is not None:
            try:
                power_command(fd, "-B", str(restore_apm))
                output = power_command(fd, "-B")
                restored = re.search(r"APM_level\s*=\s*(\d+)", output)
                if not restored or int(restored.group(1)) != restore_apm:
                    raise OSError("Restauration APM non confirmee")
                wire("hdd.power.apm_restored", original=restore_apm, verification="readback")
            except (OSError, subprocess.SubprocessError) as exc:
                wire("hdd.power.apm_restore_failed", "WARNING", exception=exception_data(exc))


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
            with hold_hdd_awake(fd):
                yield fd, evidence
        else:
            yield evidence
    finally:
        os.close(fd)
