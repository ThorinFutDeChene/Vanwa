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

from hdd_measurements import validate_measurements, STATES
from native_report import (
    NATIVE_STATES,
    validate_native,
    technical_metrics as native_technical_metrics,
)

SCHEMA_VERSION = 2
UNCLASSIFIED_SCHEMA_VERSION = 3
ATTEMPT_SCHEMA_VERSION = 4
ATTEMPT_RESULTS = frozenset({"BLOQUÉ", "ANNULATION", "INDÉTERMINÉ"})
ATTEMPT_KEY = "physical_attempt"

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
    if primary is False:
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
        elif key == 'system_uuid' and support['system_disk'] is None:
            if status != 'unavailable' or value is not None:
                raise ValueError('UUID du support système non établi')
        elif key == 'system_uuid' and support['system_disk'] is False:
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


def validate_processing_computer(computer):
    """Host identity is distinct from the role/UUID of the erased disk."""
    if not isinstance(computer, dict) or not set(PC_FIELDS) <= set(computer) <= set(PC_FIELDS) | {"UUID système"}:
        raise ValueError("Identification ordinateur de traitement invalide")
    for key in PC_FIELDS:
        if not isinstance(computer[key], str) or not computer[key].strip():
            raise ValueError("Identification ordinateur de traitement incomplète")
    if "UUID système" in computer:
        value = computer["UUID système"]
        try:
            ident = UUID(value)
            if str(ident) != value or ident.int in (0, (1 << 128) - 1):
                raise ValueError("UUID ordinateur invalide")
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("UUID ordinateur invalide") from exc
    return computer


def processing_computer(pc):
    from computer_identity import normalize_identity
    return validate_processing_computer(normalize_identity(pc))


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
    physical_metrics=None,
    native_metrics=None,
    physical_attempt=None,
):
    if primary is not None and type(primary) is not bool:
        raise ValueError("Identification système invalide")

    report = {
        "schema_version": UNCLASSIFIED_SCHEMA_VERSION if primary is None else SCHEMA_VERSION,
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
        } if primary else processing_computer(pc) if primary is None else None,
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
    if physical_metrics is not None:
        if virtual_metrics is not None:
            raise ValueError("Mesures physiques et virtuelles incompatibles")

        data = validate_measurements(physical_metrics, disk.size)
        report["simulation"] = False
        report["physical_verified"] = data["state"] == "completed"
        report["physical_hdd_metrics"] = dict(data)
        report["technical_metrics"] = physical_hdd_metrics(
            report["technical_metrics"], data
        )

    if native_metrics is not None:
        if physical_metrics is not None or virtual_metrics is not None:
            raise ValueError("Mesures physiques incompatibles")

        native = validate_native(
            native_metrics, report["support"]
        )

        report["simulation"] = False
        report["physical_verified"] = native.successful
        report["native_ssd_metrics"] = native.to_dict()
        report["technical_metrics"] = native_technical_metrics(
            report["technical_metrics"], native
        )

    if physical_attempt is not None:
        if any(x is not None for x in (physical_metrics, native_metrics, virtual_metrics)):
            raise ValueError("Mesures physiques et tentative sans mesures incompatibles")
        report["schema_version"] = ATTEMPT_SCHEMA_VERSION
        report["simulation"] = False
        report["physical_verified"] = False
        report[ATTEMPT_KEY] = dict(physical_attempt)
        report["technical_metrics"] = attempt_metrics(report["technical_metrics"])

    validate_report(report)
    return report


