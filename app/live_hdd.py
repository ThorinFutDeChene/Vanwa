"""Privileged HDD worker; JSON protocol, no shell or arbitrary command."""
import json
import os
import sys
import threading
from dataclasses import asdict
sys.path.insert(0, "/opt/vanwa")
from core import Disk, live_environment
from certificates import validate_destination
from storage_guard import StorageGuard
from hdd_physical import execute_hdd


def main():
    if os.geteuid() != 0:
        raise PermissionError("Privileges root requis")

    from diagnostic_journal import (
        WIRE, install_hooks, start_kernel_monitor, smart_snapshot,
        exception_data, wire,
    )

    output_lock = threading.Lock()

    def emit(message):
        with output_lock:
            print(json.dumps(message, allow_nan=False), flush=True)

    token = WIRE.set(
        lambda packet: emit({"diagnostic": packet})
    )
    install_hooks()
    monitor = start_kernel_monitor()

    try:
        if not live_environment():
            raise PermissionError("Vanwa Live requis")

        from live_comfort import check_sleep_policy
        issues = check_sleep_policy(True)
        if issues:
            wire("live.sleep_policy.unconfirmed", "ERROR", issues=issues)
            raise PermissionError("Protection antiveille Live non confirmee")
        wire("live.sleep_policy.worker_confirmed")

        request = json.loads(sys.stdin.readline(16384))
        if not isinstance(request, dict):
            raise ValueError("Requete HDD invalide")
        disk = Disk(**request)

        root = "/run/vanwa-data/certificat"
        validate_destination(root)
        guard = StorageGuard.capture(root)

        smart_snapshot(disk, "before")
        guard.check()

        stop = threading.Event()
        engine_done = threading.Event()

        def listen():
            try:
                line = sys.stdin.readline()
                if not line and not engine_done.is_set():
                    wire("hdd.worker.input_eof", "WARNING", phase="physical_engine")
                elif line and line.strip() != "cancel":
                    wire("hdd.worker.input_unexpected", "ERROR", message=line[:128])
            except Exception as exc:
                wire("hdd.worker.input_exception", "ERROR", exception=exception_data(exc))
            finally:
                stop.set()

        threading.Thread(target=listen, name="vanwa-hdd-input", daemon=True).start()

        def cancelled():
            guard.check()
            return stop.is_set()

        def progress(percent, phase):
            emit({"progress": percent, "phase": phase})

        wire("hdd.worker.engine.start", device=disk.path, serial=disk.serial,
             capacity=disk.size, technology=disk.kind)
        result = execute_hdd(disk, progress, cancelled)
        engine_done.set()
        wire("hdd.worker.engine.result", "ERROR" if result.state != "completed" else "INFO",
             state=result.state, written=result.written, verified=result.verified,
             write_errors=result.write_errors, sync_errors=result.sync_errors,
             verification_errors=result.verification_errors, elapsed=result.elapsed)
        # Publish the measured physical result before optional postflight probes.
        # A later diagnostic/USB error must not discard a completed 4-hour result.
        emit({"result": asdict(result)})
        smart_snapshot(disk, "after")
        guard.check()

    except Exception as exc:
        wire("hdd.worker.exception", "ERROR", exception=exception_data(exc))
        emit({"diagnostic_error": exception_data(exc)})
        raise

    finally:
        monitor.stop()
        WIRE.reset(token)

if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(1)
