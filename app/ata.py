"""ATA capability parser. No device access or destructive commands."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class ATACapabilities:
    security_supported: bool = False
    security_enabled: bool = False
    locked: bool = False
    frozen: bool = False
    enhanced_erase: bool = False
    sanitize_supported: bool = False
    block_erase: bool = False
    crypto_scramble: bool = False
    overwrite: bool = False
    security_known: bool = False

    @property
    def methods(self):
        methods = []

        if self.sanitize_supported:
            if self.block_erase:
                methods.append("ATA Sanitize Block Erase")
            if self.crypto_scramble:
                methods.append("ATA Sanitize Crypto Scramble")
            if self.overwrite:
                methods.append("ATA Sanitize Overwrite")

        if self.security_supported:
            if self.enhanced_erase:
                methods.append("ATA Enhanced Secure Erase")
            methods.append("ATA Secure Erase")

        return tuple(methods)

    @property
    def blockers(self):
        reasons = []

        if not self.security_known:
            reasons.append("Etat de securite inconnu")
        if self.locked:
            reasons.append("Support verrouille")
        if self.frozen:
            reasons.append("Support gele")
        if self.security_enabled:
            reasons.append("Securite ATA deja active")
        if not self.methods:
            reasons.append("Aucune methode compatible")

        return tuple(reasons)


def parse_identify(text):
    """Parse English hdparm IDENTIFY output conservatively."""

    if not isinstance(text, str):
        raise TypeError("Texte ATA attendu")

    lines = text.lower().splitlines()
    security = set()
    in_security = False

    for raw in lines:
        line = raw.strip()

        if line == "security:":
            in_security = True
            continue

        if in_security:
            if raw and not raw[0].isspace():
                in_security = False
            else:
                security.add(line)

    def advertised(pattern):
        return any(
            re.search(pattern, line.strip())
            and not re.search(
                r"\b(?:not|unsupported|disabled)\b", line
            )
            for line in lines
        )

    def known_state(state):
        return (
            (state in security)
            != (f"not {state}" in security)
        )

    return ATACapabilities(
        security_supported=(
            "supported" in security
            and "not supported" not in security
        ),
        security_enabled="enabled" in security,
        locked="locked" in security,
        frozen="frozen" in security,
        enhanced_erase=(
            "supported: enhanced erase" in security
            and "not supported: enhanced erase" not in security
        ),
        sanitize_supported=advertised(
            r"\bsanitize feature set\b"
        ),
        block_erase=advertised(
            r"\bblock_erase_ext command\b"
        ),
        crypto_scramble=advertised(
            r"\bcrypto_scramble_ext command\b"
        ),
        overwrite=advertised(
            r"\boverwrite_ext command\b"
        ),
        security_known=all(
            known_state(s)
            for s in ("supported", "enabled", "locked", "frozen")
        ),
    )