def validate_report(report):
    if not isinstance(report, dict):
        raise ValueError("Rapport invalide")

    try:
        if (
            type(report["schema_version"]) is not int
            or report["schema_version"] not in (1, SCHEMA_VERSION, UNCLASSIFIED_SCHEMA_VERSION, ATTEMPT_SCHEMA_VERSION)
        ):
            raise ValueError("Version de schéma incompatible")

        if report["document_type"] != "disk_erasure_report":
            raise ValueError("Type de document invalide")

        if type(report["simulation"]) is not bool:
            raise ValueError("Mode invalide")

        if type(report["physical_verified"]) is not bool:
            raise ValueError("Verification invalide")

        attempt = report["schema_version"] == ATTEMPT_SCHEMA_VERSION
        if attempt != (ATTEMPT_KEY in report):
            raise ValueError("Tentative physique hors schéma")
        if attempt and report["simulation"]:
            raise ValueError("Tentative physique non simulée obligatoire")

        if report["simulation"]:
            if report["physical_verified"]:
                raise ValueError("Verification physique interdite")
            if (
                "physical_hdd_metrics" in report
                or "native_ssd_metrics" in report
            ):
                raise ValueError("Mesures physiques hors contexte")
        elif report["schema_version"] not in (SCHEMA_VERSION, UNCLASSIFIED_SCHEMA_VERSION, ATTEMPT_SCHEMA_VERSION):
            raise ValueError("Rapport physique incompatible")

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

        unclassified = report["schema_version"] == UNCLASSIFIED_SCHEMA_VERSION or (attempt and primary is None)
        if (unclassified and primary is not None) or (not unclassified and type(primary) is not bool):
            raise ValueError("Identification système invalide")

        computer = report["computer"]

        if unclassified:
            validate_processing_computer(computer)
        elif primary:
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

        allowed_results = (
            ATTEMPT_RESULTS if attempt else RESULTS if report["simulation"]
            else set(STATES.values()) | set(NATIVE_STATES.values())
        )
        if operation["result"] not in allowed_results:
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

        if attempt:
            validate_attempt_report(report)
        elif report["schema_version"] in (SCHEMA_VERSION, UNCLASSIFIED_SCHEMA_VERSION):
            if report["simulation"]:
                validate_metrics(report["technical_metrics"], support)
            else:
                validate_physical_report(report)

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



def attempt_metrics(base):
    """No fabricated readings when physical execution has no validated result."""
    metrics = {key: {"status": "unavailable", "value": None} for key in TECHNICAL_FIELDS}
    metrics["system_uuid"] = dict(base["system_uuid"])
    return metrics


