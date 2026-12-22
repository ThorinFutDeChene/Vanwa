"""Headless tests of the GUI worker and JSON reporting."""

import sys
import queue
import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from core import fixtures
from ui import App
from batch_control import BatchControl
from report_storage import list_reports, load_report
from recap_storage import list_recaps, load_recap


class JsonWorkerTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name) / "certificat"

        self.app = SimpleNamespace(
            output=self.root,
            inventory=False,
            events=queue.Queue(),
            batch_control=BatchControl(),
        )

    def simulated_engine(self, disk, progress, **kwargs):
        progress(0, "Preparation")
        progress(50, "Simulation")
        progress(100, "Verification terminee")
        return "Verification simulee validee"

    def run_worker(self, disks=None, primary=True):
        if disks is None:
            disks = fixtures()[:1]

        primaries = {
            disk.path: primary and index == 0
            for index, disk in enumerate(disks)
        }

        App.worker(
            self.app,
            disks,
            primaries,
            "Client test",
            "Technicien test",
        )

        events = []

        while not self.app.events.empty():
            events.append(self.app.events.get_nowait())

        done = [
            value
            for kind, value in events
            if kind == "done"
        ]

        self.assertEqual(len(done), 1)

        return done[0].records

    def test_json_success(self):
        with patch(
            "ui.execute_recipe",
            side_effect=self.simulated_engine,
        ):
            records = self.run_worker()

        outcome = records[0][1]

        self.assertTrue(outcome.successful)
        self.assertEqual(outcome.path.suffix, ".json")
        self.assertEqual(len(list_reports(self.root)), 1)

    def test_no_individual_pdf(self):
        with patch(
            "ui.execute_recipe",
            side_effect=self.simulated_engine,
        ):
            self.run_worker()

        self.assertEqual(
            list(self.root.glob("*/*.pdf")),
            [],
        )

    def test_simulation_flags(self):
        with patch(
            "ui.execute_recipe",
            side_effect=self.simulated_engine,
        ):
            records = self.run_worker()

        report = load_report(records[0][1].path)

        self.assertIs(report["simulation"], True)
        self.assertIs(report["physical_verified"], False)

    def test_technical_failure(self):
        with patch(
            "ui.execute_recipe",
            side_effect=RuntimeError("Verification impossible"),
        ):
            records = self.run_worker()

        outcome = records[0][1]

        self.assertEqual(outcome.technical_result, "ÉCHEC")
        self.assertTrue(outcome.exported)
        self.assertFalse(outcome.successful)

    def test_cancelled_operation(self):
        self.app.batch_control.request_cancel()

        with patch("ui.execute_recipe") as engine:
            records = self.run_worker()

        engine.assert_not_called()

        outcome = records[0][1]

        self.assertEqual(
            outcome.technical_result,
            "ANNULATION",
        )

        self.assertTrue(outcome.exported)

    def test_export_failure_preserves_success(self):
        with patch(
            "ui.execute_recipe",
            side_effect=self.simulated_engine,
        ), patch(
            "operation_report.save_report",
            side_effect=OSError("USB indisponible"),
        ):
            records = self.run_worker()

        outcome = records[0][1]

        self.assertEqual(
            outcome.technical_result,
            "SIMULATION",
        )

        self.assertFalse(outcome.exported)
        self.assertFalse(outcome.successful)

        self.assertIn(
            "USB indisponible",
            outcome.export_error,
        )

    def test_export_failure_preserves_failure(self):
        with patch(
            "ui.execute_recipe",
            side_effect=RuntimeError("Echec moteur"),
        ), patch(
            "operation_report.save_report",
            side_effect=OSError("Disque plein"),
        ):
            records = self.run_worker()

        outcome = records[0][1]

        self.assertEqual(outcome.technical_result, "ÉCHEC")
        self.assertEqual(outcome.technical_detail, "Echec moteur")
        self.assertIn("Disque plein", outcome.export_error)

    def test_export_failure_preserves_cancellation(self):
        self.app.batch_control.request_cancel()

        with patch(
            "operation_report.save_report",
            side_effect=OSError("USB retiree"),
        ):
            records = self.run_worker()

        outcome = records[0][1]

        self.assertEqual(
            outcome.technical_result,
            "ANNULATION",
        )

        self.assertFalse(outcome.exported)

    def test_storage_guard_prevents_execution(self):
        with patch(
            "ui.validate_destination",
            side_effect=OSError("Stockage indisponible"),
        ), patch(
            "ui.execute_recipe",
        ) as engine:
            records = self.run_worker()

        engine.assert_not_called()

        self.assertEqual(
            records[0][1].technical_result,
            "ÉCHEC",
        )

    def test_multiple_supports(self):
        with patch(
            "ui.execute_recipe",
            side_effect=self.simulated_engine,
        ):
            records = self.run_worker(fixtures()[:3])

        self.assertEqual(len(records), 3)
        self.assertEqual(len(list_reports(self.root)), 3)

        self.assertTrue(
            all(outcome.successful for _, outcome in records)
        )

    def test_computer_only_on_primary(self):
        with patch(
            "ui.execute_recipe",
            side_effect=self.simulated_engine,
        ):
            records = self.run_worker(fixtures()[:3])

        reports = [
            load_report(outcome.path)
            for _, outcome in records
        ]

        self.assertIsNotNone(reports[0]["computer"])
        self.assertIsNone(reports[1]["computer"])
        self.assertIsNone(reports[2]["computer"])

    def test_legacy_pdf_preserved(self):
        directory = self.root / "2026-12-01"
        directory.mkdir(parents=True)

        old = directory / "historique.pdf"
        old.write_bytes(b"Historical PDF fixture")

        with patch(
            "ui.execute_recipe",
            side_effect=self.simulated_engine,
        ):
            self.run_worker()

        self.assertEqual(
            old.read_bytes(),
            b"Historical PDF fixture",
        )

    def test_json_recap_replaces_automatic_pdf(self):
        with patch(
            "ui.execute_recipe",
            side_effect=self.simulated_engine,
        ):
            records = self.run_worker(fixtures()[:3])

        self.assertEqual(
            list(self.root.glob("*/*.pdf")),
            [],
        )

        recaps = list_recaps(self.root)
        self.assertEqual(len(recaps), 1)

        recap = load_recap(recaps[0])

        self.assertEqual(recap["counts"]["total"], 3)
        self.assertEqual(recap["counts"]["successful"], 3)

        self.assertEqual(
            [s["report_id"] for s in recap["supports"]],
            [outcome.path.stem for _, outcome in records],
        )

    def test_unexpected_report_exception(self):
        with patch(
            "ui.execute_recipe",
            side_effect=self.simulated_engine,
        ), patch(
            "ui.record_operation",
            side_effect=RuntimeError("Passerelle indisponible"),
        ):
            records = self.run_worker()

        outcome = records[0][1]

        self.assertEqual(
            outcome.technical_result,
            "SIMULATION",
        )

        self.assertFalse(outcome.exported)
        self.assertIn(
            "Passerelle indisponible",
            outcome.export_error,
        )


if __name__ == "__main__":
    unittest.main()
