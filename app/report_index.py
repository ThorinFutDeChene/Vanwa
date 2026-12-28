"""Read-only index of Vanwa reports and historical PDFs."""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
import stat

from report_storage import load_report
from recap_storage import load_recap


@dataclass(frozen=True)
class ReportEntry:
    path: Path
    report_id: str
    started_at: datetime
    ended_at: datetime
    manufacturer: str
    model: str
    serial: str
    capacity_bytes: int
    technology: str
    transport: str
    system_disk: bool | None
    method: str
    result: str
    client: str
    technician: str
    engine: str
    engine_version: str
    simulation: bool
    processing_computer: dict | None = None
    physical_attempt: dict | None = None

    @classmethod
    def from_report(cls, path, report):
        support = report["support"]
        operation = report["operation"]
        intervention = report["intervention"]
        engine = report["engine"]

        return cls(
            path=path,
            report_id=report["report_id"],
            started_at=datetime.fromisoformat(
                operation["started_at"]
            ),
            ended_at=datetime.fromisoformat(
                operation["ended_at"]
            ),
            manufacturer=support["manufacturer"],
            model=support["model"],
            serial=support["serial"],
            capacity_bytes=support["capacity_bytes"],
            technology=support["technology"],
            transport=support["transport"],
            system_disk=support["system_disk"],
            method=operation["method"],
            result=operation["result"],
            client=intervention["client"],
            technician=intervention["technician"],
            engine=engine["name"],
            engine_version=engine["version"],
            simulation=report["simulation"],
            processing_computer=report["computer"] if support["system_disk"] is None else None,
            physical_attempt=report.get("physical_attempt"),
        )


@dataclass(frozen=True)
class RecapSupport:
    manufacturer: str
    model: str
    serial: str
    capacity_bytes: int
    technology: str
    transport: str
    system_disk: bool | None
    method: str
    technical_result: str
    technical_detail: str
    exported: bool
    export_error: str
    report_id: str | None
    physical_attempt: dict | None = None


@dataclass(frozen=True)
class RecapEntry:
    path: Path
    recap_id: str
    started_at: datetime
    ended_at: datetime
    duration_seconds: float
    client: str
    technician: str
    engine: str
    engine_version: str
    simulation: bool
    supports: tuple
    total: int
    total_capacity_bytes: int
    technical_success: int
    technical_failure: int
    cancelled: int
    exported: int
    export_failed: int
    successful: int
    processing_computer: dict | None = None

    @property
    def successful_intervention(self):
        return self.successful == self.total

    @classmethod
    def from_recap(cls, path, recap):
        operation = recap["operation"]
        intervention = recap["intervention"]
        engine = recap["engine"]

        supports = tuple(
            RecapSupport(**{
                field: support.get(field) if field == "physical_attempt" else support[field]
                for field in RecapSupport.__dataclass_fields__
            })
            for support in recap["supports"]
        )

        return cls(
            path=path,
            recap_id=recap["recap_id"],
            started_at=datetime.fromisoformat(
                operation["started_at"]
            ),
            ended_at=datetime.fromisoformat(
                operation["ended_at"]
            ),
            duration_seconds=operation["duration_seconds"],
            client=intervention["client"],
            technician=intervention["technician"],
            engine=engine["name"],
            engine_version=engine["version"],
            simulation=recap["simulation"],
            supports=supports,
            processing_computer=recap.get("computer"),
            **recap["counts"],
        )


@dataclass(frozen=True)
class LegacyPDF:
    path: Path
    folder_date: date | None
    recap: bool


@dataclass(frozen=True)
class IndexIssue:
    path: Path
    code: str
    detail: str


@dataclass(frozen=True)
class ReportIndex:
    reports: tuple
    pdfs: tuple
    issues: tuple
    recaps: tuple = ()