def validate_attempt_report(report):
    """Validate a factual intervention record, never a successful certificate."""
    support = report["support"]
    operation = report["operation"]
    attempt = report[ATTEMPT_KEY]
    if not isinstance(attempt, dict) or set(attempt) != {"status", "code", "phase", "journal_id"}:
        raise ValueError("Tentative physique incomplète")
    if report["physical_verified"] is not False or report.get("simulation", False):
        raise ValueError("Tentative sans résultat jamais certifiable")
    if any(field in report for field in ("physical_hdd_metrics", "native_ssd_metrics", "virtual_hdd_metrics")):
        raise ValueError("Mesures incompatibles avec une tentative sans résultat")
    status = attempt["status"]
    result = operation["result"]
    phase = attempt["phase"]
    if status == "not_started":
        if result not in ("BLOQUÉ", "ANNULATION") or phase != "preflight":
            raise ValueError("Blocage avant démarrage incohérent")
    elif status == "unconfirmed":
        if result not in ("INDÉTERMINÉ", "ANNULATION") or phase != "execution":
            raise ValueError("Résultat physique non confirmé incohérent")
    else:
        raise ValueError("État de tentative physique invalide")
    if not isinstance(attempt["code"], str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", attempt["code"]):
        raise ValueError("Code de cause invalide")
    journal = attempt["journal_id"]
    if not isinstance(journal, str) or not re.fullmatch(r"VANWA-DIAG-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}[.]jsonl", journal):
        raise ValueError("Identifiant de journal invalide")
    metrics = report["technical_metrics"]
    if not isinstance(metrics, dict) or set(metrics) != set(TECHNICAL_FIELDS):
        raise ValueError("Métriques indisponibles incomplètes")
    if metrics != attempt_metrics(metrics):
        raise ValueError("Mesures physiques non attestées")
    from types import SimpleNamespace
    base = simulation_metrics(SimpleNamespace(size=support["capacity_bytes"]), support["system_disk"])
    base["system_uuid"] = metrics["system_uuid"]
    validate_metrics(base, support)


def physical_hdd_metrics(base, data):
    metrics = {
        key: {"status": "unavailable", "value": None}
        for key in TECHNICAL_FIELDS
    }
    metrics["system_uuid"] = dict(base["system_uuid"])

    values = {
        "bytes_erased": data["written"],
        "percent_erased": 100 * data["written"] / data["capacity"],
        "write_errors": data["write_errors"],
        "sync_errors": data["sync_errors"],
        "verification_errors": data["verification_errors"],
        "native_final_state": data["state"],
    }

    if data["state"] == "completed":
        values.update({
            "apparent_capacity_bytes": data["capacity"],
            "real_capacity_bytes": data["capacity"],
            "final_pass_type": "zero",
            "verification_mode": "full_readback",
            "rounds_requested": 1,
            "rounds_completed": 1,
            "hpa_present": False,
            "hpa_size_bytes": 0,
            "dco_present": False,
            "dco_size_bytes": 0,
        })

    for key, value in values.items():
        metrics[key] = {"status": "measured", "value": value}

    return metrics


def validate_physical_report(report):
    support = report["support"]

    if support["technology"] in ("SSD", "NVMe"):
        validate_native_report(report)
        return

    if "native_ssd_metrics" in report:
        raise ValueError("Mesures natives hors contexte")

    if support["technology"] != "HDD":
        raise ValueError("Technologie physique non qualifiee")

    if support["transport"].lower() not in ("ata", "sata"):
        raise ValueError("Transport physique non qualifie")

    if "virtual_hdd_metrics" in report:
        raise ValueError("Mesures virtuelles incompatibles")

    data = validate_measurements(
        report["physical_hdd_metrics"],
        support["capacity_bytes"],
    )

    if report["operation"]["result"] != STATES[data["state"]]:
        raise ValueError("Resultat physique incoherent")

    if report["physical_verified"] != (data["state"] == "completed"):
        raise ValueError("Verification physique incoherente")

    metrics = report["technical_metrics"]

    if not isinstance(metrics, dict) or set(metrics) != set(TECHNICAL_FIELDS):
        raise ValueError("Metriques physiques incompletes")

    expected = physical_hdd_metrics(metrics, data)

    if json.dumps(metrics, sort_keys=True, allow_nan=False) != json.dumps(
        expected, sort_keys=True, allow_nan=False
    ):
        raise ValueError("Metriques physiques incoherentes")

    # Reutilisation du validateur historique pour le seul UUID.
    from types import SimpleNamespace
    base = simulation_metrics(
        SimpleNamespace(size=support["capacity_bytes"]),
        support["system_disk"],
    )
    base["system_uuid"] = metrics["system_uuid"]
    validate_metrics(base, support)


def validate_native_report(report):
    support = report["support"]

    if (
        "virtual_hdd_metrics" in report
        or "physical_hdd_metrics" in report
    ):
        raise ValueError("Mesures incompatibles")

    native = validate_native(
        report["native_ssd_metrics"], support
    )

    operation = report["operation"]

    if operation["method"] != native.method:
        raise ValueError("Methode native incoherente")

    if operation["result"] != NATIVE_STATES[native.state]:
        raise ValueError("Etat natif incoherent")

    if report["physical_verified"] != native.successful:
        raise ValueError("Verification native incoherente")

    metrics = report["technical_metrics"]

    if not isinstance(metrics, dict) or set(metrics) != set(TECHNICAL_FIELDS):
        raise ValueError("Metriques natives incompletes")

    expected = native_technical_metrics(metrics, native)

    if json.dumps(metrics, sort_keys=True, allow_nan=False) != json.dumps(
        expected, sort_keys=True, allow_nan=False
    ):
        raise ValueError("Metriques natives incoherentes")

    from types import SimpleNamespace

    base = simulation_metrics(
        SimpleNamespace(size=support["capacity_bytes"]),
        support["system_disk"],
    )

    base["system_uuid"] = metrics["system_uuid"]

    validate_metrics(base, support)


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
