"""Read-only report index qualification."""

import shutil
import sys
import tempfile
import unittest

from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "app"),
)

from core import fixtures
from report_schema import create_report
from report_storage import save_report
from report_index import build_index


class ReportIndexTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "certificat"

    def report(self, hour=10, result="SIMULATION"):
        start = datetime(
            2026, 12, 22, hour,
            tzinfo=timezone.utc,
        )

        return create_report(
            fixtures()[0],
            False,
            {},
            start,
            start + timedelta(seconds=30),
            "Simulation NVMe",
            result,
            "Controle simule",
            "Societe exemple",
            "Technicien exemple",
        )

    def save(self, hour=10, result="SIMULATION"):
        return save_report(
            self.root,
            self.report(hour, result),
        )

    def test_missing_root(self):
        index = build_index(self.root)
        self.assertEqual(index.reports, ())
        self.assertEqual(index.issues, ())
        self.assertFalse(self.root.exists())

    def test_empty_root(self):
        self.root.mkdir()
        index = build_index(self.root)
        self.assertEqual(index.reports, ())
        self.assertEqual(index.pdfs, ())

    def test_valid_report(self):
        path = self.save()
        index = build_index(self.root)
        self.assertEqual(len(index.reports), 1)
        self.assertEqual(index.reports[0].path, path)
        self.assertEqual(index.issues, ())

    def test_report_metadata(self):
        self.save()
        entry = build_index(self.root).reports[0]
        self.assertEqual(entry.technology, "NVMe")
        self.assertEqual(entry.client, "Societe exemple")
        self.assertTrue(entry.simulation)

    def test_chronological_order(self):
        newest = self.save(hour=14)
        oldest = self.save(hour=8)
        index = build_index(self.root)

        self.assertEqual(
            [entry.path for entry in index.reports],
            [newest, oldest],
        )

    def test_failure_report(self):
        self.save(result="ÉCHEC")
        entry = build_index(self.root).reports[0]
        self.assertEqual(entry.result, "ÉCHEC")

    def test_cancelled_report(self):
        self.save(result="ANNULATION")
        entry = build_index(self.root).reports[0]
        self.assertEqual(entry.result, "ANNULATION")

    def test_legacy_tde(self):
        report = self.report()
        report["report_id"] = report[
            "report_id"
        ].replace("VANWA-", "TDE-", 1)

        report["engine"]["name"] = (
            "Thorinux Disk Eraser"
        )

        save_report(self.root, report)

        entry = build_index(self.root).reports[0]
        self.assertTrue(
            entry.report_id.startswith("TDE-")
        )

    def test_corrupted_json(self):
        valid = self.save()
        broken = valid.parent / "broken.json"
        broken.write_text("{invalid", encoding="utf-8")

        index = build_index(self.root)

        self.assertEqual(len(index.reports), 1)
        self.assertEqual(len(index.issues), 1)
        self.assertEqual(
            index.issues[0].code,
            "INVALID_REPORT",
        )

    def test_invalid_encoding(self):
        valid = self.save()
        broken = valid.parent / "broken.json"
        broken.write_bytes(b"\xff\xfe\xff")

        index = build_index(self.root)
        self.assertEqual(len(index.reports), 1)
        self.assertEqual(len(index.issues), 1)

    def test_filename_mismatch(self):
        path = self.save()
        path.rename(path.with_name("incorrect.json"))

        index = build_index(self.root)
        self.assertEqual(index.reports, ())
        self.assertEqual(
            index.issues[0].code,
            "INVALID_REPORT",
        )

    def test_folder_date_mismatch(self):
        path = self.save()
        directory = self.root / "2026-12-21"
        directory.mkdir()
        path.rename(directory / path.name)

        index = build_index(self.root)
        self.assertEqual(len(index.reports), 1)
        self.assertEqual(
            index.issues[0].code,
            "DATE_MISMATCH",
        )

    def test_duplicate_identifier(self):
        path = self.save()
        directory = self.root / "2026-12-21"
        directory.mkdir()

        shutil.copy2(path, directory / path.name)

        index = build_index(self.root)

        self.assertEqual(index.reports, ())
        self.assertEqual(
            sum(
                issue.code == "DUPLICATE_ID"
                for issue in index.issues
            ),
            2,
        )

    def test_legacy_pdf(self):
        path = self.save()
        pdf = path.parent / "historique.pdf"
        pdf.write_bytes(b"%PDF-1.4")

        index = build_index(self.root)
        self.assertEqual(len(index.pdfs), 1)
        self.assertEqual(index.pdfs[0].path, pdf)
        self.assertFalse(index.pdfs[0].recap)

    def test_recap_pdf(self):
        path = self.save()
        pdf = path.parent / "VANWA-TEST-RECAP.pdf"
        pdf.write_bytes(b"%PDF-1.4")

        index = build_index(self.root)
        self.assertTrue(index.pdfs[0].recap)

    def test_symbolic_report(self):
        path = self.save()
        alias = path.with_name("alias.json")
        alias.symlink_to(path)

        index = build_index(self.root)

        self.assertEqual(len(index.reports), 1)
        self.assertEqual(
            index.issues[0].code,
            "SYMLINK",
        )

    def test_symbolic_directory(self):
        path = self.save()
        alias = self.root / "2026-12-21"
        alias.symlink_to(
            path.parent,
            target_is_directory=True,
        )

        index = build_index(self.root)

        self.assertEqual(len(index.reports), 1)
        self.assertEqual(
            index.issues[0].code,
            "SYMLINK",
        )

    def test_symbolic_root(self):
        self.save()
        alias = self.root.parent / "alias"
        alias.symlink_to(
            self.root,
            target_is_directory=True,
        )

        index = build_index(alias)
        self.assertEqual(index.reports, ())
        self.assertEqual(
            index.issues[0].code,
            "INVALID_ROOT",
        )

    def test_unrelated_file_ignored(self):
        path = self.save()
        (path.parent / "notes.txt").write_text("test")

        index = build_index(self.root)
        self.assertEqual(len(index.reports), 1)
        self.assertEqual(index.issues, ())

    def test_no_modification(self):
        path = self.save()

        before = (
            path.read_bytes(),
            path.stat().st_mtime_ns,
        )

        build_index(self.root)

        after = (
            path.read_bytes(),
            path.stat().st_mtime_ns,
        )

        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
