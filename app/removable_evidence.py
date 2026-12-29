"""Read-only removable transport identity observations; never opens media."""
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path


class TransportEvidenceError(ValueError):
    pass


@dataclass(frozen=True)
class BlockView:
    major_minor: str
    capacity: int
    logical_sector: int
    reported_physical_sector: int
    removable: bool
    read_only: bool
    zoned: str
    discard_max_bytes: int
    wwid: str | None


@dataclass(frozen=True)
class USBView:
    device_path: str
    interface_path: str
    vid: str
    pid: str
    revision: str
    usb_serial: str | None
    product: str | None
    busnum: int
    devnum: int
    port_path: str
    link_mbps: str
    interface_class: str
    interface_subclass: str
    interface_protocol: str
    driver: str
    transport_protocol: str
    visible_whole_devices: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class SDView:
    card_path: str
    cid_sha256: str
    manufacturer_id: str
    oem_id: str
    card_serial: str
    product: str
    csd_sha256: str
    advertised_user_capacity: int
    csd_structure: int
    card_type: str = 'SD'


@dataclass(frozen=True)
class Observation:
    path: str
    inventory_model: str
    inventory_serial: str
    block: BlockView
    transport: str
    usb: USBView | None
    sd: SDView | None
    blockers: str
    physical_media_capacity: int | None = None
    native_erase_capabilities: str = 'unverified'
    authorization: str = 'none'
    classification: str = 'exposed-block-only-no-erase-admission'


def _text(path, *, optional=False, max_length=256):
    try:
        value = path.read_text(encoding='ascii').strip()
    except FileNotFoundError:
        if optional:
            return None
        raise
    if not value and optional:
        return None
    if not value or len(value) > max_length or any(ord(c) < 32 or ord(c) > 126 for c in value):
        raise TransportEvidenceError('unverified metadata text')
    return value


def _integer(path, maximum=(1 << 64)-1):
    value = _text(path)
    if re.fullmatch(r'[0-9]{1,20}',value) is None or int(value) > maximum:
        raise TransportEvidenceError('unverified numeric attribute')
    return int(value)


def _hex(path, width):
    value = _text(path).lower()
    if re.fullmatch(r'[0-9a-f]{%d}' % width,value) is None:
        raise TransportEvidenceError('unverified hexadecimal attribute')
    return value


def _hex_numeric(path, width):
    value = _text(path).lower()
    if not re.fullmatch(r'0x[0-9a-f]{1,8}', value) or int(value,16) >= 1 << (4*width):
        raise TransportEvidenceError('unverified hexadecimal value')
    return f'{int(value,16):0{width}x}'


def _within(path, sysroot):
    resolved = path.resolve(strict=True)
    if sysroot.resolve(strict=True) not in resolved.parents:
        raise TransportEvidenceError('non-kernel metadata path')
    return resolved


def _block_view(block, disk):
    if (block/'partition').exists():
        raise TransportEvidenceError('whole block target required')
    major = _text(block/'dev')
    sectors = _integer(block/'size')
    capacity = sectors*512
    logical = _integer(block/'queue/logical_block_size',65536)
    physical = _integer(block/'queue/physical_block_size',1048576)
    removable = _integer(block/'removable',1)
    read_only = _integer(block/'ro',1)
    if (major != disk.major_minor or capacity != disk.size or capacity <= 0
            or logical < 512 or logical & (logical-1) or capacity % logical
            or physical < logical or physical & (physical-1) or physical % logical):
        raise TransportEvidenceError('block view contradicted by inventory')
    zoned = _text(block/'queue/zoned')
    if zoned not in ('none','host-aware','host-managed'):
        raise TransportEvidenceError('unknown zoned state')
    return BlockView(major,capacity,logical,physical,bool(removable),bool(read_only),zoned,
                     _integer(block/'queue/discard_max_bytes'),_text(block/'device/wwid',optional=True))


