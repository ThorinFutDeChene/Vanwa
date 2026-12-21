"""NVMe controller capability parser. No device access."""

from dataclasses import dataclass
import json


def uint(value, bits):
    if type(value) is int:
        number = value
    elif isinstance(value, str):
        value = value.strip()
        number = int(value, 16 if value.lower().startswith("0x") else 10)
    else:
        raise ValueError("Valeur numerique invalide")

    if not 0 <= number < (1 << bits):
        raise ValueError("Valeur hors limites")

    return number


@dataclass(frozen=True)
class NVMeCapabilities:
    known: bool = False
    sanitize_crypto: bool = False
    sanitize_block: bool = False
    sanitize_overwrite: bool = False
    format_supported: bool = False
    format_crypto: bool = False
    format_all_namespaces: bool = False
    erase_all_namespaces: bool = False
    namespace_count: int = 0

    @property
    def methods(self):
        if not self.known:
            return ()

        methods = []

        if self.sanitize_block:
            methods.append("NVMe Sanitize Block Erase")
        if self.sanitize_crypto:
            methods.append("NVMe Sanitize Crypto Erase")
        if self.sanitize_overwrite:
            methods.append("NVMe Sanitize Overwrite")

        if self.format_supported:
            methods.append("NVMe Format User Data Erase")

            if self.format_crypto:
                methods.append("NVMe Format Crypto Erase")

        return tuple(methods)

    @property
    def blockers(self):
        reasons = []

        if not self.known:
            reasons.append("Capacites NVMe inconnues")
        if not self.methods:
            reasons.append("Aucune methode compatible")
        if self.namespace_count < 1:
            reasons.append("Espaces de noms non identifies")

        return tuple(reasons)

    @property
    def scope_warning(self):
        return (
            "Portee controleur a verifier avant toute operation"
        )


def parse_controller(data):
    """Interpret raw Identify Controller capability fields."""

    try:
        if isinstance(data, str):
            data = json.loads(data)

        if not isinstance(data, dict):
            raise ValueError("Objet JSON attendu")

        sanicap = uint(data["sanicap"], 32)
        oacs = uint(data["oacs"], 16)
        fna = uint(data["fna"], 8)
        nn = uint(data["nn"], 32)

    except (ValueError, TypeError, KeyError):
        return NVMeCapabilities()

    return NVMeCapabilities(
        known=True,
        sanitize_crypto=bool(sanicap & 0x01),
        sanitize_block=bool(sanicap & 0x02),
        sanitize_overwrite=bool(sanicap & 0x04),
        format_supported=bool(oacs & 0x02),
        format_crypto=bool(fna & 0x04),
        format_all_namespaces=bool(fna & 0x01),
        erase_all_namespaces=bool(fna & 0x02),
        namespace_count=nn,
    )
