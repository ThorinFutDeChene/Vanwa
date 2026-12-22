"""Non-destructive recovery after unexpected worker failures."""

import queue
import sys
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
from batch_progress import BatchProgress
from intervention_result import InterventionResult
from report_storage import list_reports, load_report
from recap_storage import list_recaps


class WorkerRecoveryTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.disks = fixtures()[:3]

        self.app = SimpleNamespace(
            output=Path(temp.name) / "certificat",
            inventory=False,
            events=queue.Queue(),
            batch_control=BatchControl(),
        )

    def engine(self, disk, progress, **kwargs):
        progress(50, "Simulation")
        return "Verification simulee"

    def run_worker(self):
        with patch(
            "ui.execute_recipe",
            side_effect=self.engine,
        ) as engine:
            App.worker(
                self.app,
                self.disks,
                {d.path: False for d in self.disks},
                "Client test",
                "Technicien test",
            )

        self.engine_calls = engine.call_count

        events = []

        while not self.app.events.empty():
            events.append(self.app.events.get_nowait())

        self.assertEqual(events[-1][0], "done")

        self.assertEqual(
            sum(k == "done" for k, _ in events),
            1,
        )

        self.assertTrue(
            self.app.batch_control.finalizing()
        )

        self.assertFalse(
            self.app.batch_control.request_cancel()
        )

        result = events[-1][1]

        self.assertIsInstance(result, InterventionResult)
        self.assertEqual(result.status, "INTERNAL_ERROR")
        self.assertFalse(result.successful)
        self.assertLess(result.final_percent, 100)

        return result

    def test_batch_initialization_failure(self):
        with patch(
            "ui.BatchProgress",
            side_effect=RuntimeError("Initialisation impossible"),
        ):
            result = self.run_worker()

        self.assertEqual(result.processed, 0)
        self.assertEqual(result.unresolved_count, 3)
        self.assertEqual(result.final_percent, 0)
        self.assertEqual(self.engine_calls, 0)

    def test_identity_failure(self):
        with patch(
            "ui.capture_identity",
            side_effect=RuntimeError("Identite indisponible"),
        ):
            result = self.run_worker()

        self.assertEqual(result.unresolved, tuple(self.disks))
        self.assertEqual(self.engine_calls, 0)
        self.assertEqual(list_reports(self.app.output), [])

    def test_progress_finalization_failure(self):
        with patch.object(
            BatchProgress,
            "finish",
            side_effect=RuntimeError("Progression invalide"),
        ):
            result = self.run_worker()

        self.assertEqual(result.processed, 1)
        self.assertEqual(result.unresolved_count, 2)
        self.assertEqual(self.engine_calls, 1)

    def test_saved_report_preserved(self):
        with patch.object(
            BatchProgress,
            "finish",
            side_effect=RuntimeError("Progression invalide"),
        ):
            result = self.run_worker()

        reports = list_reports(self.app.output)

        self.assertEqual(len(reports), 1)
        self.assertEqual(result.records[0][1].path, reports[0])

        report = load_report(reports[0])

        self.assertEqual(
            report["operation"]["result"],
            "SIMULATION",
        )

    def test_unresolved_not_counted_as_export_failure(self):
        with patch(
            "ui.capture_identity",
            side_effect=RuntimeError("Identite indisponible"),
        ):
            result = self.run_worker()

        self.assertEqual(result.total, 3)
        self.assertEqual(result.export_failed, 0)
        self.assertEqual(result.technical_failure, 0)
        self.assertEqual(result.cancelled, 0)

    def test_weighted_recovery_progress(self):
        with patch.object(
            BatchProgress,
            "finish",
            side_effect=RuntimeError("Progression invalide"),
        ):
            result = self.run_worker()

        expected = (
            100 * self.disks[0].size
            / sum(d.size for d in self.disks)
        )

        self.assertAlmostEqual(result.final_percent, expected)

    def test_no_incomplete_recap_created(self):
        with patch.object(
            BatchProgress,
            "finish",
            side_effect=RuntimeError("Progression invalide"),
        ):
            self.run_worker()

        self.assertEqual(list_recaps(self.app.output), [])

    def test_error_before_first_support(self):
        with patch(
            "ui.now",
            side_effect=RuntimeError("Horloge indisponible"),
        ):
            result = self.run_worker()

        self.assertEqual(result.processed, 0)
        self.assertEqual(result.unresolved_count, 3)
        self.assertIn("Horloge indisponible", result.internal_error)

    def test_empty_internal_result(self):
        result = InterventionResult(
            (),
            internal_error="Initialisation impossible",
        )

        self.assertEqual(result.status, "INTERNAL_ERROR")
        self.assertEqual(result.final_percent, 0)
        self.assertFalse(result.successful)


if __name__ == "__main__":
    unittest.main()
