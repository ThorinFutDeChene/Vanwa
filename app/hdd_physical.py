"""Physical HDD overwrite and full readback, restricted to Vanwa Live."""

import os
import fcntl
import time

from hdd_preflight import inspect_exclusive
from hdd_engine import HDDResult

BLKFLSBUF = 0x1261
CHUNK = 4 * 1024 * 1024


def execute_hdd(disk, progress, cancelled=lambda: False):
    result = HDDResult(disk.size)
    started = time.monotonic()
    phase = "preflight"

    try:
        if os.geteuid() != 0:
            raise PermissionError("Privileges insuffisants")

        with inspect_exclusive(disk, writable=True) as (fd, evidence):
            from diagnostic_journal import wire
            wire("hdd.preflight.evidence", evidence=evidence)
            size = evidence["capacity"]
            sector = evidence["logical_sector_size"]
            zeros = bytes(CHUNK)

            phase = "write"
            phase_started = time.monotonic_ns()
            chunk_index = 0
            wire("hdd.phase.start", phase=phase, capacity=size,
                 chunk_size=CHUNK, logical_sector_size=sector)

            while result.written < size:
                if cancelled():
                    phase = "sync"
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

                if count <= 0 or count > length or count % sector:
                    wire("hdd.write.invalid_result", "ERROR", chunk_index=chunk_index,
                         offset=offset, requested_bytes=length, actual_bytes=count,
                         elapsed_ns=chunk_elapsed, completed_bytes=result.written)
                    raise OSError("Ecriture incomplete ou non alignee")

                result.written += count
                wire("hdd.io.chunk", durable=False, phase="write", chunk_index=chunk_index,
                     offset=offset, requested_bytes=length, actual_bytes=count,
                     elapsed_ns=chunk_elapsed, completed_bytes=result.written,
                     total_bytes=size)
                progress(
                    49 * result.written / size,
                    "Ecrasement physique"
                )

            wire("hdd.phase.end", phase="write", completed_bytes=result.written,
                 total_bytes=size, elapsed_ns=time.monotonic_ns() - phase_started)

            phase = "sync"
            sync_started = time.monotonic_ns()
            wire("hdd.sync.start", completed_bytes=result.written)
            os.fsync(fd)
            wire("hdd.sync.fsync.complete", elapsed_ns=time.monotonic_ns() - sync_started)
            flush_started = time.monotonic_ns()
            fcntl.ioctl(fd, BLKFLSBUF)
            wire("hdd.sync.cache_flush.complete", elapsed_ns=time.monotonic_ns() - flush_started)
            wire("hdd.sync.complete", elapsed_ns=time.monotonic_ns() - sync_started)

            phase = "verify"
            phase_started = time.monotonic_ns()
            chunk_index = 0
            wire("hdd.phase.start", phase=phase, capacity=size,
                 chunk_size=CHUNK, logical_sector_size=sector)

            while result.verified < size:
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
                    wire("hdd.verification.mismatch", "ERROR", chunk_index=chunk_index,
                         offset=offset, requested_bytes=length, actual_bytes=len(data),
                         elapsed_ns=chunk_elapsed, completed_bytes=result.verified,
                         total_bytes=size)
                    raise OSError(
                        f"Verification incorrecte a {offset}"
                    )

                result.verified += length
                wire("hdd.io.chunk", durable=False, phase="verify", chunk_index=chunk_index,
                     offset=offset, requested_bytes=length, actual_bytes=len(data),
                     elapsed_ns=chunk_elapsed, completed_bytes=result.verified,
                     total_bytes=size)
                progress(
                    50 + 49 * result.verified / size,
                    "Verification physique"
                )

            wire("hdd.phase.end", phase="verify", completed_bytes=result.verified,
                 total_bytes=size, elapsed_ns=time.monotonic_ns() - phase_started)
            if cancelled():
                result.state = "cancelled"
                result.detail = "Verification interrompue"
                return result
            result.state = "completed"
            result.detail = (
                "Ecrasement et relecture de toute la capacite "
                "adressable, HPA et DCO exclus"
            )

    except Exception as exc:
        from diagnostic_journal import wire, exception_data
        wire("hdd.engine.exception", "ERROR", phase=phase, written=result.written,
             verified=result.verified, capacity=result.capacity,
             write_errors=result.write_errors, sync_errors=result.sync_errors,
             verification_errors=result.verification_errors,
             exception=exception_data(exc))
        result.state = "failed"
        result.detail = str(exc)

        if phase == "write":
            result.write_errors += 1
        elif phase == "sync":
            result.sync_errors += 1
        elif phase == "verify":
            result.verification_errors += 1

    finally:
        result.elapsed = time.monotonic() - started

    return result
