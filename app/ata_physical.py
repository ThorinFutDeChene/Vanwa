"""ATA physical operation planning and result validation.

Native execution is not enabled by this module.
"""

from dataclasses import dataclass
from enum import Enum

from ata import ATACapabilities
from policy import ATA_PRIORITY
from ssd_preflight import SSDPreflight


class ATAState(str, Enum):
    PREPARED = "prepared"
    ACCEPTED = "accepted"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    UNKNOWN = "unknown"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class ATAPlan:
    path: str
    major_minor: str
    serial: str
    capacity: int
    method: str


@dataclass(frozen=True)
class ATAResult:
    plan: ATAPlan
    state: ATAState
    native_return_code: int | None = None
    completion_confirmed: bool = False
    verification_method: str = ""
    detail: str = ""
    bytes_erased: int | None = None

    @property
    def successful(self):
        return (
            self.state == ATAState.COMPLETED
            and type(self.native_return_code) is int
            and self.native_return_code == 0
            and self.completion_confirmed is True
            and bool(self.verification_method.strip())
        )


def prepare_operation(preflight, requested_method=None):
    if not isinstance(preflight, SSDPreflight):
        raise PermissionError("Physical preflight required")

    if preflight.technology != "SSD":
        raise PermissionError("ATA SSD required")

    caps = preflight.capabilities

    if not isinstance(caps, ATACapabilities):
        raise PermissionError("ATA capabilities required")

    if caps.blockers:
        raise PermissionError("; ".join(caps.blockers))

    if (
        preflight.capacity <= 0
        or not preflight.serial.strip()
        or preflight.serial == "Non disponible"
        or not preflight.major_minor
    ):
        raise PermissionError("Incomplete target identity")

    methods = tuple(
        method for method in ATA_PRIORITY
        if method in caps.methods
    )

    if not methods:
        raise PermissionError("No compatible ATA operation")

    if requested_method is None:
        method = methods[0]
    elif requested_method in methods:
        method = requested_method
    else:
        raise PermissionError("Requested method unsupported")

    return ATAPlan(
        path=preflight.path,
        major_minor=preflight.major_minor,
        serial=preflight.serial,
        capacity=preflight.capacity,
        method=method,
    )


def validate_result(result):
    if not isinstance(result, ATAResult):
        raise ValueError("Invalid ATA result")

    if result.bytes_erased is not None:
        if (
            type(result.bytes_erased) is not int
            or not 0 <= result.bytes_erased <= result.plan.capacity
        ):
            raise ValueError("Invalid erased byte count")

    if result.state == ATAState.COMPLETED:
        if not result.successful:
            raise ValueError("Completion not established")

    return result
