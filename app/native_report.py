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


def physical_proof_rows(native_data=None,hdd_data=None,*,capacity=None,exported=True):
    """Derive presentation facts from validated measurements; never upgrade JSON.

    This is not a new signed claim and does not infer a standardized PURGE
    classification from an advertised or successful native operation.
    """
    if native_data is not None:
        clear=clear_report_rows(native_data)
        if clear:
            if not exported:
                return tuple((label,"Non attesté (rapport individuel non enregistré)" if label=="Niveau attesté" else value)
                             for label,value in clear)
            return clear
        result=validate(PhysicalResult(**native_data))
        verified=result.successful and exported
        return (
            ("Niveau attesté","Achèvement natif vérifié ; niveau normalisé non classé" if verified else "Non attesté"),
            ("Périmètre","Support identifié et capacité rapportée ; étendue native détaillée non attestée par ce schéma."),
            ("Limites","Le statut du contrôleur ne démontre pas à lui seul la couverture des zones réservées, remappées, autres espaces ou clés. Aucune attestation PURGE ou DESTROY."),
            ("État natif final",result.state),
            ("Retour de commande native",result.native_return_code),
            ("Méthode de vérification",result.verification_method or "Non attestée"),
            ("Octets écrits",result.bytes_erased if result.bytes_erased is not None else "Non mesuré par le moteur natif"),
            ("Octets relus et vérifiés",result.bytes_verified if result.bytes_verified is not None else "Non mesuré par le moteur natif"),
        )
    if hdd_data is not None:
        from hdd_measurements import validate_measurements
        data=validate_measurements(hdd_data,capacity)
        verified=data["state"]=="completed" and exported
        return (
            ("Niveau attesté","CLEAR" if verified else "Non attesté (écrasement logique)"),
            ("Périmètre",CLEAR_SCOPE),
            ("Limites",CLEAR_LIMITS),
            ("Octets écrits",data["written"]),
            ("Octets relus et vérifiés",data["verified"]),
            ("Erreurs écriture / synchronisation / vérification",
             f'{data["write_errors"]} / {data["sync_errors"]} / {data["verification_errors"]}'),
            ("Vérification intégrale après synchronisation","Attestée" if verified else "Non attestée"),
        )
    return ()