def build_index(root):
    """Scan report directories without writing any files."""

    root = Path(root)
    reports = []
    recaps = []
    pdfs = []
    issues = []

    def issue(path, code, detail):
        issues.append(
            IndexIssue(path, code, str(detail))
        )

    def children(path):
        try:
            return sorted(path.iterdir())
        except OSError as exc:
            issue(path, "UNREADABLE", exc)
            return []

    try:
        mode = root.lstat().st_mode
    except FileNotFoundError:
        return ReportIndex((), (), ())
    except OSError as exc:
        issue(root, "UNREADABLE", exc)
        return ReportIndex((), (), tuple(issues))

    if not stat.S_ISDIR(mode):
        issue(
            root,
            "INVALID_ROOT",
            "Racine de rapports non autorisee",
        )
        return ReportIndex((), (), tuple(issues))

    for directory in children(root):

        if directory.is_symlink():
            issue(
                directory,
                "SYMLINK",
                "Lien symbolique ignore",
            )
            continue

        if not directory.is_dir():
            continue

        try:
            folder_date = date.fromisoformat(
                directory.name
            )

            if folder_date.isoformat() != directory.name:
                folder_date = None

        except ValueError:
            folder_date = None

        for path in children(directory):

            suffix = path.suffix.lower()

            if suffix not in (".json", ".pdf"):
                continue

            if path.is_symlink():
                issue(
                    path,
                    "SYMLINK",
                    "Lien symbolique ignore",
                )
                continue

            try:
                mode = path.lstat().st_mode
            except OSError as exc:
                issue(path, "UNREADABLE", exc)
                continue

            if not stat.S_ISREG(mode):
                issue(
                    path,
                    "INVALID_FILE",
                    "Fichier non regulier",
                )
                continue

            if suffix == ".pdf":
                pdfs.append(
                    LegacyPDF(
                        path=path,
                        folder_date=folder_date,
                        recap=path.stem.upper().endswith(
                            "-RECAP"
                        ),
                    )
                )
                continue

            if path.name.startswith("VANWA-RECAP-"):
                try:
                    recap = load_recap(path)
                    recaps.append(
                        RecapEntry.from_recap(path, recap)
                    )
                except (
                    OSError,
                    ValueError,
                    TypeError,
                    OverflowError,
                    RecursionError,
                ) as exc:
                    issue(
                        path,
                        "INVALID_RECAP",
                        f"{type(exc).__name__}: {exc}",
                    )
                continue

            try:
                report = load_report(path)
                entry = ReportEntry.from_report(
                    path, report
                )

            except (
                OSError,
                ValueError,
                TypeError,
                OverflowError,
                RecursionError,
            ) as exc:
                issue(
                    path,
                    "INVALID_REPORT",
                    f"{type(exc).__name__}: {exc}",
                )
                continue

            if folder_date != entry.started_at.date():
                issue(
                    path,
                    "DATE_MISMATCH",
                    "Date du dossier incoherente",
                )

            reports.append(entry)

    counts = Counter(
        entry.report_id for entry in reports
    )

    for entry in reports:
        if counts[entry.report_id] > 1:
            issue(
                entry.path,
                "DUPLICATE_ID",
                entry.report_id,
            )

    # Do not silently choose between duplicate reports.
    reports = [
        entry for entry in reports
        if counts[entry.report_id] == 1
    ]

    reports.sort(
        key=lambda entry: (
            entry.started_at,
            entry.report_id,
        ),
        reverse=True,
    )

    recap_counts = Counter(
        entry.recap_id for entry in recaps
    )

    for entry in recaps:
        if recap_counts[entry.recap_id] > 1:
            issue(
                entry.path,
                "DUPLICATE_RECAP_ID",
                entry.recap_id,
            )

    recaps = [
        entry for entry in recaps
        if recap_counts[entry.recap_id] == 1
    ]

    individual = {
        entry.report_id: entry
        for entry in reports
    }

    for recap in recaps:
        for support in recap.supports:
            if not support.exported:
                continue

            report = individual.get(support.report_id)

            if report is None:
                issue(
                    recap.path,
                    "MISSING_REPORT_REFERENCE",
                    support.report_id,
                )
                continue

            fields = (
                "manufacturer",
                "model",
                "serial",
                "capacity_bytes",
                "technology",
                "transport",
                "system_disk",
                "method",
                "physical_attempt",
            )

            mismatches = [
                field for field in fields
                if getattr(report, field)
                != getattr(support, field)
            ]

            if support.system_disk is None and report.processing_computer != recap.processing_computer:
                mismatches.append("processing_computer")

            if report.result != support.technical_result:
                mismatches.append("result")

            for field in (
                "client",
                "technician",
                "engine",
                "engine_version",
                "simulation",
            ):
                if getattr(report, field) != getattr(recap, field):
                    mismatches.append(field)

            if (
                report.started_at < recap.started_at
                or report.ended_at > recap.ended_at
            ):
                mismatches.append("operation_dates")

            if mismatches:
                issue(
                    recap.path,
                    "INCONSISTENT_REPORT_REFERENCE",
                    support.report_id + ": "
                    + ", ".join(mismatches),
                )

    recaps.sort(
        key=lambda entry: (
            entry.started_at,
            entry.recap_id,
        ),
        reverse=True,
    )

    pdfs.sort(
        key=lambda entry: (
            entry.folder_date or date.min,
            entry.path.name,
        ),
        reverse=True,
    )

    issues.sort(
        key=lambda entry: (
            str(entry.path),
            entry.code,
        )
    )

    return ReportIndex(
        reports=tuple(reports),
        pdfs=tuple(pdfs),
        issues=tuple(issues),
        recaps=tuple(recaps),
    )
