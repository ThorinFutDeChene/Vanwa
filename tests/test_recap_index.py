"""Qualification of multisupport recap indexing."""

import copy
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
from recap_schema import create_recap, compute_counts
from recap_storage import save_recap
from report_index import build_index


class RecapIndexTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name) / "certificat"
        self.start = datetime(
            2026, 12, 22, 10,
            tzinfo=timezone.utc,
        )
        self.end = self.start + timedelta(minutes=5)
        self.paths = []
        self.supports = []

        for disk in fixtures()[:2]:
            report = create_report(
                disk, False, {},
                self.start, self.end,
                "Simulation",
                "SIMULATION",
                "Controle simule",
                "Client Alpha",
                "Technicien Beta",
            )

            path = save_report(self.root, report)
            self.paths.append(path)

            self.supports.append({
                **report["support"],
                "method": "Simulation",
                "technical_result": "SIMULATION",
                "technical_detail": "Controle simule",
                "exported": True,
                "export_error": "",
                "report_id": report["report_id"],
            })

    def recap(self):
        return create_recap(
            copy.deepcopy(self.supports),
            self.start,
            self.end,
            "Client Alpha",
            "Technicien Beta",
        )

    def save(self):
        return save_recap(self.root, self.recap())

    def index(self):
        return build_index(self.root)

    def codes(self):
        return tuple(i.code for i in self.index().issues)

    def test_individual_only(self):
        index = self.index()
        self.assertEqual(len(index.reports), 2)
        self.assertEqual(index.recaps, ())

    def test_valid_recap(self):
        path = self.save()
        index = self.index()
        self.assertEqual(len(index.recaps), 1)
        self.assertEqual(index.recaps[0].path, path)
        self.assertEqual(index.issues, ())

    def test_separate_indexes(self):
        self.save()
        index = self.index()
        self.assertEqual(len(index.reports), 2)
        self.assertEqual(len(index.recaps), 1)

    def test_metadata(self):
        self.save()
        entry = self.index().recaps[0]
        self.assertEqual(entry.client, "Client Alpha")
        self.assertEqual(entry.technician, "Technicien Beta")
        self.assertEqual(entry.duration_seconds, 300)
        self.assertTrue(entry.simulation)

    def test_counts(self):
        self.save()
        entry = self.index().recaps[0]
        self.assertEqual(entry.total, 2)
        self.assertEqual(entry.successful, 2)
        self.assertEqual(entry.exported, 2)
        self.assertTrue(entry.successful_intervention)

    def test_capacity(self):
        self.save()
        entry = self.index().recaps[0]
        self.assertEqual(
            entry.total_capacity_bytes,
            sum(s["capacity_bytes"] for s in self.supports),
        )

    def test_support_metadata(self):
        self.save()
        entry = self.index().recaps[0]
        self.assertEqual(
            entry.supports[0].serial,
            self.supports[0]["serial"],
        )

    def test_report_reference(self):
        self.save()
        entry = self.index().recaps[0]
        self.assertEqual(
            entry.supports[0].report_id,
            self.paths[0].stem,
        )

    def test_corrupted_recap(self):
        path = self.save()
        path.write_text("{invalid")
        self.assertEqual(self.index().recaps, ())
        self.assertIn("INVALID_RECAP", self.codes())

    def test_missing_reference(self):
        self.save()
        self.paths[0].unlink()
        self.assertIn(
            "MISSING_REPORT_REFERENCE",
            self.codes(),
        )
        self.assertEqual(len(self.index().recaps), 1)

    def test_inconsistent_reference(self):
        recap = self.recap()
        recap["supports"][0]["serial"] = "INCORRECT"
        save_recap(self.root, recap)
        self.assertIn(
            "INCONSISTENT_REPORT_REFERENCE",
            self.codes(),
        )

    def test_inconsistent_client(self):
        recap = self.recap()
        recap["intervention"]["client"] = "Autre client"
        save_recap(self.root, recap)
        self.assertIn(
            "INCONSISTENT_REPORT_REFERENCE",
            self.codes(),
        )

    def test_export_failure(self):
        recap = self.recap()
        recap["supports"][0].update(
            exported=False,
            export_error="Export impossible",
            report_id=None,
        )
        recap["counts"] = compute_counts(recap["supports"])
        save_recap(self.root, recap)

        index = self.index()
        entry = index.recaps[0]

        self.assertEqual(entry.export_failed, 1)
        self.assertEqual(entry.successful, 1)
        self.assertFalse(entry.successful_intervention)
        self.assertEqual(index.issues, ())

    def test_wrong_filename(self):
        path = self.save()
        path.rename(path.with_name(
            "VANWA-RECAP-invalid.json"
        ))
        self.assertIn("INVALID_RECAP", self.codes())

    def test_wrong_directory(self):
        path = self.save()
        directory = self.root / "2026-12-21"
        directory.mkdir()
        path.rename(directory / path.name)
        self.assertIn("INVALID_RECAP", self.codes())

    def test_symbolic_recap(self):
        path = self.save()
        alias = path.with_name("VANWA-RECAP-alias.json")
        alias.symlink_to(path)
        self.assertIn("SYMLINK", self.codes())
        self.assertEqual(len(self.index().recaps), 1)

    def test_legacy_pdf_preserved(self):
        path = self.save()
        (path.parent / "historique.pdf").write_bytes(
            b"%PDF-1.4"
        )
        index = self.index()
        self.assertEqual(len(index.pdfs), 1)
        self.assertEqual(len(index.recaps), 1)

    def test_read_only(self):
        path = self.save()
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        self.index()
        after = (path.read_bytes(), path.stat().st_mtime_ns)
        self.assertEqual(before, after)

    def test_chronological_order(self):
        first = self.save()
        recap = create_recap(
            copy.deepcopy(self.supports),
            self.start - timedelta(minutes=1),
            self.end,
            "Client Alpha",
            "Technicien Beta",
        )
        second = save_recap(self.root, recap)

        self.assertEqual(
            [entry.path for entry in self.index().recaps],
            [first, second],
        )

    def test_empty_root(self):
        index = build_index(self.root / "absent")
        self.assertEqual(index.recaps, ())
        self.assertEqual(index.issues, ())


if __name__ == "__main__":
    unittest.main()
