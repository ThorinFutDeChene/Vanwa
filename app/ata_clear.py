"""Explicit logical CLEAR execution; no native erase, unlock or power changes."""
import os
import time

from ata_clear_preflight import ATAClearPlan, inspect_clear, check_target, collect_plan
from core import fixtures, live_environment
from diagnostic_journal import wire, exception_data
from hdd_engine import HDDResult
from hdd_physical import overwrite_descriptor
from native_methods import ATA_CLEAR_METHOD


def execute_clear(disk, expected_plan, *, recovery_store, progress, cancelled):
    """Only callable on a freshly confirmed, exclusive exact CLEAR plan.

    The write/read loop is the same measured descriptor engine as HDD, without
    HDD ATA power settings. No native firmware erase is attempted.
    """
    if (os.geteuid() != 0 or not live_environment() or disk in fixtures()
            or disk.kind != "SSD" or not isinstance(expected_plan, ATAClearPlan)
            or expected_plan.method != ATA_CLEAR_METHOD):
        raise PermissionError("Confirmed physical SATA CLEAR plan required")
    if recovery_store is None:
        raise PermissionError("Persistent native recovery/history verification required")
    result = HDDResult(disk.size)
    started = time.monotonic()
    try:
        recovery_store.assert_clear_safe(disk)
        with inspect_clear(disk,writable=True) as (fd,plan,evidence,geometry,identity):
            if plan != expected_plan:
                raise PermissionError("Confirmed logical CLEAR plan changed")
            recovery_store.assert_clear_safe(disk)
            wire("ata.clear.execution.confirmed",method=plan.method,
                 plan_evidence_sha256=plan.identity_evidence,capacity=plan.capacity,
                 logical_sector_size=plan.logical_sector_size)
            def checked():
                check_target(fd,disk,geometry,identity)
            def final():
                current,_ = collect_plan(fd,disk,geometry,identity)
                if current != expected_plan:
                    raise PermissionError("Final CLEAR device evidence changed")
            result = overwrite_descriptor(fd,evidence,progress,cancelled,
                                           check_target=checked,final_check=final,
                                           event_prefix="ata.clear",logical=True)
    except Exception as exc:
        wire("ata.clear.engine.exception","ERROR", phase="preflight",
             written=result.written,verified=result.verified,
             exception=exception_data(exc,include_message=False))
        result.state = "failed"
        result.detail = "Précontrôle CLEAR refusé ou résultat non confirmé ; consulter le diagnostic."
    finally:
        result.elapsed = time.monotonic()-started
    return result
