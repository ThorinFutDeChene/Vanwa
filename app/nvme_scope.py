"""Conservative NVMe namespace scope validation.

Pure validation only. No device access or destructive commands.
"""

import re
from dataclasses import dataclass

from nvme_caps import NVMeCapabilities


@dataclass(frozen=True)
class NVMeScope:
    controller: str
    namespace: str
    nsid: int
    serial: str
    major_minor: str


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
