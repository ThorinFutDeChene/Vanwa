"""Independent pre-execution safety checks."""

from core import discover, fixtures, live_environment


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
