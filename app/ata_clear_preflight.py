"""Read-only evidence for the explicit SATA logical CLEAR fallback.

No capacity change, security command, native erase, unlock or power action.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import struct
import time

from ata import parse_identify
from ata_physical import ATAPlan
from core import fixtures, live_environment, run, inspect_tree, flatten
from diagnostic_journal import wire, exception_data, TRACE_DEPTH
from execution_guard import authorize_probe
from hdd_capacity import validate_capacity
from native_methods import ATA_CLEAR_METHOD
from ssd_preflight import validate_target, inspect_descriptor, verify_path

BLKROGET = 0x125e
SYS_BLOCK = Path("/sys/dev/block")
READ_OPTIONS = frozenset({"-I", "--Istdout", "-N", "--dco-identify"})


@dataclass(frozen=True)
class ATAClearPlan(ATAPlan):
    logical_sector_size: int
    identity_evidence: str


@dataclass(frozen=True)
class IdentifyEvidence:
    serial: str
    model: str
    firmware: str
    capacity: int
    sector: int
    hpa: bool
    dco: bool
    amac: bool
    security_word: int
    wwn: tuple


def read_words(output, target):
    """Parse hdparm --Istdout only (32 lines of eight 16-bit words)."""
    if not isinstance(output, str) or len(output) > 4096:
        raise PermissionError("ATA IDENTIFY data unknown")
    lines = [line for line in output.splitlines() if line.strip()]
    if lines and lines[0].strip() == target + ":":
        lines.pop(0)
    if len(lines) != 32 or any(not re.fullmatch(r"\s*(?:[0-9a-fA-F]{4}\s+){7}[0-9a-fA-F]{4}\s*", l) for l in lines):
        raise PermissionError("ATA IDENTIFY data incomplete")
    words = tuple(int(w, 16) for line in lines for w in line.split())
    if words[255] & 0xff == 0xa5:
        if sum((w & 0xff) + (w >> 8) for w in words) % 256:
            raise PermissionError("ATA IDENTIFY checksum invalid")
    return words


def ascii_field(words, start, end):
    try:
        value = bytes(b for w in words[start:end] for b in (w >> 8, w & 0xff)).decode("ascii").strip(" \x00")
    except UnicodeDecodeError:
        raise PermissionError("ATA identification field invalid") from None
    if not value or any(not 32 <= ord(ch) <= 126 for ch in value):
        raise PermissionError("ATA identification field unknown")
    return " ".join(value.split())


def validate_words(words, caps, disk, capacity, sector):
    """Require a complete current IDENTIFY, with independent kernel and
    textual security corroboration. Absence of capability is based on valid
    feature bits, never the failure of a command.
    """
    if len(words) != 256 or any(type(w) is not int or not 0 <= w <= 0xffff for w in words):
        raise PermissionError("ATA IDENTIFY invalid")
    if (words[0] in (0, 0xffff) or words[0] & 0x8004
            or words[2] in (0x37c8, 0x8c73)
            or words[80] in (0, 0xffff) or not words[80] & 0x7f00
            or words[83] & 0xc000 != 0x4000 or words[87] & 0xc000 != 0x4000
            or words[49] & 0x0200 == 0 or words[217] != 1):
        raise PermissionError("Modern ATA SSD IDENTIFY not established")
    # Word 59 high capability bits: do not infer absence from the textual
    # abbreviation alone. Unsupported/contradictory/advertised Sanitize all
    # remain ineligible for this first CLEAR lot.
    if words[59] & 0xfe00 or any((caps.sanitize_supported, caps.block_erase,
                                  caps.crypto_scramble, caps.overwrite)):
        raise PermissionError("ATA Sanitize presence or state uncertain")
    security = words[128]
    if (security == 0xffff or bool(words[82] & 2) != bool(security & 1)
            or tuple(bool(security & (1 << bit)) for bit in range(6))
            != (caps.security_supported, caps.security_enabled, caps.locked,
                caps.frozen, caps.security_count_expired, caps.enhanced_erase)):
        raise PermissionError("ATA Security evidence contradictory")
    require_clear_security(caps)
    ident_serial = ascii_field(words, 10, 20)
    ident_model = ascii_field(words, 27, 47)
    firmware = ascii_field(words, 23, 27)
    if ident_serial != " ".join(disk.serial.split()) or ident_model != " ".join(disk.model.split()):
        raise PermissionError("ATA identity changed")
    if words[83] & (1 << 10):
        count = sum(words[100 + i] << (16 * i) for i in range(4))
        if not 0 < count <= 2**48:
            raise PermissionError("ATA 48-bit capacity invalid")
    else:
        count = words[60] | words[61] << 16
        if not 0 < count <= 2**28:
            raise PermissionError("ATA 28-bit capacity invalid")
    if words[106] & 0xc000 != 0x4000:
        raise PermissionError("ATA logical sector size unknown")
    logical = 2 * (words[117] | words[118] << 16) if words[106] & 0x1000 else 512
    if logical not in (512, 4096) or logical != sector or count * logical != capacity:
        raise PermissionError("ATA and kernel capacity/sector mismatch")
    extended_valid = bool(words[86] & 0x8000) and words[119] & 0xc000 == 0x4000
    # ACS-3 onward: AMAC may replace HPA. Do not ignore ambiguous support.
    if words[80] & 0x7c00 and not extended_valid:
        raise PermissionError("ATA accessible maximum capability unknown")
    amac = extended_valid and bool(words[119] & 0x100)
    wwn = tuple(words[108:112]) if words[87] & 0x100 else ()
    if wwn and (not any(wwn) or all(w == 0xffff for w in wwn)):
        raise PermissionError("ATA WWID unknown")
    return IdentifyEvidence(ident_serial, ident_model, firmware, capacity, sector,
                            bool(words[82] & 0x400), bool(words[83] & 0x800),
                            amac, security & 0x3f, wwn)


def require_clear_security(caps):
    if (not caps.security_known or caps.locked or caps.security_enabled
            or caps.security_count_expired is not False):
        raise PermissionError("ATA Security state not admissible for CLEAR")
    if caps.sanitize_supported or caps.block_erase or caps.crypto_scramble or caps.overwrite:
        raise PermissionError("ATA Sanitize presence or state uncertain")
    if not caps.frozen and caps.methods:
        raise PermissionError("Native ATA method still admissible")


def read_query(fd, disk, option):
    if option not in READ_OPTIONS:
        raise PermissionError("Only read-only ATA evidence commands")
    verify_path(fd, disk)
    inspect_descriptor(fd, disk)
    command = ["/usr/sbin/hdparm", option, f"/proc/self/fd/{fd}"]
    started = time.monotonic_ns()
    wire("ata.clear.query.start", command=option, timeout=30)
    depth = TRACE_DEPTH.set(TRACE_DEPTH.get()+1)
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=30,
                                check=False, pass_fds=(fd,),
                                env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"})
    except (OSError, subprocess.SubprocessError) as exc:
        wire("ata.clear.query.error", "ERROR", command=option,
             exception=exception_data(exc, include_message=False))
        raise PermissionError("ATA evidence command failed") from None
    finally:
        TRACE_DEPTH.reset(depth)
    wire("ata.clear.query.end", command=option, returncode=result.returncode,
         elapsed_ns=time.monotonic_ns()-started, stdout_length=len(result.stdout),
         stderr_length=len(result.stderr))
    # Do not log raw vendor-specific IDENTIFY fields.
    verify_path(fd, disk)
    inspect_descriptor(fd, disk)
    if result.returncode or result.stderr.strip():
        raise PermissionError("ATA evidence unavailable")
    return result.stdout


def inspect_capacity(fd, disk, geometry):
    _, capacity, sector = geometry
    caps = parse_identify(read_query(fd, disk, "-I"))
    require_clear_security(caps)
    words = read_words(read_query(fd, disk, "--Istdout"), f"/proc/self/fd/{fd}")
    ident = validate_words(words, caps, disk, capacity, sector)
    visible = native = capacity // sector
    if ident.hpa or ident.amac:
        output = read_query(fd, disk, "-N")
        matches = re.findall(r"(?m)^\s*max sectors\s*=\s*(\d+)\s*/\s*(\d+)(?:\s*,.*)?\s*$", output)
        if len(matches) != 1:
            raise PermissionError("ATA HPA/AMAC capacity unknown")
        visible, native = map(int, matches[0])
    real = native
    if ident.dco:
        output = read_query(fd, disk, "--dco-identify")
        matches = re.findall(r"(?m)^\s*Real max sectors:\s*(\d+)\s*$", output)
        if len(matches) != 1 or re.search(r"checksum.*(?:fail|bad|invalid)|(?:fail|bad|invalid).*checksum", output, re.I):
            raise PermissionError("ATA DCO capacity unknown")
        real = int(matches[0])
    evidence = {"capacity":capacity, "logical_sector_size":sector,
                "visible_sectors":visible, "native_sectors":native, "real_sectors":real,
                "hpa_present":visible != native, "dco_present":native != real,
                "hpa_advertised":ident.hpa,"amac_advertised":ident.amac,
                "dco_advertised":ident.dco,
                "hpa_basis":"native_max_read" if ident.hpa or ident.amac else "valid_identify_not_advertised",
                "dco_basis":"dco_identify_read" if ident.dco else "valid_identify_not_advertised",
                "sanitize_basis":"valid_identify_feature_bits_absent",
                "security_frozen":caps.frozen,
                "native_methods":caps.methods, "native_blockers":caps.blockers}
    validate_capacity(evidence, sector)
    wire("ata.clear.preflight.capacity", evidence=evidence)
    return ident,evidence


def current_topology(disk):
    # Re-read complete inventory including protected boot/data disks, so the
    # serial/WWID duplicate check is not limited to visible UI choices.
    raw = json.loads(run("/usr/bin/lsblk", "--json", "--bytes", "--tree", "-o",
        "PATH,KNAME,TYPE,SIZE,VENDOR,MODEL,SERIAL,TRAN,ROTA,RO,RM,MOUNTPOINTS,MAJ:MIN,FSTYPE,LABEL,PARTLABEL"))
    inventory = inspect_tree(raw, live=True)
    matches = [d for d in inventory if d.major_minor == disk.major_minor]
    if len(matches) != 1:
        raise PermissionError("Missing or ambiguous ATA target")
    fresh = matches[0]
    allowed = {"Commande native non qualifiee", "Commande native non qualifiée"}
    if ({s.strip() for s in fresh.blocked.split(";") if s.strip()} - allowed
            or fresh.kind != "SSD" or fresh.transport not in ("ata","sata")
            or any(getattr(fresh,k) != getattr(disk,k) for k in
                ("path","major_minor","brand","model","serial","size","kind","transport"))):
        raise PermissionError("ATA target protected or changed")
    nodes = [d for d in raw["blockdevices"] if d.get("type") == "disk"]
    same_serial = [n for n in nodes if str(n.get("serial") or "").strip() == disk.serial]
    if len(same_serial) != 1 or same_serial[0].get("maj:min") != disk.major_minor:
        raise PermissionError("Duplicate or unknown ATA serial")
    node = SYS_BLOCK.joinpath(disk.major_minor).resolve(strict=True)
    if (node / "partition").exists() or not (node / "dev").read_text().strip() == disk.major_minor:
        raise PermissionError("Whole disk topology unknown")
    if any(part.startswith("usb") and part[3:].isdigit() for part in node.parts):
        raise PermissionError("USB target refused")
    if (node / "ro").read_text().strip() != "0":
        raise PermissionError("Device read-only")
    for item in flatten(same_serial[0]):
        major = item.get("maj:min", "")
        if not isinstance(major,str) or not re.fullmatch(r"[0-9]+:[0-9]+",major):
            raise PermissionError("Partition topology unknown")
        child = SYS_BLOCK.joinpath(major).resolve(strict=True)
        if child != node and node not in child.parents:
            raise PermissionError("Unexpected device dependency")
        if (child / "dev").read_text().strip() != major:
            raise PermissionError("Device dependency identity changed")
        holders = child / "holders"
        if not holders.is_dir() or any(holders.iterdir()):
            raise PermissionError("Device holders present or unknown")
        if any(m for m in item.get("mountpoints") or ()):
            raise PermissionError("Mounted or active target")
    def wwid(path):
        values = []
        for candidate in (path / "wwid", path / "device/wwid"):
            try:
                value = candidate.read_text(encoding="utf-8").strip()
            except FileNotFoundError:
                value = ""
            values.append(value)
        return tuple(values)
    ids = wwid(node)
    if any(ids):
        target_ids = {v.casefold() for v in ids if v}
        for other in nodes:
            if other.get("maj:min") == disk.major_minor:
                continue
            major = other.get("maj:min", "")
            if not isinstance(major,str) or not re.fullmatch(r"[0-9]+:[0-9]+",major):
                raise PermissionError("Other device identity unknown")
            other_ids = {v.casefold() for v in wwid(SYS_BLOCK.joinpath(major).resolve(strict=True)) if v}
            if target_ids & other_ids:
                raise PermissionError("Duplicate ATA WWID")
    return str(node), ids


def check_target(fd, disk, geometry, identity):
    # authorize_probe permits the static "native non qualifiée" inventory
    # marker only; exclusive writable open and all independent CLEAR
    # preconditions are separately mandatory before any data write.
    authorize_probe(disk)
    if current_topology(disk) != identity:
        raise PermissionError("ATA target topology changed")
    verify_path(fd,disk)
    if inspect_descriptor(fd,disk) != geometry:
        raise PermissionError("ATA target geometry changed")
    if struct.unpack("=I", fcntl.ioctl(fd,BLKROGET,bytes(4)))[0] != 0:
        raise PermissionError("ATA target read-only")


def collect_plan(fd,disk,geometry,identity):
    check_target(fd,disk,geometry,identity)
    ident,evidence = inspect_capacity(fd,disk,geometry)
    check_target(fd,disk,geometry,identity)
    digest = hashlib.sha256(json.dumps(
        {"identity":identity, "geometry":geometry, "serial":ident.serial,
         "model":ident.model,"firmware":ident.firmware,"brand":disk.brand,
         "security":ident.security_word,"wwn":ident.wwn,
         "evidence":evidence}, sort_keys=True,separators=(",",":")).encode("utf-8")).hexdigest()
    plan = ATAClearPlan(disk.path,disk.major_minor,disk.serial,disk.size,
                        ATA_CLEAR_METHOD,geometry[2],digest)
    wire("ata.clear.preflight.admissible", plan_evidence_sha256=digest, method=plan.method,
         logical_sector_size=plan.logical_sector_size, capacity=plan.capacity,
         scope="entire_addressable_logical_device", level="CLEAR")
    return plan,evidence


@contextmanager
def inspect_clear(disk, *, writable=False):
    if os.geteuid() != 0 or not live_environment() or disk in fixtures() or disk.kind != "SSD":
        raise PermissionError("Privileged physical ATA Live required")
    validate_target(disk)
    authorize_probe(disk)
    identity = current_topology(disk)
    fd = os.open(disk.path, (os.O_RDWR if writable else os.O_RDONLY)
                 | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        geometry = inspect_descriptor(fd,disk)
        plan,evidence = collect_plan(fd,disk,geometry,identity)
        yield fd,plan,evidence,geometry,identity
    finally:
        os.close(fd)


def prepare_clear(disk):
    """Read-only plan, no writable descriptor, no command changes."""
    with inspect_clear(disk) as (_,plan,_,_,_):
        return plan
