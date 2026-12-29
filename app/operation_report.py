"""Bridge between simulation results and JSON storage."""

from dataclasses import dataclass, replace
from pathlib import Path

from computer_identity import identity_for_support
from report_schema import (
    create_report,
    RESULTS,
    serialize_report,
    deserialize_report,
)
from report_storage import report_relative_path
from document_storage import (
    open_directory_chain,
    read_regular_at,
    verify_directory_identity,
)
from certificates import validate_destination
import os
from report_storage import save_report
from recipe_bridge import recipe_decision


@dataclass(frozen=True)
class OperationReport:

    technical_result: str
    technical_detail: str
    method: str
    path: Path | None = None
    export_error: str = ""
    payload: bytes = b""

    @property
    def recoverable(self):
        return bool(self.payload) and not self.exported

    @property
    def report_id(self):
        if not self.payload:
            return None

        return deserialize_report(
            self.payload.decode("utf-8")
        )["report_id"]

    @property
    def exported(self):
        return (
            self.path is not None
            and not self.export_error
        )

    @property
    def successful(self):
        return (
            self.technical_result in ("SIMULATION", "SUCCÈS")
            and self.exported
        )

    @property
    def batch_state(self):
        if not self.exported:
            return "ECHEC"

        if self.technical_result in ("SIMULATION", "SUCCÈS"):
            return "TERMINE"

        if self.technical_result == "ANNULATION":
            return "ANNULE"

        return "ECHEC"

    @property
    def display_result(self):
        if self.exported:
            return self.technical_result

        return (
            self.technical_result
            + " — ÉCHEC EXPORT"
        )


def record_operation(
    root,
    disk,
    primary,
    computer_snapshot,
    start,
    end,
    result,
    detail,
    client="",
    technician="",
    storage_guard=None,
    physical_metrics=None,
    native_metrics=None,
    physical_attempt=None,
    attempted_method=None,
):
    """Preserve technical results independently of export."""

    from native_report import NATIVE_STATES
    from report_schema import ATTEMPT_RESULTS

    if physical_attempt is not None:
        allowed = ATTEMPT_RESULTS
    elif native_metrics is not None:
        allowed = set(NATIVE_STATES.values())
    elif physical_metrics is not None:
        allowed = {"SUCCÈS", "ÉCHEC", "ANNULATION"}
    else:
        allowed = RESULTS

    if result not in allowed:
        raise ValueError("Resultat technique invalide")

    if primary is not None and type(primary) is not bool:
        raise ValueError("Identification systeme invalide")

    decision = recipe_decision(disk)

    if physical_attempt is None and native_metrics is None and not decision.allowed:
        raise ValueError("Support non admissible")

    if decision.simulation_only is not True:
        raise PermissionError("Operation physique interdite")

    if physical_attempt is not None:
        if not isinstance(attempted_method, str) or not attempted_method.strip():
            raise ValueError("Methode envisagee absente")
        method = attempted_method
    elif native_metrics is not None:
        method = native_metrics["method"]
    elif physical_metrics is not None:
        method = "Ecrasement integral + lecture de controle"
    else:
        method = decision.method

    virtual_metrics = getattr(detail, "virtual_metrics", None)
    detail = (
        str(detail or "").strip()
        or "Aucun detail technique disponible"
    )

    payload = b""

    try:
        pc = identity_for_support(
            computer_snapshot,
            primary,
        )

        report = create_report(
            disk,
            primary,
            pc,
            start,
            end,
            method,
            result,
            detail,
            client,
            technician,
            virtual_metrics=virtual_metrics,
            physical_metrics=physical_metrics,
            **({"native_metrics": native_metrics}
               if native_metrics is not None else {}),
            **({"physical_attempt": physical_attempt}
               if physical_attempt is not None else {}),
        )

        payload = serialize_report(report).encode("utf-8")
        if storage_guard is not None:
            storage_guard.check()

        path = save_report(root, report)

        if storage_guard is not None:
            storage_guard.check()

    except Exception as exc:
        from diagnostic_journal import failure
        failure("certificate.storage.exception", exc)
        return OperationReport(
            technical_result=result,
            technical_detail=detail,
            method=method,
            payload=payload,
            export_error=(
                f"{type(exc).__name__}: {exc}"
            ),
        )

    return OperationReport(
        technical_result=result,
        technical_detail=detail,
        method=method,
        path=path,
        payload=payload,
    )


