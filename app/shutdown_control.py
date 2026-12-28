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


def shutdown_message(records, summary_failed=False, *, terminal=False, unresolved=0):
    if not records and not terminal:
        raise ValueError("Aucune intervention terminee")

    missing = sum(
        not outcome.exported
        for _, outcome in records
    )

    anomalies = sum(
        outcome.technical_result not in ("SIMULATION", "SUCCÈS")
        for _, outcome in records
    )

    lines = ["Éteindre l'ordinateur ?"]

    if anomalies:
        lines.append(
            f"{anomalies} support(s) avec anomalie "
            "ou annulation."
        )

    if unresolved:
        lines.append(f"{unresolved} support(s) sans résultat confirmé.")
    if unresolved or any(outcome.technical_result in ("INDÉTERMINÉ", "ANNULATION") for _, outcome in records):
        lines.append("Une opération firmware peut encore être active. Vérifier son état avant extinction.")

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
    terminal=False,
    audit=None,
):
    if running or (not records and not terminal):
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

    # Before systemctl can terminate this process, durably record the exact
    # non-forced request. The final completion cannot be claimed after exit.
    if audit is not None:
        audit.emit("shutdown.request", confirmed=True)

    runner(
        ["/usr/bin/systemctl", "poweroff"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )

    return "REQUESTED"



class ShutdownAudit:
    """Independent retained diagnostic, not appended to an erasure journal."""
    def __init__(self, output):
        import uuid
        import diagnostic_journal as diag
        metadata = diag.environment(live=True)
        metadata["journal_kind"] = "manual_shutdown"
        self.journal = diag.Journal(
            output, str(uuid.uuid4()),
            {"model": "Arrêt manuel", "serial": "Sans objet"},
            metadata, live=True,
        )
        self.error = ""

    def emit(self, event, severity="INFO", **data):
        try:
            if not self.journal.emit(event, severity, **data):
                self.error = self.journal.last_error or "Écriture du diagnostic impossible"
        except Exception as exc:
            self.error = str(exc)

    def finish(self, status):
        try:
            if not self.journal.finish(False, status=status):
                self.error = self.journal.last_error or "Finalisation du diagnostic impossible"
        except Exception as exc:
            self.error = str(exc)
            self.journal.close()
