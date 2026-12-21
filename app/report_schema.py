"""Versioned technical report format."""

import json
import re
from datetime import datetime
from core import VERSION, new_id
from identity import (
    ERASER_NAME,
    LEGACY_ENGINE_NAME,
    REPORT_PREFIX,
    LEGACY_REPORT_PREFIX,
)

SCHEMA_VERSION = 1

RESULTS = {
    "SIMULATION",
    "ÉCHEC",
    "ANNULATION",
}

PC_FIELDS = (
    "Marque",
    "Modèle",
    "N° de série",
)


def clean(value):
    return str(value or "").strip() or "Non disponible"


def create_report(
    disk,
    primary,
    pc,
    start,
    end,
    method,
    result,
    detail,
    client="",
    technician="",
):
    if type(primary) is not bool:
        raise ValueError("Identification système invalide")

    report = {
        "schema_version": SCHEMA_VERSION,
        "document_type": "disk_erasure_report",
        "report_id": new_id(),
        "engine": {
            "name": ERASER_NAME,
            "version": VERSION,
        },
        "simulation": True,
        "physical_verified": False,
        "support": {
            "manufacturer": clean(disk.brand),
            "model": clean(disk.model),
            "serial": clean(disk.serial),
            "capacity_bytes": disk.size,
            "technology": clean(disk.kind),
            "transport": clean(disk.transport),
            "system_disk": primary,
        },
        "computer": {
            key: clean(pc.get(key))
            for key in PC_FIELDS
        } if primary else None,
        "operation": {
            "method": method,
            "started_at": start.isoformat(),
            "ended_at": end.isoformat(),
            "duration_seconds": (
                end - start
            ).total_seconds(),
            "result": result,
            "verification_detail": detail,
        },
        "intervention": {
            "client": str(client or "").strip(),
            "technician": str(technician or "").strip(),
        },
    }

    validate_report(report)
    return report


def validate_report(report):
    if not isinstance(report, dict):
        raise ValueError("Rapport invalide")

    try:
        if (
            type(report["schema_version"]) is not int
            or report["schema_version"] != SCHEMA_VERSION
        ):
            raise ValueError("Version de schéma incompatible")

        if report["document_type"] != "disk_erasure_report":
            raise ValueError("Type de document invalide")

        if report["simulation"] is not True:
            raise ValueError("Rapport physique interdit")

        if report["physical_verified"] is not False:
            raise ValueError("Vérification physique interdite")

        ident = report["report_id"]

        if (
            not isinstance(ident, str)
            or not re.fullmatch(
                r"(?:VANWA|TDE)-[0-9]{8}-[0-9A-F]{32}",
                ident,
            )
            or "/" in ident
            or "\\" in ident
        ):
            raise ValueError("Identifiant invalide")

        engine = report["engine"]

        expected_engine = (
            LEGACY_ENGINE_NAME
            if ident.startswith(LEGACY_REPORT_PREFIX)
            else ERASER_NAME
        )

        if engine["name"] != expected_engine:
            raise ValueError("Moteur inconnu")

        if not isinstance(engine["version"], str):
            raise ValueError("Version moteur invalide")

        support = report["support"]

        for key in (
            "manufacturer",
            "model",
            "serial",
            "technology",
            "transport",
        ):
            if (
                not isinstance(support[key], str)
                or not support[key].strip()
            ):
                raise ValueError("Identification incomplète")

        capacity = support["capacity_bytes"]

        if type(capacity) is not int or capacity <= 0:
            raise ValueError("Capacité invalide")

        primary = support["system_disk"]

        if type(primary) is not bool:
            raise ValueError("Identification système invalide")

        computer = report["computer"]

        if primary:
            if not isinstance(computer, dict):
                raise ValueError("Identification PC absente")

            for key in PC_FIELDS:
                if (
                    not isinstance(computer[key], str)
                    or not computer[key].strip()
                ):
                    raise ValueError("Identification PC invalide")

        elif computer is not None:
            raise ValueError("Identification PC non autorisée")

        operation = report["operation"]

        if operation["result"] not in RESULTS:
            raise ValueError("Résultat inconnu")

        for key in ("method", "verification_detail"):
            if (
                not isinstance(operation[key], str)
                or not operation[key].strip()
            ):
                raise ValueError("Opération incomplète")

        start = datetime.fromisoformat(
            operation["started_at"]
        )

        end = datetime.fromisoformat(
            operation["ended_at"]
        )

        if start.utcoffset() is None or end.utcoffset() is None:
            raise ValueError("Fuseau horaire absent")

        duration = operation["duration_seconds"]

        if (
            type(duration) not in (int, float)
            or end < start
            or duration != (end - start).total_seconds()
        ):
            raise ValueError("Durée incohérente")

        intervention = report["intervention"]

        for key in ("client", "technician"):
            if not isinstance(intervention[key], str):
                raise ValueError("Intervention invalide")

    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Structure de rapport invalide") from exc

    return report


def serialize_report(report):
    validate_report(report)

    return json.dumps(
        report,
        ensure_ascii=False,
        indent=2,
        allow_nan=False,
    ) + "\n"


def deserialize_report(text):
    report = json.loads(text)
    return validate_report(report)
