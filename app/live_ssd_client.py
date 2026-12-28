"""Unprivileged SSD worker protocol client."""

import json
import subprocess
import threading

from dataclasses import asdict
from math import isfinite

from core import live_environment, fixtures
from physical_result import PhysicalResult, validate
from ssd_preflight_error import SSDPreflightBlocked
from diagnostic_journal import event as diagnostic_event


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


def receive_response(stream):
    while True:
        event = receive(stream.readline())
        if event.get('type') != 'diagnostic':
            return event
        packet = event['diagnostic']
        diagnostic_event(packet['event'], packet['severity'], durable=packet.get('durable', True), **packet['data'])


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


def probe_ata(disk):
    """One bounded read-only worker session; no erase confirmation token."""
    if not live_environment() or disk in fixtures() or disk.kind != "SSD":
        raise PermissionError("Physical ATA Live session required")
    result = subprocess.run(
        WORKER, input=json.dumps({"action": "probe", "disk": asdict(disk), "method": None}, allow_nan=False) + "\n",
        text=True, capture_output=True, timeout=90,
    )
    terminal = None
    for line in result.stdout.splitlines():
        event = receive(line)
        if event.get("type") == "diagnostic":
            packet = event["diagnostic"]
            diagnostic_event(packet["event"], packet["severity"],
                             durable=packet.get("durable", True), **packet["data"])
            continue
        if terminal is not None:
            raise RuntimeError("Unexpected event after ATA probe")
        terminal = event
    if terminal is None:
        raise RuntimeError("No ATA probe response")
    if terminal.get("type") == "checked" and result.returncode == 0:
        if set(terminal) != {"type", "plan"}:
            raise RuntimeError("Unexpected ATA probe response fields")
        return validate_plan(disk, terminal["plan"], None)
    if (terminal.get("type") == "error" and terminal.get("error") == "SSDPreflightBlocked"
            and result.returncode == 1):
        raise SSDPreflightBlocked.from_public(terminal.get("blocked"), disk.kind)
    raise RuntimeError("ATA probe failed or state uncertain")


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

        event = receive_response(proc.stdout)
        diagnostic_event('ssd.worker.preparation', 'ERROR' if event.get('type') == 'error' else 'INFO',
                         response=event)

        if event.get("type") != "prepared":
            if event.get("type") == "error" and event.get("error") == "SSDPreflightBlocked":
                # Only a canonical, technology-matching refusal before plan
                # validation/confirmation can claim no native start.
                try:
                    blocked = SSDPreflightBlocked.from_public(
                        event.get("blocked"), disk.kind
                    )
                except ValueError:
                    raise RuntimeError("SSD preparation failed: invalid refusal") from None
                proc.stdin.close()
                for line in proc.stdout:
                    final_event = receive(line)
                    if final_event.get("type") != "diagnostic":
                        raise RuntimeError("Unexpected event after SSD preparation refusal")
                    packet = final_event["diagnostic"]
                    diagnostic_event(packet["event"], packet["severity"],
                                     durable=packet.get("durable", True), **packet["data"])
                if proc.wait() != 1:
                    raise RuntimeError("SSD preparation failed: invalid termination")
                raise blocked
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

            event = receive_response(proc.stdout)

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
                if kind == 'diagnostic':
                    packet = event['diagnostic']
                    diagnostic_event(packet['event'], packet['severity'], durable=packet.get('durable', True), **packet['data'])
                    continue
                if kind != "progress":
                    diagnostic_event('ssd.worker.response', 'ERROR' if kind == 'error' else 'INFO', response=event)

                if kind == "error" and result is not None:
                    diagnostic_event("ssd.worker.post_result_error", "WARNING",
                                     error=event.get("error"), diagnostic=event.get("diagnostic"))
                    continue

                if result is not None:
                    diagnostic_event("ssd.worker.event_after_result", "ERROR", event_type=kind)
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
