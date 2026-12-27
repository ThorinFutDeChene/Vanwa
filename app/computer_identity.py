"""Computer identity snapshot before disk processing."""

from core import pc_info
from uuid import UUID

FIELDS = (
    "Marque",
    "Modèle",
    "N° de série",
)

UNKNOWN = "Non disponible"

DEMO_IDENTITY = {
    "Marque": "Lenovo (fictif)",
    "Modèle": "ThinkPad (fictif)",
    "N° de série": "DEMO-PC",
}


def normalize_identity(data):
    """Normalize missing or unusable SMBIOS values."""

    if not isinstance(data, dict):
        data = {}

    result = {}

    invalid = {
        "",
        "none",
        "unknown",
        "not specified",
        "not available",
        "not applicable",
        "default string",
        "system serial number",
        "system manufacturer",
        "system product name",
        "to be filled by o.e.m.",
        "non disponible",
    }

    for field in FIELDS:
        value = data.get(field)

        if not isinstance(value, str):
            value = ""

        value = value.strip()

        if value.casefold() in invalid:
            value = UNKNOWN

        result[field] = value

    try:
        ident = UUID(str(data.get('UUID système', '')))
        if ident.int not in (0, (1 << 128) - 1):
            result['UUID système'] = str(ident)
    except (ValueError, TypeError):
        pass

    return result


def capture_identity(inventory, primaries, reader=None):
    """Capture identity once, before processing any support."""

    if not any(flag is True or flag is None for flag in primaries.values()):
        return {}

    if not inventory:
        return dict(DEMO_IDENTITY)

    if reader is None:
        reader = pc_info

    try:
        return normalize_identity(reader())
    except OSError:
        return normalize_identity({})


def identity_for_support(snapshot, primary):
    """Preserve legacy roles; None identifies the processing host for any disk."""

    if primary is not None and type(primary) is not bool:
        raise ValueError("Invalid system disk flag")

    if primary is False:
        return {}

    return normalize_identity(snapshot)
