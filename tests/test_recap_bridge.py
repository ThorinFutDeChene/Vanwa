"""Non-destructive multisupport integration tests."""

import sys
import queue
import tempfile
import unittest

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from core import fixtures
from ui import App
from batch_control import BatchControl
from operation_report import OperationReport, record_operation
from recap_bridge import build_support, record_recap
from recap_storage import list_recaps, load_recap
from report_storage import list_reports


class RecapBridgeTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name) / "certificat"
        self.disks = fixtures()[:3]

        self.start = datetime(
            2026, 12, 22, 10, 0,
            tzinfo=timezone.utc,
        )
        self.end = self.start + timedelta(seconds=30)

        self.primaries = {
            disk.path: index == 0
            for index, disk in enumerate(self.disks)
        }

        self.app = SimpleNamespace(
            output=self.root,
            inventory=False,
            events=queue.Queue(),
            batch_control=BatchControl(),
        )

    def engine(self, disk, progress, **kwargs):
        progress(50, "Simulation")
        progress(100, "Verification")
        return "Verification simulee"

    def run_worker(self, disks=None):
        disks = self.disks if disks is None else disks

        App.worker(
            self.app,
            disks,
            self.primaries,
            "Client test",
            "Technicien test",
        )

        events = []

        while not self.app.events.empty():
            events.append(self.app.events.get_nowait())

        self.assertEqual(events[-1][0], "done")
        self.assertEqual(
            sum(kind == "done" for kind, _ in events),
            1,
        )

        return events

    def recap(self):
        paths = list_recaps(self.root)
        self.assertEqual(len(paths), 1)
        return load_recap(paths[0])

    def successful_worker(self):
        with patch(
            "ui.execute_recipe",
            side_effect=self.engine,
        ):
            return self.run_worker()

    def test_empty_intervention(self):
        with self.assertRaises(ValueError):
            record_recap(
                self.root, [], {},
                self.start, self.end,
            )

    def test_single_support_no_recap(self):
        with patch(
            "ui.execute_recipe",
            side_effect=self.engine,
        ):
            self.run_worker(self.disks[:1])

        self.assertEqual(list_recaps(self.root), [])
        self.assertEqual(len(list_reports(self.root)), 1)

    def test_multiple_supports(self):
        self.successful_worker()
        self.assertEqual(self.recap()["counts"]["total"], 3)

    def test_individual_reports_exclude_recap(self):
        self.successful_worker()
        self.assertEqual(len(list_reports(self.root)), 3)

        for path in list_reports(self.root):
            self.assertFalse(
                path.name.startswith("VANWA-RECAP-")
            )

    def test_capacity(self):
        self.successful_worker()
        self.assertEqual(
            self.recap()["counts"]["total_capacity_bytes"],
            sum(d.size for d in self.disks),
        )

    def test_references(self):
        self.successful_worker()
        self.assertEqual(
            {s["report_id"] for s in self.recap()["supports"]},
            {p.stem for p in list_reports(self.root)},
        )

    def test_primary(self):
        self.successful_worker()
        self.assertEqual(
            [s["system_disk"] for s in self.recap()["supports"]],
            [True, False, False],
        )

    def test_intervention_identity(self):
        self.successful_worker()
        self.assertEqual(
            self.recap()["intervention"],
            {
                "client": "Client test",
                "technician": "Technicien test",
            },
        )

    def test_simulation_only(self):
        self.successful_worker()
        recap = self.recap()
        self.assertIs(recap["simulation"], True)
        self.assertIs(recap["physical_verified"], False)

    def test_technical_failure(self):
        with patch(
            "ui.execute_recipe",
            side_effect=RuntimeError("Echec moteur"),
        ):
            self.run_worker()

        counts = self.recap()["counts"]
        self.assertEqual(counts["technical_failure"], 3)
        self.assertEqual(counts["exported"], 3)
        self.assertEqual(counts["successful"], 0)

    def test_cancellation(self):
        self.app.batch_control.request_cancel()

        with patch("ui.execute_recipe") as engine:
            self.run_worker()

        engine.assert_not_called()
        counts = self.recap()["counts"]
        self.assertEqual(counts["cancelled"], 3)
        self.assertEqual(counts["exported"], 3)

    def test_mixed_technical_results(self):
        with patch(
            "ui.execute_recipe",
            side_effect=[
                "Verification simulee",
                RuntimeError("Echec moteur"),
                InterruptedError("Annulation"),
            ],
        ):
            self.run_worker()

        counts = self.recap()["counts"]
        self.assertEqual(counts["technical_success"], 1)
        self.assertEqual(counts["technical_failure"], 1)
        self.assertEqual(counts["cancelled"], 1)
        self.assertEqual(counts["exported"], 3)

    def test_individual_export_failure(self):
        with patch(
            "ui.execute_recipe",
            side_effect=self.engine,
        ), patch(
            "operation_report.save_report",
            side_effect=OSError("Export impossible"),
        ):
            self.run_worker()

        recap = self.recap()
        counts = recap["counts"]

        self.assertEqual(counts["technical_success"], 3)
        self.assertEqual(counts["export_failed"], 3)
        self.assertEqual(counts["successful"], 0)

        for support in recap["supports"]:
            self.assertIsNone(support["report_id"])
            self.assertFalse(support["exported"])
            self.assertIn(
                "Export impossible",
                support["export_error"],
            )

    def test_partial_export_failure(self):
        def record(*args, **kwargs):
            if args[1] == self.disks[1]:
                return OperationReport(
                    technical_result="SIMULATION",
                    technical_detail="Verification simulee",
                    method="Recette HDD",
                    export_error="Export impossible",
                )

            return record_operation(*args, **kwargs)

        with patch(
            "ui.execute_recipe",
            side_effect=self.engine,
        ), patch(
            "ui.record_operation",
            side_effect=record,
        ):
            self.run_worker()

        counts = self.recap()["counts"]

        self.assertEqual(counts["technical_success"], 3)
        self.assertEqual(counts["exported"], 2)
        self.assertEqual(counts["export_failed"], 1)
        self.assertEqual(counts["successful"], 2)

    def test_recap_export_failure(self):
        with patch(
            "ui.execute_recipe",
            side_effect=self.engine,
        ), patch(
            "recap_bridge.save_recap",
            side_effect=OSError("Recap impossible"),
        ):
            events = self.run_worker()

        self.assertEqual(len(list_reports(self.root)), 3)
        self.assertEqual(list_recaps(self.root), [])

        result = events[-1][1]
        self.assertTrue(result.recap_failed)
        self.assertFalse(result.successful)
        self.assertIn("Recap impossible", result.recap_error)
        self.assertFalse(
            any(kind == "warning" for kind, _ in events)
        )

    def test_recap_failure_preserves_outcomes(self):
        with patch(
            "ui.execute_recipe",
            side_effect=self.engine,
        ), patch(
            "recap_bridge.save_recap",
            side_effect=OSError("Recap impossible"),
        ):
            events = self.run_worker()

        self.assertTrue(
            all(
                outcome.successful
                for _, outcome in events[-1][1].records
            )
        )

    def test_no_new_pdf(self):
        self.successful_worker()
        self.assertEqual(
            list(self.root.glob("*/*.pdf")),
            [],
        )

    def test_historical_pdf_preserved(self):
        directory = self.root / "2026-12-01"
        directory.mkdir(parents=True)

        old = directory / "historique-RECAP.pdf"
        old.write_bytes(b"Historical PDF fixture")

        self.successful_worker()

        self.assertEqual(
            old.read_bytes(),
            b"Historical PDF fixture",
        )

    def test_empty_technical_detail(self):
        outcome = OperationReport(
            technical_result="ÉCHEC",
            technical_detail="",
            method="Recette HDD",
            export_error="Export impossible",
        )

        support = build_support(
            self.disks[1], outcome, False
        )

        self.assertTrue(support["technical_detail"])

    def test_two_successive_interventions(self):
        self.successful_worker()
        self.successful_worker()

        self.assertEqual(len(list_recaps(self.root)), 2)
        self.assertEqual(len(list_reports(self.root)), 6)


if __name__ == "__main__":
    unittest.main()
