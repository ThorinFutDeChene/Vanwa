"""Physical HDD overwrite and full readback, restricted to Vanwa Live."""

import os
import fcntl
import time

from hdd_preflight import inspect_exclusive, verify_hdd_target, verify_hdd_capacity
from hdd_engine import HDDResult

BLKFLSBUF = 0x1261
CHUNK = 4 * 1024 * 1024


def overwrite_descriptor(fd, evidence, progress, cancelled=lambda: False, *,
                         check_target=lambda: None, final_check=lambda: None,
                         event_prefix="hdd", logical=False):
    """Common full addressable overwrite on an already authorized descriptor.

    This internal primitive owns no device path or authorization. Callers must
    acquire and continuously validate their exclusive device descriptor. Tests
    exercise regular files only with injected cache-flush behavior.
    """
    from diagnostic_journal import wire, exception_data
    result = HDDResult(evidence["capacity"])
    started = time.monotonic()
    size = evidence["capacity"]
    sector = evidence["logical_sector_size"]
    zeros = bytes(CHUNK)
    phase = "preflight"
    last_check = started

    def checked(force=False):
        nonlocal last_check
        now = time.monotonic()
        if force or now - last_check >= 1:
            check_target()
            last_check = now

    def trace(name, severity="INFO", **fields):
        wire(event_prefix + "." + name, severity, **fields)

    try:
        # Exact capacity and target proof acquired by caller before entry.
        if type(size) is not int or size <= 0 or sector not in (512,4096) or size % sector or CHUNK % sector:
            raise PermissionError("Invalid overwrite geometry")
        checked(True)
        phase = "write"
        phase_started = time.monotonic_ns()
        chunk_index = 0
        trace("phase.start", phase=phase, capacity=size,
              chunk_size=CHUNK, logical_sector_size=sector)
        while result.written < size:
            checked()
            if cancelled():
                phase = "sync"
                checked(True)
                os.fsync(fd)
                result.state = "cancelled"
                result.detail = "Ecrasement interrompu"
                return result
            offset = result.written
            length = min(CHUNK, size - result.written)
            chunk_started = time.monotonic_ns()
            count = os.pwrite(fd, zeros[:length], offset)
            chunk_elapsed = time.monotonic_ns() - chunk_started
            chunk_index += 1
            if type(count) is not int or count <= 0 or count > length or count % sector:
                trace("write.invalid_result", "ERROR", chunk_index=chunk_index,
                      offset=offset, requested_bytes=length, actual_bytes=count,
                      elapsed_ns=chunk_elapsed, completed_bytes=result.written)
                raise OSError("Ecriture incomplete ou non alignee")
            result.written += count
            trace("io.chunk", durable=False, phase="write", chunk_index=chunk_index,
                  offset=offset, requested_bytes=length, actual_bytes=count,
                  elapsed_ns=chunk_elapsed, completed_bytes=result.written,
                  total_bytes=size)
            progress(49 * result.written / size, "Ecrasement logique" if logical else "Ecrasement physique")

        trace("phase.end", phase="write", completed_bytes=result.written, total_bytes=size,
              elapsed_ns=time.monotonic_ns() - phase_started)
        phase = "sync"
        checked(True)
        sync_started = time.monotonic_ns()
        trace("sync.start", completed_bytes=result.written)
        os.fsync(fd)
        trace("sync.fsync.complete", elapsed_ns=time.monotonic_ns() - sync_started)
        flush_started = time.monotonic_ns()
        fcntl.ioctl(fd, BLKFLSBUF)
        trace("sync.cache_flush.complete", elapsed_ns=time.monotonic_ns() - flush_started)
        trace("sync.complete", elapsed_ns=time.monotonic_ns() - sync_started)
        checked(True)

        phase = "verify"
        phase_started = time.monotonic_ns()
        chunk_index = 0
        trace("phase.start", phase=phase, capacity=size,
              chunk_size=CHUNK, logical_sector_size=sector)
        while result.verified < size:
            checked()
            if cancelled():
                result.state = "cancelled"
                result.detail = "Verification interrompue"
                return result
            offset = result.verified
            length = min(CHUNK, size - result.verified)
            chunk_started = time.monotonic_ns()
            data = os.pread(fd, length, offset)
            chunk_elapsed = time.monotonic_ns() - chunk_started
            chunk_index += 1
            if data != zeros[:length]:
                trace("verification.mismatch", "ERROR", chunk_index=chunk_index,
                      offset=offset, requested_bytes=length, actual_bytes=len(data),
                      elapsed_ns=chunk_elapsed, completed_bytes=result.verified,
                      total_bytes=size)
                raise OSError(f"Verification incorrecte a {offset}")
            result.verified += length
            trace("io.chunk", durable=False, phase="verify", chunk_index=chunk_index,
                  offset=offset, requested_bytes=length, actual_bytes=len(data),
                  elapsed_ns=chunk_elapsed, completed_bytes=result.verified,
                  total_bytes=size)
            progress(50 + 49 * result.verified / size,
                     "Relecture logique integrale" if logical else "Verification physique")
        trace("phase.end", phase="verify", completed_bytes=result.verified,
              total_bytes=size, elapsed_ns=time.monotonic_ns() - phase_started)
        checked(True)
        final_check()
        if cancelled():
            result.state = "cancelled"
            result.detail = "Verification interrompue"
            return result
        result.state = "completed"
        result.detail = ("CLEAR : écrasement synchronisé et relecture intégrale de la capacité logique adressable ; "
                         "zones réservées, remappées et non accessibles hors garantie."
                         if logical else "Ecrasement et relecture de toute la capacite adressable, HPA et DCO exclus")
    except Exception as exc:
        trace("engine.exception", "ERROR", phase=phase, written=result.written,
              verified=result.verified, capacity=result.capacity, write_errors=result.write_errors,
              sync_errors=result.sync_errors, verification_errors=result.verification_errors,
              exception=exception_data(exc, include_message=not logical))
        result.state = "failed"
        result.detail = ("CLEAR non confirmé : écrasement, synchronisation ou relecture/identité incomplets."
                         if logical else str(exc))
        if phase == "write":
            result.write_errors += 1
        elif phase == "sync":
            result.sync_errors += 1
        elif phase == "verify":
            result.verification_errors += 1
    finally:
        result.elapsed = time.monotonic() - started
    return result


def execute_hdd(disk, progress, cancelled=lambda: False):
    from diagnostic_journal import wire, exception_data
    result = HDDResult(disk.size)
    started = time.monotonic()
    try:
        if os.geteuid() != 0:
            raise PermissionError("Privileges insuffisants")
        with inspect_exclusive(disk, writable=True) as (fd, evidence):
            wire("hdd.preflight.evidence", evidence=evidence)
            result = overwrite_descriptor(
                fd, evidence, progress, cancelled,
                check_target=lambda: verify_hdd_target(fd, disk, evidence),
                final_check=lambda: verify_hdd_capacity(fd, disk, evidence),
            )
    except Exception as exc:
        wire("hdd.engine.exception", "ERROR", phase="preflight", written=result.written,
             verified=result.verified, capacity=result.capacity, write_errors=result.write_errors,
             sync_errors=result.sync_errors, verification_errors=result.verification_errors,
             exception=exception_data(exc))
        result.state = "failed"
        result.detail = str(exc)
    finally:
        result.elapsed = time.monotonic() - started
    return result
