"""Stable, safe public reasons for refusal *before* native execution.

The wire protocol conveys only fixed codes and canonical reason strings.
Arbitrary exception messages (which can contain device/security secrets) are
never used as UI-facing reasons or elevated into a preflight refusal.
"""
from types import MappingProxyType

_REASONS = MappingProxyType({
    "ATA_SECURITY_UNKNOWN": "État de sécurité ATA inconnu ou contradictoire : effacement natif non démarré.",
    "ATA_LOCKED": "SSD verrouillé : effacement natif non démarré.",
    "ATA_FROZEN": "SSD gelé : effacement natif non démarré.",
    "ATA_SECURITY_ENABLED": "Sécurité ATA déjà active : effacement natif non démarré.",
    "ATA_COUNT_EXPIRED": "Compteur de sécurité ATA expiré : effacement natif non démarré.",
    "ATA_NO_METHOD": "Aucune méthode ATA compatible : effacement natif non démarré.",
    "ATA_SANITIZE_EVIDENCE": "Preuve ATA Sanitize inconnue ou contradictoire : effacement natif non démarré.",
    "ATA_SANITIZE_NOT_IDLE": "ATA Sanitize non disponible à l’état initial : effacement natif non démarré.",
    "ATA_CLEAR_REFUSED": "Précontrôle CLEAR refusé : effacement logique non démarré. Identité, capacité ou état natif non confirmé (voir diagnostic).",
    "NVME_CAPABILITIES_UNKNOWN": "Capacités NVMe inconnues : effacement natif non démarré.",
    "NVME_NAMESPACE_UNKNOWN": "Espaces de noms NVMe non identifiés : effacement natif non démarré.",
    "NVME_NO_METHOD": "Aucune méthode NVMe compatible : effacement natif non démarré.",
    "SSD_RECOVERY_PENDING": "Une opération native antérieure reste indéterminée ou ses preuves sont indisponibles : aucun nouvel effacement démarré.",
    "SSD_PREFLIGHT_REFUSED": "Précontrôle de sécurité refusé : effacement natif non démarré.",
})


class SSDPreflightBlocked(PermissionError):
    phase = "preflight"

    def __init__(self, code):
        if not isinstance(code, str) or code not in _REASONS:
            raise ValueError("Invalid SSD preflight refusal code")
        self.code = code
        self.reason = _REASONS[code]
        super().__init__(self.reason)

    def public(self):
        return {"code": self.code, "phase": self.phase, "reason": self.reason}

    @classmethod
    def from_public(cls, payload, technology):
        """Refuse unexpected/forged metadata; accept only canonical reasons."""
        if not isinstance(payload, dict) or set(payload) != {"code", "phase", "reason"}:
            raise ValueError("Invalid SSD preflight refusal")
        problem = cls(payload["code"])
        if payload != problem.public():
            raise ValueError("Mismatching SSD preflight refusal")
        if (
            technology not in ("SSD", "NVMe")
            or (problem.code.startswith("ATA_") and technology != "SSD")
            or (problem.code.startswith("NVME_") and technology != "NVMe")
        ):
            raise ValueError("Mismatching SSD refusal technology")
        return problem


def classify(capabilities, technology):
    """Classify a known capability refusal without trusting free text."""
    from ata import ATACapabilities
    from nvme_caps import NVMeCapabilities

    if technology == "SSD" and isinstance(capabilities, ATACapabilities):
        if not capabilities.security_known:
            code = "ATA_SECURITY_UNKNOWN"
        elif capabilities.locked:
            code = "ATA_LOCKED"
        elif capabilities.security_enabled:
            code = "ATA_SECURITY_ENABLED"
        elif capabilities.security_count_expired is True:
            code = "ATA_COUNT_EXPIRED"
        elif capabilities.frozen:
            code = "ATA_FROZEN"
        elif not capabilities.methods:
            code = "ATA_NO_METHOD"
        else:
            code = "SSD_PREFLIGHT_REFUSED"
    elif technology == "NVMe" and isinstance(capabilities, NVMeCapabilities):
        if not capabilities.known:
            code = "NVME_CAPABILITIES_UNKNOWN"
        elif capabilities.namespace_count < 1:
            code = "NVME_NAMESPACE_UNKNOWN"
        elif not capabilities.methods:
            code = "NVME_NO_METHOD"
        else:
            code = "SSD_PREFLIGHT_REFUSED"
    else:
        code = "SSD_PREFLIGHT_REFUSED"
    return SSDPreflightBlocked(code)
