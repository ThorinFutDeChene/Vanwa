"""Read-only NVMe scope evidence collection."""

import re
import subprocess

from pathlib import Path
from dataclasses import dataclass, replace
from nvme_namespace import strict_json, namespace_identity, controller_identity, digest

from execution_guard import authorize_probe
from nvme_caps import parse_controller, NVMeCapabilities, uint
from nvme_scope import (
    NVMeScope,
    validate_scope,
    validate_namespace_ids,
    validate_topology,
)


@dataclass(frozen=True)
class NVMeEvidence:
    scope: NVMeScope
    capabilities: NVMeCapabilities


def native_json(*args):
    from diagnostic_journal import trace_command
    result = trace_command(subprocess.run,
        ["/usr/sbin/nvme", *args, "-o", "json"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
    )
    if result.returncode or result.stderr.strip():
        raise PermissionError("Native NVMe interrogation failed")
    data = strict_json(result.stdout)

    if not isinstance(data, dict):
        raise PermissionError("Invalid native response")

    return data


def namespace_inventory(data):
    if not isinstance(data, dict):
        raise PermissionError("Invalid namespace inventory")

    if "nsid_list" not in data:
        raise PermissionError("Missing namespace inventory")

    values = data["nsid_list"]

    if not isinstance(values, (list, tuple)):
        raise PermissionError("Invalid namespace inventory")

    if all(type(value) is int for value in values):
        return validate_namespace_ids(values)

    if all(
        type(value) is dict and set(value) == {"nsid"}
        for value in values
    ):
        return validate_namespace_ids(
            [value["nsid"] for value in values]
        )

    raise PermissionError("Invalid namespace inventory format")


def allocated_inventory(controller, identity, active, nsid):
    try:
        return namespace_inventory(
            native_json("list-ns", controller, "--all")
        )
    except subprocess.CalledProcessError as exc:
        # Only the explicit unsupported-field response is eligible.
        responses = []
        for raw in (exc.stdout, exc.stderr):
            if not raw or not raw.strip():
                continue
            try:
                error = strict_json(raw)
            except (ValueError, TypeError):
                raise exc
            if not (isinstance(error, dict) and error.get("type") == "nvme"
                    and isinstance(error.get("error"), str)
                    and error["error"].startswith("Invalid Field in Command:")):
                raise exc
            responses.append(error)
        if not responses or any(response != responses[0] for response in responses):
            raise exc

        # NN bounds the valid NSIDs. With NN=1 and NSID=1
        # active, no additional valid namespace ID exists.
        if (
            uint(identity["oacs"], 16) & 0x08
            or uint(identity["nn"], 32) != 1
            or uint(identity.get("mnan", 0), 32) not in (0, 1)
            or active != (1,)
            or nsid != 1
        ):
            raise PermissionError(
                "Allocated namespace scope not established"
            ) from exc

        return (1,)


def read_namespace_id(path):
    name = Path(path).name
    value = (
        Path("/sys/class/block") / name / "nsid"
    ).read_text(encoding="ascii").strip()

    if not re.fullmatch(r"[0-9]+", value):
        raise PermissionError("Invalid kernel NSID")

    nsid = int(value)
    validate_namespace_ids([nsid])

    return nsid


def collect_once(disk, geometry):
    if disk.kind != "NVMe" or disk.transport != "nvme":
        raise PermissionError("Unsupported NVMe target")

    match = re.fullmatch(
        r"/dev/(nvme[0-9]+)n[0-9]+",
        disk.path,
    )

    if match is None:
        raise PermissionError("Invalid NVMe namespace path")

    controller = "/dev/" + match.group(1)

    authorize_probe(disk)

    identity = native_json("id-ctrl", controller)
    capabilities = parse_controller(identity)
    ctrl_identity = controller_identity(identity, disk)

    serial = identity.get("sn")

    if not isinstance(serial, str):
        raise PermissionError("Missing controller serial")

    nsid = read_namespace_id(disk.path)

    active = namespace_inventory(
        native_json("list-ns", controller)
    )

    allocated = allocated_inventory(
        controller, identity, active, nsid
    )

    scope = validate_scope(
        disk,
        capabilities,
        controller=controller,
        controller_serial=serial.strip(),
        namespace_id=nsid,
        active_ids=active,
        allocated_ids=allocated,
    )

    topology = validate_topology(disk, scope)
    namespace = namespace_identity(native_json("id-ns", controller, f"--namespace-id={nsid}"), disk, geometry)
    authorize_probe(disk)
    if validate_topology(disk, scope) != topology:
        raise PermissionError("NVMe topology changed")
    scope = replace(scope, identity_evidence=digest(ctrl_identity, namespace, scope, topology))
    return NVMeEvidence(scope, capabilities)


def collect_evidence(disk, geometry):
    """Require two consistent observations before returning evidence.

    Evidence is not an exclusive device lock or an erasure authorization.
    """

    first = collect_once(disk, geometry)
    second = collect_once(disk, geometry)

    if first != second:
        raise PermissionError("NVMe evidence changed")

    return second
