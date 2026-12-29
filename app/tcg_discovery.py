"""Bounded, offline TCG Level 0 discovery decoder; never authorizes removal."""

from dataclasses import dataclass

MAX_RESPONSE = 65536
HEADER = 48
SSC = {0x0100: 'enterprise-1', 0x0200: 'opal-1', 0x0203: 'opal-2'}
REMOVAL = {0: 'overwrite', 1: 'block', 2: 'crypto', 5: 'vendor-specific'}


class DiscoveryError(ValueError):
    """Malformed or unsupported evidence; no positive conclusion."""


@dataclass(frozen=True)
class SSCClaim:
    family: str
    version: int
    minor: int
    base_comid: int
    comid_count: int


@dataclass(frozen=True)
class RemovalClaim:
    processing: bool
    interrupted: bool
    mechanisms: tuple[str, ...]
    reserved_bits: int


@dataclass(frozen=True)
class Discovery:
    revision: int
    ssc_claims: tuple[SSCClaim, ...]
    locking_supported: bool | None
    locking_enabled: bool | None
    locked: bool | None
    media_encryption: bool | None
    removal: RemovalClaim | None
    uninterpreted_codes: tuple[int, ...]
    # These are unauthenticated device claims, not action eligibility/proof.
    authorization: str = 'none'
    classification: str = 'unbound-read-only-evidence'


def decode(payload: bytes) -> Discovery:
    if not isinstance(payload, bytes) or not HEADER <= len(payload) <= MAX_RESPONSE:
        raise DiscoveryError('invalid discovery response size')
    end = int.from_bytes(payload[:4], 'big') + 4
    revision = int.from_bytes(payload[4:8], 'big')
    if not HEADER <= end <= len(payload) or revision != 1:
        raise DiscoveryError('invalid discovery length or unsupported revision')
    # The transport may pad the response. Never interpret padding as evidence.
    pos = HEADER
    seen = set()
    unknown = []
    claims = []
    locking = (None, None, None, None)
    tper = False
    removal = None
    while pos < end:
        if end - pos < 4:
            raise DiscoveryError('truncated descriptor header')
        code = int.from_bytes(payload[pos:pos+2], 'big')
        version, minor = divmod(payload[pos+2], 16)
        n = payload[pos+3]
        stop = pos + 4 + n
        if code in seen or stop > end or code == 0:
            raise DiscoveryError('duplicate, reserved or truncated descriptor')
        seen.add(code)
        body = payload[pos+4:stop]
        pos = stop
        if code == 1:
            if version != 1 or minor or n != 12:
                raise DiscoveryError('unsupported TPer descriptor')
            tper = True
        elif code == 2:
            if version not in (1, 2, 3) or minor or n != 12:
                raise DiscoveryError('unsupported locking descriptor')
            locking = tuple(bool(body[0] & (1 << bit)) for bit in range(4))
            if (locking[1] and not locking[0]) or (locking[2] and not locking[1]):
                raise DiscoveryError('contradictory locking state')
        elif code in SSC:
            if n != 16 or (code != 0x0203 and (version != 1 or minor)) or (
                    code == 0x0203 and (version not in (1, 2) or minor > 3)):
                raise DiscoveryError('unsupported SSC descriptor')
            base = int.from_bytes(body[:2], 'big')
            count = int.from_bytes(body[2:4], 'big')
            if base < 2 or count < (2 if code == 0x0100 else 1) or base + count > 65536:
                raise DiscoveryError('invalid SSC communication range')
            claims.append(SSCClaim(SSC[code], version, minor, base, count))
        elif code == 0x0404:
            # Decode only the version explicitly documented in Opal 2.30.
            if version != 2 or minor or n != 32:
                unknown.append(code)
                continue
            mask = body[2]
            removal = RemovalClaim(bool(body[1] & 1), bool(body[1] & 2),
                                   tuple(name for bit, name in REMOVAL.items() if mask & (1 << bit)),
                                   mask & ~0x27)
        else:
            unknown.append(code)
    if claims and (not tper or locking[0] is not True):
        raise DiscoveryError('SSC claim lacks mandatory base descriptors')
    if any(c.family.startswith('opal') for c in claims) and locking[3] is not True:
        raise DiscoveryError('Opal claim contradicts encryption flag')
    return Discovery(revision, tuple(claims), *locking, removal, tuple(sorted(unknown)))
