"""Common physical engine dispatcher.

Not registered as an executable privileged worker.
"""

import os
import time

from core import live_environment, fixtures
from execution_guard import authorize_execution
from hdd_physical import execute_hdd
from ata_backend import execute_ata
from ata_clear import execute_clear
from native_methods import ATA_CLEAR_METHOD, ATA_CLEAR_VERIFICATION
from nvme_backend import execute_nvme
from physical_result import (
    PhysicalResult,
    from_native,
    validate,
)


def execute(
    disk,
    *,
    expected_plan=None,
    recovery_store=None,
    progress=lambda percent, phase: None,
    cancelled=lambda: False,
):
    if os.geteuid() != 0 or not live_environment():
        raise PermissionError("Privileged Vanwa Live required")

    if disk in fixtures():
        raise PermissionError("Simulation device refused")

    if disk.kind == "HDD":
        authorize_execution(disk)

        native = execute_hdd(
            disk, progress, cancelled
        )

        return validate(PhysicalResult(
            technology="HDD",
            method="HDD overwrite and full readback",
            capacity=disk.size,
            state=native.state,
            elapsed=native.elapsed,
            native_return_code=None,
            completion_confirmed=(
                native.state == "completed"
            ),
            verification_method="Full addressable readback",
            bytes_erased=native.written,
            bytes_verified=native.verified,
            detail=native.detail,
        ))

    if disk.kind not in ("SSD", "NVMe"):
        raise PermissionError("Unsupported technology")

    if expected_plan is None:
        raise PermissionError("Confirmed operation required")

    if disk.kind == "SSD" and expected_plan.method == ATA_CLEAR_METHOD:
        measured = execute_clear(disk, expected_plan, recovery_store=recovery_store,
                                 progress=progress, cancelled=cancelled)
        from hdd_measurements import measurements
        metrics = measurements(measured)
        if metrics["capacity"] != disk.size:
            raise ValueError("CLEAR target capacity mismatch")
        complete = (metrics["state"] == "completed" and
                    metrics["written"] == metrics["verified"] == disk.size)
        return validate(PhysicalResult(
            technology="SSD", method=ATA_CLEAR_METHOD, capacity=disk.size,
            state=metrics["state"], elapsed=metrics["elapsed"],
            native_return_code=None, completion_confirmed=complete,
            verification_method=ATA_CLEAR_VERIFICATION if complete else "",
            bytes_erased=metrics["written"],bytes_verified=metrics["verified"],
            detail=metrics["detail"],
        ))

    started = time.monotonic()

    if disk.kind == "SSD":
        native = execute_ata(
            disk,
            expected_plan,
            recovery_store=recovery_store,
            progress=progress,
            cancelled=cancelled,
        )

    else:
        native = execute_nvme(
            disk,
            expected_plan,
            progress=progress,
            cancelled=cancelled,
        )

    if native.plan != expected_plan:
        raise ValueError("Native result plan mismatch")

    return from_native(
        native,
        disk,
        time.monotonic() - started,
    )
