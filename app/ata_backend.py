"""Native ATA backend. Restricted to explicitly authorized operations."""

import os
import re
import secrets
import subprocess
import time

from dataclasses import replace
from pathlib import Path

from ata import parse_identify
from ata_physical import (
    ATAResult,
    ATAState,
    prepare_operation,
    validate_result,
)
from ata_sanitize import parse_status, supervise_sanitize, SanitizeStatus, SanitizeState
from ssd_preflight import (
    inspect_descriptor,
    verify_path,
    validate_target,
    inspect_exclusive,
)
from execution_guard import authorize_probe
from core import live_environment


SANITIZE_COMMANDS = {
    "ATA Sanitize Block Erase": (
        "--sanitize-block-erase",
    ),
    "ATA Sanitize Crypto Scramble": (
        "--sanitize-crypto-scramble",
    ),
    "ATA Sanitize Overwrite": (
        "--sanitize-overwrite",
        "hex:00000000",
    ),
}

SECURITY_COMMANDS = {
    "ATA Secure Erase": "--security-erase",
    "ATA Enhanced Secure Erase": "--security-erase-enhanced",
}


class NativeATA:
    def __init__(self, fd, disk, runner=subprocess.run):
        self.fd = fd
        self.disk = disk
        self.runner = runner

    def check_target(self):
        authorize_probe(self.disk)
        verify_path(self.fd, self.disk)
        inspect_descriptor(self.fd, self.disk)

    def invoke(self, options, timeout=30):
        self.check_target()

        from diagnostic_journal import trace_command
        result = trace_command(self.runner,
            [
                "/usr/sbin/hdparm",
                *options,
                f"/proc/self/fd/{self.fd}",
            ],
            pass_fds=(self.fd,),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env={
                "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
                "LC_ALL": "C",
            },
        )

        self.check_target()
        return result

    def identify(self):
        result = self.invoke(("-I",))

        if result.returncode != 0:
            raise OSError("ATA IDENTIFY failed")

        return parse_identify(result.stdout)

    def read_status(self):
        result = self.invoke(("--sanitize-status",))

        if result.returncode == 0 and result.stderr.strip():
            return SanitizeStatus(SanitizeState.UNKNOWN)
        return parse_status(
            result.stdout + "\n" + result.stderr,
            result.returncode,
        )

    def start_sanitize(self, plan):
        options = SANITIZE_COMMANDS.get(plan.method)

        if options is None:
            raise PermissionError("Unsupported Sanitize operation")

        if (
            plan.path != self.disk.path
            or plan.serial != self.disk.serial
            or plan.major_minor != self.disk.major_minor
            or plan.capacity != self.disk.size
        ):
            raise PermissionError("Operation target mismatch")

        caps = self.identify()

        if caps.blockers or plan.method not in caps.methods:
            raise PermissionError("ATA capability changed")
        # The supervisor already checked before the start boundary, but
        # IDENTIFY itself can take time. Re-read independent state now.
        if self.read_status().state != SanitizeState.IDLE:
            raise PermissionError("ATA Sanitize state changed before start")

        result = self.invoke((
            "--yes-i-know-what-i-am-doing",
            *options,
        ))

        return result.returncode

    def security_command(self, option, password, timeout=30):
        if option not in (
            "--security-set-pass",
            "--security-erase",
            "--security-erase-enhanced",
        ):
            raise PermissionError("Unsupported security operation")

        if not re.fullmatch(r"[a-f0-9]{32}", password):
            raise ValueError("Invalid temporary ATA password")

        return self.invoke((
            "--user-master", "u",
            option, password,
        ), timeout=timeout).returncode


