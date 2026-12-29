"""Embedded storage scope diagnostics. No media open, command or erase admission."""
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from removable_evidence import (BlockView, TransportEvidenceError, _block_view,
    _hex, _hex_numeric, _integer, _text, _usb_path, _visible_peers, _within)


@dataclass(frozen=True)
class ExtCSD:
    capture_sha256: str
    revision: int
    declared_user_bytes: int
    logical_sector: int
    boot_area_bytes_each: int
    rpmb_bytes: int
    gp_bytes: tuple[int, ...]
    partition_configuration_complete: bool
    enhanced_user_region: tuple[int, int] | None
    selected_partition: int
    security_feature_byte: int
    secure_erase_advertised: bool
    secure_trim_group_clear_advertised: bool
    sanitize_advertised: bool
    authorization: str = 'none'
    provenance: str = 'offline-capture-not-bound-to-device'


def parse_ext_csd(data: bytes) -> ExtCSD:
    """Parse only modern high-capacity, sector-addressed MMC captures.

    Advertised features are not execution support or completion evidence.
    An offline capture is never associated with a live block by capacity alone.
    """
    if not isinstance(data,bytes) or len(data)!=512:
        raise TransportEvidenceError('EXT_CSD must be exactly 512 bytes')
    rev=data[192]
    user=int.from_bytes(data[212:216],'little')*512
    if rev not in (6,7,8) or data[194] not in (1,2) or user<=2**31:
        raise TransportEvidenceError('unsupported EXT_CSD layout/addressing')
    if data[61] not in (0,1):
        raise TransportEvidenceError('unknown EXT_CSD logical sector')
    logical=4096 if data[61] else 512
    if user % logical:
        raise TransportEvidenceError('inconsistent EXT_CSD geometry')
    group=data[221]*data[224]*512*1024
    gp=tuple(int.from_bytes(data[i:i+3],'little')*group for i in range(143,155,3))
    mult=[int.from_bytes(data[i:i+3],'little') for i in range(143,155,3)]
    completed=bool(data[155]&1)
    enh_mult=int.from_bytes(data[140:143],'little')
    enhanced_enabled=bool(data[156]&1)
    if (any(mult) and (not group or not data[160]&1 or not completed)
            or enhanced_enabled and (not data[160]&2 or not completed or not group or not enh_mult)):
        raise TransportEvidenceError('inconsistent partition layout')
    enhanced=None
    if enhanced_enabled:
        start=int.from_bytes(data[136:140],'little')*512
        size=enh_mult*group
        if start%logical or size%logical or start+size>user:
            raise TransportEvidenceError('enhanced area outside declared user space')
        enhanced=(start,size)
    # GP sizes are separate areas; they are not added to the exposed user bytes.
    features=data[231]
    return ExtCSD(hashlib.sha256(data).hexdigest(),rev,user,logical,data[226]*131072,
                  data[168]*131072,gp,completed,enhanced,data[179]&7,features,
                  bool(features&1),bool(features&0x10),bool(features&0x40))


@dataclass(frozen=True)
class MMCView:
    card_path: str
    cid_sha256: str
    csd_sha256: str
    manufacturer: str
    product: str
    serial: str
    ext_csd_revision: int
    reported_rpmb_bytes: int | None
    enhanced_user_region: tuple[int,int] | None
    enhanced_region_status: str
    # Only visible kernel block areas, not a complete hardware partition list.
    visible_areas: tuple[tuple[str,str], ...]
    excluded_areas: tuple[str, ...]


@dataclass(frozen=True)
class UFSView:
    host: str
    scsi_address: str
    boot_lun_id: int
    lun_write_protect: int
    lun_memory_type: int
    logical_block_count: int
    logical_block_bytes: int
    declared_luns: int | None
    declared_well_known_luns: int | None
    specification_version: int | None
    secure_removal_type: int | None
    visible_ordinary_blocks: tuple[tuple[str,str], ...]
    excluded_areas: tuple[str, ...]


@dataclass(frozen=True)
class EmbeddedObservation:
    path: str
    inventory_model: str
    inventory_serial: str
    transport: str
    block: BlockView
    mmc: MMCView | None
    ufs: UFSView | None
    blockers: str
    authorization: str = 'none'
    native_erase_capabilities: str = 'unverified'
    physical_media_capacity: int | None = None
    classification: str = 'selected-user-address-space-only-no-erase-admission'


def _optional_hex(path,bits):
    value=_text(path,optional=True)
    if value is None:
        return None
    if not re.fullmatch(r'0x[0-9a-fA-F]{1,16}',value) or int(value,16)>=1<<bits:
        raise TransportEvidenceError('unknown hexadecimal descriptor value')
    return int(value,16)


def _required_hex(path,bits):
    result=_optional_hex(path,bits)
    if result is None:
        raise TransportEvidenceError('missing descriptor attribute')
    return result


