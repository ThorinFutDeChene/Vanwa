"""Versioned multisupport intervention recap."""

import json
import re
import uuid
from report_schema import (validate_metrics, validate_physical_report,
                           validate_processing_computer, processing_computer, validate_attempt_report)

from datetime import datetime
from identity import ERASER_NAME, VERSION

SCHEMA_VERSION = 1
UNCLASSIFIED_SCHEMA_VERSION = 2
ATTEMPT_SCHEMA_VERSION = 3
ATTEMPT_UNCLASSIFIED_SCHEMA_VERSION = 4

RESULTS = frozenset({
    "SIMULATION",
    "SUCCÈS",
    "ÉCHEC",
    "ANNULATION",
    "INDÉTERMINÉ",
    "BLOQUÉ",
})

REPORT_ID = re.compile(
    r"VANWA-[0-9]{8}-[0-9A-F]{32}"
)

RECAP_ID = re.compile(
    r"VANWA-RECAP-[0-9]{8}-[0-9A-F]{32}"
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def parse_date(value):
    require(isinstance(value, str), "Date invalide")
    parsed = datetime.fromisoformat(value)
    require(
        parsed.utcoffset() is not None,
        "Fuseau horaire obligatoire",
    )
    return parsed


def is_physical(support):
    return (
        "physical_hdd_metrics" in support
        or "native_ssd_metrics" in support
        or "physical_attempt" in support
    )


def compute_counts(supports):
    return {
        "total": len(supports),
        "total_capacity_bytes": sum(
            s["capacity_bytes"] for s in supports
        ),
        "technical_success": sum(
            s["technical_result"] in ("SIMULATION", "SUCCÈS")
            for s in supports
        ),
        "technical_failure": sum(
            s["technical_result"] in ("ÉCHEC", "INDÉTERMINÉ", "BLOQUÉ")
            for s in supports
        ),
        "cancelled": sum(
            s["technical_result"] == "ANNULATION"
            for s in supports
        ),
        "exported": sum(
            s["exported"] for s in supports
        ),
        "export_failed": sum(
            not s["exported"] for s in supports
        ),
        "successful": sum(
            s["technical_result"] in ("SIMULATION", "SUCCÈS")
            and s["exported"]
            for s in supports
        ),
    }


def create_recap(
    supports,
    start,
    end,
    client="",
    technician="",
    computer=None,
):
    supports = [dict(s) for s in supports]
    unclassified = bool(supports) and all(s["system_disk"] is None for s in supports)
    if unclassified and computer is None:
        raise ValueError("Ordinateur de traitement absent")
    if not unclassified and computer is not None:
        raise ValueError("Ordinateur hors récapitulatif non classé")

    has_attempt = any("physical_attempt" in s for s in supports)
    schema = ((ATTEMPT_UNCLASSIFIED_SCHEMA_VERSION if unclassified else ATTEMPT_SCHEMA_VERSION) if has_attempt
              else UNCLASSIFIED_SCHEMA_VERSION if unclassified else SCHEMA_VERSION)
    recap = {
        "schema_version": schema,
        "document_type": "disk_erasure_recap",
        "recap_id": (
            f"VANWA-RECAP-{start:%Y%m%d}-"
            f"{uuid.uuid4().hex.upper()}"
        ),
        "engine": {
            "name": ERASER_NAME,
            "version": VERSION,
        },
        "simulation": not any(is_physical(s) for s in supports),
        "physical_verified": all(is_physical(s) and s["technical_result"] == "SUCCÈS" and s["exported"] for s in supports),
        "intervention": {
            "client": str(client or "").strip(),
            "technician": str(technician or "").strip(),
        },
        "operation": {
            "started_at": start.isoformat(),
            "ended_at": end.isoformat(),
            "duration_seconds": (
                end - start
            ).total_seconds(),
        },
        "supports": supports,
        "counts": compute_counts(supports),
    }

    if unclassified:
        recap["computer"] = processing_computer(computer)
    return validate_recap(recap)


def validate_recap(recap):
    require(isinstance(recap, dict), "Récapitulatif invalide")

    try:
        require(
            type(recap["schema_version"]) is int
            and recap["schema_version"] in (SCHEMA_VERSION, UNCLASSIFIED_SCHEMA_VERSION, ATTEMPT_SCHEMA_VERSION, ATTEMPT_UNCLASSIFIED_SCHEMA_VERSION),
            "Version de schéma incompatible",
        )
        require(
            recap["document_type"] == "disk_erasure_recap",
            "Type de document invalide",
        )
        require(
            isinstance(recap["recap_id"], str)
            and RECAP_ID.fullmatch(recap["recap_id"]),
            "Identifiant récapitulatif invalide",
        )
        require(
            type(recap["simulation"]) is bool,
            "Rapport physique interdit",
        )
        require(
            type(recap["physical_verified"]) is bool,
            "Vérification physique interdite",
        )

        engine = recap["engine"]

        require(
            engine["name"] == ERASER_NAME,
            "Moteur inconnu",
        )
        require(
            isinstance(engine["version"], str)
            and bool(engine["version"].strip()),
            "Version moteur invalide",
        )

        intervention = recap["intervention"]

        for field in ("client", "technician"):
            require(
                isinstance(intervention[field], str),
                "Intervention invalide",
            )

        operation = recap["operation"]
        start = parse_date(operation["started_at"])
        end = parse_date(operation["ended_at"])

        duration = operation["duration_seconds"]

        require(
            type(duration) in (int, float)
            and duration >= 0
            and duration == (end - start).total_seconds(),
            "Durée incohérente",
        )

        supports = recap["supports"]
        attempt_schema = recap["schema_version"] in (ATTEMPT_SCHEMA_VERSION, ATTEMPT_UNCLASSIFIED_SCHEMA_VERSION)
        unclassified = recap["schema_version"] in (UNCLASSIFIED_SCHEMA_VERSION, ATTEMPT_UNCLASSIFIED_SCHEMA_VERSION)
        if unclassified:
            validate_processing_computer(recap["computer"])
        elif "computer" in recap:
            raise ValueError("Ordinateur hors récapitulatif non classé")

        require(
            isinstance(supports, list)
            and len(supports) >= 2,
            "Deux supports minimum",
        )

        references = set()
        primary_count = 0

        for support in supports:
            require(
                isinstance(support, dict),
                "Support invalide",
            )

            for field in (
                "manufacturer",
                "model",
                "serial",
                "technology",
                "transport",
                "method",
                "technical_detail",
            ):
                require(
                    isinstance(support[field], str)
                    and bool(support[field].strip()),
                    f"Champ support invalide : {field}",
                )

            require(
                type(support["capacity_bytes"]) is int
                and support["capacity_bytes"] > 0,
                "Capacité invalide",
            )
            require(
                support["system_disk"] is None if unclassified else type(support["system_disk"]) is bool,
                "Identification système invalide",
            )

            if is_physical(support):
                measurement_keys = [
                    key for key in (
                        "physical_hdd_metrics",
                        "native_ssd_metrics",
                        "physical_attempt",
                    )
                    if key in support
                ]

                require(
                    len(measurement_keys) == 1,
                    "Mesures physiques incompatibles",
                )

                key = measurement_keys[0]

                validator = validate_attempt_report if key == "physical_attempt" else validate_physical_report
                require(key != "physical_attempt" or attempt_schema, "Tentative physique hors schéma")
                validator({
                    "support": support,
                    key: support[key],
                    "technical_metrics": support["technical_metrics"],
                    "operation": {
                        "result": support["technical_result"],
                        "method": support["method"],
                    },
                    "physical_verified": support["technical_result"] == "SUCCÈS",
                })
            else:
                require(support["technical_result"] not in ("SUCCÈS", "BLOQUÉ"), "Résultat physique sans preuve")
                if "technical_metrics" in support:
                    validate_metrics(support["technical_metrics"], support)

            primary_count += support["system_disk"] is True

            require(
                support["technical_result"] in RESULTS,
                "Résultat technique invalide",
            )
            require(
                type(support["exported"]) is bool,
                "État export invalide",
            )
            require(
                isinstance(support["export_error"], str),
                "Erreur export invalide",
            )

            reference = support["report_id"]

            if support["exported"]:
                require(
                    isinstance(reference, str)
                    and REPORT_ID.fullmatch(reference),
                    "Référence individuelle invalide",
                )
                require(
                    reference not in references,
                    "Référence individuelle dupliquée",
                )
                require(
                    support["export_error"] == "",
                    "Export incohérent",
                )
                references.add(reference)

            else:
                require(
                    reference is None,
                    "Référence export non disponible",
                )
                require(
                    bool(support["export_error"].strip()),
                    "Erreur export non renseignée",
                )

        require(
            primary_count <= 1,
            "Plusieurs disques système",
        )

        require(attempt_schema == any("physical_attempt" in s for s in supports), "Schéma de tentative incohérent")
        require(recap["simulation"] == (not any(is_physical(s) for s in supports)), "Mode incoherent")
        require(recap["physical_verified"] == all(is_physical(s) and s["technical_result"] == "SUCCÈS" and s["exported"] for s in supports), "Verification incoherente")
        expected = compute_counts(supports)
        counts = recap["counts"]

        require(
            isinstance(counts, dict)
            and counts.keys() == expected.keys(),
            "Compteurs invalides",
        )

        for key, value in expected.items():
            require(
                type(counts[key]) is int
                and counts[key] == value,
                f"Compteur incohérent : {key}",
            )

    except (KeyError, TypeError) as exc:
        raise ValueError(
            "Structure récapitulative invalide"
        ) from exc

    return recap


def serialize_recap(recap):
    validate_recap(recap)

    return json.dumps(
        recap,
        ensure_ascii=False,
        indent=2,
        allow_nan=False,
    ) + "\n"


def deserialize_recap(text):
    return validate_recap(json.loads(text))