def supervise_security(
    plan,
    backend,
    *,
    recovery_store,
    progress=lambda percent, phase: None,
    cancelled=lambda: False,
):
    """ATA Security operation with mandatory recovery persistence."""

    if plan.method not in SECURITY_COMMANDS:
        raise PermissionError("Unsupported Security Erase operation")

    password = secrets.token_hex(16)
    attempted = False
    native_code = None

    def result(state, detail, confirmed=False):
        return validate_result(ATAResult(
            plan=plan,
            state=state,
            native_return_code=native_code,
            completion_confirmed=confirmed,
            verification_method=(
                "ATA command completion and security state"
                if confirmed else ""
            ),
            detail=detail,
            bytes_erased=None,
        ))

    try:
        backend.check_target()
        caps = backend.identify()

        if caps.blockers or plan.method not in caps.methods:
            return result(
                ATAState.FAILED,
                "ATA Security state not admissible",
            )

        if cancelled():
            return result(
                ATAState.CANCELLED,
                "Cancelled before security activation",
            )

        # Must succeed before changing the drive security state.
        recovery_store.save(plan, password)

        if cancelled():
            recovery_store.clear(plan)
            return result(
                ATAState.CANCELLED,
                "Cancelled before security activation",
            )

        backend.check_target()
        attempted = True

        progress(None, "Activation temporaire ATA Security")

        native_code = backend.security_command(
            "--security-set-pass", password
        )

        if native_code != 0:
            return result(
                ATAState.UNKNOWN,
                "Password activation uncertain; recovery required",
            )

        caps = backend.identify()

        if (
            not caps.security_known
            or caps.security_count_expired is True
            or not caps.security_enabled
            or caps.locked
            or caps.frozen
        ):
            return result(
                ATAState.UNKNOWN,
                "Unexpected security state; recovery required",
            )

        # Once the password is installed, do not abandon the drive
        # merely because cancellation was requested.
        progress(None, "ATA Secure Erase en cours")

        native_code = backend.security_command(
            SECURITY_COMMANDS[plan.method],
            password,
            timeout=86400,
        )

        if native_code != 0:
            return result(
                ATAState.UNKNOWN,
                "Erase completion uncertain; recovery required",
            )

        backend.check_target()
        caps = backend.identify()

        if (
            not caps.security_known
            or caps.security_count_expired is True
            or caps.security_enabled
            or caps.locked
        ):
            return result(
                ATAState.UNKNOWN,
                "Final security state not confirmed",
            )

        recovery_store.clear(plan)

        final = result(
            ATAState.COMPLETED,
            "Native erase and final security state confirmed",
            confirmed=True,
        )

        progress(100, "ATA Secure Erase termine")
        return final

    except Exception as exc:
        from diagnostic_journal import wire, exception_data
        wire("ata.security.exception", "ERROR", exception=exception_data(exc, include_message=False))
        # Never export a password through exception details or logs.
        return result(
            ATAState.UNKNOWN if attempted else ATAState.FAILED,
            "Native Security operation interrupted",
        )


def execute_ata(
    disk,
    expected_plan,
    *,
    recovery_store=None,
    progress=lambda percent, phase: None,
    cancelled=lambda: False,
):
    """Native entry point; no GUI or privileged worker registration yet."""

    if os.geteuid() != 0 or not live_environment():
        raise PermissionError("Privileged Vanwa Live required")

    if disk.kind != "SSD":
        raise PermissionError("ATA SSD required")

    validate_target(disk)

    if expected_plan.method not in (
        *SANITIZE_COMMANDS,
        *SECURITY_COMMANDS,
    ):
        raise PermissionError("Unsupported ATA method")

    if (
        expected_plan.method in SECURITY_COMMANDS
        and recovery_store is None
    ):
        raise PermissionError("Persistent recovery store required")

    # Retain the same exclusive descriptor throughout the operation.
    with inspect_exclusive(disk, expose_fd=True) as (fd, evidence):
        current_plan = prepare_operation(
            evidence,
            expected_plan.method,
        )

        if current_plan != expected_plan:
            raise PermissionError("Confirmed operation changed")

        backend = NativeATA(fd, disk)

        if current_plan.method in SANITIZE_COMMANDS:
            return supervise_sanitize(
                current_plan,
                read_status=backend.read_status,
                start_operation=backend.start_sanitize,
                check_target=backend.check_target,
                progress=progress,
                cancelled=cancelled,
            )

        return supervise_security(
            current_plan,
            backend,
            recovery_store=recovery_store,
            progress=progress,
            cancelled=cancelled,
        )
