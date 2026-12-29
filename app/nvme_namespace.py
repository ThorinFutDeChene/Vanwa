"""Pure NVMe Identify Namespace geometry and scope evidence."""
import re
import json
import hashlib
import math
from nvme_caps import uint

def parse_format_geometry(data):
    if not isinstance(data, dict):
        raise PermissionError("Invalid namespace geometry")

    try:
        flbas = uint(data["flbas"], 8)
        dps = uint(data["dps"], 8)
        lbafs = data["lbafs"]

        index = (flbas & 0x0f) | ((flbas & 0x60) >> 1)

        if flbas & 0x80 or dps & 0xf0 or (dps & 7) > 3:
            raise ValueError("Reserved format or protection bits")
        if not isinstance(lbafs, list):
            raise ValueError("Invalid LBA format list")

        if index >= len(lbafs):
            raise ValueError("Unknown LBA format")

        entry = lbafs[index]
        metadata = uint(entry["ms"], 16)
        exponent = uint(entry["ds"], 8)

        if dps & 7 and metadata == 0:
            raise ValueError("Protection information requires metadata")
        if not 9 <= exponent <= 16:
            raise ValueError("Invalid LBA size")

        return (
            index,
            (flbas >> 4) & 1,
            dps & 7,
            (dps >> 3) & 1,
            1 << exponent,
            metadata,
        )

    except (ValueError, TypeError, KeyError, IndexError):
        raise PermissionError("Unknown namespace geometry")


def strict_json(text):
    """Reject duplicate members and non-finite numeric tokens at every depth."""
    def pairs(items):
        data = {}
        for key, value in items:
            if key in data:
                raise ValueError('duplicate NVMe JSON field')
            data[key] = value
        return data
    def invalid(_):
        raise ValueError('invalid NVMe JSON constant')
    def finite(raw):
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError("non-finite NVMe JSON number")
        return value
    return json.loads(text, object_pairs_hook=pairs, parse_constant=invalid, parse_float=finite)


def namespace_identity(data, disk, geometry):
    """Correlate formatted LBA size and NSZE to the held kernel descriptor."""
    try:
        nsze, ncap, nuse = (uint(data[name], 64) for name in ('nsze', 'ncap', 'nuse'))
        fmt = parse_format_geometry(data)
        size = fmt[4]
        if not (0 < ncap <= nsze and 0 <= nuse <= ncap):
            raise ValueError('inconsistent namespace capacity')
        if geometry != (disk.major_minor, disk.size, size) or nsze * size != disk.size:
            raise ValueError('namespace capacity or LBA size differs from kernel')
        # A missing/malformed field is not evidence; explicit all-zero fields
        # are legitimate (identifier not provided).
        identifiers = []
        for name, length in (('nguid', 32), ('eui64', 16)):
            value = data[name]
            if not isinstance(value, str) or re.fullmatch(r'[0-9a-fA-F]{%d}' % length, value) is None:
                raise ValueError('invalid namespace identifier')
            identifiers.append(value.lower())
        # NSZE, NCAP, formatted metadata and identity are stable; NUSE may
        # legitimately change as data is removed, so do not bind utilization.
        return {'nsze': nsze, 'ncap': ncap, 'format': fmt,
                'nguid': identifiers[0], 'eui64': identifiers[1]}
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise PermissionError('NVMe namespace identity or geometry unverified') from exc


def controller_identity(data, disk):
    def label(key):
        value = data[key]
        if not isinstance(value, str) or not value.strip() or len(value) > 256 or any(ord(c) < 32 or ord(c) > 126 for c in value):
            raise ValueError('invalid NVMe identity text')
        return ' '.join(value.split())
    try:
        model, firmware, serial = label('mn'), label('fr'), label('sn')
        if model != ' '.join(disk.model.split()) or serial != ' '.join(disk.serial.split()):
            raise ValueError('controller model or serial mismatch')
        return {'model': model, 'serial': serial, 'firmware': firmware,
                'cntlid': uint(data['cntlid'], 16),
                **{name: uint(data[name], width) for name, width in
                   (('sanicap', 32), ('oacs', 16), ('fna', 8), ('nn', 32))}}
    except (ValueError, TypeError, KeyError) as exc:
        raise PermissionError('NVMe controller identity unverified') from exc


def digest(controller, namespace, scope, topology):
    data = {'controller': controller, 'namespace': namespace,
            'path': scope.namespace, 'controller_path': scope.controller,
            'nsid': scope.nsid, 'major_minor': scope.major_minor, 'topology': topology}
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode('ascii')).hexdigest()
