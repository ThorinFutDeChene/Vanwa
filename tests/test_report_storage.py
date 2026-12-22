"""Non-destructive JSON storage tests."""

import sys
import tempfile
import unittest

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "app"),
)

from core import fixtures
from report_schema import create_report
from report_storage import (
    report_relative_path,
    save_report,
    load_report,
    list_reports,
)


class ReportStorageTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name) / "certificat"

    def report(self, result="SIMULATION"):
        start = datetime(
            2026, 12, 22, 10, 0,
            tzinfo=timezone.utc,
        )

        return create_report(
            fixtures()[0],
            False,
            {},
            start,
            start + timedelta(seconds=30),
            "NVMe Sanitize Block Erase",
            result,
            "Verification simulee",
            "Client de recette",
            "Technicien",
        )

    def test_save(self):
        report = self.report()
        path = save_report(self.root, report)

        self.assertTrue(path.is_file())
        self.assertEqual(path.suffix, ".json")

    def test_date_directory(self):
        path = save_report(self.root, self.report())

        self.assertEqual(
            path.parent.name,
            "2026-12-22",
        )

    def test_filename(self):
        report = self.report()
        path = save_report(self.root, report)

        self.assertEqual(
            path.name,
            report["report_id"] + ".json",
        )

    def test_roundtrip(self):
        report = self.report()

        self.assertEqual(
            load_report(save_report(self.root, report)),
            report,
        )

    def test_no_overwrite(self):
        report = self.report()
        path = save_report(self.root, report)
        original = path.read_bytes()

        with self.assertRaises(FileExistsError):
            save_report(self.root, report)

        self.assertEqual(path.read_bytes(), original)

    def test_multiple_reports(self):
        first = save_report(self.root, self.report())
        second = save_report(self.root, self.report())

        self.assertNotEqual(first, second)
        self.assertEqual(len(list_reports(self.root)), 2)

    def test_failure_report(self):
        report = self.report("ÉCHEC")

        self.assertEqual(
            load_report(save_report(self.root, report)),
            report,
        )

    def test_cancelled_report(self):
        report = self.report("ANNULATION")

        self.assertEqual(
            load_report(save_report(self.root, report)),
            report,
        )

    def test_unicode(self):
        report = self.report()

        report["intervention"]["client"] = "Société française"

        path = save_report(self.root, report)

        self.assertIn(
            "Société française",
            path.read_text(encoding="utf-8"),
        )

    def test_invalid_report(self):
        report = self.report()
        report["simulation"] = False

        with self.assertRaises(ValueError):
            save_report(self.root, report)

        self.assertFalse(self.root.exists())

    def test_invalid_identifier(self):
        report = self.report()
        report["report_id"] = "../../invalid"

        with self.assertRaises(ValueError):
            report_relative_path(report)

    def test_invalid_json(self):
        path = self.root / "invalid.json"

        self.root.mkdir()
        path.write_text("{invalid", encoding="utf-8")

        with self.assertRaises(ValueError):
            load_report(path)

    def test_inconsistent_filename(self):
        path = save_report(self.root, self.report())
        renamed = path.with_name("incorrect.json")
        path.rename(renamed)

        with self.assertRaises(ValueError):
            load_report(renamed)

    def test_legacy_report(self):
        report = self.report()

        report["report_id"] = report["report_id"].replace(
            "VANWA-", "TDE-", 1
        )

        report["engine"]["name"] = "Thorinux Disk Eraser"

        path = save_report(self.root, report)

        self.assertTrue(path.name.startswith("TDE-"))
        self.assertEqual(load_report(path), report)

    def test_preserve_old_pdf(self):
        directory = self.root / "2026-12-22"
        directory.mkdir(parents=True)

        old = directory / "historique.pdf"
        old.write_bytes(b"Historical PDF fixture")

        save_report(self.root, self.report())

        self.assertEqual(
            old.read_bytes(),
            b"Historical PDF fixture",
        )

        self.assertEqual(len(list_reports(self.root)), 1)

    def test_empty_history(self):
        self.assertEqual(list_reports(self.root), [])

    def test_storage_unavailable(self):
        with patch(
            "report_storage.validate_destination",
            side_effect=OSError("Stockage indisponible"),
        ):
            with self.assertRaises(OSError):
                save_report(self.root, self.report())

        self.assertFalse(self.root.exists())

    def test_fsync_failure(self):
        with patch(
            "report_storage.validate_destination",
            return_value=self.root,
        ):
            with patch(
                "report_storage.os.fsync",
                side_effect=OSError("Erreur de synchronisation"),
            ):
                with self.assertRaises(OSError):
                    save_report(self.root, self.report())

        self.assertEqual(list_reports(self.root), [])

    def test_symbolic_directory(self):
        self.root.mkdir()

        target = Path(self.temp.name) / "external"
        target.mkdir()

        (self.root / "2026-12-22").symlink_to(
            target,
            target_is_directory=True,
        )

        with self.assertRaises(OSError):
            save_report(self.root, self.report())

        self.assertEqual(list(target.iterdir()), [])

    def test_symbolic_report(self):
        path = save_report(self.root, self.report())

        alias = path.with_name("alias.json")
        alias.symlink_to(path)

        with self.assertRaises(OSError):
            load_report(alias)


if __name__ == "__main__":
    unittest.main()
