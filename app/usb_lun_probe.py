"""Explicit candidate USB logical-unit diagnostic; no native pass-through or erase."""
import os
from dataclasses import dataclass
from pathlib import Path
from core import discover, live_environment, fixtures
from removable_evidence import inspect, Observation
from scsi_receive import receive
from scsi_evidence import (parse_inquiry, parse_pages, parse_serial, parse_lu_naa,
                           parse_capacity, parse_luns, Capacity, SCSIEvidenceError)
from ssd_preflight import inspect_descriptor, verify_path


@dataclass(frozen=True)
class USBLUNObservation:
    transport: Observation
    vendor: str
    model: str
    firmware: str
    lun_serial: str
    lun_naa: str
    capacity: Capacity
    authorization: str = 'none'
    classification: str = 'usb-exposed-lun-claim-only'
    downstream_physical_capacity: int | None = None
    downstream_native_erase_capabilities: str = 'unverified'


def _authorize(disk):
    if disk in fixtures() or disk.kind not in ('SSD','HDD') or disk.serial in ('','Non disponible'):
        raise PermissionError('complete USB target identity required')
    observation = inspect(disk,discover())
    allowed = {'USB protégé (recette)','Amovible','Commande native non qualifiée',
               'Commande native non qualifiee','Transport non qualifié','Transport non qualifie'}
    blockers = {r.strip() for r in disk.blocked.split(';') if r.strip()}
    if (observation.transport != 'usb-exposed-lun' or observation.usb is None
            or observation.usb.transport_protocol not in ('uas','bulk-only') or blockers-allowed
            or observation.block.read_only or observation.block.zoned!='none'
            or observation.usb.visible_whole_devices != ((Path(disk.path).name,disk.major_minor),)):
        raise PermissionError('single idle protected-inventory USB LUN required')
    if not observation.block.wwid or not observation.block.wwid.startswith('naa.'):
        raise PermissionError('USB exposed-LUN WWID unverified')
    return observation


def _observe(reader,disk,geometry,observation):
    vendor,model,fw = parse_inquiry(reader('inquiry'),allow_removable=True)
    if vendor.casefold() != ' '.join(disk.brand.split()).casefold() or model != ' '.join(disk.model.split()):
        raise SCSIEvidenceError('USB exposed INQUIRY mismatch')
    parse_pages(reader('vpd-pages'))
    serial=parse_serial(reader('vpd-serial'))
    if serial != ' '.join(disk.serial.split()):
        raise SCSIEvidenceError('USB exposed serial mismatch')
    naa=parse_lu_naa(reader('vpd-identity'))
    if 'naa.'+naa != observation.block.wwid.lower():
        raise SCSIEvidenceError('USB exposed LUN WWID mismatch')
    capacity=parse_capacity(reader('capacity16'),geometry)
    parse_luns(reader('report-luns'))
    return USBLUNObservation(observation,vendor,model,fw,serial,naa,capacity)


def collect(disk):
    if os.geteuid()!=0 or not live_environment():
        raise PermissionError('Vanwa Live and root required')
    observation=_authorize(disk)
    fd=os.open(disk.path,os.O_RDONLY|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        geometry=inspect_descriptor(fd,disk)
        if geometry!=(observation.block.major_minor,observation.block.capacity,observation.block.logical_sector):
            raise PermissionError('USB kernel view changed')
        def check():
            if _authorize(disk)!=observation:
                raise PermissionError('USB enclosure identity changed')
            verify_path(fd,disk)
            if inspect_descriptor(fd,disk)!=geometry:
                raise PermissionError('USB descriptor geometry changed')
        def reader(name):
            check()
            try:
                return receive(fd,name)
            finally:
                check()
        first=_observe(reader,disk,geometry,observation)
        second=_observe(reader,disk,geometry,observation)
        check()
        if first!=second:
            raise SCSIEvidenceError('USB exposed LUN changed')
        return second
    finally:
        os.close(fd)
