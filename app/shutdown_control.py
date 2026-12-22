"""Explicit shutdown control, simulated by default."""

import os
import subprocess
from pathlib import Path


LIVE_MOUNT = Path("/run/vanwa-data")
LIVE_OUTPUT = LIVE_MOUNT / "certificat"
LIVE_APP = Path("/opt/vanwa/ui.py")


def live_authorized(requested, application, output):
    if requested is not True:
        return False

    try:
        if Path(application).resolve() != LIVE_APP:
            return False

        if Path(output).resolve() != LIVE_OUTPUT:
            return False

        cmdline = Path("/proc/cmdline").read_text(
            encoding="utf-8"
        ).split()

        return (
            "boot=live" in cmdline
            and os.path.ismount(LIVE_MOUNT)
            and any(
                (LIVE_MOUNT / marker).is_file()
                for marker in (
                    ".vanwa-recette",
                    ".thorinux-recette",
                )
            )
        )

    except OSError:
        return False


def shutdown_message(records, summary_failed=False):
    if not records:
        raise ValueError("Aucune intervention terminee")

    missing = sum(
        not outcome.exported
        for _, outcome in records
    )

    anomalies = sum(
        outcome.technical_result != "SIMULATION"
        for _, outcome in records
    )

    lines = ["Éteindre l'ordinateur ?"]

    if anomalies:
        lines.append(
            f"{anomalies} support(s) avec anomalie "
            "ou annulation."
        )

    if missing:
        lines.append(
            f"ATTENTION : {missing} rapport(s) "
            "non enregistré(s)."
        )

    if summary_failed:
        lines.append(
            "ATTENTION : le récapitulatif "
            "multisupport n'a pas été enregistré."
        )

    if missing or summary_failed:
        lines.append(
            "Les données non enregistrées "
            "risquent d'être perdues."
        )

    return "\n\n".join(lines)


def request_poweroff(
    *,
    running,
    records,
    requested,
    application,
    output,
    runner=None,
):
    if running or not records:
        raise RuntimeError(
            "Extinction interdite avant la fin "
            "de l'intervention"
        )

    if requested is not True:
        return "SIMULATED"

    if not live_authorized(
        requested, application, output
    ):
        raise PermissionError(
            "Environnement Live Vanwa non autorise"
        )

    if runner is None:
        runner = subprocess.run

    # Synchronize the writable USB filesystem.
    # Abort shutdown if synchronization fails.
    runner(
        ["/usr/bin/sync", "-f", str(LIVE_MOUNT)],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )

    # Recheck the environment before requesting poweroff.
    if not live_authorized(
        requested, application, output
    ):
        raise PermissionError(
            "Partition Live devenue indisponible"
        )

    runner(
        ["/usr/bin/systemctl", "poweroff"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )

    return "REQUESTED"
