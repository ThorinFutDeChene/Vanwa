"""Pure SCSI direct-access diagnostic decoding, not erasure admission."""
from dataclasses import dataclass


class SCSIEvidenceError(ValueError):
    pass


def _ascii(raw):
    if not raw or any(c < 32 or c > 126 for c in raw):
        raise SCSIEvidenceError('invalid device identity text')
    value = ' '.join(raw.decode('ascii').split())
    if not value:
        raise SCSIEvidenceError('missing device identity text')
    return value


def parse_inquiry(data, *, allow_removable=False):
    if len(data) < 36 or data[0] != 0 or (data[1] & 0x80 and not allow_removable) or data[4] + 5 < 36 or data[4] + 5 > len(data):
        raise SCSIEvidenceError('unverified direct-access non-removable inquiry')
    return (_ascii(data[8:16]), _ascii(data[16:32]), _ascii(data[32:36]))


def _vpd(data, code):
    if len(data) < 4 or data[0] != 0 or data[1] != code:
        raise SCSIEvidenceError('unexpected VPD page')
    end = int.from_bytes(data[2:4], 'big') + 4
    if not 4 < end <= len(data):
        raise SCSIEvidenceError('truncated or empty VPD page')
    return data[4:end]


def parse_pages(data):
    pages = _vpd(data, 0)
    if len(set(pages)) != len(pages) or not {0, 0x80, 0x83} <= set(pages):
        raise SCSIEvidenceError('mandatory identity VPD not established')
    return tuple(sorted(pages))


def parse_serial(data):
    return _ascii(_vpd(data, 0x80))


def _parse_naa(data, *, require_port):
    """Keep globally assigned binary NAA LU/port identifiers only."""
    body = _vpd(data, 0x83)
    pos = 0
    ids = {0: set(), 1: set()}
    while pos < len(body):
        if len(body) - pos < 4:
            raise SCSIEvidenceError('truncated VPD designator')
        a, b, reserved, length = body[pos:pos+4]
        stop = pos + 4 + length
        if not length or stop > len(body) or reserved:
            raise SCSIEvidenceError('invalid VPD designator length')
        assoc, typ, codeset = (b >> 4) & 3, b & 15, a & 15
        raw = body[pos+4:stop]
        pos = stop
        if assoc not in ids or typ != 3 or (assoc == 1 and not require_port):
            continue
        # NAA 5 (8 bytes) or NAA 6 (16 bytes), no local-only identifiers.
        naa = raw[0] >> 4
        if codeset != 1 or (naa, length) not in ((5, 8), (6, 16)) or not any(raw[1:]):
            raise SCSIEvidenceError('unverified binary NAA')
        if assoc == 1 and (not (b & 0x80) or (a >> 4) != 6):
            raise SCSIEvidenceError('target port is not a proven SAS SSP identifier')
        key = raw.hex()
        if key in ids[assoc]:
            raise SCSIEvidenceError('duplicate NAA designator')
        ids[assoc].add(key)
    if len(ids[0]) != 1 or (require_port and len(ids[1]) != 1):
        raise SCSIEvidenceError('ambiguous LUN or port identity')
    return (next(iter(ids[0])), next(iter(ids[1])) if require_port else None)


def parse_naa(data):
    return _parse_naa(data, require_port=True)


def parse_lu_naa(data):
    """An exposed LU identifier never proves the downstream physical media."""
    return _parse_naa(data, require_port=False)[0]


@dataclass(frozen=True)
class Capacity:
    capacity: int
    logical_sector: int
    protection: bool
    protection_type: int
    physical_block_exponent: int
    provisioning: bool
    basis: int


def parse_capacity(data, geometry):
    if len(data) != 32:
        raise SCSIEvidenceError('invalid READ CAPACITY 16 length')
    last, sector = int.from_bytes(data[:8], 'big'), int.from_bytes(data[8:12], 'big')
    basis = (data[12] >> 4) & 3
    pi, ptype = bool(data[12] & 1), (data[12] >> 1) & 7
    capacity = (last+1) * sector
    if (last == 0xffffffffffffffff or sector not in (512, 4096) or basis not in (0, 1)
            or (pi and ptype > 2) or (capacity, sector) != geometry[1:]):
        raise SCSIEvidenceError('capacity/sector or format contradiction')
    return Capacity(capacity, sector, pi, ptype if pi else 0, data[13]&15, bool(data[14]&0x80), basis)


def parse_luns(data):
    if len(data) < 16 or len(data) > 4096:
        raise SCSIEvidenceError('invalid REPORT LUNS response')
    n = int.from_bytes(data[:4], 'big')
    if n != 8 or n + 8 > len(data) or data[4:8] != bytes(4) or data[8:16] != bytes(8):
        raise SCSIEvidenceError('sole conventionally addressed LUN 0 not proven')
    return (0,)


def parse_support(data, opcode, action=None):
    if len(data) < 2 or data[0]:
        raise SCSIEvidenceError('truncated support report')
    state = data[1] & 7
    if state == 0:
        return 'unavailable'
    if state == 1:
        return 'not-supported'
    if state not in (3, 5) or len(data) < 4 or data[1] & 0x80:
        raise SCSIEvidenceError('reserved/unsolicited support response')
    length = int.from_bytes(data[2:4], 'big')
    if length != (10 if action is not None else 6) or len(data) < 4+length or data[4] != opcode:
        raise SCSIEvidenceError('support response does not match requested command')
    if action is not None and (data[5]&31) != action:
        raise SCSIEvidenceError('support response is for different service action')
    return 'standard-claim' if state == 3 else 'vendor-specific-claim'
