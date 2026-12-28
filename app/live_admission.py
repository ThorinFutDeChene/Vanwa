"""GUI admission is advisory; the worker revalidates the target."""

from core import fixtures


NATIVE_BLOCKERS = {
    "",
    "Commande native non qualifiée",
    "Commande native non qualifiee",
}


def admissible(disk):
    if disk in fixtures():
        return False

    if (
        disk.size <= 0
        or not disk.serial.strip()
        or disk.serial == "Non disponible"
        or not disk.major_minor
    ):
        return False

    if disk.kind == "HDD":
        return (
            disk.transport in ("ata", "sata")
            and not disk.blocked
        )

    blockers = {
        reason.strip()
        for reason in disk.blocked.split(";")
        if reason.strip()
    }

    if disk.kind == "SSD":
        return (
            disk.transport in ("ata", "sata")
            and blockers <= NATIVE_BLOCKERS
        )

    if disk.kind == "NVMe":
        return (
            disk.transport == "nvme"
            and blockers <= NATIVE_BLOCKERS | {
                "Transport non qualifié",
                "Transport non qualifie",
            }
        )

    return False


def physical_method_label(disk):
    if not admissible(disk):
        return "Support non admissible"

    if disk.kind == "HDD":
        return "Ecrasement integral + lecture de controle"

    if disk.kind == "SSD":
        return "Natif prioritaire ; CLEAR sur accord si admissible"
    return "Methode native determinee par precontrole"
