"""Read-only qualification of physical HDD targets; no destructive entry point."""
import os
import re
import subprocess
from contextlib import contextmanager
from execution_guard import authorize_execution
from core import fixtures, live_environment
from hdd_capacity import validate_capacity
from ssd_preflight import inspect_descriptor, verify_path

def parse_hpa(output):
    matches = re.findall(r"(?m)^\s*max sectors\s*=\s*(\d+)\s*/\s*(\d+)(?:\s*,[^\r\n]*)?\s*$", output)
    if len(matches) != 1:
        raise ValueError("HPA indetermine")
    visible, native = map(int, matches[0])
    if not 0 < visible <= native:
        raise ValueError("Capacite HPA incoherente")
    return visible, native


def parse_dco(output):
    matches = re.findall(r"(?m)^\s*Real max sectors:\s*(\d+)\s*$", output)
    if (len(matches) != 1 or int(matches[0]) <= 0 or
            re.search(r"checksum.*(?:fail|bad|invalid)|(?:fail|bad|invalid).*checksum", output, re.I)):
        raise ValueError("DCO indetermine")
    return int(matches[0])


def query(fd, option):
    if option not in ("-N", "--dco-identify"):
        raise PermissionError("Interrogation ATA en lecture seule requise")
    from diagnostic_journal import trace_command
    return trace_command(subprocess.check_output,
        ["hdparm", option, f"/proc/self/fd/{fd}"], text=True, timeout=20, pass_fds=(fd,),
        env={**os.environ, "LC_ALL": "C"}, stderr=subprocess.STDOUT)


def validate_hdd(disk):
    if os.geteuid() != 0 or not live_environment() or disk in fixtures():
        raise PermissionError("Session Live physique root obligatoire")
    if (disk.kind != "HDD" or disk.transport.lower() not in ("ata", "sata")
            or not re.fullmatch(r"/dev/sd[a-z]+", disk.path)
            or not re.fullmatch(r"[0-9]+:[0-9]+", disk.major_minor)
            or not disk.serial.strip() or disk.serial == "Non disponible" or disk.size <= 0):
        raise PermissionError("Identite HDD ATA exacte obligatoire")


def verify_hdd_target(fd, disk, expected=None):
    """Reconfirm the open physical descriptor and current independent inventory."""
    validate_hdd(disk)
    verify_path(fd, disk)
    geometry = inspect_descriptor(fd, disk)
    authorize_execution(disk)
    verify_path(fd, disk)
    if inspect_descriptor(fd, disk) != geometry:
        raise PermissionError("Geometrie HDD modifiee")
    if expected is not None and (geometry[1], geometry[2]) != (expected["capacity"], expected["logical_sector_size"]):
        raise PermissionError("Capacite ou taille de secteur HDD modifiee")
    return geometry


def read_capacity(fd, disk):
    """Establish exact HPA/DCO capacity using positive read-only evidence."""
    geometry = verify_hdd_target(fd, disk)
    _, capacity, sector = geometry
    visible, native = parse_hpa(query(fd, "-N"))
    if verify_hdd_target(fd, disk) != geometry:
        raise PermissionError("Geometrie HDD modifiee pendant HPA")
    real = parse_dco(query(fd, "--dco-identify"))
    if verify_hdd_target(fd, disk) != geometry:
        raise PermissionError("Geometrie HDD modifiee pendant DCO")
    if not visible <= native <= real:
        raise ValueError("Capacites natives incoherentes")
    evidence = {"capacity": capacity, "visible_sectors": visible,
                "native_sectors": native, "real_sectors": real,
                "hpa_present": visible < native, "dco_present": native < real,
                "logical_sector_size": sector}
    validate_capacity(evidence, sector)
    return evidence


def verify_hdd_capacity(fd, disk, expected):
    """Final positive capacity recheck must match the initial proof exactly."""
    if read_capacity(fd, disk) != expected:
        raise PermissionError("Preuves de capacite HDD modifiees")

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
    validate_hdd(disk)
    authorize_execution(disk)
    access = os.O_RDWR if writable else os.O_RDONLY
    fd = os.open(disk.path, access | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        evidence = read_capacity(fd, disk)
        if writable:
            with hold_hdd_awake(fd):
                verify_hdd_target(fd, disk, evidence)
                yield fd, evidence
        else:
            yield evidence
    finally:
        os.close(fd)
