"""ATA Sanitize status interpretation and operation supervision."""

import re
import time

from dataclasses import dataclass
from enum import Enum
from ata_physical import ATAResult, ATAState, validate_result


class SanitizeState(str, Enum):
    IDLE = "idle"
    FROZEN = "frozen"
    RUNNING = "running"
    FAILED = "failed"
    COMPLETED = "completed"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class SanitizeStatus:
    state: SanitizeState
    percent: int | None = None
    previous_success: bool = False


METHODS = frozenset({
    "ATA Sanitize Block Erase",
    "ATA Sanitize Crypto Scramble",
    "ATA Sanitize Overwrite",
})


def parse_status(output, return_code=0):
    if not isinstance(output, str):
        return SanitizeStatus(SanitizeState.UNKNOWN)

    states = re.findall(
        r"^\s*State:\s*SD([0-4])\b",
        output,
        re.MULTILINE,
    )

    if return_code != 0:
        if re.search(
            r"\bSD3 Sanitize Operation Failed\b",
            output,
            re.IGNORECASE,
        ):
            return SanitizeStatus(SanitizeState.FAILED)

        return SanitizeStatus(SanitizeState.UNKNOWN)

    if len(states) != 1:
        return SanitizeStatus(SanitizeState.UNKNOWN)

    previous_success = bool(re.search(
        r"^\s*Last Sanitize Operation Completed Without Error\s*$",
        output,
        re.MULTILINE,
    ))

    state = states[0]

    if state == "0":
        return SanitizeStatus(
            SanitizeState.IDLE,
            previous_success=previous_success,
        )

    if state == "1":
        return SanitizeStatus(SanitizeState.FROZEN)

    if state == "3":
        return SanitizeStatus(SanitizeState.FAILED)

    if state == "4":
        return SanitizeStatus(SanitizeState.COMPLETED)

    progress = re.findall(
        r"^\s*Progress:\s*0x([0-9a-fA-F]+)\s*\((\d+)%\)\s*$",
        output,
        re.MULTILINE,
    )

    if len(progress) == 1:
        raw = int(progress[0][0], 16)
        percent = int(progress[0][1])

        if 0 <= raw <= 65535 and 0 <= percent <= 100:
            expected = min(100, 100 * (raw + 1) // 65535)
            if percent == expected:
                return SanitizeStatus(
                    SanitizeState.RUNNING,
                    min(99, percent),
                    previous_success,
                )

    return SanitizeStatus(
        SanitizeState.RUNNING,
        previous_success=previous_success,
    )


def supervise_sanitize(
    plan,
    *,
    read_status,
    start_operation,
    check_target,
    progress=lambda percent, phase: None,
    cancelled=lambda: False,
    clock=time.monotonic,
    pause=time.sleep,
    poll_interval=5,
    timeout=86400,
):
    """Supervise one operation through an injected native backend.

    No native command is executed directly by this module.
    """

    if plan.method not in METHODS:
        raise PermissionError("Unsupported Sanitize method")

    if poll_interval <= 0 or timeout <= 0:
        raise ValueError("Invalid supervision timing")

    native_code = None
    started = False
    observed_running = False
    initial = None

    def result(state, detail, confirmed=False):
        return validate_result(ATAResult(
            plan=plan,
            state=state,
            native_return_code=native_code,
            completion_confirmed=confirmed,
            verification_method=(
                "ATA Sanitize firmware status"
                if confirmed else ""
            ),
            detail=detail,
            bytes_erased=None,
        ))

    try:
        check_target()
        initial = read_status()

        if initial.state != SanitizeState.IDLE:
            return result(
                ATAState.FAILED,
                "Initial Sanitize state not admissible",
            )

        if cancelled():
            return result(
                ATAState.CANCELLED,
                "Cancelled before native operation",
            )

        check_target()
        progress(0, "Preparation ATA Sanitize")

        # Mark attempted before calling the backend: a timeout
        # can occur after the firmware accepted the command.
        started = True
        native_code = start_operation(plan)

        if type(native_code) is not int or native_code != 0:
            return result(
                ATAState.UNKNOWN,
                "Native command acceptance not established",
            )

        deadline = clock() + timeout

        while clock() < deadline:
            check_target()
            status = read_status()

            if status.state == SanitizeState.FAILED:
                return result(
                    ATAState.FAILED,
                    "Firmware reported Sanitize failure",
                )

            if status.state == SanitizeState.RUNNING:
                observed_running = True

                progress(
                    status.percent,
                    "ATA Sanitize en cours",
                )

            elif status.state in (
                SanitizeState.IDLE,
                SanitizeState.COMPLETED,
            ):
                success = (
                    status.state == SanitizeState.COMPLETED
                    or status.previous_success
                )

                fresh_evidence = (
                    observed_running
                    or not initial.previous_success
                )

                if success and fresh_evidence:
                    check_target()

                    final = result(
                        ATAState.COMPLETED,
                        "Firmware completion confirmed",
                        confirmed=True,
                    )

                    progress(100, "ATA Sanitize termine")
                    return final

                return result(
                    ATAState.UNKNOWN,
                    "Fresh completion evidence unavailable",
                )

            else:
                return result(
                    ATAState.UNKNOWN,
                    "Unexpected native status",
                )

            if cancelled():
                # Never claim the firmware operation stopped.
                return result(
                    ATAState.UNKNOWN,
                    "Monitoring interrupted; firmware may continue",
                )

            pause(poll_interval)

        return result(
            ATAState.UNKNOWN,
            "Supervision timeout; firmware may continue",
        )

    except Exception as exc:
        return result(
            ATAState.UNKNOWN if started else ATAState.FAILED,
            str(exc),
        )