def _usb_path(device):
    """Use nearest USB interface ancestor, not a hub serial or lsblk TRAN."""
    for node in (device, *device.parents):
        if re.fullmatch(r'[0-9]+-[0-9]+(?:\.[0-9]+)*:[0-9]+\.[0-9]+',node.name):
            parent = node.parent
            if node.name.split(':',1)[0] != parent.name:
                raise TransportEvidenceError('USB interface parent mismatch')
            return node,parent
    return None


def _visible_peers(sysroot, parent):
    peers = []
    for peer in (sysroot/'class/block').iterdir():
        if (peer/'partition').exists():
            continue
        try:
            resolved = _within(peer/'device',sysroot)
        except FileNotFoundError:
            continue
        if resolved == parent or parent in resolved.parents:
            major = _text(peer/'dev')
            if not re.fullmatch(r'[0-9]+:[0-9]+',major):
                raise TransportEvidenceError('peer block identity unknown')
            peers.append((peer.name,major))
    if len(set(peers)) != len(peers) or len({major for _,major in peers}) != len(peers):
        raise TransportEvidenceError('duplicate peer block identity')
    return tuple(sorted(peers))


def _usb_view(sysroot, iface, parent, disk, inventory):
    # Match the kernel USB bus class, not merely a string in a block pathname.
    if _within(sysroot/'bus/usb/devices'/parent.name,sysroot) != parent or _within(sysroot/'bus/usb/devices'/iface.name,sysroot) != iface:
        raise TransportEvidenceError('USB topology mismatch')
    if _hex(iface/'bInterfaceClass',2) != '08':
        raise TransportEvidenceError('USB mass storage interface not established')
    subclass = _hex(iface/'bInterfaceSubClass',2)
    protocol = _hex(iface/'bInterfaceProtocol',2)
    driver = _within(iface/'driver',sysroot).name
    kind = {('uas','62'):'uas',('usb-storage','50'):'bulk-only'}.get((driver,protocol),'unverified')
    if subclass != '06':
        kind = 'unverified'
    speed = _text(parent/'speed')
    if re.fullmatch(r'[0-9]+(?:\.[0-9]+)?',speed) is None or float(speed) <= 0:
        raise TransportEvidenceError('invalid USB link speed')
    port = _text(parent/'devpath')
    if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)*',port):
        raise TransportEvidenceError('invalid USB port path')
    busnum, devnum = _integer(parent/'busnum',65535), _integer(parent/'devnum',65535)
    if not busnum or not devnum or parent.name != f'{busnum}-{port}':
        raise TransportEvidenceError('USB bus or port contradiction')
    peers = _visible_peers(sysroot,parent)
    if (Path(disk.path).name,disk.major_minor) not in peers:
        raise TransportEvidenceError('selected block not on claimed bridge')
    # A protected/missing sibling may be on the same reader or enclosure.
    # Never authorize interrogation/operation of the whole shared enclosure.
    current = {(Path(d.path).name,d.major_minor) for d in inventory}
    if any(peer not in current for peer in peers):
        raise PermissionError('USB enclosure includes protected or unknown sibling')
    return USBView(str(parent),str(iface),_hex(parent/'idVendor',4),_hex(parent/'idProduct',4),
                   _hex(parent/'bcdDevice',4),_text(parent/'serial',optional=True),_text(parent/'product',optional=True),
                   busnum,devnum,port,speed,'08',subclass,protocol,driver,kind,peers)


def sd_csd_capacity(csd):
    """SD CSD v1/v2 reported user address range, not physical flash size."""
    if not isinstance(csd,str) or not re.fullmatch(r'[0-9a-fA-F]{32}',csd):
        raise TransportEvidenceError('invalid SD CSD length')
    value = int(csd,16)
    def bits(start,n):
        return (value >> start) & ((1<<n)-1)
    structure = bits(126,2)
    if structure == 0:
        read_block_bits = bits(80,4)
        if read_block_bits not in (9,10,11):
            raise TransportEvidenceError('invalid SDSC read block size')
        capacity = (bits(62,12)+1) << (bits(47,3)+2+read_block_bits)
    elif structure == 1:
        capacity = (bits(48,22)+1) * 512*1024
    else:
        raise TransportEvidenceError('unknown SD CSD structure')
    return structure,capacity