def confirm_existing_report(root, report, payload):
    """Confirm an identical report without overwriting it."""

    root = Path(validate_destination(root))
    relative = report_relative_path(report)

    root_fd = open_directory_chain(root)

    try:
        directory_fd = open_directory_chain(
            root / relative.parent
        )

        try:
            verify_directory_identity(root, root_fd)
            verify_directory_identity(
                root / relative.parent,
                directory_fd,
            )

            actual = read_regular_at(
                directory_fd,
                relative.name,
            )

            if actual != payload:
                raise FileExistsError(
                    "Rapport existant de contenu different"
                )

            fd = os.open(
                relative.name,
                os.O_RDONLY
                | os.O_NOFOLLOW
                | os.O_NONBLOCK
                | os.O_CLOEXEC,
                dir_fd=directory_fd,
            )

            try:
                import stat

                metadata = os.fstat(fd)

                if not stat.S_ISREG(metadata.st_mode):
                    raise OSError("Rapport non regulier")

                os.fsync(fd)
            finally:
                os.close(fd)

            os.fsync(directory_fd)
            os.fsync(root_fd)

            verify_directory_identity(root, root_fd)
            verify_directory_identity(
                root / relative.parent,
                directory_fd,
            )

            if read_regular_at(
                directory_fd,
                relative.name,
            ) != payload:
                raise OSError(
                    "Rapport modifie pendant la verification"
                )

            return root / relative

        finally:
            os.close(directory_fd)

    finally:
        os.close(root_fd)



def confirm_physical_report_before_cleanup(outcome,guard):
    """Check original exported bytes and durable identity before deleting a journal."""
    if outcome.technical_result!="SUCCÈS" or not outcome.exported or not outcome.payload:
        raise ValueError("Rapport physique réussi et durable requis")
    report=deserialize_report(outcome.payload.decode("utf-8"))
    if (serialize_report(report).encode("utf-8")!=outcome.payload or report["simulation"]
            or not report["physical_verified"] or report["operation"]["result"]!="SUCCÈS"
            or report["operation"]["method"]!=outcome.method):
        raise ValueError("Preuve physique non confirmée")
    root=guard.check()
    path=confirm_existing_report(root,report,outcome.payload)
    if path!=Path(outcome.path):
        raise OSError("Chemin de rapport substitué")
    guard.check()
    return report["report_id"]


def retry_operation_export(root, outcome):
    """Retry documentation only, never the erasure engine."""

    if not isinstance(outcome, OperationReport):
        raise TypeError("Resultat incompatible")

    if outcome.exported:
        return outcome

    if not outcome.payload:
        return outcome

    try:
        report = deserialize_report(
            outcome.payload.decode("utf-8")
        )

        if serialize_report(report).encode("utf-8") != outcome.payload:
            raise ValueError("Contenu documentaire incoherent")

        if (
            report["operation"]["result"]
            != outcome.technical_result
            or report["operation"]["method"]
            != outcome.method
            or report["operation"]["verification_detail"]
            != outcome.technical_detail
        ):
            raise ValueError("Resultat technique incoherent")

        try:
            path = save_report(root, report)

        except FileExistsError:
            path = confirm_existing_report(
                root,
                report,
                outcome.payload,
            )

        return replace(
            outcome,
            path=path,
            export_error="",
        )

    except Exception as exc:
        return replace(
            outcome,
            path=None,
            export_error=f"{type(exc).__name__}: {exc}",
        )
