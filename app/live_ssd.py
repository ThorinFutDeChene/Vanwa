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
from ssd_preflight_error import SSDPreflightBlocked
from ata_physical import prepare_operation as prepare_ata
from nvme_backend import prepare_operation as prepare_nvme
from ata_recovery import ATARecoveryStore
from physical_dispatch import execute
from physical_result import validate
from native_methods import ATA_CLEAR_METHOD
from native_pending import NativePendingStore
from ata_clear_preflight import prepare_clear, ATAClearPlan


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

    if requested_method == ATA_CLEAR_METHOD:
        if disk.kind != "SSD":
            raise PermissionError("Logical CLEAR requires a SATA SSD")
        return prepare_clear(disk)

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

    if request["action"] not in ("prepare", "probe"):
        raise PermissionError("Preparation required")

    if request["method"] is not None and not isinstance(
        request["method"], str
    ):
        raise ValueError("Invalid requested method")

    disk = Disk(**request["disk"])
    probe_only = request["action"] == "probe"
    if probe_only and (disk.kind != "SSD" or request["method"] is not None):
        raise PermissionError("Read-only ATA probe required")

    guard.check()

    from diagnostic_journal import smart_snapshot, wire, exception_data
    wire("ssd.worker.preflight", device=disk.path, serial=disk.serial,
         capacity=disk.size, technology=disk.kind)
    if not probe_only:
        smart_snapshot(disk, "before")
    guard.check()

    try:
        try:
            if request["method"] == ATA_CLEAR_METHOD:
                if disk.kind != "SSD" or probe_only:
                    raise PermissionError("Explicit SATA CLEAR confirmation required")
                ATARecoveryStore(guard).assert_clear_safe(disk)
            plan = planner(disk, request["method"])
            if plan.method == ATA_CLEAR_METHOD:
                if request["method"] != ATA_CLEAR_METHOD or not isinstance(plan, ATAClearPlan) or probe_only:
                    raise PermissionError("Implicit logical CLEAR prohibited")
            elif request["method"] == ATA_CLEAR_METHOD:
                raise PermissionError("Requested CLEAR method changed")
            if not probe_only:
                try:
                    from ata_clear_history import assert_no_native_history
                    NativePendingStore(guard).assert_safe(disk)
                    if plan.method != ATA_CLEAR_METHOD:
                        if disk.kind=="SSD" and ATARecoveryStore(guard).has_pending():
                            raise PermissionError("ATA recovery record unresolved")
                        assert_no_native_history(guard,disk)
                except (OSError,ValueError) as problem:
                    wire("ssd.worker.recovery.refused","ERROR",exception=exception_data(problem,include_message=False))
                    raise SSDPreflightBlocked("SSD_RECOVERY_PENDING") from None
        except Exception as problem:
            if request["method"] != ATA_CLEAR_METHOD or disk.kind != "SSD":
                raise
            # This branch is before any prepared token. A closed code can
            # explicitly attest NO logical write; native exceptions and
            # post-confirmation failures retain the historical semantics.
            wire("ata.clear.preflight.refused", "ERROR", exception=exception_data(problem))
            raise SSDPreflightBlocked("ATA_CLEAR_REFUSED") from None
    except SSDPreflightBlocked as exc:
        # This is the only point that may describe "not started":
        # no token/plan has been sent and no execution is possible.
        wire("ssd.worker.exception", "ERROR", exception=exception_data(exc))
        emit({
            "type": "error",
            "error": "SSDPreflightBlocked",
            "blocked": exc.public(),
            "diagnostic": exception_data(exc, include_message=False),
        })
        return 1

    if probe_only:
        # A distinct protocol state: never emit an execution token, read an
        # execution message, or invoke the engine on this code path.
        guard.check()
        wire("ata.recheck.worker.checked", method=plan.method)
        emit({"type": "checked", "plan": asdict(plan)})
        return 0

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
    operation_done = threading.Event()

    def listen():
        try:
            message = read_message(source)
            if message != {"action": "cancel"}:
                wire("ssd.worker.input.unexpected", "ERROR", message=message)
                stop.set()
                return
            stop.set()
        except Exception as exc:
            if not operation_done.is_set():
                wire("ssd.worker.input.exception", "WARNING", exception=exception_data(exc))
                stop.set()

    threading.Thread(
        target=listen,
        name="vanwa-ssd-input",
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

    # A non-secret durable barrier is established before native execution.
    # Do not rely on the asynchronous GUI receiving a diagnostic event.
    pending=NativePendingStore(guard)
    marker=None
    pending.assert_safe(disk)
    if plan.method != ATA_CLEAR_METHOD:
        from ata_clear_history import assert_no_native_history
        if disk.kind=="SSD" and ATARecoveryStore(guard).has_pending():
            raise PermissionError("ATA recovery record unresolved")
        assert_no_native_history(guard,disk)
        marker=pending.begin(disk,plan)
        wire("ssd.worker.native.pending",method=plan.method)
    wire("ssd.worker.engine.start", method=plan.method, device=disk.path)
    try:
        result = executor(
            disk,
            expected_plan=plan,
            recovery_store=ATARecoveryStore(guard),
            progress=progress,
            cancelled=cancelled,
        )
    except BaseException:
        operation_done.set()
        smart_snapshot(disk, "after")
        guard.check()
        raise

    validate(result)
    if marker is not None and result.successful:
        pending.complete(disk,plan,marker,result)
        wire("ssd.worker.native.completion_recorded",method=plan.method)
    wire("ssd.worker.engine.result", "ERROR" if not result.successful else "INFO",
         state=result.state, method=result.method, detail=result.detail,
         elapsed=result.elapsed, confirmed=result.completion_confirmed)
    operation_done.set()
    emit({"type": "result", "result": result.to_dict()})
    smart_snapshot(disk, "after")
    guard.check()


def main():
    from diagnostic_journal import (
        WIRE, install_hooks, start_kernel_monitor, wire, exception_data,
    )

    output_lock = threading.Lock()

    def emit(message):
        with output_lock:
            print(
                json.dumps(message, allow_nan=False),
                flush=True,
            )

    token = WIRE.set(
        lambda packet: emit({"type": "diagnostic", "diagnostic": packet})
    )
    install_hooks()
    monitor = start_kernel_monitor()

    try:
        if os.geteuid() != 0 or not live_environment():
            raise PermissionError("Privileged Vanwa Live required")

        from live_comfort import check_sleep_policy
        issues = check_sleep_policy(True)
        if issues:
            wire("live.sleep_policy.unconfirmed", "ERROR", issues=issues)
            raise PermissionError("Protection antiveille Live non confirmee")
        wire("live.sleep_policy.worker_confirmed")

        guard = StorageGuard.capture(CERTIFICATE_ROOT)
        return run_session(
            sys.stdin,
            emit,
            guard=guard,
        ) or 0

    except Exception as exc:
        wire("ssd.worker.exception", "ERROR", exception=exception_data(exc))
        emit({
            "type": "error",
            "error": type(exc).__name__,
            "diagnostic": exception_data(exc, include_message=False),
        })
        return 1

    finally:
        monitor.stop()
        WIRE.reset(token)

if __name__ == "__main__":
    sys.exit(main())
