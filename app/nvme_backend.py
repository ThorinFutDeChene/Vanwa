"""Native NVMe operation planning and supervised execution."""

import json
import os
import re
import stat
import subprocess
import struct
import time

from dataclasses import dataclass
from pathlib import Path
from enum import Enum
from math import isfinite

from core import live_environment
from execution_guard import authorize_probe
from nvme_caps import NVMeCapabilities, uint
from nvme_evidence import collect_evidence
from nvme_scope import NVMeScope
from policy import NVME_PRIORITY
from ssd_preflight import (
    SSDPreflight,
    inspect_exclusive,
    inspect_descriptor,
    verify_path,
    validate_target,
)


SANITIZE_ACTIONS = {
    "NVMe Sanitize Block Erase": 2,
    "NVMe Sanitize Overwrite": 3,
    "NVMe Sanitize Crypto Erase": 4,
}

FORMAT_ACTIONS = {
    "NVMe Format User Data Erase": 1,
    "NVMe Format Crypto Erase": 2,
}


class NVMeState(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    UNKNOWN = "unknown"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class NVMePlan:
    path: str
    controller: str
    nsid: int
    serial: str
    major_minor: str
    capacity: int
    method: str


@dataclass(frozen=True)
class NVMeResult:
    plan: NVMePlan
    state: NVMeState
    native_return_code: int | None = None
    completion_confirmed: bool = False
    verification_method: str = ""
    detail: str = ""
    bytes_erased: int | None = None

    @property
    def successful(self):
        return (
            self.state == NVMeState.COMPLETED
            and type(self.native_return_code) is int
            and self.native_return_code == 0
            and self.completion_confirmed is True
            and bool(self.verification_method)
        )


@dataclass(frozen=True)
class SanitizeLog:
    state: NVMeState
    percent: float | None = None
    action: int | None = None
    global_data_erased: bool = False


def prepare_operation(preflight, requested_method=None):
    if not isinstance(preflight, SSDPreflight):
        raise PermissionError("Physical preflight required")

    if preflight.technology != "NVMe":
        raise PermissionError("NVMe target required")

    caps = preflight.capabilities
    scope = preflight.scope

    if not isinstance(caps, NVMeCapabilities):
        raise PermissionError("NVMe capabilities required")

    if caps.blockers or caps.namespace_count != 1:
        raise PermissionError("Unsupported NVMe scope")

    if not isinstance(scope, NVMeScope):
        raise PermissionError("Validated NVMe scope required")

    if (
        scope.namespace != preflight.path
        or scope.serial != preflight.serial
        or scope.major_minor != preflight.major_minor
        or not 1 <= scope.nsid < 0xffffffff
        or preflight.capacity <= 0
    ):
        raise PermissionError("Scope identity mismatch")

    methods = tuple(
        method for method in NVME_PRIORITY
        if method in caps.methods
    )

    if not methods:
        raise PermissionError("No compatible NVMe method")

    if requested_method is None:
        method = methods[0]
    elif requested_method in methods:
        method = requested_method
    else:
        raise PermissionError("Unsupported NVMe method")

    return NVMePlan(
        preflight.path,
        scope.controller,
        scope.nsid,
        preflight.serial,
        preflight.major_minor,
        preflight.capacity,
        method,
    )


def parse_sanitize_log(data):
    if isinstance(data, bytes):
        if len(data) != 512:
            return SanitizeLog(NVMeState.UNKNOWN)

        progress, status, command = struct.unpack_from(
            "<HHI", data
        )

        if status & 7 != 2 and progress != 65535:
            return SanitizeLog(NVMeState.UNKNOWN)

        data = {
            "sprog": progress,
            "sstat": status,
            "scdw10": command,
        }

    try:
        if isinstance(data, str):
            data = json.loads(data)

        status = uint(data["sstat"], 16)
        progress = uint(data["sprog"], 16)
        command = uint(data["scdw10"], 32)

    except (ValueError, KeyError, TypeError):
        return SanitizeLog(NVMeState.UNKNOWN)

    code = status & 7
    action = command & 7
    erased = bool(status & 0x100)

    if code == 0:
        state = NVMeState.IDLE
    elif code == 1:
        state = NVMeState.COMPLETED
    elif code == 2:
        state = NVMeState.RUNNING
    elif code == 3:
        state = NVMeState.FAILED
    elif code == 4:
        state = NVMeState.COMPLETED
    else:
        state = NVMeState.UNKNOWN

    percent = None

    if state == NVMeState.RUNNING:
        percent = min(99.0, progress * 100 / 65536)

    return SanitizeLog(
        state,
        percent,
        action,
        erased,
    )


def parse_format_geometry(data):
    if not isinstance(data, dict):
        raise PermissionError("Invalid namespace geometry")

    try:
        flbas = uint(data["flbas"], 8)
        dps = uint(data["dps"], 8)
        lbafs = data["lbafs"]

        index = (flbas & 0x0f) | ((flbas & 0x60) >> 1)

        if not isinstance(lbafs, list):
            raise ValueError("Invalid LBA format list")

        if index >= len(lbafs):
            raise ValueError("Unknown LBA format")

        entry = lbafs[index]
        metadata = uint(entry["ms"], 16)
        exponent = uint(entry["ds"], 8)

        if not 9 <= exponent <= 16:
            raise ValueError("Invalid LBA size")

        return (
            index,
            (flbas >> 4) & 1,
            dps & 7,
            (dps >> 3) & 1,
            1 << exponent,
            metadata,
        )

    except (ValueError, TypeError, KeyError, IndexError):
        raise PermissionError("Unknown namespace geometry")


def validate_topology(disk, scope):
    """Reject fabrics, multipath and multiple controller topologies."""

    namespace = Path("/sys/class/block") / Path(disk.path).name
    controller = (
        Path("/sys/class/nvme") / Path(scope.controller).name
    )

    namespace = namespace.resolve(strict=True)
    controller = controller.resolve(strict=True)

    if controller not in namespace.parents:
        raise PermissionError("Namespace/controller mismatch")

    if (
        (controller / "transport")
        .read_text().strip() != "pcie"
    ):
        raise PermissionError("Only local PCIe NVMe supported")

    nqn = (controller / "subsysnqn").read_text().strip()

    if not nqn:
        raise PermissionError("Missing subsystem identity")

    matches = []

    for candidate in Path("/sys/class/nvme").iterdir():
        if not re.fullmatch(r"nvme[0-9]+", candidate.name):
            continue

        candidate_nqn = (
            candidate / "subsysnqn"
        ).read_text().strip()

        if candidate_nqn == nqn:
            matches.append(candidate.resolve(strict=True))

    if matches != [controller]:
        raise PermissionError("Multiple NVMe controllers detected")


class NativeNVMe:
    def __init__(
        self,
        namespace_fd,
        controller_fd,
        disk,
        scope,
        runner=subprocess.run,
    ):
        self.namespace_fd = namespace_fd
        self.controller_fd = controller_fd
        self.disk = disk
        self.scope = scope
        self.runner = runner

    def check_target(self):
        authorize_probe(self.disk)

        verify_path(self.namespace_fd, self.disk)
        inspect_descriptor(self.namespace_fd, self.disk)

        descriptor = os.fstat(self.controller_fd)
        current = os.stat(
            self.scope.controller,
            follow_symlinks=False,
        )

        if (
            not stat.S_ISCHR(descriptor.st_mode)
            or not stat.S_ISCHR(current.st_mode)
            or descriptor.st_rdev != current.st_rdev
            or descriptor.st_ino != current.st_ino
            or descriptor.st_dev != current.st_dev
        ):
            raise PermissionError("Controller identity changed")

        validate_topology(self.disk, self.scope)

        current = collect_evidence(self.disk)

        if current.scope != self.scope:
            raise PermissionError("NVMe scope changed")

        return current.capabilities

    def invoke(self, command, options=(), timeout=30, *, binary=False):
        from diagnostic_journal import trace_command
        result = trace_command(self.runner,
            [
                "/usr/sbin/nvme",
                command,
                f"/proc/self/fd/{self.controller_fd}",
                *options,
            ],
            pass_fds=(self.controller_fd,),
            capture_output=True,
            text=not binary,
            check=False,
            timeout=timeout,
            env={
                "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
                "LC_ALL": "C",
            },
        )

        return result

    def read_json(self, command, options=()):
        result = self.invoke(
            command,
            (*options, "-o", "json"),
        )

        if result.returncode != 0:
            raise OSError("Native NVMe interrogation failed")

        data = json.loads(result.stdout)

        if not isinstance(data, dict):
            raise ValueError("Invalid NVMe response")

        return data

    def read_status(self):
        result = self.invoke(
            "sanitize-log",
            ("-b",),
            binary=True,
        )

        if result.returncode != 0:
            raise OSError("Native Sanitize log interrogation failed")

        if type(result.stdout) is not bytes:
            raise ValueError("Invalid binary Sanitize response")

        return parse_sanitize_log(result.stdout)

    def read_geometry(self):
        return parse_format_geometry(
            self.read_json(
                "id-ns",
                (f"--namespace-id={self.scope.nsid}",),
            )
        )

    def check_plan(self, plan):
        caps = self.check_target()

        if (
            plan.path != self.disk.path
            or plan.controller != self.scope.controller
            or plan.nsid != self.scope.nsid
            or plan.serial != self.disk.serial
            or plan.major_minor != self.disk.major_minor
            or plan.capacity != self.disk.size
            or caps.blockers
            or plan.method not in caps.methods
        ):
            raise PermissionError("Confirmed operation changed")

    def start_sanitize(self, plan):
        action = SANITIZE_ACTIONS.get(plan.method)

        if action is None:
            raise PermissionError("Unsupported Sanitize action")

        self.check_plan(plan)

        options = [f"--sanact={action}"]

        if action == 3:
            options.extend((
                "--owpass=1",
                "--ovrpat=0",
            ))

        return self.invoke(
            "sanitize",
            tuple(options),
        ).returncode

    def start_format(self, plan, geometry):
        ses = FORMAT_ACTIONS.get(plan.method)

        if ses is None:
            raise PermissionError("Unsupported Format action")

        self.check_plan(plan)

        if self.read_geometry() != geometry:
            raise PermissionError("LBA geometry changed")

        lbaf, mset, pi, pil, size, metadata = geometry

        return self.invoke(
            "format",
            (
                f"--namespace-id={plan.nsid}",
                f"--ses={ses}",
                f"--lbaf={lbaf}",
                f"--ms={mset}",
                f"--pi={pi}",
                f"--pil={pil}",
                "--force",
            ),
            timeout=86400,
        ).returncode


def supervise(
    plan,
    backend,
    *,
    progress=lambda percent, phase: None,
    cancelled=lambda: False,
    clock=time.monotonic,
    pause=time.sleep,
    poll_interval=5,
    timeout=86400,
):
    if (
        not isfinite(timeout)
        or not isfinite(poll_interval)
        or timeout <= 0
        or poll_interval <= 0
    ):
        raise ValueError("Invalid supervision timing")

    native_code = None
    attempted = False

    def result(state, detail, confirmed=False, verification=""):
        return NVMeResult(
            plan=plan,
            state=state,
            native_return_code=native_code,
            completion_confirmed=confirmed,
            verification_method=verification,
            detail=detail,
            bytes_erased=None,
        )

    try:
        backend.check_plan(plan)

        if cancelled():
            return result(
                NVMeState.CANCELLED,
                "Cancelled before native operation",
            )

        if plan.method in SANITIZE_ACTIONS:
            action = SANITIZE_ACTIONS[plan.method]

            initial = backend.read_status()

            if initial.state not in (
                NVMeState.IDLE,
                NVMeState.COMPLETED,
            ):
                return result(
                    NVMeState.FAILED,
                    "Initial Sanitize state not admissible",
                )

            if cancelled():
                return result(
                    NVMeState.CANCELLED,
                    "Cancelled before Sanitize",
                )

            attempted = True
            native_code = backend.start_sanitize(plan)

            if native_code != 0:
                return result(
                    NVMeState.UNKNOWN,
                    "Native acceptance uncertain",
                )

            deadline = clock() + timeout
            running = False

            while clock() < deadline:
                backend.check_target()
                status = backend.read_status()

                if status.state == NVMeState.FAILED:
                    return result(
                        NVMeState.FAILED,
                        "Firmware reported Sanitize failure",
                    )

                if status.action != action:
                    return result(
                        NVMeState.UNKNOWN,
                        "Sanitize action mismatch",
                    )

                if status.state == NVMeState.RUNNING:
                    running = True
                    progress(status.percent, "NVMe Sanitize")

                elif status.state == NVMeState.COMPLETED:
                    fresh = (
                        running
                        or initial.state == NVMeState.IDLE
                        or initial.action != action
                    )

                    if not fresh or not status.global_data_erased:
                        return result(
                            NVMeState.UNKNOWN,
                            "Fresh completion evidence unavailable",
                        )

                    backend.check_target()
                    progress(100, "NVMe Sanitize termine")

                    return result(
                        NVMeState.COMPLETED,
                        "Firmware completion confirmed",
                        True,
                        "NVMe Sanitize log",
                    )

                else:
                    return result(
                        NVMeState.UNKNOWN,
                        "Unexpected Sanitize state",
                    )

                if cancelled():
                    return result(
                        NVMeState.UNKNOWN,
                        "Monitoring stopped; firmware may continue",
                    )

                pause(poll_interval)

            return result(
                NVMeState.UNKNOWN,
                "Sanitize monitoring timeout",
            )

        if plan.method in FORMAT_ACTIONS:
            geometry = backend.read_geometry()

            if cancelled():
                return result(
                    NVMeState.CANCELLED,
                    "Cancelled before Format",
                )

            progress(None, "NVMe Format en cours")
            attempted = True

            native_code = backend.start_format(plan, geometry)

            if native_code != 0:
                return result(
                    NVMeState.UNKNOWN,
                    "Format completion uncertain",
                )

            backend.check_target()

            if backend.read_geometry() != geometry:
                return result(
                    NVMeState.UNKNOWN,
                    "Final LBA geometry mismatch",
                )

            progress(100, "NVMe Format termine")

            return result(
                NVMeState.COMPLETED,
                "Native Format completed; geometry preserved",
                True,
                "NVMe command completion and namespace identify",
            )

        raise PermissionError("Unsupported NVMe operation")

    except Exception as exc:
        from diagnostic_journal import wire, exception_data
        wire("nvme.engine.exception", "ERROR", exception=exception_data(exc))
        return result(
            NVMeState.UNKNOWN if attempted else NVMeState.FAILED,
            type(exc).__name__ + ": " + str(exc),
        )


def execute_nvme(
    disk,
    expected_plan,
    *,
    progress=lambda percent, phase: None,
    cancelled=lambda: False,
):
    if os.geteuid() != 0 or not live_environment():
        raise PermissionError("Privileged Vanwa Live required")

    if disk.kind != "NVMe":
        raise PermissionError("NVMe target required")

    validate_target(disk)

    with inspect_exclusive(disk, expose_fd=True) as (fd, evidence):
        current = prepare_operation(
            evidence,
            expected_plan.method,
        )

        if current != expected_plan:
            raise PermissionError("Confirmed operation changed")

        validate_topology(disk, evidence.scope)

        ctrl_fd = os.open(
            current.controller,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
        )

        try:
            backend = NativeNVMe(
                fd,
                ctrl_fd,
                disk,
                evidence.scope,
            )

            return supervise(
                current,
                backend,
                progress=progress,
                cancelled=cancelled,
            )

        finally:
            os.close(ctrl_fd)
