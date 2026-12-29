"""Read-only NVMe scope evidence collection."""

import re
import os
import stat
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


def native_json(command, controller, *options, controller_fd=None):
    # This helper is strictly read-only; commands and options are not supplied
    # by the UI. The actual collector uses a pinned controller descriptor.
    if not re.fullmatch(r"/dev/nvme[0-9]+", controller):
        raise PermissionError("Invalid controller path")
    allowed = ((command == "id-ctrl" and not options)
               or (command == "list-ns" and options in ((), ("--all",)))
               or (command == "id-ns" and len(options) == 1
                   and re.fullmatch(r"--namespace-id=[1-9][0-9]*", options[0])))
    if not allowed:
        raise PermissionError("Unsupported read-only command")
    target = controller if controller_fd is None else f"/proc/self/fd/{controller_fd}"
    from diagnostic_journal import trace_command
    result = trace_command(subprocess.run,
        ["/usr/sbin/nvme", command, target, *options, "-o", "json"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
        pass_fds=() if controller_fd is None else (controller_fd,),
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


def allocated_inventory(controller, identity, active, nsid, *, reader=None):
    if reader is None:
        reader = native_json
    try:
        return namespace_inventory(
            reader("list-ns", controller, "--all")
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


def controller_path(disk):
    if disk.kind != "NVMe" or disk.transport != "nvme":
        raise PermissionError("Unsupported NVMe target")

    match = re.fullmatch(
        r"/dev/(nvme[0-9]+)n[0-9]+",
        disk.path,
    )

    if match is None:
        raise PermissionError("Invalid NVMe namespace path")

    return "/dev/" + match.group(1)


def controller_descriptor(fd, controller):
    held = os.fstat(fd)
    current = os.stat(controller, follow_symlinks=False)
    if not stat.S_ISCHR(held.st_mode) or not stat.S_ISCHR(current.st_mode):
        raise PermissionError("NVMe character controller required")
    identity = (held.st_dev, held.st_ino, held.st_rdev)
    if identity != (current.st_dev, current.st_ino, current.st_rdev):
        raise PermissionError("NVMe controller node changed")
    kernel = (Path("/sys/class/nvme") / Path(controller).name / "dev").read_text(encoding="ascii").strip()
    if kernel != f"{os.major(held.st_rdev)}:{os.minor(held.st_rdev)}":
        raise PermissionError("NVMe controller kernel identity mismatch")
    return identity


def collect_once(disk, geometry, controller, reader, node_identity):
    authorize_probe(disk)

    identity = reader("id-ctrl", controller)
    capabilities = parse_controller(identity)
    ctrl_identity = controller_identity(identity, disk)

    serial = identity.get("sn")

    if not isinstance(serial, str):
        raise PermissionError("Missing controller serial")

    nsid = read_namespace_id(disk.path)

    active = namespace_inventory(
        reader("list-ns", controller)
    )

    allocated = allocated_inventory(
        controller, identity, active, nsid, reader=reader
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
    namespace = namespace_identity(reader("id-ns", controller, f"--namespace-id={nsid}"), disk, geometry)
    authorize_probe(disk)
    if validate_topology(disk, scope) != topology:
        raise PermissionError("NVMe topology changed")
    scope = replace(scope, identity_evidence=digest(ctrl_identity, namespace, scope, (topology, node_identity)))
    return NVMeEvidence(scope, capabilities)


def collect_evidence(disk, geometry):
    """Require two consistent observations before returning evidence.

    Evidence is not an exclusive device lock or an erasure authorization.
    """

    controller = controller_path(disk)
    authorize_probe(disk)
    fd = os.open(controller, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        node_identity = controller_descriptor(fd, controller)
        def check():
            if controller_descriptor(fd, controller) != node_identity:
                raise PermissionError("NVMe controller identity changed")
        def reader(command, path, *options):
            if path != controller:
                raise PermissionError("Unexpected controller read")
            check()
            try:
                return native_json(command, path, *options, controller_fd=fd)
            finally:
                check()
        first = collect_once(disk, geometry, controller, reader, node_identity)
        second = collect_once(disk, geometry, controller, reader, node_identity)
        check()
        if first != second:
            raise PermissionError("NVMe evidence changed")
        return second
    finally:
        os.close(fd)
