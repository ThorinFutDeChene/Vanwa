"""Non-destructive method selection policy."""

from dataclasses import dataclass
from ata import ATACapabilities
from nvme_caps import NVMeCapabilities


@dataclass(frozen=True)
class Decision:
    method: str = ""
    blockers: tuple = ()
    scope: str = ""
    simulation_only: bool = True

    @property
    def allowed(self):
        return bool(self.method) and not self.blockers


ATA_PRIORITY = (
    "ATA Sanitize Block Erase",
    "ATA Sanitize Crypto Scramble",
    "ATA Sanitize Overwrite",
    "ATA Enhanced Secure Erase",
    "ATA Secure Erase",
)

NVME_PRIORITY = (
    "NVMe Sanitize Block Erase",
    "NVMe Sanitize Crypto Erase",
    "NVMe Sanitize Overwrite",
    "NVMe Format User Data Erase",
    "NVMe Format Crypto Erase",
)


def select_method(disk, capabilities=None):
    """Select a simulation method, never authorize real erasure."""

    if disk.blocked:
        return Decision(blockers=(disk.blocked,))

    if disk.transport.lower() == "usb":
        return Decision(blockers=("USB protege",))

    if disk.size <= 0:
        return Decision(blockers=("Capacite invalide",))

    if (
        not disk.serial.strip()
        or disk.serial == "Non disponible"
        or not disk.major_minor
    ):
        return Decision(blockers=("Identite incomplete",))

    if disk.kind == "HDD":
        if disk.transport not in ("sata", "ata", "sas"):
            return Decision(
                blockers=("Transport HDD non qualifie",)
            )

        return Decision(
            method="Ecrasement integral + lecture de controle",
            scope="Fichier virtuel uniquement",
        )

    if disk.kind == "SSD":
        if disk.transport not in ("sata", "ata"):
            return Decision(
                blockers=("Transport ATA non qualifie",)
            )

        if not isinstance(capabilities, ATACapabilities):
            return Decision(
                blockers=("Capacites ATA absentes",)
            )

        priority = ATA_PRIORITY
        scope = "Support ATA fictif"

    elif disk.kind == "NVMe":
        if disk.transport != "nvme":
            return Decision(
                blockers=("Transport NVMe non qualifie",)
            )

        if not isinstance(capabilities, NVMeCapabilities):
            return Decision(
                blockers=("Capacites NVMe absentes",)
            )

        priority = NVME_PRIORITY
        scope = "Sous-systeme NVMe fictif"

    else:
        return Decision(
            blockers=("Technologie non qualifiee",)
        )

    if capabilities.blockers:
        return Decision(
            blockers=capabilities.blockers
        )

    method = next(
        (
            name for name in priority
            if name in capabilities.methods
        ),
        "",
    )

    if not method:
        return Decision(
            blockers=("Aucune methode compatible",)
        )

    return Decision(method=method, scope=scope)
