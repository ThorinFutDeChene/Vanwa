"""Native SSD report integration, without device access."""

from physical_result import PhysicalResult, validate


NATIVE_STATES = {
    "completed": "SUCCÈS",
    "failed": "ÉCHEC",
    "unknown": "INDÉTERMINÉ",
    "cancelled": "ANNULATION",
}


def validate_native(data, support):
    result = validate(PhysicalResult(**data))

    if result.technology != support["technology"]:
        raise ValueError("Native technology mismatch")

    if result.capacity != support["capacity_bytes"]:
        raise ValueError("Native capacity mismatch")

    if result.technology == "SSD":
        if support["transport"] not in ("ata", "sata"):
            raise ValueError("Invalid ATA transport")

    elif result.technology == "NVMe":
        if support["transport"] != "nvme":
            raise ValueError("Invalid NVMe transport")

    else:
        raise ValueError("Unsupported native report")

    return result


def technical_metrics(base, result):
    metrics = {
        key: {"status": "unavailable", "value": None}
        for key in base
    }

    metrics["system_uuid"] = dict(base["system_uuid"])

    def measured(key, value):
        if value is not None:
            metrics[key] = {
                "status": "measured",
                "value": value,
            }

    measured("apparent_capacity_bytes", result.capacity)
    measured("native_final_state", result.state)
    measured("controller_return_code", result.native_return_code)
    measured("bytes_erased", result.bytes_erased)

    if result.verification_method:
        measured(
            "verification_mode",
            result.verification_method,
        )

    if result.bytes_erased is not None:
        measured(
            "percent_erased",
            100 * result.bytes_erased / result.capacity,
        )

        if result.elapsed > 0:
            measured(
                "average_throughput_bytes_per_second",
                result.bytes_erased / result.elapsed,
            )

    return metrics
