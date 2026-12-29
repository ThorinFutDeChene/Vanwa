"""Candidate read-only direct SAS/SSP evidence (no erasure admission)."""
import os
import re
from pathlib import Path
from dataclasses import dataclass

from core import discover, fixtures, live_environment
from ssd_preflight import inspect_descriptor, verify_path
from scsi_receive import receive
from scsi_evidence import (Capacity, SCSIEvidenceError, parse_inquiry, parse_pages,
                           parse_serial, parse_naa, parse_capacity, parse_luns, parse_support)


@dataclass(frozen=True)
class Topology:
    device: str
    hctl: str
    end_device: str
    port_naa: str
    lun_naa: str


@dataclass(frozen=True)
class SASObservation:
    major_minor: str
    serial: str
    vendor: str
    model: str
    firmware: str
    topology: Topology
    capacity: Capacity
    support: tuple[tuple[str, str], ...]
    authorization: str = 'none'
    classification: str = 'read-only-lun-claims-no-erase-admission'


def _label(value):
    return ' '.join(value.split())


def _authorized(disk):
    if (disk in fixtures() or disk.kind not in ('SSD', 'HDD') or disk.transport != 'sas'
            or not re.fullmatch(r'/dev/sd[a-z]+', disk.path)
            or not re.fullmatch(r'[0-9]+:[0-9]+', disk.major_minor) or disk.size <= 0
            or any(not v.strip() or v == 'Non disponible' for v in (disk.serial, disk.model, disk.brand))):
        raise PermissionError('native SAS diagnostic target not established')
    allowed = {'Commande native non qualifiée', 'Commande native non qualifiee'}
    def blockers(d):
        return {r.strip() for r in d.blocked.split(';') if r.strip()} - allowed
    if blockers(disk):
        raise PermissionError('protected or busy SAS disk')
    inventory = discover()  # existing boot protection excludes protected ancestry
    matches = [d for d in inventory if d.major_minor == disk.major_minor]
    if len(matches) != 1 or sum(_label(d.serial) == _label(disk.serial) for d in inventory) != 1:
        raise PermissionError('ambiguous SAS identity')
    current = matches[0]
    if blockers(current) or any(getattr(current, f) != getattr(disk, f) for f in
            ('path', 'brand', 'model', 'serial', 'size', 'kind', 'transport', 'major_minor')):
        raise PermissionError('SAS identity or protection changed')


def inspect_topology(disk, *, sysroot=Path('/sys')):
    """Strictly limit this candidate to direct, single-path LUN 0 on SSP."""
    block = sysroot / 'class/block' / Path(disk.path).name
    device = (block / 'device').resolve(strict=True)
    hctl = device.name
    if not re.fullmatch(r'[0-9]+:[0-9]+:[0-9]+:0', hctl):
        raise PermissionError('sole conventionally addressed SAS LUN 0 required')
    if (block/'dev').read_text().strip() != disk.major_minor or (block/'queue/zoned').read_text().strip() != 'none':
        raise PermissionError('SAS kernel identity or zoned scope unverified')
    if any(p.startswith(('usb', 'expander-')) for p in device.parts):
        raise PermissionError('bridged/expander scope not qualified')
    ends = [p for p in device.parents if re.fullmatch(r'end_device-[0-9]+:[0-9]+(?::[0-9]+)?', p.name)]
    if len(ends) != 1:
        raise PermissionError('direct SAS endpoint not established')
    end = ends[0]
    cls = sysroot/'class/sas_device'/end.name
    actual = cls.resolve(strict=True)
    if actual not in (end, end / "sas_device" / end.name):
        raise PermissionError('SAS endpoint mismatch')
    protocols = (cls/'target_port_protocols').read_text().strip().lower()
    if protocols != 'ssp':
        raise PermissionError('native SSP target not established')
    port = (cls/'sas_address').read_text().strip().lower()
    if not re.fullmatch(r'0x5[0-9a-f]{15}', port):
        raise PermissionError('SAS port identity unavailable')
    wwid = (device/'wwid').read_text().strip().lower()
    if not re.fullmatch(r'naa\.(?:5[0-9a-f]{15}|6[0-9a-f]{31})', wwid):
        raise PermissionError('globally assigned LUN WWID unavailable')
    scsi = sysroot/'class/scsi_device'
    siblings = [x.name for x in scsi.iterdir() if x.name.startswith(hctl.rsplit(':',1)[0]+':')]
    if siblings != [hctl]:
        raise PermissionError('multiple SCSI logical units present')
    # The cache is not positive drive evidence; it checks for aliases across
    # all visible block nodes, including ones hidden by Vanwa boot protection.
    for other in (sysroot/'class/block').iterdir():
        if other.name == block.name or (other/'partition').exists():
            continue
        try:
            candidate = (other/'device/wwid').read_text().strip().lower()
        except FileNotFoundError:
            continue
        if candidate == wwid:
            raise PermissionError('duplicate LUN WWID / possible multipath')
    return Topology(str(device), hctl, str(end), port[2:], wwid[4:])


def _observe(reader, disk, geometry, topology):
    vendor, model, firmware = parse_inquiry(reader('inquiry'))
    if vendor.casefold() != _label(disk.brand).casefold() or model != _label(disk.model):
        raise SCSIEvidenceError('INQUIRY model/vendor mismatch')
    parse_pages(reader('vpd-pages'))
    serial = parse_serial(reader('vpd-serial'))
    if serial != _label(disk.serial):
        raise SCSIEvidenceError('VPD serial mismatch')
    lun, port = parse_naa(reader('vpd-identity'))
    if (lun, port) != (topology.lun_naa, topology.port_naa):
        raise SCSIEvidenceError('VPD identity does not correlate to kernel')
    cap = parse_capacity(reader('capacity16'), geometry)
    parse_luns(reader('report-luns'))
    support = tuple((name, parse_support(reader('report-'+name), opcode, action))
                    for name, opcode, action in (('overwrite', 0x48, 1), ('block', 0x48, 2),
                    ('crypto', 0x48, 3), ('format', 4, None)))
    return SASObservation(disk.major_minor, serial, vendor, model, firmware, topology, cap, support)


def collect(disk):
    """Exact separate diagnostic; never emits an execution token or method."""
    if os.geteuid() != 0 or not live_environment():
        raise PermissionError('Vanwa Live and root required')
    _authorized(disk)
    topology = inspect_topology(disk)
    fd = os.open(disk.path, os.O_RDONLY | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        geometry = inspect_descriptor(fd, disk)
        def check():
            _authorized(disk)
            verify_path(fd, disk)
            if inspect_descriptor(fd, disk) != geometry or inspect_topology(disk) != topology:
                raise PermissionError('SAS descriptor, capacity or topology changed')
        def reader(request):
            check()
            try:
                return receive(fd, request)
            finally:
                check()
        first = _observe(reader, disk, geometry, topology)
        second = _observe(reader, disk, geometry, topology)
        check()
        if first != second:
            raise SCSIEvidenceError('SAS read-only observation changed')
        return second
    finally:
        os.close(fd)
