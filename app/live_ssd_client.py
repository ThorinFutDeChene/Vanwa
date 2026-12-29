"""Unprivileged SSD worker protocol client."""

import json
import subprocess
import threading
import re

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
    if not isinstance(plan, dict) or disk.kind not in ("SSD", "NVMe"):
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

    from native_methods import ATA_PRIORITY, NVME_PRIORITY, ATA_CLEAR_METHOD

    if plan.get("method") == ATA_CLEAR_METHOD:
        # CLEAR is never a native default or a read-only ATA recheck result.
        # It is accepted only after an explicit requested_method and a fresh
        # exact proof bound to this plan.
        if (disk.kind != "SSD" or disk.transport not in ("ata", "sata")
                or method != ATA_CLEAR_METHOD):
            raise PermissionError("Unexpected CLEAR downgrade")
        if set(plan) != {"path", "serial", "major_minor", "capacity", "method",
                        "logical_sector_size", "identity_evidence"}:
            raise PermissionError("Incomplete CLEAR plan")
        sector = plan["logical_sector_size"]
        evidence = plan["identity_evidence"]
        if (type(sector) is not int or sector not in (512, 4096)
                or type(plan["capacity"]) is not int or plan["capacity"] <= 0
                or plan["capacity"] % sector != 0
                or not isinstance(evidence, str) or re.fullmatch(r"[a-f0-9]{64}", evidence) is None):
            raise PermissionError("Invalid CLEAR proof")
    else:
        methods = ATA_PRIORITY if disk.kind == "SSD" else NVME_PRIORITY
        expected_fields = {"path", "serial", "major_minor", "capacity", "method"}
        if disk.kind == "NVMe":
            expected_fields |= {"controller", "nsid", "identity_evidence"}
            if not isinstance(plan.get("identity_evidence"), str) or re.fullmatch(r"[a-f0-9]{64}", plan["identity_evidence"]) is None:
                raise PermissionError("Invalid NVMe scope proof")
            match = re.fullmatch(r"/dev/(nvme[0-9]+)n[0-9]+", disk.path)
            if (match is None or plan.get("controller") != "/dev/" + match.group(1)
                    or type(plan.get("nsid")) is not int or not 1 <= plan["nsid"] < 0xffffffff):
                raise PermissionError("Invalid NVMe scope identity")
        if (plan.get("method") not in methods or set(plan) != expected_fields
                or type(plan["capacity"]) is not int):
            raise PermissionError("Unexpected native method or plan")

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
            and set(terminal) <= {"type", "error", "blocked", "diagnostic"}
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
    from native_methods import ATA_CLEAR_METHOD
    if requested_method == ATA_CLEAR_METHOD and (disk.kind != "SSD" or disk.transport not in ("ata", "sata")):
        raise PermissionError("ATA CLEAR requires SATA SSD")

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
                if not set(event) <= {"type", "error", "blocked", "diagnostic"}:
                    raise RuntimeError("SSD preparation failed: unexpected refusal fields")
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

        if plan["method"] == ATA_CLEAR_METHOD:
            diagnostic_event("ssd.clear.plan", method=plan["method"], capacity=plan["capacity"],
                             logical_sector_size=plan["logical_sector_size"],
                             identity_evidence_sha256=plan["identity_evidence"],
                             scope="addressable logical bytes", level="CLEAR")
        token = event["confirmation_token"]

        if (
            not isinstance(token, str)
            or re.fullmatch(r"[a-f0-9]{64}", token) is None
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

        if plan["method"] == ATA_CLEAR_METHOD:
            diagnostic_event("ssd.clear.confirmed", method=plan["method"], capacity=plan["capacity"],
                             identity_evidence_sha256=plan["identity_evidence"])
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

def execute_adaptive(disk, confirm, progress, cancelled, offer_clear, *, allow_clear=True):
    """Native-first; a separate, explicitly authorized CLEAR prepare only
    after a canonical pre-plan native refusal. No fallback after any start,
    progress, confirmation, ambiguous error, native result, or cancellation.

    The first execute() has already drained the worker and verified the
    refusal/exit code before SSDPreflightBlocked can be raised.
    """
    from native_methods import ATA_CLEAR_METHOD
    prepared_seen = False

    def native_confirm(plan):
        nonlocal prepared_seen
        prepared_seen = True
        return confirm(plan)

    def native_progress(percent, phase):
        nonlocal prepared_seen
        prepared_seen = True
        progress(percent, phase)

    try:
        return execute(disk, native_confirm, native_progress, cancelled)
    except SSDPreflightBlocked as blocked:
        # Even an erroneous caller/mock can't transform a post-plan refusal
        # into permission to reissue a destructive operation.
        if prepared_seen:
            raise RuntimeError("Native operation state unknown") from blocked
        if (allow_clear is not True or disk.kind != "SSD"
                or disk.transport not in ("ata", "sata")
                or blocked.code not in ("ATA_FROZEN", "ATA_NO_METHOD")
                or cancelled()):
            raise
        diagnostic_event("ssd.adaptive.clear_candidate", "WARNING", blocked=blocked.public(),
                         method=ATA_CLEAR_METHOD, level="CLEAR", state="not_admitted")
        accepted = offer_clear(blocked) is True
        diagnostic_event("ssd.adaptive.clear_objective", "WARNING", accepted=accepted,
                         method=ATA_CLEAR_METHOD, level="CLEAR")
        if not accepted:
            raise
        if cancelled():
            return None
        # The second session is a brand-new privileged prepare. It must
        # establish CLEAR eligibility and receive a separate plan consent.
        # Never retry it or select another method on any outcome.
        return execute(disk, confirm, progress, cancelled, requested_method=ATA_CLEAR_METHOD)
