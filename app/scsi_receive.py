"""Fixed receive-only SCSI diagnostic requests. No arbitrary CDB interface."""
import ctypes as C
import fcntl
import platform
from types import MappingProxyType

SG_IO = 0x2285

class ReceiveError(ValueError):
    pass

# Every allowed shape is a fixed data-in diagnostic, never a firmware method.
REQUESTS = MappingProxyType({
    'tcg-discovery': (bytes.fromhex('a2 01 00 01 80 00 00 00 00 08 00 00'), 4096),
    'inquiry': (bytes.fromhex('12 00 00 02 00 00'), 512),
    'vpd-pages': (bytes.fromhex('12 01 00 10 00 00'), 4096),
    'vpd-serial': (bytes.fromhex('12 01 80 10 00 00'), 4096),
    'vpd-identity': (bytes.fromhex('12 01 83 10 00 00'), 4096),
    'capacity16': (bytes.fromhex('9e 10 00 00 00 00 00 00 00 00 00 00 00 20 00 00'), 32),
    'report-luns': (bytes.fromhex('a0 00 00 00 00 00 00 00 10 00 00 00'), 4096),
    # Query support only; A3/0C is REPORT SUPPORTED OPERATION CODES,
    # not SANITIZE or FORMAT. Requested CDB appears only in report selector.
    'report-overwrite': (bytes.fromhex('a3 0c 02 48 00 01 00 00 00 40 00 00'), 64),
    'report-block': (bytes.fromhex('a3 0c 02 48 00 02 00 00 00 40 00 00'), 64),
    'report-crypto': (bytes.fromhex('a3 0c 02 48 00 03 00 00 00 40 00 00'), 64),
    'report-format': (bytes.fromhex('a3 0c 01 04 00 00 00 00 00 40 00 00'), 64),
})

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


def receive(fd, request):
    if request not in REQUESTS:
        raise ReceiveError("unknown read-only request")
    cdb, transfer = REQUESTS[request]
    if platform.system() != 'Linux' or platform.machine() != 'x86_64' or C.sizeof(_SG) != 88:
        raise ReceiveError('unsupported sg_io ABI')
    # Keep every pointer's owner alive until the synchronous ioctl returns.
    data = (C.c_ubyte * transfer)()
    sense = (C.c_ubyte * 64)()
    command = (C.c_ubyte * len(cdb)).from_buffer_copy(cdb)
    header = _SG(interface_id=ord('S'), dxfer_direction=-3,
                 cmd_len=len(cdb), mx_sb_len=len(sense), dxfer_len=transfer,
                 dxferp=C.addressof(data), cmdp=C.addressof(command),
                 sbp=C.addressof(sense), timeout=15000)
    wire = bytearray(bytes(header))
    rc = fcntl.ioctl(fd, SG_IO, wire, True)
    result = _SG.from_buffer_copy(wire)
    # Kernel/transport error, sense, residual length or altered request fields
    # must not be interpreted as positive evidence. Sense payload is not logged.
    if (rc != 0 or result.status or result.masked_status or result.msg_status
            or result.host_status or result.driver_status or result.sb_len_wr
            or result.info or not 0 <= result.resid <= transfer
            or result.dxfer_len != transfer or result.dxfer_direction != -3
            or result.cmd_len != len(cdb) or result.interface_id != ord('S')):
        raise ReceiveError('unverified SCSI receive status')
    return bytes(data[:transfer - result.resid])
