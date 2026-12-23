"""Independent pre-execution safety checks."""

from core import discover, fixtures, live_environment


def authorize_probe(disk):
    """Authorize read-only SSD interrogation, never erasure."""
    if disk in fixtures():
        raise PermissionError("Simulation device refused")

    if (disk.kind, disk.transport) not in (
        ("SSD", "sata"),
        ("SSD", "ata"),
        ("NVMe", "nvme"),
    ):
        raise PermissionError("Unsupported SSD transport")

    if (
        not disk.serial.strip()
        or disk.serial == "Non disponible"
        or not disk.major_minor
        or disk.size <= 0
    ):
        raise PermissionError("Incomplete device identity")

    allowed = {"Commande native non qualifiee",
               "Commande native non qualifiée"}

    if disk.kind == "NVMe":
        allowed.update({
            "Transport non qualifie",
            "Transport non qualifié",
        })

    def verify_blockers(candidate):
        blockers = {
            reason.strip()
            for reason in candidate.blocked.split(";")
            if reason.strip()
        }
        if blockers - allowed:
            raise PermissionError("Protected or busy device")

    verify_blockers(disk)

    matches = [
        candidate for candidate in discover()
        if candidate.major_minor == disk.major_minor
    ]

    if len(matches) != 1:
        raise PermissionError("Missing or ambiguous device")

    candidate = matches[0]
    verify_blockers(candidate)

    for field in (
        "path", "major_minor", "brand", "model",
        "serial", "size", "kind", "transport",
    ):
        if getattr(candidate, field) != getattr(disk, field):
            raise PermissionError(
                "Device identity changed: " + field
            )


def authorize_execution(disk):
    """Reject protected, missing or changed devices."""

    if disk.blocked:
        raise PermissionError(
            "Support interdit : " + disk.blocked
        )

    if str(disk.transport).lower() == "usb":
        raise PermissionError(
            "Support USB protégé"
        )

    # Only exact, known fixtures may bypass physical discovery.
    if disk in fixtures():
        try:
            live = live_environment()
        except OSError as exc:
            raise PermissionError(
                "Environnement d'exécution non identifiable"
            ) from exc

        if live:
            raise PermissionError(
                "Supports fictifs interdits en session Live"
            )

        return

    try:
        current = discover()
    except Exception as exc:
        raise PermissionError(
            "Impossible de vérifier la sécurité "
            "du support"
        ) from exc

    matches = [
        candidate
        for candidate in current
        if candidate.major_minor == disk.major_minor
    ]

    if len(matches) != 1:
        raise PermissionError(
            "Support absent, protégé ou ambigu"
        )

    candidate = matches[0]

    if candidate.blocked:
        raise PermissionError(
            "Support désormais interdit : "
            + candidate.blocked
        )

    fields = (
        "path",
        "major_minor",
        "brand",
        "model",
        "serial",
        "size",
        "kind",
        "transport",
    )

    for field in fields:
        if getattr(candidate, field) != getattr(disk, field):
            raise PermissionError(
                "Identité du support modifiée : "
                + field
            )

    if not candidate.serial:
        raise PermissionError(
            "Numéro de série absent"
        )
