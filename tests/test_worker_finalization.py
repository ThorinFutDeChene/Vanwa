"""Non-destructive worker finalization integration tests."""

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
from intervention_result import InterventionResult
from operation_report import record_operation
from recap_bridge import record_recap
from report_storage import list_reports, load_report
from recap_storage import list_recaps, load_recap


class WorkerFinalizationTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name) / "certificat"
        self.disks = fixtures()[:3]

        self.app = SimpleNamespace(
            output=self.root,
            inventory=False,
            events=queue.Queue(),
            batch_control=BatchControl(),
        )

    def engine(self, disk, progress, **kwargs):
        progress(0, "Preparation")
        progress(50, "Simulation")
        progress(100, "Verification")
        return "Verification simulee validee"

    def pending_events(self):
        with self.app.events.mutex:
            return tuple(self.app.events.queue)

    def percentages(self, events):
        return [
            value[0]
            for kind, value in events
            if kind == "batch"
        ]

    def assert_no_hundred(self, events):
        for percent in self.percentages(events):
            if percent is not None:
                self.assertLessEqual(percent, 99)

    def run_worker(self, disks=None, engine=None):
        disks = self.disks if disks is None else disks
        engine = self.engine if engine is None else engine

        with patch("ui.execute_recipe", side_effect=engine):
            App.worker(
                self.app,
                disks,
                {
                    disk.path: index == 0
                    for index, disk in enumerate(disks)
                },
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
        self.assertIsInstance(
            events[-1][1], InterventionResult
        )
        self.assert_no_hundred(events[:-1])
        self.assertFalse(
            any(kind == "warning" for kind, _ in events)
        )

        return events

    def final_percent(self, events):
        return events[-1][1].final_percent

    def warnings(self, events):
        result = events[-1][1]
        return [result.recap_error] if result.recap_failed else []

    def test_single_success_after_export(self):
        checked = []

        def export(*args, **kwargs):
            self.assert_no_hundred(self.pending_events())
            outcome = record_operation(*args, **kwargs)
            self.assertTrue(outcome.exported)
            load_report(outcome.path)
            self.assert_no_hundred(self.pending_events())
            checked.append(outcome.path)
            return outcome

        with patch("ui.record_operation", side_effect=export):
            events = self.run_worker(self.disks[:1])

        self.assertEqual(len(checked), 1)
        self.assertEqual(self.final_percent(events), 100)
        self.assertEqual(list_recaps(self.root), [])

    def test_multiple_success_after_recap(self):
        checked = []

        def export(*args, **kwargs):
            self.assertEqual(len(list_reports(self.root)), 3)
            self.assert_no_hundred(self.pending_events())

            path = record_recap(*args, **kwargs)
            recap = load_recap(path)

            self.assertEqual(recap["counts"]["successful"], 3)
            self.assert_no_hundred(self.pending_events())
            checked.append(path)

            return path

        with patch("ui.record_recap", side_effect=export):
            events = self.run_worker()

        self.assertEqual(len(checked), 1)
        self.assertEqual(self.final_percent(events), 100)
        self.assertEqual(self.warnings(events), [])

    def test_recap_pending_progress(self):
        checked = []

        def export(*args, **kwargs):
            events = self.pending_events()
            self.assertEqual(self.percentages(events)[-1], 99)

            self.assertTrue(
                any(
                    kind == "batch"
                    and "enregistrement du récapitulatif" in value[1]
                    for kind, value in events
                )
            )

            checked.append(True)
            return record_recap(*args, **kwargs)

        with patch("ui.record_recap", side_effect=export):
            self.run_worker()

        self.assertEqual(checked, [True])

    def test_hundred_emitted_once(self):
        events = self.run_worker()

        self.assertEqual(
            self.percentages(events).count(100),
            0,
        )
        self.assertEqual(self.final_percent(events), 100)
        self.assert_no_hundred(events[:-1])

    def test_single_export_failure(self):
        with patch(
            "operation_report.save_report",
            side_effect=OSError("Export impossible"),
        ):
            events = self.run_worker(self.disks[:1])

        self.assert_no_hundred(events)
        self.assertEqual(self.final_percent(events), 0)

        outcome = events[-1][1].records[0][1]
        self.assertEqual(outcome.technical_result, "SIMULATION")
        self.assertFalse(outcome.exported)

    def test_all_individual_exports_failed(self):
        with patch(
            "operation_report.save_report",
            side_effect=OSError("Export impossible"),
        ):
            events = self.run_worker()

        self.assert_no_hundred(events)
        self.assertEqual(self.final_percent(events), 0)

        recap = load_recap(list_recaps(self.root)[0])
        self.assertEqual(recap["counts"]["export_failed"], 3)
        self.assertEqual(recap["counts"]["technical_success"], 3)

    def test_partial_individual_export_failure(self):
        from report_storage import save_report

        def export(root, report):
            if report["support"]["serial"] == self.disks[1].serial:
                raise OSError("Export individuel impossible")

            return save_report(root, report)

        with patch(
            "operation_report.save_report",
            side_effect=export,
        ):
            events = self.run_worker()

        self.assert_no_hundred(events)
        self.assertEqual(len(list_reports(self.root)), 2)

        expected = (
            100 * (self.disks[0].size + self.disks[2].size)
            / sum(d.size for d in self.disks)
        )

        self.assertAlmostEqual(
            self.final_percent(events),
            expected,
        )

    def test_recap_export_failure(self):
        with patch(
            "recap_bridge.save_recap",
            side_effect=OSError("Recap impossible"),
        ):
            events = self.run_worker()

        self.assert_no_hundred(events)
        self.assertEqual(self.final_percent(events), 99)
        self.assertEqual(len(self.warnings(events)), 1)
        self.assertIn("Recap impossible", self.warnings(events)[0])
        self.assertEqual(list_recaps(self.root), [])

    def test_missing_recap(self):
        with patch("ui.record_recap", return_value=None):
            events = self.run_worker()

        self.assert_no_hundred(events)
        self.assertEqual(self.final_percent(events), 99)
        self.assertEqual(len(self.warnings(events)), 1)
        self.assertIn(
            "obligatoire non enregistré",
            self.warnings(events)[0],
        )

    def test_recap_failure_preserves_reports(self):
        with patch(
            "recap_bridge.save_recap",
            side_effect=OSError("Recap impossible"),
        ):
            events = self.run_worker()

        reports = list_reports(self.root)
        self.assertEqual(len(reports), 3)

        for path in reports:
            report = load_report(path)
            self.assertEqual(
                report["operation"]["result"],
                "SIMULATION",
            )

        self.assertTrue(
            all(outcome.successful for _, outcome in events[-1][1].records)
        )

    def test_partial_technical_failure(self):
        def engine(disk, progress, **kwargs):
            if disk.path == self.disks[1].path:
                raise RuntimeError("Verification impossible")

            return self.engine(disk, progress, **kwargs)

        events = self.run_worker(engine=engine)

        self.assert_no_hundred(events)

        expected = (
            100 * (self.disks[0].size + self.disks[2].size)
            / sum(d.size for d in self.disks)
        )

        self.assertAlmostEqual(
            self.final_percent(events),
            expected,
        )

        recap = load_recap(list_recaps(self.root)[0])
        self.assertEqual(recap["counts"]["technical_failure"], 1)
        self.assertEqual(recap["counts"]["exported"], 3)

    def test_partial_cancellation(self):
        called = []

        def engine(disk, progress, **kwargs):
            called.append(disk.path)
            detail = self.engine(disk, progress, **kwargs)
            self.app.batch_control.request_cancel()
            return detail

        events = self.run_worker(engine=engine)

        self.assertEqual(called, [self.disks[0].path])
        self.assert_no_hundred(events)

        records = events[-1][1].records

        self.assertEqual(
            [outcome.technical_result for _, outcome in records],
            ["SIMULATION", "ANNULATION", "ANNULATION"],
        )

        self.assertTrue(records[0][1].successful)
        self.assertEqual(len(list_reports(self.root)), 3)

        expected = (
            100 * self.disks[0].size
            / sum(d.size for d in self.disks)
        )

        self.assertAlmostEqual(
            self.final_percent(events),
            expected,
        )

    def test_total_cancellation(self):
        self.app.batch_control.request_cancel()

        def engine(*args, **kwargs):
            self.fail("Le moteur ne doit pas etre appele")

        events = self.run_worker(engine=engine)

        self.assert_no_hundred(events)
        self.assertEqual(self.final_percent(events), 0)

        self.assertTrue(
            all(
                outcome.technical_result == "ANNULATION"
                for _, outcome in events[-1][1].records
            )
        )

    def test_nvme_indeterminate_progress(self):
        disk = next(d for d in self.disks if d.kind == "NVMe")

        def engine(disk, progress, **kwargs):
            self.assertTrue(kwargs["indeterminate"])
            progress(None, "Simulation native")
            return "Verification simulee"

        events = self.run_worker([disk], engine=engine)

        self.assertIn(None, self.percentages(events))
        self.assert_no_hundred(events[:-1])
        self.assertEqual(self.final_percent(events), 100)

    def test_terminal_event_order(self):
        with patch(
            "recap_bridge.save_recap",
            side_effect=OSError("Recap impossible"),
        ):
            events = self.run_worker()

        self.assertEqual(
            [kind for kind, _ in events[-3:]],
            ["finalizing", "batch", "done"],
        )

        self.assertEqual(self.final_percent(events), 99)
        self.assertEqual(
            events[-1][1].status,
            "EXPORT_FAILED",
        )


if __name__ == "__main__":
    unittest.main()
