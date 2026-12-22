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
            size = evidence["capacity"]
            sector = evidence["logical_sector_size"]
            zeros = bytes(CHUNK)

            phase = "write"

            while result.written < size:
                if cancelled():
                    phase = "sync"
                    os.fsync(fd)
                    result.state = "cancelled"
                    result.detail = "Ecrasement interrompu"
                    return result

                length = min(CHUNK, size - result.written)
                count = os.pwrite(
                    fd, zeros[:length], result.written
                )

                if count <= 0 or count > length or count % sector:
                    raise OSError("Ecriture incomplete ou non alignee")

                result.written += count
                progress(
                    49 * result.written / size,
                    "Ecrasement physique"
                )

            phase = "sync"
            os.fsync(fd)
            fcntl.ioctl(fd, BLKFLSBUF)

            phase = "verify"

            while result.verified < size:
                if cancelled():
                    result.state = "cancelled"
                    result.detail = "Verification interrompue"
                    return result

                length = min(CHUNK, size - result.verified)
                data = os.pread(fd, length, result.verified)

                if data != zeros[:length]:
                    raise OSError(
                        f"Verification incorrecte a {result.verified}"
                    )

                result.verified += length
                progress(
                    50 + 49 * result.verified / size,
                    "Verification physique"
                )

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
