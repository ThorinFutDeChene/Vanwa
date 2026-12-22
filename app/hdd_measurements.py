"""Validation des mesures issues du moteur HDD physique."""

import math
from dataclasses import asdict


COUNTERS = (
    "capacity",
    "written",
    "verified",
    "write_errors",
    "sync_errors",
    "verification_errors",
)

STATES = {
    "completed": "SUCCÈS",
    "failed": "ÉCHEC",
    "cancelled": "ANNULATION",
}


def validate_measurements(data, capacity):
    if not isinstance(data, dict):
        raise ValueError("Mesures invalides")

    if set(data) != set(COUNTERS) | {
        "elapsed", "state", "detail"
    }:
        raise ValueError("Mesures incompletes")

    for key in COUNTERS:
        if type(data[key]) is not int or data[key] < 0:
            raise ValueError("Compteur invalide : " + key)

    if data["capacity"] != capacity or capacity <= 0:
        raise ValueError("Capacite incoherente")

    if not 0 <= data["verified"] <= data["written"] <= capacity:
        raise ValueError("Volume traite incoherent")

    elapsed = data["elapsed"]
    if (
        type(elapsed) not in (int, float)
        or not math.isfinite(elapsed)
        or elapsed < 0
    ):
        raise ValueError("Duree invalide")

    if data["state"] not in STATES:
        raise ValueError("Etat inconnu")

    if not isinstance(data["detail"], str) or not data["detail"].strip():
        raise ValueError("Detail absent")

    if data["state"] == "completed":
        if data["written"] != capacity or data["verified"] != capacity:
            raise ValueError("Effacement incomplet")

        if any(data[key] for key in (
            "write_errors",
            "sync_errors",
            "verification_errors",
        )):
            raise ValueError("Effacement avec erreurs")

    return data


def measurements(result):
    return validate_measurements(
        asdict(result), result.capacity
    )


def operation_result(result):
    data = measurements(result)
    return STATES[data["state"]]


def physical_verified(result):
    data = measurements(result)
    return data["state"] == "completed"


def completion_percent(result):
    data = measurements(result)
    return 100 * data["written"] / data["capacity"]
