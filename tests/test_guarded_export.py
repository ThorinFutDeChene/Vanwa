"""Qualification of guarded report exports."""

import errno
import sys
import tempfile
import unittest

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "app"),
)

from core import fixtures
from operation_report import (
    record_operation,
    retry_operation_export,
)
from storage_guard import StorageGuard


class GuardedExportTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name) / "certificat"
        self.guard = StorageGuard.capture(self.root)
        self.disk = fixtures()[0]
        self.date = datetime.now(timezone.utc)

    def record(self, guard):
        return record_operation(
            self.root,
            self.disk,
            False,
            {},
            self.date,
            self.date,
            "SIMULATION",
            "Verification simulee",
            "",
            "",
            storage_guard=guard,
        )

    def test_normal_export(self):
        self.assertTrue(
            self.record(self.guard).exported
        )

    def test_storage_errors(self):
        for code in (
            errno.EIO,
            errno.ENOSPC,
            errno.EROFS,
            errno.ENODEV,
            errno.ESTALE,
        ):
            with self.subTest(code=code):
                guard = Mock()
                guard.check.side_effect = OSError(
                    code, "Stockage indisponible"
                )

                with patch(
                    "operation_report.save_report"
                ) as save:
                    outcome = self.record(guard)

                save.assert_not_called()

                self.assertFalse(outcome.exported)
                self.assertTrue(outcome.recoverable)
                self.assertTrue(outcome.report_id)

                self.assertEqual(
                    outcome.technical_result,
                    "SIMULATION",
                )

    def test_storage_lost_after_export(self):
        guard = Mock()

        guard.check.side_effect = [
            self.root,
            OSError(errno.ENODEV, "Volume absent"),
        ]

        outcome = self.record(guard)

        self.assertFalse(outcome.exported)
        self.assertTrue(outcome.recoverable)

    def test_replaced_storage(self):
        self.root.rename(
            self.root.with_name("previous")
        )

        self.root.mkdir()

        outcome = self.record(self.guard)

        self.assertFalse(outcome.exported)
        self.assertTrue(outcome.recoverable)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_missing_storage(self):
        self.root.rmdir()

        outcome = self.record(self.guard)

        self.assertFalse(outcome.exported)
        self.assertTrue(outcome.recoverable)
        self.assertFalse(self.root.exists())

    def test_recovery_after_failure(self):
        guard = Mock()

        guard.check.side_effect = OSError(
            errno.EIO, "Erreur E/S"
        )

        original = self.record(guard)

        recovered = retry_operation_export(
            self.root, original
        )

        self.assertTrue(recovered.exported)

        self.assertEqual(
            recovered.report_id,
            original.report_id,
        )

        self.assertEqual(
            recovered.payload,
            original.payload,
        )

    def test_recovery_after_uncertain_publication(self):
        guard = Mock()

        guard.check.side_effect = [
            self.root,
            OSError(errno.EIO, "Controle final impossible"),
        ]

        original = self.record(guard)

        self.assertFalse(original.exported)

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


if __name__ == "__main__":
    unittest.main()
