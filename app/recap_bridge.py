"""Bridge between individual outcomes and intervention recap."""

from pathlib import Path

from recap_schema import create_recap
from recap_storage import save_recap


def build_support(disk, outcome, primary):
    """Preserve technical and export results independently."""

    return {
        "manufacturer": disk.brand,
        "model": disk.model,
        "serial": disk.serial,
        "capacity_bytes": disk.size,
        "technology": disk.kind,
        "transport": disk.transport,
        "system_disk": primary,
        "method": outcome.method,
        "technical_result": outcome.technical_result,
        "technical_detail": (
            str(outcome.technical_detail or "").strip()
            or "Aucun détail technique disponible"
        ),
        "exported": outcome.exported,
        "export_error": outcome.export_error,
        "report_id": (
            Path(outcome.path).stem
            if outcome.exported else None
        ),
    }


def record_recap(
    root,
    records,
    primaries,
    start,
    end,
    client="",
    technician="",
):
    """Save a recap only for multisupport interventions."""

    records = list(records)

    if not records:
        raise ValueError("Aucun support traité")

    if len(records) == 1:
        return None

    supports = [
        build_support(
            disk,
            outcome,
            primaries[disk.path],
        )
        for disk, outcome in records
    ]

    recap = create_recap(
        supports,
        start,
        end,
        client,
        technician,
    )

    return save_recap(root, recap)
