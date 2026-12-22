"""Headless tests of the technical report presentation."""

import sys
import unittest
import copy

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from core import fixtures
from report_schema import create_report
from history_view import HistoryView
from report_detail import (
    DISCLAIMER,
    build_sections,
    display_value,
    format_date,
    format_capacity,
    format_duration,
    result_color,
    GREEN,
    RED,
    ORANGE,
)


class ReportDetailTests(unittest.TestCase):

    def report(self, primary=False, result="SIMULATION"):
        start = datetime(
            2026, 12, 22, 10,
            tzinfo=timezone.utc,
        )

        computer = {
            "Marque": "Lenovo",
            "Modèle": "ThinkPad",
            "N° de série": "DEMO-PC",
        } if primary else {}

        return create_report(
            fixtures()[0],
            primary,
            computer,
            start,
            start + timedelta(seconds=90),
            "Simulation NVMe",
            result,
            "Contrôle simulé",
            "Société Alpha",
            "Éric",
        )

    def sections(self, **kwargs):
        return {
            title: dict(rows)
            for title, rows in build_sections(
                self.report(**kwargs)
            )
        }

    def test_empty_value(self):
        self.assertEqual(
            display_value(""), "Non renseigné"
        )

    def test_none_value(self):
        self.assertEqual(
            display_value(None), "Non renseigné"
        )

    def test_zero_value(self):
        self.assertEqual(display_value(0), "0")

    def test_date(self):
        self.assertEqual(
            format_date("2026-12-22T10:00:00+00:00"),
            "22/12/2026 à 10:00:00 +0000",
        )

    def test_capacity_go(self):
        self.assertEqual(
            format_capacity(500000000000),
            "500 Go (500 000 000 000 octets)",
        )

    def test_capacity_to(self):
        self.assertEqual(
            format_capacity(1000000000000),
            "1 To (1 000 000 000 000 octets)",
        )

    def test_duration_zero(self):
        self.assertEqual(
            format_duration(0),
            "00 h 00 min 00 s",
        )

    def test_duration_minutes(self):
        self.assertEqual(
            format_duration(90),
            "00 h 01 min 30 s",
        )

    def test_duration_hours(self):
        self.assertEqual(
            format_duration(3661),
            "01 h 01 min 01 s",
        )

    def test_duration_over_day(self):
        self.assertEqual(
            format_duration(90000),
            "25 h 00 min 00 s",
        )

    def test_primary_sections(self):
        self.assertEqual(
            len(self.sections(primary=True)), 6
        )

    def test_secondary_sections(self):
        self.assertEqual(
            len(self.sections()), 5
        )

    def test_primary_computer(self):
        rows = self.sections(primary=True)[
            "Identification de l'ordinateur"
        ]

        self.assertEqual(rows["Marque"], "Lenovo")
        self.assertEqual(rows["Numéro de série"], "DEMO-PC")

    def test_secondary_computer_absent(self):
        self.assertNotIn(
            "Identification de l'ordinateur",
            self.sections(),
        )

    def test_intervention(self):
        rows = self.sections()["Intervention"]

        self.assertEqual(rows["Client"], "Société Alpha")
        self.assertEqual(rows["Technicien"], "Éric")

    def test_support(self):
        rows = self.sections()[
            "Identification du support"
        ]

        self.assertEqual(rows["Technologie"], "NVMe")
        self.assertEqual(rows["Disque système"], "Non")

    def test_method(self):
        rows = self.sections()["Opération"]

        self.assertEqual(
            rows["Méthode simulée"],
            "Simulation NVMe",
        )

    def test_simulation_flags(self):
        rows = self.sections()[
            "Résultat et vérification"
        ]

        self.assertEqual(rows["Simulation"], "Oui")
        self.assertEqual(
            rows["Effacement physique vérifié"],
            "Non",
        )

    def test_failure_result(self):
        rows = self.sections(result="ÉCHEC")[
            "Résultat et vérification"
        ]

        self.assertEqual(
            rows["Résultat technique"], "ÉCHEC"
        )

    def test_cancelled_result(self):
        rows = self.sections(result="ANNULATION")[
            "Résultat et vérification"
        ]

        self.assertEqual(
            rows["Résultat technique"], "ANNULATION"
        )

    def test_success_color(self):
        self.assertEqual(
            result_color("SIMULATION"), GREEN
        )

    def test_failure_color(self):
        self.assertEqual(result_color("ÉCHEC"), RED)

    def test_cancelled_color(self):
        self.assertEqual(
            result_color("ANNULATION"), ORANGE
        )

    def test_disclaimer(self):
        self.assertIn("NON VALABLE", DISCLAIMER)
        self.assertIn("SIMULATION", DISCLAIMER)

    def test_invalid_report(self):
        report = self.report()
        report["simulation"] = False

        with self.assertRaises(ValueError):
            build_sections(report)

    def test_report_not_modified(self):
        report = self.report(primary=True)
        before = copy.deepcopy(report)

        build_sections(report)

        self.assertEqual(report, before)

    def test_history_integration(self):
        view = SimpleNamespace(root=Mock())
        path = Path("report.json")
        report = self.report()

        with patch(
            "report_storage.load_report",
            return_value=report,
        ) as loader, patch(
            "report_detail.show_report",
        ) as viewer:
            HistoryView.open_json(view, path)

        loader.assert_called_once_with(path)
        viewer.assert_called_once_with(
            view.root, report
        )

    def test_invalid_report_not_opened(self):
        view = SimpleNamespace(root=Mock())

        with patch(
            "report_storage.load_report",
            side_effect=ValueError("Rapport invalide"),
        ), patch(
            "report_detail.show_report",
        ) as viewer:
            with self.assertRaises(ValueError):
                HistoryView.open_json(
                    view, Path("invalid.json")
                )

        viewer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
