"""Read-only identification of protected Vanwa media."""

from dataclasses import dataclass
import re


PROTECTED_LABELS = frozenset({
    "VANWA",
    "VANWA_DATA",
    "TDE_DATA",
})

BOOT_MOUNTS = frozenset({
    "/run/live/medium",
    "/lib/live/mount/medium",
})

DATA_MOUNTS = frozenset({
    "/run/vanwa-data",
    "/run/thorinux-data",
})

DEVICE_ID = re.compile(r"[0-9]+:[0-9]+")


@dataclass(frozen=True)
class Protection:
    protected_ids: frozenset
    boot_ids: frozenset
    data_ids: frozenset
    blockers: tuple

    @property
    def allowed(self):
        return not self.blockers

    def protects(self, major_minor):
        return major_minor in self.protected_ids


def normalize_label(value):
    return str(value or "").strip().upper()


def valid_id(value):
    return (
        isinstance(value, str)
        and DEVICE_ID.fullmatch(value) is not None
    )


def descendants(node):
    yield node

    for child in node.get("children") or []:
        yield from descendants(child)


def identify_protection(tree, *, live=False):
    """Identify whole disks, never individual partitions."""

    protected = set()
    boot = set()
    data = set()
    blockers = []

    for disk in tree.get("blockdevices") or []:
        if disk.get("type") != "disk":
            continue

        disk_id = disk.get("maj:min")
        labelled = False
        boot_found = False
        data_found = False

        for node in descendants(disk):
            labels = {
                normalize_label(node.get("label")),
                normalize_label(node.get("partlabel")),
            }

            if labels & PROTECTED_LABELS:
                labelled = True

            mounts = set(
                node.get("mountpoints") or []
            )

            if mounts & BOOT_MOUNTS:
                boot_found = True

            if mounts & DATA_MOUNTS:
                data_found = True

        if not (
            labelled or boot_found or data_found
        ):
            continue

        if not valid_id(disk_id):
            blockers.append(
                "Support Vanwa sans identifiant système fiable"
            )
            continue

        protected.add(disk_id)

        if boot_found:
            boot.add(disk_id)

        if data_found:
            data.add(disk_id)

    if live:
        if len(boot) != 1:
            blockers.append(
                "Support physique de démarrage "
                "absent ou ambigu"
            )

        if len(data) != 1:
            blockers.append(
                "Support physique des rapports "
                "absent ou ambigu"
            )

        if boot and data and boot != data:
            blockers.append(
                "Démarrage et rapports sur des "
                "supports physiques différents"
            )

    return Protection(
        protected_ids=frozenset(protected),
        boot_ids=frozenset(boot),
        data_ids=frozenset(data),
        blockers=tuple(dict.fromkeys(blockers)),
    )
