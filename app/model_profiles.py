"""Exact advisory model profiles; no expansion of native method admission.

An observed model/firmware/transport can correlate research to the current
device. An advisory is neither a capability query nor a certificate.
"""
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class AdvisoryProfile:
    profile_id: str
    model: str
    firmware: str
    transport: str
    next_evidence: tuple[str, ...]
    documented_family_features: tuple[str, ...]
    sources: tuple[str, ...]
    qualification: str = 'research-only'
    authorization: str = 'none'


_SAMSUNG_860_PRO = AdvisoryProfile(
    'samsung-860-pro-512-rvm01b6q-native-ata',
    'Samsung SSD 860 PRO 512GB', 'RVM01B6Q', 'native-ata',
    ('current-identify-security-and-sanitize', 'native-tcg-level0-discovery',
     'exact-firmware-vendor-method-and-scope', 'physical-method-qualification'),
    ('ATA Security', 'self-encrypting feature family', 'TCG Opal family'),
    ('https://download.semiconductor.samsung.com/resources/data-sheet/Samsung_SSD_860_PRO_Data_Sheet_Rev1_1_10129514061335.pdf',
     'https://semiconductor.samsung.com/consumer-storage/support/tools/'),
)
PROFILES = MappingProxyType({
    (_SAMSUNG_860_PRO.model,_SAMSUNG_860_PRO.firmware,_SAMSUNG_860_PRO.transport):_SAMSUNG_860_PRO,
})


def lookup(model,firmware,transport):
    """Match complete verified identity labels exactly; no wildcards/case folding."""
    if transport not in ('ata','sata'):
        return None
    if not all(isinstance(s,str) for s in (model,firmware)):
        return None
    if not model or not firmware or any(ord(c)<32 or ord(c)>126 for c in model+firmware):
        return None
    # ATA fields are space padded. Normalize outer and repeated spaces only.
    return PROFILES.get((' '.join(model.split()),firmware.strip(),'native-ata'))


def journal_advisory(model,firmware,transport):
    """Record only a static advisory identifier after caller validated identity."""
    profile=lookup(model,firmware,transport)
    if profile is not None:
        from diagnostic_journal import wire
        wire('device.profile.advisory',profile_id=profile.profile_id,
             next_evidence=profile.next_evidence,qualification=profile.qualification,
             authorization='none')
    return profile
