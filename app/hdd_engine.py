"""Measured HDD algorithm; qualification on regular files only."""
from dataclasses import dataclass
import os
import stat
import time

@dataclass
class HDDResult:
    capacity: int
    written: int = 0
    verified: int = 0
    write_errors: int = 0
    sync_errors: int = 0
    verification_errors: int = 0
    elapsed: float = 0.0
    state: str = "failed"
    detail: str = ""

class HDDCancelled(Exception):
    pass


def run_hdd(stream, size, progress=lambda p, phase: None,
            cancelled=lambda: False, chunk=4*1024*1024):
    fd = stream.fileno()
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        raise PermissionError("Physical devices remain disabled")
    if type(size) is not int or size <= 0 or info.st_size != size:
        raise ValueError("Invalid target capacity")
    if type(chunk) is not int or not 0 < chunk <= 16*1024*1024:
        raise ValueError("Invalid chunk size")
    result = HDDResult(size)
    start = time.monotonic()
    zeros = bytes(chunk)
    phase = "write"
    try:
        stream.seek(0)
        while result.written < size:
            if cancelled():
                raise HDDCancelled("Cancelled")
            n = min(chunk, size-result.written)
            count = stream.write(zeros[:n])
            if type(count) is not int or not 0 < count <= n:
                raise OSError("Invalid write count")
            result.written += count
            progress(49*result.written/size, "Ecrasement")
        phase = "sync"
        stream.flush()
        os.fsync(fd)
        phase = "verify"
        stream.seek(0)
        while result.verified < size:
            if cancelled():
                raise HDDCancelled("Cancelled")
            n = min(chunk, size-result.verified)
            data = stream.read(n)
            if data != zeros[:n]:
                raise OSError("Verification failed at byte "+str(result.verified))
            result.verified += n
            progress(50+49*result.verified/size, "Verification")
        if cancelled():
            raise HDDCancelled("Cancelled")
        if os.fstat(fd).st_size != size:
            raise OSError("Target capacity changed")
        result.state = "completed"
        result.detail = "Regular test file fully overwritten and read back"
        progress(100, "Termine")
    except HDDCancelled as exc:
        result.state = "cancelled"
        result.detail = str(exc)
        if phase == "write" and result.written:
            try:
                stream.flush()
                os.fsync(fd)
            except OSError as sync_exc:
                result.sync_errors += 1
                result.state = "failed"
                result.detail += "; " + str(sync_exc)
    except Exception as exc:
        result.state = "failed"
        result.detail = str(exc)
        if phase == "write":
            result.write_errors += 1
        elif phase == "sync":
            result.sync_errors += 1
        else:
            result.verification_errors += 1
    finally:
        result.elapsed = time.monotonic()-start
    return result


class HDDDetail(str):
    def __new__(cls, text, result):
        obj = super().__new__(cls, text)
        obj.virtual_metrics = dict(vars(result))
        return obj
