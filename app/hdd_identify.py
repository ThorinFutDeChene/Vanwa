"""Conservative capacity-feature evidence for a modern rotating ATA disk.

This logic cannot authorize a device. All hardware access and admission stay
in hdd_preflight. Older/incomplete capability evidence cannot skip HPA/DCO.
"""
from dataclasses import dataclass
from ata_identify_words import ascii_field


@dataclass(frozen=True)
class HDDIdentify:
    hpa: bool
    amac: bool
    dco: bool
    sanitize: bool
    rotation_rpm: int
    firmware: str
    security_word: int


def inspect_words(words, disk, capacity, sector):
    if len(words) != 256 or any(type(w) is not int or not 0 <= w <= 0xffff for w in words):
        raise PermissionError('ATA IDENTIFY invalide')
    if words[0] in (0, 0xffff) or words[0] & 0x8084 or words[2] in (0x37c8, 0x8c73):
        raise PermissionError('ATA IDENTIFY incomplet ou cible non ATA')
    if (ascii_field(words, 10, 20) != ' '.join(disk.serial.split()) or
            ascii_field(words, 27, 47) != ' '.join(disk.model.split())):
        raise PermissionError('Identite HDD ATA incoherente')
    if words[217] == 1:
        raise PermissionError('ATA IDENTIFY annonce un SSD, pas un HDD')
    security = words[128]
    sanitize = bool(words[59] & 0xfe00)
    if security == 0xffff or security&0x06:
        raise PermissionError('ATA Security verrouillee, active ou inconnue')
    # Absence is never inferred on legacy/unknown feature words. Keep the
    # historical two positive capacity inquiries for these devices, unless
    # raw evidence announces a native operation whose state is unestablished.
    if (words[80] in (0, 0xffff) or not words[80] & 0x7f00 or
            words[83] & 0xc000 != 0x4000 or words[87] & 0xc000 != 0x4000 or
            not words[49] & 0x0200 or not 0x401 <= words[217] < 0xffff or
            words[106] & 0xc000 != 0x4000):
        if sanitize: raise PermissionError('ATA Sanitize annonce avec IDENTIFY incomplet')
        return None
    if words[83] & 0x400:
        count = sum(words[100+i] << (16*i) for i in range(4))
        valid = 0 < count <= 2**48
    else:
        count = words[60] | words[61] << 16
        valid = 0 < count <= 2**28
    logical = 2 * (words[117] | words[118] << 16) if words[106] & 0x1000 else 512
    if not valid or logical not in (512,4096) or logical != sector or count*logical != capacity:
        raise PermissionError('Capacite et secteur ATA/noyau incoherents')
    extended_valid = bool(words[86] & 0x8000) and words[119] & 0xc000 == 0x4000
    if words[80] & 0x7c00 and not extended_valid:
        # ACS-3 and later may use AMAC instead of HPA. Don't skip inquiries.
        if sanitize: raise PermissionError('ATA Sanitize annonce avec IDENTIFY incomplet')
        return None
    hpa = bool(words[82] & 0x400)
    dco = bool(words[83] & 0x800)
    amac = extended_valid and bool(words[119] & 0x100)
    if (not hpa and words[85] & 0x400 or not dco and words[86] & 0x800 or
            not dco and words[69] & 0x1000):
        raise PermissionError('Preuves de fonctionnalites ATA contradictoires')
    if bool(words[82]&2) != bool(security&1) or not security&1 and security&0x3e:
        raise PermissionError('ATA Security verrouillee, active ou incoherente')
    # Do not silently downgrade an announced Sanitize function. Caller must
    # prove a read-only idle status before permitting the logical overwrite.
    return HDDIdentify(hpa, amac, dco, sanitize, words[217],
                       ascii_field(words,23,27), security&0x3f)
