"""Common physical erasure result contract."""

from dataclasses import dataclass, asdict
from math import isfinite




TERMINAL_STATES = frozenset({
    "completed",
    "failed",
    "unknown",
    "cancelled",
})


@dataclass(frozen=True)
class PhysicalResult:
    technology: str
    method: str
    capacity: int
    state: str
    elapsed: float
    native_return_code: int | None
    completion_confirmed: bool
    verification_method: str
    bytes_erased: int | None
    bytes_verified: int | None
    detail: str

    @property
    def successful(self):
        from native_methods import ATA_CLEAR_METHOD, ATA_CLEAR_VERIFICATION
        basic = (
            self.state == "completed"
            and self.completion_confirmed is True
            and isinstance(self.verification_method, str)
            and bool(self.verification_method.strip())
        )
        if self.method == ATA_CLEAR_METHOD:
            return (basic and self.technology == "SSD" and type(self.capacity) is int
                    and self.capacity > 0 and self.native_return_code is None
                    and type(self.bytes_erased) is int and type(self.bytes_verified) is int
                    and self.bytes_erased == self.bytes_verified == self.capacity
                    and self.verification_method == ATA_CLEAR_VERIFICATION)
        return basic

    def to_dict(self):
        return asdict(self)


def validate(result):
    if not isinstance(result, PhysicalResult):
        raise ValueError("Invalid physical result")

    if result.technology not in ("HDD", "SSD", "NVMe"):
        raise ValueError("Invalid technology")

    for value in (
        result.method,
        result.verification_method,
        result.detail,
    ):
        if not isinstance(value, str):
            raise ValueError("Invalid result text")

    from native_methods import ATA_PRIORITY, NVME_PRIORITY, ATA_CLEAR_METHOD
    clear = result.method == ATA_CLEAR_METHOD
    if clear and result.technology != "SSD":
        raise ValueError("CLEAR SSD technology mismatch")
    if result.technology in ("SSD", "NVMe"):
        methods = ATA_PRIORITY + (ATA_CLEAR_METHOD,) if result.technology == "SSD" else NVME_PRIORITY
        if result.method not in methods:
            raise ValueError("Invalid SSD method")
    if clear and result.native_return_code is not None:
        raise ValueError("CLEAR has no native command return code")

    if result.state not in TERMINAL_STATES:
        raise ValueError("Non-terminal result")

    if type(result.capacity) is not int or result.capacity <= 0:
        raise ValueError("Invalid capacity")

    if (
        type(result.elapsed) not in (int, float)
        or not isfinite(result.elapsed)
        or result.elapsed < 0
    ):
        raise ValueError("Invalid elapsed time")

    if type(result.completion_confirmed) is not bool:
        raise ValueError("Invalid completion evidence")

    if result.native_return_code is not None:
        if type(result.native_return_code) is not int:
            raise ValueError("Invalid native return code")

    for value in (result.bytes_erased, result.bytes_verified):
        if value is not None and (
            type(value) is not int
            or not 0 <= value <= result.capacity
        ):
            raise ValueError("Invalid byte measurement")

    if (
        result.bytes_verified is not None
        and result.bytes_erased is not None
        and result.bytes_verified > result.bytes_erased
    ):
        raise ValueError("Verification exceeds erasure")

    if clear and (type(result.bytes_erased) is not int or type(result.bytes_verified) is not int):
        raise ValueError("CLEAR requires exact measured byte counts")

    if result.state == "completed":
        if not result.successful or not result.method.strip():
            raise ValueError("Unconfirmed physical completion")

        if result.technology in ("SSD", "NVMe") and not clear:
            if result.native_return_code != 0:
                raise ValueError("Native command not successful")

        if result.technology == "HDD":
            if (
                result.bytes_erased != result.capacity
                or result.bytes_verified != result.capacity
            ):
                raise ValueError("Incomplete HDD verification")

    elif result.completion_confirmed:
        raise ValueError("Contradictory completion evidence")

    return result


def from_native(native, disk, elapsed):
    from ata_physical import ATAResult
    from nvme_backend import NVMeResult
    if disk.kind == "SSD":
        expected = ATAResult
    elif disk.kind == "NVMe":
        expected = NVMeResult
    else:
        raise ValueError("Unsupported native result")

    if not isinstance(native, expected):
        raise ValueError("Native result technology mismatch")

    plan = native.plan

    if (
        plan.path != disk.path
        or plan.serial != disk.serial
        or plan.major_minor != disk.major_minor
        or plan.capacity != disk.size
    ):
        raise ValueError("Native result identity mismatch")

    result = PhysicalResult(
        technology=disk.kind,
        method=plan.method,
        capacity=disk.size,
        state=native.state.value,
        elapsed=elapsed,
        native_return_code=native.native_return_code,
        completion_confirmed=native.completion_confirmed,
        verification_method=native.verification_method,
        bytes_erased=native.bytes_erased,
        bytes_verified=None,
        detail=native.detail,
    )

    return validate(result)


def report_measurements(result):
    validate(result)

    def quantity(value):
        return {
            "value": value,
            "availability": (
                "measured" if value is not None
                else "unavailable"
            ),
        }

    erased = result.bytes_erased

    percentage = (
        100 * erased / result.capacity
        if erased is not None else None
    )

    return {
        "technology": result.technology,
        "method": result.method,
        "simulation": False,
        "state": result.state,
        "completion_confirmed": result.completion_confirmed,
        "verification_method": result.verification_method,
        "native_return_code": quantity(
            result.native_return_code
        ),
        "capacity": quantity(result.capacity),
        "bytes_erased": quantity(erased),
        "bytes_verified": quantity(result.bytes_verified),
        "percent_erased": quantity(percentage),
        "elapsed_seconds": quantity(result.elapsed),
    }
