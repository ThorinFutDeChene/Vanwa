"""Recover documentary exports without executing an erasure."""

from dataclasses import replace
from pathlib import Path
import os

from operation_report import retry_operation_export
from recap_bridge import build_support
from recap_schema import create_recap, serialize_recap
from recap_storage import save_recap, recap_relative_path
from document_storage import (
    open_directory_chain,
    read_regular_at,
    verify_directory_identity,
    list_pending_documents,
)


class DocumentRecovery:

    def __init__(
        self, guard, primaries, start, end,
        client="", technician=""
    ):
        self.guard = guard
        self.primaries = dict(primaries)
        self.start = start
        self.end = end
        self.client = client
        self.technician = technician
        self.recap = None
        self.computer_snapshot = None

    def save_recap(self, records):
        root = self.guard.check()

        if any(not outcome.exported for _, outcome in records):
            raise RuntimeError(
                "Recapitulatif differe : rapports individuels en attente"
            )

        if self.recap is None:
            self.recap = create_recap(
                [
                    build_support(
                        disk, outcome,
                        self.primaries[disk.path],
                    )
                    for disk, outcome in records
                ],
                self.start,
                self.end,
                self.client,
                self.technician,
                computer=self.computer_snapshot if all(flag is None for flag in self.primaries.values()) else None,
            )

        try:
            path = save_recap(root, self.recap)

        except FileExistsError:
            relative = recap_relative_path(self.recap)
            expected = serialize_recap(
                self.recap
            ).encode("utf-8")

            directory = root / relative.parent
            fd = open_directory_chain(directory)

            try:
                verify_directory_identity(directory, fd)

                if read_regular_at(fd, relative.name) != expected:
                    raise FileExistsError(
                        "Recapitulatif existant incompatible"
                    )

                file_fd = os.open(
                    relative.name,
                    os.O_RDONLY | os.O_NOFOLLOW
                    | os.O_NONBLOCK | os.O_CLOEXEC,
                    dir_fd=fd,
                )

                try:
                    os.fsync(file_fd)
                finally:
                    os.close(file_fd)

                os.fsync(fd)
                verify_directory_identity(directory, fd)

                if read_regular_at(fd, relative.name) != expected:
                    raise OSError(
                        "Recapitulatif modifie pendant le controle"
                    )

                path = root / relative

            finally:
                os.close(fd)

            root_fd = open_directory_chain(root)

            try:
                os.fsync(root_fd)
                verify_directory_identity(root, root_fd)
            finally:
                os.close(root_fd)

        self.guard.check()
        return path

    def retry(self, result):
        root = self.guard.check()
        records = []

        for disk, outcome in result.records:
            self.guard.check()

            if not outcome.exported:
                original = outcome
                outcome = retry_operation_export(root, outcome)

                try:
                    self.guard.check()
                except OSError as exc:
                    outcome = replace(
                        original,
                        path=None,
                        export_error=str(exc),
                    )

            records.append((disk, outcome))

        updated = replace(result, records=tuple(records))

        if (
            updated.recap_required
            and not updated.recap_exported
            and not updated.unresolved
            and not updated.export_failed
        ):
            try:
                path = self.save_recap(records)

                updated = replace(
                    updated,
                    recap_path=path,
                    recap_error="",
                )

            except Exception as exc:
                updated = replace(
                    updated,
                    recap_error=f"{type(exc).__name__}: {exc}",
                )

        return updated

    def pending_files(self):
        return list_pending_documents(self.guard.check())


def recovery_required(result):
    return result is not None and (
        bool(result.export_failed)
        or (
            result.recap_failed
            and not result.unresolved
        )
    )


def recovery_possible(result):
    """Offer retry only when a validated payload or a reconstructable recap exists."""
    if result is None:
        return False
    if any(outcome.recoverable for _, outcome in result.records):
        return True
    return bool(result.recap_failed and not result.unresolved and not result.export_failed)
