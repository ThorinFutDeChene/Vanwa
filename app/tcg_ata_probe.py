"""Candidate read-only TCG acquisition on a guarded native ATA SSD.

No product call site until native transport qualification. No ability to send
security commands, modify kernel policy, open a session, or admit an erase.
"""
import ctypes as C
import fcntl
import os
import platform
from dataclasses import dataclass

from tcg_discovery import Discovery, DiscoveryError, decode

SG_IO = 0x2285
TRANSFER = 4096
# SECURITY PROTOCOL IN, TCG 01, Discovery ComID 0001, INC_512, 8 sectors.
_CDB = bytes.fromhex('a2 01 00 01 80 00 00 00 00 08 00 00')


class _SG(C.Structure):
    _fields_ = [
        ('interface_id', C.c_int), ('dxfer_direction', C.c_int),
        ('cmd_len', C.c_ubyte), ('mx_sb_len', C.c_ubyte),
        ('iovec_count', C.c_ushort), ('dxfer_len', C.c_uint),
        ('dxferp', C.c_void_p), ('cmdp', C.c_void_p), ('sbp', C.c_void_p),
        ('timeout', C.c_uint), ('flags', C.c_uint), ('pack_id', C.c_int),
        ('usr_ptr', C.c_void_p), ('status', C.c_ubyte),
        ('masked_status', C.c_ubyte), ('msg_status', C.c_ubyte),
        ('sb_len_wr', C.c_ubyte), ('host_status', C.c_ushort),
        ('driver_status', C.c_ushort), ('resid', C.c_int),
        ('duration', C.c_uint), ('info', C.c_uint),
    ]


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
    if platform.system() != 'Linux' or platform.machine() != 'x86_64' or C.sizeof(_SG) != 88:
        raise DiscoveryError('unsupported sg_io ABI')
    # Keep every pointer's owner alive until the synchronous ioctl returns.
    data = (C.c_ubyte * TRANSFER)()
    sense = (C.c_ubyte * 64)()
    command = (C.c_ubyte * len(_CDB)).from_buffer_copy(_CDB)
    header = _SG(interface_id=ord('S'), dxfer_direction=-3,
                 cmd_len=len(_CDB), mx_sb_len=len(sense), dxfer_len=TRANSFER,
                 dxferp=C.addressof(data), cmdp=C.addressof(command),
                 sbp=C.addressof(sense), timeout=15000)
    wire = bytearray(bytes(header))
    rc = fcntl.ioctl(fd, SG_IO, wire, True)
    result = _SG.from_buffer_copy(wire)
    # Kernel/transport error, sense, residual length or altered request fields
    # must not be interpreted as positive evidence. Sense payload is not logged.
    if (rc != 0 or result.status or result.masked_status or result.msg_status
            or result.host_status or result.driver_status or result.sb_len_wr
            or result.info or not 0 <= result.resid <= TRANSFER
            or result.dxfer_len != TRANSFER or result.dxfer_direction != -3
            or result.cmd_len != len(_CDB) or result.interface_id != ord('S')):
        raise DiscoveryError('unverified SCSI receive status')
    return decode(bytes(data[:TRANSFER - result.resid]))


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
