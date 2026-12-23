"""Read-only NVMe scope evidence collection."""

import json
import os
import re
import subprocess

from pathlib import Path
from dataclasses import dataclass

from execution_guard import authorize_probe
from nvme_caps import parse_controller, NVMeCapabilities
from nvme_scope import (
    NVMeScope,
    validate_scope,
    validate_namespace_ids,
)


@dataclass(frozen=True)
class NVMeEvidence:
    scope: NVMeScope
    capabilities: NVMeCapabilities


def native_json(*args):
    result = subprocess.run(
        ["nvme", *args, "-o", "json"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
        env={**os.environ, "LC_ALL": "C"},
    )
    data = json.loads(result.stdout)

    if not isinstance(data, dict):
        raise PermissionError("Invalid native response")

    return data


def namespace_inventory(data):
    if not isinstance(data, dict):
        raise PermissionError("Invalid namespace inventory")

    if "nsid_list" not in data:
        raise PermissionError("Missing namespace inventory")

    return validate_namespace_ids(data["nsid_list"])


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


def collect_once(disk):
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

    serial = identity.get("sn")

    if not isinstance(serial, str):
        raise PermissionError("Missing controller serial")

    nsid = read_namespace_id(disk.path)

    active = namespace_inventory(
        native_json("list-ns", controller)
    )

    allocated = namespace_inventory(
        native_json("list-ns", controller, "--all")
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

    authorize_probe(disk)

    return NVMeEvidence(scope, capabilities)


def collect_evidence(disk):
    """Require two consistent observations before returning evidence.

    Evidence is not an exclusive device lock or an erasure authorization.
    """

    first = collect_once(disk)
    second = collect_once(disk)

    if first != second:
        raise PermissionError("NVMe evidence changed")

    return second