def _sd_view(sysroot, device, block, disk):
    card = device
    if not re.fullmatch(r'mmc[0-9]+:[0-9a-fA-F]{4}',card.name) or _text(card/'type') != 'SD':
        raise TransportEvidenceError('native SD card not established (MMC is separate)')
    if _within(sysroot/'bus/mmc/devices'/card.name,sysroot) != card:
        raise TransportEvidenceError('SD kernel card identity mismatch')
    cid = _hex(card/'cid',32)
    man = _hex_numeric(card/'manfid',2)
    oem = _hex_numeric(card/'oemid',4)
    serial = _hex_numeric(card/'serial',8)
    name = _text(card/'name')
    try:
        embedded_name = bytes.fromhex(cid[6:16]).decode('ascii')
    except UnicodeError as exc:
        raise TransportEvidenceError('invalid SD CID product') from exc
    if (cid[:2] != man or cid[2:6] != oem or cid[18:26] != serial
            or serial == '00000000' or embedded_name.strip() != name):
        raise TransportEvidenceError('SD CID identity contradiction')
    if disk.serial not in ('','Non disponible'):
        # lsblk may expose the CID-derived hexadecimal serial with 0x prefix.
        observed = disk.serial.strip().lower().removeprefix('0x')
        if observed != serial:
            raise TransportEvidenceError('inventory SD serial mismatch')
    csd = _hex(card/'csd',32)
    structure,capacity = sd_csd_capacity(csd)
    if capacity != disk.size:
        raise TransportEvidenceError('SD CSD capacity disagrees with exposed block')
    if _visible_peers(sysroot,card) != ((block.name,disk.major_minor),):
        raise TransportEvidenceError('SD card has multiple/unknown block areas')
    return SDView(str(card),hashlib.sha256(bytes.fromhex(cid)).hexdigest(),man,oem,serial,name,
                  hashlib.sha256(bytes.fromhex(csd)).hexdigest(),capacity,structure)


def inspect(disk, inventory, *, sysroot=Path('/sys')):
    """Select only metadata of an exact whole disk already in protected inventory."""
    if not re.fullmatch(r'/dev/(?:sd[a-z]+|mmcblk[0-9]+)',disk.path) or not re.fullmatch(r'[0-9]+:[0-9]+',disk.major_minor):
        raise PermissionError('unsupported removable target identity')
    matches = [d for d in inventory if d.major_minor == disk.major_minor]
    if len(matches) != 1 or matches[0] != disk:
        raise PermissionError('target absent, protected or changed')
    block = sysroot/'class/block'/Path(disk.path).name
    _within(block,sysroot)
    device = _within(block/'device',sysroot)
    view = _block_view(block,disk)
    usb_path = _usb_path(device)
    if usb_path:
        usb = _usb_view(sysroot,*usb_path,disk,inventory)
        return Observation(disk.path,disk.model,disk.serial,view,'usb-exposed-lun',usb,None,disk.blocked)
    if disk.transport == 'usb':
        raise TransportEvidenceError('USB inventory without USB topology')
    if re.fullmatch(r'/dev/mmcblk[0-9]+',disk.path):
        card = _sd_view(sysroot,device,block,disk)
        return Observation(disk.path,disk.model,disk.serial,view,'native-sd',None,card,disk.blocked)
    raise TransportEvidenceError('native removable transport unverified')


def collect(disk):
    """Live-only, two consistent sysfs observations; no /dev open or ioctl."""
    from core import discover, fixtures, live_environment
    if not live_environment() or disk in fixtures():
        raise PermissionError('Vanwa Live and actual target required')
    first = inspect(disk,discover())
    second = inspect(disk,discover())
    if first != second:
        raise TransportEvidenceError('removable observation changed')
    return second
