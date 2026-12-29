"""Conservative NVMe namespace scope validation.

Pure validation only. No device access or destructive commands.
"""

import re
from pathlib import Path
from dataclasses import dataclass

from nvme_caps import NVMeCapabilities


@dataclass(frozen=True)
class NVMeScope:
    controller: str
    namespace: str
    nsid: int
    serial: str
    major_minor: str
    identity_evidence: str = ""


def validate_namespace_ids(values):
    if not isinstance(values, (list, tuple)):
        raise PermissionError("Invalid namespace inventory")

    if any(
        type(value) is not int
        or not 1 <= value < 0xffffffff
        for value in values
    ):
        raise PermissionError("Invalid namespace identifier")

    if len(set(values)) != len(values):
        raise PermissionError("Duplicate namespace identifiers")

    return tuple(sorted(values))


def validate_scope(
    disk,
    capabilities,
    *,
    controller,
    controller_serial,
    namespace_id,
    active_ids,
    allocated_ids,
):
    """Validate supplied scope evidence without authorizing erasure."""

    if disk.kind != "NVMe" or disk.transport != "nvme":
        raise PermissionError("Unsupported NVMe target")

    match = re.fullmatch(
        r"/dev/(nvme[0-9]+)n[0-9]+",
        disk.path,
    )

    if match is None:
        raise PermissionError("Invalid namespace path")

    if controller != "/dev/" + match.group(1):
        raise PermissionError("Controller mismatch")

    if (
        not isinstance(capabilities, NVMeCapabilities)
        or not capabilities.known
        or capabilities.blockers
    ):
        raise PermissionError("Unknown controller capabilities")

    if capabilities.namespace_count != 1:
        raise PermissionError("Multiple or unknown namespaces")

    if (
        not disk.serial.strip()
        or disk.serial == "Non disponible"
        or controller_serial != disk.serial
    ):
        raise PermissionError("Controller identity mismatch")

    if (
        not re.fullmatch(r"[0-9]+:[0-9]+", disk.major_minor)
        or disk.size <= 0
    ):
        raise PermissionError("Incomplete namespace identity")

    if (
        type(namespace_id) is not int
        or not 1 <= namespace_id < 0xffffffff
    ):
        raise PermissionError("Invalid selected NSID")

    active = validate_namespace_ids(active_ids)
    allocated = validate_namespace_ids(allocated_ids)

    if active != (namespace_id,):
        raise PermissionError("Active namespace scope mismatch")

    if allocated != (namespace_id,):
        raise PermissionError("Allocated namespace scope mismatch")

    return NVMeScope(
        controller=controller,
        namespace=disk.path,
        nsid=namespace_id,
        serial=disk.serial,
        major_minor=disk.major_minor,
    )


def validate_topology(disk, scope, *, sysroot=Path("/sys")):
    """Reject fabrics, multipath and multiple controller topologies."""

    namespace = sysroot / "class/block" / Path(disk.path).name
    controller = (
        sysroot / "class/nvme" / Path(scope.controller).name
    )

    namespace = namespace.resolve(strict=True)
    controller = controller.resolve(strict=True)

    if controller not in namespace.parents:
        raise PermissionError("Namespace/controller mismatch")

    if (
        (controller / "transport")
        .read_text().strip() != "pcie"
    ):
        raise PermissionError("Only local PCIe NVMe supported")

    nqn = (controller / "subsysnqn").read_text().strip()

    if not nqn:
        raise PermissionError("Missing subsystem identity")

    matches = []

    for candidate in (sysroot / "class/nvme").iterdir():
        if not re.fullmatch(r"nvme[0-9]+", candidate.name):
            continue

        candidate_nqn = (
            candidate / "subsysnqn"
        ).read_text().strip()

        if candidate_nqn == nqn:
            matches.append(candidate.resolve(strict=True))

    if matches != [controller]:
        raise PermissionError("Multiple NVMe controllers detected")

    return (str(controller), str(namespace), nqn)
