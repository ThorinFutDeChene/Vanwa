"""Candidate read-only TCG acquisition on a guarded native ATA SSD.

No product call site until native transport qualification. No ability to send
security commands, modify kernel policy, open a session, or admit an erase.
"""
import os
from dataclasses import dataclass

from tcg_discovery import Discovery, DiscoveryError, decode

from scsi_receive import receive, ReceiveError, _SG, SG_IO, REQUESTS
_CDB, TRANSFER = REQUESTS['tcg-discovery']


@dataclass(frozen=True)
class ATAObservation:
    major_minor: str
    serial: str
    model: str
    capacity: int
    logical_sector_size: int
    discovery: Discovery
    authorization: str = 'none'
    classification: str = 'current-read-only-device-claim'


def _receive(fd):
    try:
        return decode(receive(fd, 'tcg-discovery'))
    except ReceiveError as exc:
        raise DiscoveryError(str(exc)) from exc


def collect(disk):
    """Two independent receive-only observations, bound to protected inventory.

    Never use a namespace, USB bridge, or protected device. A refusal is not
    evidence that TCG is unsupported. Does not change the existing ATA gate.
    """
    from core import live_environment
    from execution_guard import authorize_probe
    from ssd_preflight import validate_target, inspect_descriptor, verify_path
    if os.geteuid() != 0 or not live_environment():
        raise PermissionError('Vanwa Live and root required')
    if disk.kind != 'SSD' or disk.transport not in ('ata', 'sata') or not disk.model.strip():
        raise PermissionError('native ATA SSD required')
    validate_target(disk)
    authorize_probe(disk)
    fd = os.open(disk.path, os.O_RDONLY | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        geometry = inspect_descriptor(fd, disk)
        def check():
            authorize_probe(disk)
            verify_path(fd, disk)
            if inspect_descriptor(fd, disk) != geometry:
                raise PermissionError('ATA geometry changed')
        check()
        first = _receive(fd)
        check()
        second = _receive(fd)
        check()
        if first != second:
            raise DiscoveryError('TCG observation changed')
        return ATAObservation(disk.major_minor, disk.serial, disk.model,
                              geometry[1], geometry[2], second)
    finally:
        os.close(fd)
