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

    from native_methods import ATA_CLEAR_METHOD
    if result.method == ATA_CLEAR_METHOD and result.successful:
        measured("final_pass_type", "zero")
        measured("rounds_requested", 1)
        measured("rounds_completed", 1)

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


# Derived from the validated canonical method identifier and exact result
# evidence. The report schema and historical metrics remain unchanged.
CLEAR_SCOPE = "Totalité des octets logiquement adressables du support sélectionné."
CLEAR_LIMITS = ("Les zones remappées, réservées, de surprovisionnement ou non adressables "
                "peuvent rester hors traitement. Aucune garantie PURGE ou DESTROY.")


def clear_report_rows(data):
    """Report display/PDF facts; not a new unvalidated claim in the JSON."""
    from native_methods import ATA_CLEAR_METHOD
    if not isinstance(data, dict) or data.get("method") != ATA_CLEAR_METHOD:
        return ()
    result = validate(PhysicalResult(**data))
    return (
        ("Niveau attesté", "CLEAR" if result.successful else "Non attesté (méthode CLEAR)"),
        ("Périmètre", CLEAR_SCOPE),
        ("Limites", CLEAR_LIMITS),
        ("Octets écrits", result.bytes_erased),
        ("Octets relus et vérifiés", result.bytes_verified),
        ("Vérification intégrale après synchronisation", "Attestée" if result.successful else "Non attestée"),
        ("Retour de commande native", "Sans objet (écrasement logique)"),
    )