def _mmc(sysroot,device,block,disk,view):
    if (not re.fullmatch(r'mmc[0-9]+:[0-9a-fA-F]{4}',device.name)
            or _text(device/'type')!='MMC'
            or _within(sysroot/'bus/mmc/devices'/device.name,sysroot)!=device):
        raise TransportEvidenceError('native MMC type and bus not established')
    cid=_hex(device/'cid',32)
    csd=_hex(device/'csd',32)
    serial=_hex_numeric(device/'serial',8)
    if serial=='00000000' or disk.serial.lower().removeprefix('0x')!=serial:
        raise TransportEvidenceError('MMC serial mismatch')
    rev=_required_hex(device/'rev',8)
    if rev not in (6,7,8):
        raise TransportEvidenceError('unsupported MMC revision')
    peers=_visible_peers(sysroot,device)
    if (block.name,disk.major_minor) not in peers:
        raise TransportEvidenceError('MMC whole user area missing')
    area_names=[name for name,_ in peers]
    if any(not re.fullmatch(re.escape(block.name)+r'(?:boot[01]|gp[0-3])?',name) for name in area_names):
        raise TransportEvidenceError('unknown MMC sibling area')
    raw_rpmb=_optional_hex(device/'raw_rpmb_size_mult',8)
    off=_text(device/'enhanced_area_offset',optional=True)
    size=_text(device/'enhanced_area_size',optional=True)
    enhanced=None
    status='unverified'
    if (off is None)!=(size is None):
        raise TransportEvidenceError('incomplete enhanced area attributes')
    if off is not None:
        # Linux exports unsigned -EINVAL when enhanced region is unavailable.
        o=_integer(device/'enhanced_area_offset')
        s=_integer(device/'enhanced_area_size',(1<<32)-1)
        if (o,s)==((1<<64)-22,(1<<32)-22):
            status='not-exported'
        elif s>0 and o%view.logical_sector==0 and s*1024%view.logical_sector==0 and o+s*1024<=view.capacity:
            enhanced=(o,s*1024)
            status='reported-within-user-area'
        else:
            raise TransportEvidenceError('enhanced area geometry mismatch')
    return MMCView(str(device),hashlib.sha256(bytes.fromhex(cid)).hexdigest(),
                   hashlib.sha256(bytes.fromhex(csd)).hexdigest(),_hex_numeric(device/'manfid',6),
                   _text(device/'name'),serial,rev,None if raw_rpmb is None else raw_rpmb*131072,
                   enhanced,status,peers,
                   ('boot0/boot1','RPMB','general-purpose partitions','unmapped/reserve flash'))


def _ufs(sysroot,device,block,disk,view,inventory):
    match=re.fullmatch(r'([0-9]+):0:0:([0-9]+)',device.name)
    if not match or int(match[2])>31:
        raise TransportEvidenceError('not an ordinary UFS SCSI LUN')
    host_name='host'+match[1]
    hosts=[node for node in device.parents if node.name==host_name]
    if len(hosts)!=1:
        raise TransportEvidenceError('SCSI host topology unknown')
    host=hosts[0]
    host_class=sysroot/'class/scsi_host'/host_name
    if (_within(host_class/'device',sysroot)!=host or
            _text(host_class/'proc_name')!='ufshcd' or
            _within(sysroot/'class/scsi_device'/device.name/'device',sysroot)!=device):
        raise TransportEvidenceError('native UFS host not established')
    unit=device/'unit_descriptor'
    exp=_required_hex(unit/'logical_block_size',8)
    count=_required_hex(unit/'logical_block_count',64)
    if exp not in range(9,17) or not count or (1<<exp)!=view.logical_sector or count*(1<<exp)!=view.capacity:
        raise TransportEvidenceError('UFS LUN geometry contradicts kernel')
    peers=_visible_peers(sysroot,host)
    if (block.name,disk.major_minor) not in peers:
        raise TransportEvidenceError('selected UFS LUN absent')
    available={(Path(d.path).name,d.major_minor) for d in inventory}
    if any(peer not in available for peer in peers):
        raise PermissionError('UFS host includes protected or unknown block LUN')
    # Descriptor group is on the physical host device, not the selected SCSI LUN.
    descriptor=host.parent/'device_descriptor'
    n=_optional_hex(descriptor/'number_of_luns',8)
    w=_optional_hex(descriptor/'number_of_wluns',8)
    if n is not None and n<len(peers):
        raise TransportEvidenceError('reported LUN count contradicts visible blocks')
    return UFSView(host_name,device.name,_required_hex(unit/'boot_lun_id',8),
                   _required_hex(unit/'lun_write_protect',8),_required_hex(unit/'lun_memory_type',8),
                   count,1<<exp,n,w,_optional_hex(descriptor/'specification_version',16),
                   _optional_hex(descriptor/'secure_removal_type',8),peers,
                   ('other logical units','boot logical units','well-known LUNs including RPMB',
                    'unmapped/reserve flash'))


def inspect(disk,inventory,*,sysroot=Path('/sys')):
    if not re.fullmatch(r'/dev/(?:sd[a-z]+|mmcblk[0-9]+)',disk.path) or not re.fullmatch(r'[0-9]+:[0-9]+',disk.major_minor):
        raise PermissionError('whole embedded target required')
    matches=[d for d in inventory if d.major_minor==disk.major_minor]
    if len(matches)!=1 or matches[0]!=disk:
        raise PermissionError('target absent, protected or changed')
    block=sysroot/'class/block'/Path(disk.path).name
    _within(block,sysroot)
    device=_within(block/'device',sysroot)
    if _usb_path(device) or disk.transport=='usb':
        raise TransportEvidenceError('USB bridge cannot establish embedded storage')
    view=_block_view(block,disk)
    if block.name.startswith('mmcblk'):
        return EmbeddedObservation(disk.path,disk.model,disk.serial,'native-mmc',view,
                                   _mmc(sysroot,device,block,disk,view),None,disk.blocked)
    return EmbeddedObservation(disk.path,disk.model,disk.serial,'native-ufs',view,None,
                               _ufs(sysroot,device,block,disk,view,inventory),disk.blocked)


def collect(disk):
    from core import discover,fixtures,live_environment
    if not live_environment() or disk in fixtures():
        raise PermissionError('Vanwa Live and actual target required')
    first=inspect(disk,discover())
    second=inspect(disk,discover())
    if first!=second:
        raise TransportEvidenceError('embedded storage observation changed')
    return second
