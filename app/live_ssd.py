"""Privileged SSD worker with explicit operation confirmation."""

import json
import os
import sys
import threading
import secrets

from dataclasses import asdict

sys.path.insert(0, "/opt/vanwa")

from core import Disk, fixtures, live_environment
from execution_guard import authorize_probe
from storage_guard import StorageGuard
from ssd_preflight import inspect_exclusive
from ata_physical import prepare_operation as prepare_ata
from nvme_backend import prepare_operation as prepare_nvme
from ata_recovery import ATARecoveryStore
from physical_dispatch import execute
from physical_result import validate


MAX_REQUEST = 16384
CERTIFICATE_ROOT = "/run/vanwa-data/certificat"


def read_message(stream):
    line = stream.readline(MAX_REQUEST + 1)

    if not line or len(line) > MAX_REQUEST:
        raise ValueError("Invalid worker request length")

    data = json.loads(line)

    if not isinstance(data, dict):
        raise ValueError("Invalid worker request")

    return data


def prepare(disk, requested_method=None):
    if disk in fixtures():
        raise PermissionError("Simulation device refused")

    if disk.kind not in ("SSD", "NVMe"):
        raise PermissionError("SSD target required")

    authorize_probe(disk)

    with inspect_exclusive(disk) as evidence:
        if disk.kind == "SSD":
            return prepare_ata(
                evidence, requested_method
            )

        return prepare_nvme(
            evidence, requested_method
        )


def run_session(
    source,
    emit,
    *,
    guard,
    planner=prepare,
    executor=execute,
):
    request = read_message(source)

    if set(request) != {
        "action",
        "disk",
        "method",
    }:
        raise ValueError("Unexpected preparation fields")

    if request["action"] != "prepare":
        raise PermissionError("Preparation required")

    if request["method"] is not None and not isinstance(
        request["method"], str
    ):
        raise ValueError("Invalid requested method")

    disk = Disk(**request["disk"])

    guard.check()

    plan = planner(disk, request["method"])

    token = secrets.token_hex(32)

    emit({
        "type": "prepared",
        "plan": asdict(plan),
        "confirmation_token": token,
    })

    confirmation = read_message(source)

    if confirmation == {"action": "cancel"}:
        emit({"type": "cancelled"})
        return

    if confirmation != {
        "action": "execute",
        "confirmation_token": token,
        "plan": asdict(plan),
    }:
        raise PermissionError("Invalid operation confirmation")

    guard.check()

    stop = threading.Event()

    def listen():
        try:
            message = read_message(source)

            if message != {"action": "cancel"}:
                stop.set()
                return

            stop.set()

        except Exception:
            stop.set()

    threading.Thread(
        target=listen,
        daemon=True,
    ).start()

    def cancelled():
        guard.check()
        return stop.is_set()

    def progress(percent, phase):
        emit({
            "type": "progress",
            "percent": percent,
            "phase": phase,
        })

    result = executor(
        disk,
        expected_plan=plan,
        recovery_store=ATARecoveryStore(guard),
        progress=progress,
        cancelled=cancelled,
    )

    validate(result)

    emit({
        "type": "result",
        "result": result.to_dict(),
    })


def main():
    if os.geteuid() != 0 or not live_environment():
        raise PermissionError("Privileged Vanwa Live required")

    guard = StorageGuard.capture(CERTIFICATE_ROOT)

    def emit(message):
        print(
            json.dumps(message, allow_nan=False),
            flush=True,
        )

    try:
        run_session(
            sys.stdin,
            emit,
            guard=guard,
        )

    except Exception as exc:
        # Do not expose native command arguments or credentials.
        emit({
            "type": "error",
            "error": type(exc).__name__,
        })
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
