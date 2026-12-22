"""Document recovery without physical operations."""

import sys
import tempfile
import unittest

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "app"),
)

from core import fixtures
from operation_report import record_operation
from intervention_result import InterventionResult
from storage_guard import StorageGuard
from document_recovery import (
    DocumentRecovery,
    recovery_required,
)


class DocumentRecoveryTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name) / "certificat"
        self.guard = StorageGuard.capture(self.root)
        self.disks = fixtures()[:2]
        self.date = datetime.now(timezone.utc)

        self.recovery = DocumentRecovery(
            self.guard,
            {disk.path: False for disk in self.disks},
            self.date,
            self.date,
        )

    def outcome(self, disk):
        return record_operation(
            self.root, disk, False, {},
            self.date, self.date,
            "SIMULATION", "Verification simulee",
            "", "",
        )

    def failed_outcome(self, disk):
        with patch(
            "operation_report.save_report",
            side_effect=OSError("Export impossible"),
        ):
            return self.outcome(disk)

    def test_single_recovery(self):
        disk = self.disks[0]
        original = self.failed_outcome(disk)
        result = InterventionResult(((disk, original),))

        self.assertTrue(recovery_required(result))

        updated = self.recovery.retry(result)

        self.assertFalse(recovery_required(updated))
        self.assertEqual(
            updated.records[0][1].payload,
            original.payload,
        )

    def test_multiple_recovery(self):
        records = tuple(
            (disk, self.failed_outcome(disk))
            for disk in self.disks
        )

        updated = self.recovery.retry(
            InterventionResult(records)
        )

        self.assertEqual(updated.exported, 2)
        self.assertTrue(updated.recap_exported)
        self.assertFalse(recovery_required(updated))

    def test_recap_deferred(self):
        records = tuple(
            (disk, self.failed_outcome(disk))
            for disk in self.disks
        )

        with self.assertRaises(RuntimeError):
            self.recovery.save_recap(records)

        self.assertIsNone(self.recovery.recap)

    def test_recap_identity_preserved(self):
        records = tuple(
            (disk, self.outcome(disk))
            for disk in self.disks
        )

        with patch(
            "document_recovery.save_recap",
            side_effect=OSError("Erreur E/S"),
        ):
            with self.assertRaises(OSError):
                self.recovery.save_recap(records)

        identity = self.recovery.recap["recap_id"]
        path = self.recovery.save_recap(records)

        self.assertEqual(path.stem, identity)

    def test_recap_idempotent(self):
        records = tuple(
            (disk, self.outcome(disk))
            for disk in self.disks
        )

        path = self.recovery.save_recap(records)
        payload = path.read_bytes()

        self.assertEqual(
            self.recovery.save_recap(records), path
        )

        self.assertEqual(path.read_bytes(), payload)

    def test_conflicting_recap_preserved(self):
        records = tuple(
            (disk, self.outcome(disk))
            for disk in self.disks
        )

        path = self.recovery.save_recap(records)
        path.write_bytes(b"conflit")

        with self.assertRaises(FileExistsError):
            self.recovery.save_recap(records)

        self.assertEqual(path.read_bytes(), b"conflit")

    def test_replaced_storage_rejected(self):
        disk = self.disks[0]
        original = self.failed_outcome(disk)

        self.root.rename(self.root.with_name("previous"))
        self.root.mkdir()

        with self.assertRaises(OSError):
            self.recovery.retry(
                InterventionResult(((disk, original),))
            )

        self.assertEqual(list(self.root.iterdir()), [])

    def test_no_incomplete_recap(self):
        disk = self.disks[0]

        result = InterventionResult(
            ((disk, self.failed_outcome(disk)),),
            internal_error="Intervention interrompue",
            unresolved=(self.disks[1],),
        )

        updated = self.recovery.retry(result)

        self.assertEqual(updated.exported, 1)
        self.assertFalse(updated.recap_exported)
        self.assertEqual(updated.unresolved_count, 1)

    def test_pending_detection(self):
        directory = self.root / "2026-12-22"
        directory.mkdir()

        path = directory / (
            ".vanwa-pending-" + "a" * 32 + ".tmp"
        )

        path.write_bytes(b"document")

        self.assertIn(path, self.recovery.pending_files())
        self.assertTrue(path.exists())


if __name__ == "__main__":
    unittest.main()
