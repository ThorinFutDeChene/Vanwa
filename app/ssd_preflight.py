"""Exclusive SSD preflight, without physical erasure."""

import os
import re
import stat
import struct
import fcntl

from contextlib import contextmanager
from dataclasses import dataclass

from core import fixtures, live_environment
from execution_guard import authorize_probe
from ssd_capabilities import probe_capabilities
from nvme_evidence import collect_evidence
from ssd_preflight_error import classify
from ata_sanitize_evidence import announced as sanitize_announced, collect as collect_ata_sanitize

BLKGETSIZE64 = 0x80081272
BLKSSZGET = 0x1268


@dataclass(frozen=True)
class SSDPreflight:
    path: str
    major_minor: str
    serial: str
    capacity: int
    logical_sector_size: int
    technology: str
    capabilities: object
    scope: object = None


def validate_target(disk):
    if disk in fixtures():
        raise PermissionError("Simulation device refused")

    if disk.kind == "SSD":
        if disk.transport not in ("ata", "sata"):
            raise PermissionError("Invalid ATA transport")

        pattern = r"/dev/sd[a-z]+"

    elif disk.kind == "NVMe":
        if disk.transport != "nvme":
            raise PermissionError("Invalid NVMe transport")

        pattern = r"/dev/nvme[0-9]+n[0-9]+"

    else:
        raise PermissionError("Unsupported technology")

    if not re.fullmatch(pattern, disk.path):
        raise PermissionError("Invalid physical device path")

    if not re.fullmatch(r"[0-9]+:[0-9]+", disk.major_minor):
        raise PermissionError("Invalid block device identity")

    if (
        not disk.serial.strip()
        or disk.serial == "Non disponible"
        or disk.size <= 0
    ):
        raise PermissionError("Incomplete device identity")


def inspect_descriptor(fd, disk):
    info = os.fstat(fd)

    if not stat.S_ISBLK(info.st_mode):
        raise PermissionError("Physical block device required")

    identity = (
        f"{os.major(info.st_rdev)}:"
        f"{os.minor(info.st_rdev)}"
    )

    if identity != disk.major_minor:
        raise PermissionError("Device identity changed")

    capacity = struct.unpack(
        "=Q",
        fcntl.ioctl(fd, BLKGETSIZE64, bytes(8)),
    )[0]

    sector = struct.unpack(
        "=I",
        fcntl.ioctl(fd, BLKSSZGET, bytes(4)),
    )[0]

    if capacity != disk.size or capacity <= 0:
        raise PermissionError("Device capacity changed")

    if (
        sector < 512
        or sector > 65536
        or sector & (sector - 1)
        or capacity % sector
    ):
        raise PermissionError("Invalid logical sector geometry")

    return identity, capacity, sector


def verify_path(fd, disk):
    descriptor = os.fstat(fd)
    current = os.stat(disk.path, follow_symlinks=False)

    if not stat.S_ISBLK(current.st_mode):
        raise PermissionError("Block device replaced")

    if (
        current.st_rdev != descriptor.st_rdev
        or current.st_ino != descriptor.st_ino
        or current.st_dev != descriptor.st_dev
    ):
        raise PermissionError("Device path changed")


@contextmanager
def inspect_exclusive(disk, *, expose_fd=False):
    """Hold an exclusive read-only namespace/device descriptor.

    This is preflight evidence, not authorization to erase.
    """

    if os.geteuid() != 0:
        raise PermissionError("Root privileges required")

    if not live_environment():
        raise PermissionError("Vanwa Live required")

    validate_target(disk)
    authorize_probe(disk)

    fd = os.open(
        disk.path,
        os.O_RDONLY
        | os.O_EXCL
        | os.O_NOFOLLOW
        | os.O_CLOEXEC,
    )

    try:
        geometry = inspect_descriptor(fd, disk)
        verify_path(fd, disk)

        if disk.kind == "NVMe":
            evidence = collect_evidence(disk, geometry)
            capabilities = evidence.capabilities
            scope = evidence.scope

        else:
            capabilities = probe_capabilities(disk)
            scope = None
            # Observe the independent Sanitize state even when Security alone
            # is frozen. This does not bypass the existing Security gate.
            if (sanitize_announced(capabilities) and capabilities.security_known
                    and not capabilities.locked and not capabilities.security_enabled
                    and capabilities.security_count_expired is not True):
                scope = collect_ata_sanitize(fd,disk,geometry,capabilities)

        if capabilities.blockers:
            raise classify(capabilities, disk.kind)

        authorize_probe(disk)
        verify_path(fd, disk)

        if inspect_descriptor(fd, disk) != geometry:
            raise PermissionError("Device geometry changed")

        identity, capacity, sector = geometry

        evidence = SSDPreflight(
            path=disk.path,
            major_minor=identity,
            serial=disk.serial,
            capacity=capacity,
            logical_sector_size=sector,
            technology=disk.kind,
            capabilities=capabilities,
            scope=scope,
        )

        if expose_fd:
            yield fd, evidence
        else:
            yield evidence

    finally:
        os.close(fd)
