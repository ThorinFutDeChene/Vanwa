"""Versioned technical report format."""

import json
import re
from uuid import UUID
from datetime import datetime
from core import VERSION, new_id
from identity import (
    ERASER_NAME,
    LEGACY_ENGINE_NAME,
    REPORT_PREFIX,
    LEGACY_REPORT_PREFIX,
)

SCHEMA_VERSION = 2

# Physical measurements are never inferred from simulated progress.
TECHNICAL_FIELDS = (
    'system_uuid', 'apparent_capacity_bytes', 'real_capacity_bytes',
    'prng_algorithm', 'final_pass_type', 'verification_mode',
    'bytes_erased', 'percent_erased', 'rounds_requested', 'rounds_completed',
    'hpa_present', 'hpa_size_bytes', 'dco_present', 'dco_size_bytes',
    'write_errors', 'sync_errors', 'verification_errors',
    'average_throughput_bytes_per_second', 'native_final_state',
    'controller_return_code',
)


def simulation_metrics(disk, primary):
    metrics = {key: {'status': 'unavailable', 'value': None}
               for key in TECHNICAL_FIELDS}
    metrics['apparent_capacity_bytes'] = {'status': 'simulation', 'value': disk.size}
    if not primary:
        metrics['system_uuid']['status'] = 'not_applicable'
    return metrics


def validate_metrics(metrics, support):
    if not isinstance(metrics, dict) or set(metrics) != set(TECHNICAL_FIELDS):
        raise ValueError('Metriques techniques incompletes')
    for key, entry in metrics.items():
        if not isinstance(entry, dict) or set(entry) != {'status', 'value'}:
            raise ValueError('Metrique invalide')
        status, value = entry['status'], entry['value']
        if key == 'apparent_capacity_bytes':
            if status != 'simulation' or type(value) is not int or value != support['capacity_bytes']:
                raise ValueError('Capacite simulee incoherente')
        elif key == 'system_uuid' and not support['system_disk']:
            if status != 'not_applicable' or value is not None:
                raise ValueError('UUID hors support systeme')
        elif key == 'system_uuid' and status == 'measured':
            try:
                ident = UUID(value)
                if ident.int in (0, (1 << 128) - 1) or str(ident) != value:
                    raise ValueError('UUID invalide')
            except (ValueError, TypeError, AttributeError) as exc:
                raise ValueError('UUID invalide') from exc
        elif status != 'unavailable' or value is not None:
            raise ValueError('Mesure physique non qualifiee')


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
    virtual_metrics=None,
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

    report["technical_metrics"] = simulation_metrics(disk, primary)
    if primary:
        try:
            ident = UUID(str(pc.get('UUID système', '')))
            if ident.int not in (0, (1 << 128) - 1):
                report['technical_metrics']['system_uuid'] = {'status': 'measured', 'value': str(ident)}
        except (ValueError, TypeError):
            pass
    if virtual_metrics is not None:
        report["virtual_hdd_metrics"] = dict(virtual_metrics)
    validate_report(report)
    return report


def validate_report(report):
    if not isinstance(report, dict):
        raise ValueError("Rapport invalide")

    try:
        if (
            type(report["schema_version"]) is not int
            or report["schema_version"] not in (1, SCHEMA_VERSION)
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

        if report["schema_version"] == 2:
            validate_metrics(report["technical_metrics"], support)

        if "virtual_hdd_metrics" in report:
            m = report["virtual_hdd_metrics"]
            if support["technology"] != "HDD" or operation["result"] != "SIMULATION":
                raise ValueError("Mesures virtuelles hors contexte")
            if not isinstance(m, dict) or set(m) != {"capacity", "written", "verified", "write_errors", "sync_errors", "verification_errors", "elapsed", "state", "detail"}:
                raise ValueError("Mesures virtuelles invalides")
            if any(type(m[k]) is not int for k in ("capacity", "written", "verified", "write_errors", "sync_errors", "verification_errors")):
                raise ValueError("Compteurs virtuels invalides")
            if m["capacity"] != 32*1024*1024 or m["written"] != m["capacity"] or m["verified"] != m["capacity"] or m["state"] != "completed":
                raise ValueError("Recette virtuelle incomplete")
            if any(m[k] != 0 for k in ("write_errors", "sync_errors", "verification_errors")):
                raise ValueError("Erreurs virtuelles")
            import math
            if type(m["elapsed"]) not in (int, float) or not math.isfinite(m["elapsed"]) or m["elapsed"] < 0 or not isinstance(m["detail"], str):
                raise ValueError("Duree virtuelle invalide")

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
