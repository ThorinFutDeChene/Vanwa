"""Non-destructive recovery of individual report exports."""

import errno
import sys
import tempfile
import unittest

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from dataclasses import replace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from core import fixtures
from operation_report import (
    record_operation,
    retry_operation_export,
)
from report_storage import (
    load_report,
    list_reports,
    report_relative_path,
)
from report_schema import deserialize_report


class ExportRecoveryTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name) / "certificat"
        self.disk = fixtures()[0]

        self.start = datetime(
            2026, 12, 22, 10, 0,
            tzinfo=timezone.utc,
        )

        self.end = datetime(
            2026, 12, 22, 10, 5,
            tzinfo=timezone.utc,
        )

    def record(self, result="SIMULATION"):
        return record_operation(
            self.root,
            self.disk,
            False,
            {},
            self.start,
            self.end,
            result,
            "Verification simulee",
            "Client test",
            "",
        )

    def failed(self, code=errno.EIO, result="SIMULATION"):
        with patch(
            "operation_report.save_report",
            side_effect=OSError(code, "Export impossible"),
        ):
            return self.record(result)

    def test_payload_preserved(self):
        outcome = self.failed()

        self.assertFalse(outcome.exported)
        self.assertTrue(outcome.recoverable)
        self.assertIsInstance(outcome.payload, bytes)
        self.assertTrue(outcome.report_id)

    def test_successful_payload_preserved(self):
        outcome = self.record()

        self.assertTrue(outcome.exported)
        self.assertFalse(outcome.recoverable)
        self.assertEqual(
            outcome.path.read_bytes(),
            outcome.payload,
        )

    def test_recovery(self):
        original = self.failed()
        recovered = retry_operation_export(
            self.root, original
        )

        self.assertTrue(recovered.exported)
        self.assertEqual(
            recovered.report_id,
            original.report_id,
        )
        self.assertEqual(
            recovered.path.read_bytes(),
            original.payload,
        )

    def test_dates_preserved(self):
        original = self.failed()
        recovered = retry_operation_export(
            self.root, original
        )

        report = load_report(recovered.path)

        self.assertEqual(
            datetime.fromisoformat(
                report["operation"]["started_at"]
            ),
            self.start,
        )
        self.assertEqual(
            datetime.fromisoformat(
                report["operation"]["ended_at"]
            ),
            self.end,
        )

    def test_no_duplicate(self):
        original = self.failed()

        first = retry_operation_export(
            self.root, original
        )
        second = retry_operation_export(
            self.root, original
        )

        self.assertTrue(first.exported)
        self.assertTrue(second.exported)
        self.assertEqual(first.path, second.path)
        self.assertEqual(len(list_reports(self.root)), 1)

    def test_existing_export_unchanged(self):
        original = self.record()

        with patch("operation_report.save_report") as save:
            recovered = retry_operation_export(
                self.root, original
            )

        save.assert_not_called()
        self.assertEqual(recovered, original)

    def test_conflicting_file_preserved(self):
        original = self.failed()

        report = deserialize_report(
            original.payload.decode("utf-8")
        )

        path = self.root / report_relative_path(report)
        path.parent.mkdir(parents=True)
        path.write_bytes(b"existing document")

        recovered = retry_operation_export(
            self.root, original
        )

        self.assertFalse(recovered.exported)
        self.assertTrue(recovered.recoverable)
        self.assertEqual(
            path.read_bytes(),
            b"existing document",
        )

    def test_storage_errors(self):
        for code in (
            errno.EIO,
            errno.ENOSPC,
            errno.EROFS,
            errno.ENODEV,
        ):
            with self.subTest(code=code):
                original = self.failed(code)

                self.assertTrue(original.recoverable)

                with patch(
                    "operation_report.save_report",
                    side_effect=OSError(code, "Stockage absent"),
                ):
                    recovered = retry_operation_export(
                        self.root, original
                    )

                self.assertFalse(recovered.exported)
                self.assertEqual(
                    recovered.payload,
                    original.payload,
                )
                self.assertEqual(
                    recovered.report_id,
                    original.report_id,
                )

    def test_cancellation_preserved(self):
        original = self.failed(result="ANNULATION")
        recovered = retry_operation_export(
            self.root, original
        )

        self.assertTrue(recovered.exported)
        self.assertFalse(recovered.successful)
        self.assertEqual(
            recovered.technical_result,
            "ANNULATION",
        )

    def test_technical_failure_preserved(self):
        original = self.failed(result="ÉCHEC")
        recovered = retry_operation_export(
            self.root, original
        )

        self.assertTrue(recovered.exported)
        self.assertFalse(recovered.successful)
        self.assertEqual(
            recovered.technical_result,
            "ÉCHEC",
        )

    def test_invalid_payload(self):
        original = replace(
            self.failed(),
            payload=b"invalid",
        )

        recovered = retry_operation_export(
            self.root, original
        )

        self.assertFalse(recovered.exported)
        self.assertEqual(list_reports(self.root), [])

    def test_inconsistent_result(self):
        original = replace(
            self.failed(),
            technical_result="ANNULATION",
        )

        recovered = retry_operation_export(
            self.root, original
        )

        self.assertFalse(recovered.exported)
        self.assertEqual(list_reports(self.root), [])

    def test_schema_failure_not_recoverable(self):
        with patch(
            "operation_report.create_report",
            side_effect=ValueError("Schema invalide"),
        ):
            original = self.record()

        self.assertFalse(original.exported)
        self.assertFalse(original.recoverable)
        self.assertEqual(
            retry_operation_export(self.root, original),
            original,
        )

    def test_existing_report_sync_failure(self):
        original = self.failed()

        first = retry_operation_export(
            self.root, original
        )

        self.assertTrue(first.exported)

        with patch(
            "operation_report.save_report",
            side_effect=FileExistsError("Existe"),
        ), patch(
            "operation_report.os.fsync",
            side_effect=OSError("Sync impossible"),
        ):
            recovered = retry_operation_export(
                self.root, original
            )

        self.assertFalse(recovered.exported)
        self.assertTrue(recovered.recoverable)
        self.assertEqual(
            first.path.read_bytes(),
            original.payload,
        )


if __name__ == "__main__":
    unittest.main()
