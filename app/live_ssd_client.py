"""Unprivileged SSD worker protocol client."""

import json
import subprocess
import threading

from dataclasses import asdict
from math import isfinite

from core import live_environment, fixtures
from physical_result import PhysicalResult, validate


WORKER = [
    "/usr/bin/sudo",
    "-n",
    "/usr/bin/python3",
    "-I",
    "/opt/vanwa/live_ssd.py",
]


def send(proc, message):
    proc.stdin.write(
        json.dumps(message, allow_nan=False) + "\n"
    )
    proc.stdin.flush()


def receive(line):
    if not line or len(line) > 65536:
        raise RuntimeError("Invalid SSD worker response")

    event = json.loads(line)

    if not isinstance(event, dict):
        raise RuntimeError("Invalid SSD worker response")

    return event


def validate_plan(disk, plan, method):
    if not isinstance(plan, dict):
        raise ValueError("Invalid operation plan")

    for name in (
        "path",
        "serial",
        "major_minor",
    ):
        if plan.get(name) != getattr(disk, name):
            raise PermissionError("Worker target mismatch")

    if plan.get("capacity") != disk.size:
        raise PermissionError("Worker capacity mismatch")

    from policy import ATA_PRIORITY, NVME_PRIORITY

    methods = (
        ATA_PRIORITY if disk.kind == "SSD"
        else NVME_PRIORITY
    )

    if plan.get("method") not in methods:
        raise PermissionError("Unexpected native method")

    if method is not None and plan["method"] != method:
        raise PermissionError("Requested method changed")

    return plan


def validate_progress(event):
    percent = event["percent"]

    if percent is not None and (
        type(percent) not in (int, float)
        or not isfinite(percent)
        or not 0 <= percent <= 100
    ):
        raise ValueError("Invalid progress")

    if not isinstance(event["phase"], str):
        raise ValueError("Invalid progress phase")

    return percent, event["phase"]


def validate_result(disk, plan, payload):
    result = validate(
        PhysicalResult(**payload)
    )

    if (
        result.technology != disk.kind
        or result.capacity != disk.size
        or result.method != plan["method"]
    ):
        raise ValueError("Worker result mismatch")

    return result


def execute(
    disk,
    confirm,
    progress,
    cancelled,
    requested_method=None,
):
    if not live_environment() or disk in fixtures():
        raise PermissionError("Physical Live session required")

    if disk.kind not in ("SSD", "NVMe"):
        raise PermissionError("SSD target required")

    with subprocess.Popen(
        WORKER,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as proc:

        send(proc, {
            "action": "prepare",
            "disk": asdict(disk),
            "method": requested_method,
        })

        event = receive(proc.stdout.readline())

        if event.get("type") != "prepared":
            raise RuntimeError("SSD preparation failed")

        plan = validate_plan(
            disk,
            event["plan"],
            requested_method,
        )

        token = event["confirmation_token"]

        if (
            not isinstance(token, str)
            or len(token) != 64
        ):
            raise RuntimeError("Invalid confirmation token")

        if cancelled() or not confirm(plan) or cancelled():
            send(proc, {"action": "cancel"})

            event = receive(proc.stdout.readline())

            if (
                event.get("type") != "cancelled"
                or proc.wait() != 0
            ):
                raise RuntimeError("Worker cancellation failed")

            return None

        send(proc, {
            "action": "execute",
            "confirmation_token": token,
            "plan": plan,
        })

        done = threading.Event()

        def watch():
            while not done.wait(.2):
                if cancelled():
                    try:
                        send(proc, {"action": "cancel"})
                    except OSError:
                        pass

                    return

        watcher = threading.Thread(
            target=watch,
            daemon=True,
        )

        watcher.start()

        result = None

        try:
            for line in proc.stdout:
                event = receive(line)
                kind = event.get("type")

                if result is not None:
                    raise RuntimeError(
                        "Unexpected event after result"
                    )

                if kind == "progress":
                    progress(
                        *validate_progress(event)
                    )

                elif kind == "result":
                    result = validate_result(
                        disk, plan, event["result"]
                    )

                else:
                    raise RuntimeError(
                        "Native operation state unknown"
                    )

        finally:
            done.set()
            watcher.join()
            proc.stdin.close()

        if proc.wait() != 0 or result is None:
            raise RuntimeError(
                "Physical worker interrupted: state unknown"
            )

        return result
