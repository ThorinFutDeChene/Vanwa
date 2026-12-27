"""Read-only native SSD capability discovery."""

import os
import re
import subprocess

from ata import parse_identify
from nvme_caps import parse_controller
from execution_guard import authorize_probe
from core import fixtures


def probe_capabilities(disk):
    """Discover physical capabilities without modifying the device."""

    if disk in fixtures():
        raise PermissionError("Simulation device refused")

    if disk.kind == "SSD":
        if disk.transport not in ("ata", "sata"):
            raise PermissionError("Unsupported ATA transport")

        if not re.fullmatch(r"/dev/sd[a-z]+", disk.path):
            raise PermissionError("Invalid ATA device path")

        command = ["hdparm", "-I", disk.path]
        parser = parse_identify

    elif disk.kind == "NVMe":
        if disk.transport != "nvme":
            raise PermissionError("Unsupported NVMe transport")

        if not re.fullmatch(r"/dev/nvme[0-9]+n[0-9]+", disk.path):
            raise PermissionError("Invalid NVMe namespace path")

        command = ["nvme", "id-ctrl", disk.path, "-o", "json"]
        parser = parse_controller

    else:
        raise ValueError("Unsupported SSD technology")

    authorize_probe(disk)

    from diagnostic_journal import trace_command
    result = trace_command(subprocess.run,
        command,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
        env={**os.environ, "LC_ALL": "C"},
    )

    authorize_probe(disk)

    return parser(result.stdout)
