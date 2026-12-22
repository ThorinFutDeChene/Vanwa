"""Qualification of read-only multisupport details."""

import copy
import sys
import tempfile
import unittest

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from core import fixtures
from report_schema import create_report
from report_storage import save_report
from recap_schema import create_recap, compute_counts
from recap_storage import save_recap
from history_view import HistoryView

from recap_detail import (
    build_recap_sections,
    load_context,
    load_reference,
    reference_status,
)


class RecapDetailTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name) / "certificat"
        self.start = datetime(
            2026, 12, 22, 10,
            tzinfo=timezone.utc,
        )
        self.end = self.start + timedelta(seconds=90)

        self.paths = []
        self.reports = []
        supports = []

        for disk in fixtures()[:2]:
            report = create_report(
                disk, False, {},
                self.start, self.end,
                "Simulation",
                "SIMULATION",
                "Contrôle simulé",
                "Société Alpha",
                "Éric",
            )

            self.reports.append(report)
            self.paths.append(save_report(self.root, report))

            supports.append({
                **report["support"],
                "method": "Simulation",
                "technical_result": "SIMULATION",
                "technical_detail": "Contrôle simulé",
                "exported": True,
                "export_error": "",
                "report_id": report["report_id"],
            })

        self.recap = create_recap(
            supports,
            self.start,
            self.end,
            "Société Alpha",
            "Éric",
        )

    def save(self):
        return save_recap(self.root, self.recap)

    def sections(self):
        return dict(
            (title, dict(rows))
            for title, rows in build_recap_sections(self.recap)
        )

    def status(self, path, number=0):
        recap, entry, index = load_context(self.root, path)

        return reference_status(
            index, entry, entry.supports[number]
        )

    def test_section_count(self):
        self.assertEqual(len(self.sections()), 5)

    def test_identity(self):
        rows = self.sections()[
            "Identification de l'intervention"
        ]
        self.assertEqual(rows["Identifiant"], self.recap["recap_id"])

    def test_client(self):
        rows = self.sections()[
            "Identification de l'intervention"
        ]
        self.assertEqual(rows["Client"], "Société Alpha")

    def test_technician(self):
        rows = self.sections()[
            "Identification de l'intervention"
        ]
        self.assertEqual(rows["Technicien"], "Éric")

    def test_duration(self):
        rows = self.sections()["Durée et capacité"]
        self.assertEqual(rows["Durée totale"], "00 h 01 min 30 s")

    def test_support_count(self):
        rows = self.sections()["Durée et capacité"]
        self.assertEqual(rows["Nombre de supports"], "2")

    def test_capacity(self):
        rows = self.sections()["Durée et capacité"]
        self.assertIn("octets", rows["Capacité cumulée"])

    def test_success_count(self):
        rows = self.sections()["Bilan technique et documentaire"]
        self.assertEqual(rows["Succès complets"], "2")

    def test_export_count(self):
        rows = self.sections()["Bilan technique et documentaire"]
        self.assertEqual(rows["Rapports enregistrés"], "2")

    def test_physical_disclaimer(self):
        rows = self.sections()["Bilan technique et documentaire"]
        self.assertEqual(rows["Effacement physique vérifié"], "Non")

    def test_support_serial(self):
        rows = dict(build_recap_sections(self.recap)[3][1])
        self.assertEqual(
            rows["Numéro de série"],
            self.recap["supports"][0]["serial"],
        )

    def test_support_reference(self):
        rows = dict(build_recap_sections(self.recap)[3][1])
        self.assertEqual(
            rows["Rapport individuel"],
            self.reports[0]["report_id"],
        )

    def test_invalid_recap(self):
        self.recap["simulation"] = False

        with self.assertRaises(ValueError):
            self.sections()

    def test_no_mutation(self):
        before = copy.deepcopy(self.recap)
        self.sections()
        self.assertEqual(self.recap, before)

    def test_context(self):
        path = self.save()
        recap, entry, index = load_context(self.root, path)

        self.assertEqual(recap, self.recap)
        self.assertEqual(entry.total, 2)
        self.assertEqual(len(index.reports), 2)

    def test_available_reference(self):
        status, entry = self.status(self.save())

        self.assertEqual(status, "DISPONIBLE")
        self.assertEqual(entry.path, self.paths[0])

    def test_missing_reference(self):
        path = self.save()
        self.paths[0].unlink()

        status, entry = self.status(path)

        self.assertEqual(status, "RAPPORT MANQUANT OU AMBIGU")
        self.assertIsNone(entry)

    def test_inconsistent_reference(self):
        self.recap["supports"][0]["serial"] = "INCORRECT"

        status, entry = self.status(self.save())

        self.assertEqual(status, "RAPPORT INCOHÉRENT")
        self.assertIsNone(entry)

    def test_export_failure(self):
        self.recap["supports"][0].update(
            exported=False,
            export_error="Export impossible",
            report_id=None,
        )

        self.recap["counts"] = compute_counts(
            self.recap["supports"]
        )

        status, entry = self.status(self.save())

        self.assertEqual(status, "ÉCHEC EXPORT")
        self.assertIsNone(entry)

    def test_open_reference(self):
        report = load_reference(
            self.root,
            self.save(),
            self.reports[0]["report_id"],
        )

        self.assertEqual(report, self.reports[0])

    def test_unknown_reference(self):
        with self.assertRaises(ValueError):
            load_reference(
                self.root, self.save(), "UNKNOWN"
            )

    def test_removed_reference(self):
        path = self.save()
        self.status(path)
        self.paths[0].unlink()

        with self.assertRaises(ValueError):
            load_reference(
                self.root,
                path,
                self.reports[0]["report_id"],
            )

    def test_symbolic_recap(self):
        path = self.save()
        alias = path.with_name("alias.json")
        alias.symlink_to(path)

        with self.assertRaises(OSError):
            load_context(self.root, alias)

    def test_external_path(self):
        with self.assertRaises(ValueError):
            load_context(
                self.root,
                self.root.parent / "outside.json",
            )

    def test_corrupted_recap(self):
        path = self.save()
        path.write_text("{invalid")

        with self.assertRaises(ValueError):
            load_context(self.root, path)

    def test_read_only(self):
        path = self.save()
        paths = [path, *self.paths]

        before = {
            p: (p.read_bytes(), p.stat().st_mtime_ns)
            for p in paths
        }

        load_context(self.root, path)

        load_reference(
            self.root,
            path,
            self.reports[0]["report_id"],
        )

        after = {
            p: (p.read_bytes(), p.stat().st_mtime_ns)
            for p in paths
        }

        self.assertEqual(before, after)

    def test_history_integration(self):
        view = SimpleNamespace(
            root=Mock(),
            output=self.root,
        )

        path = self.save()

        with patch("recap_detail.show_recap") as viewer:
            HistoryView.open_recap(view, path)

        viewer.assert_called_once_with(
            view.root, self.root, path
        )

    def test_open_anomalies_disabled(self):
        view = SimpleNamespace(
            tabs=Mock(),
            issue_tab="issue",
            recap_tab="recap",
            open_button=Mock(),
        )

        view.tabs.select.return_value = "issue"

        HistoryView.update_open_button(view)

        view.open_button.configure.assert_called_once_with(
            state="disabled"
        )


if __name__ == "__main__":
    unittest.main()
