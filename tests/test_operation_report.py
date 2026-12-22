"""Non-destructive operation reporting tests."""

import sys
import tempfile
import unittest

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from core import fixtures
from operation_report import record_operation
from recipe_bridge import recipe_decision
from report_storage import load_report, list_reports


class OperationReportTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name) / "certificat"

        self.start = datetime(
            2026, 12, 22, 10, 0,
            tzinfo=timezone.utc,
        )

        self.end = self.start + timedelta(seconds=30)

        self.pc = {
            "Marque": "Lenovo",
            "Modèle": "ThinkPad",
            "N° de série": "DEMO-PC",
        }

    def record(
        self,
        disk=None,
        result="SIMULATION",
        primary=False,
        detail="Verification simulee",
    ):
        if disk is None:
            disk = fixtures()[0]

        return record_operation(
            self.root,
            disk,
            primary,
            self.pc,
            self.start,
            self.end,
            result,
            detail,
            "Client test",
            "Technicien test",
        )

    def test_successful_operation(self):
        outcome = self.record()

        self.assertTrue(outcome.successful)
        self.assertTrue(outcome.exported)
        self.assertTrue(outcome.path.is_file())
        self.assertEqual(outcome.batch_state, "TERMINE")

    def test_technical_result(self):
        outcome = self.record()
        report = load_report(outcome.path)

        self.assertEqual(
            report["operation"]["result"],
            "SIMULATION",
        )

    def test_simulation_protection(self):
        report = load_report(self.record().path)

        self.assertIs(report["simulation"], True)
        self.assertIs(report["physical_verified"], False)

    def test_nvme_method(self):
        disk = fixtures()[0]
        outcome = self.record(disk=disk)

        self.assertEqual(
            load_report(outcome.path)["operation"]["method"],
            recipe_decision(disk).method,
        )

    def test_hdd_method(self):
        disk = fixtures()[1]
        outcome = self.record(disk=disk)

        self.assertEqual(
            load_report(outcome.path)["operation"]["method"],
            recipe_decision(disk).method,
        )

    def test_ssd_method(self):
        disk = fixtures()[2]
        outcome = self.record(disk=disk)

        self.assertEqual(
            load_report(outcome.path)["operation"]["method"],
            recipe_decision(disk).method,
        )

    def test_failed_operation(self):
        outcome = self.record(result="ÉCHEC")

        self.assertFalse(outcome.successful)
        self.assertTrue(outcome.exported)
        self.assertEqual(outcome.batch_state, "ECHEC")

        self.assertEqual(
            load_report(outcome.path)["operation"]["result"],
            "ÉCHEC",
        )

    def test_cancelled_operation(self):
        outcome = self.record(result="ANNULATION")

        self.assertFalse(outcome.successful)
        self.assertTrue(outcome.exported)
        self.assertEqual(outcome.batch_state, "ANNULE")

        self.assertEqual(
            load_report(outcome.path)["operation"]["result"],
            "ANNULATION",
        )

    def test_export_failure_after_success(self):
        with patch(
            "operation_report.save_report",
            side_effect=OSError("USB indisponible"),
        ):
            outcome = self.record()

        self.assertEqual(
            outcome.technical_result,
            "SIMULATION",
        )

        self.assertFalse(outcome.successful)
        self.assertFalse(outcome.exported)
        self.assertIsNone(outcome.path)
        self.assertEqual(outcome.batch_state, "ECHEC")

        self.assertIn(
            "USB indisponible",
            outcome.export_error,
        )

    def test_export_failure_after_technical_failure(self):
        with patch(
            "operation_report.save_report",
            side_effect=OSError("Disque plein"),
        ):
            outcome = self.record(
                result="ÉCHEC",
                detail="Verification impossible",
            )

        self.assertEqual(
            outcome.technical_result,
            "ÉCHEC",
        )

        self.assertEqual(
            outcome.technical_detail,
            "Verification impossible",
        )

        self.assertIn(
            "Disque plein",
            outcome.export_error,
        )

    def test_export_failure_after_cancellation(self):
        with patch(
            "operation_report.save_report",
            side_effect=OSError("USB retiree"),
        ):
            outcome = self.record(
                result="ANNULATION",
            )

        self.assertEqual(
            outcome.technical_result,
            "ANNULATION",
        )

        self.assertFalse(outcome.exported)

        self.assertEqual(
            outcome.batch_state,
            "ECHEC",
        )

    def test_primary_computer_identity(self):
        outcome = self.record(primary=True)
        report = load_report(outcome.path)

        self.assertEqual(report["computer"], self.pc)
        self.assertTrue(report["support"]["system_disk"])

    def test_secondary_computer_identity(self):
        outcome = self.record(primary=False)
        report = load_report(outcome.path)

        self.assertIsNone(report["computer"])
        self.assertFalse(report["support"]["system_disk"])

    def test_intervention_identity(self):
        report = load_report(self.record().path)

        self.assertEqual(
            report["intervention"],
            {
                "client": "Client test",
                "technician": "Technicien test",
            },
        )

    def test_empty_detail(self):
        outcome = self.record(detail="")

        self.assertTrue(outcome.exported)
        self.assertTrue(outcome.technical_detail)

    def test_invalid_result(self):
        with self.assertRaises(ValueError):
            self.record(result="EFFACEMENT REUSSI")

        self.assertEqual(list_reports(self.root), [])

    def test_invalid_primary(self):
        with self.assertRaises(ValueError):
            self.record(primary=1)

    def test_protected_support(self):
        with self.assertRaises(ValueError):
            self.record(disk=fixtures()[3])

        self.assertEqual(list_reports(self.root), [])

    def test_multiple_supports(self):
        outcomes = [
            self.record(disk=disk)
            for disk in fixtures()[:3]
        ]

        self.assertTrue(
            all(outcome.exported for outcome in outcomes)
        )

        self.assertEqual(
            len(list_reports(self.root)),
            3,
        )

    def test_display_export_error(self):
        with patch(
            "operation_report.save_report",
            side_effect=OSError("Export impossible"),
        ):
            outcome = self.record()

        self.assertEqual(
            outcome.display_result,
            "SIMULATION — ÉCHEC EXPORT",
        )

    def test_no_physical_policy(self):
        from types import SimpleNamespace

        decision = SimpleNamespace(
            allowed=True,
            simulation_only=False,
            method="Physical operation",
        )

        with patch(
            "operation_report.recipe_decision",
            return_value=decision,
        ):
            with self.assertRaises(PermissionError):
                self.record()

        self.assertEqual(list_reports(self.root), [])

    def test_schema_failure_preserves_result(self):
        with patch(
            "operation_report.create_report",
            side_effect=ValueError("Schema invalide"),
        ):
            outcome = self.record()

        self.assertEqual(
            outcome.technical_result,
            "SIMULATION",
        )

        self.assertFalse(outcome.exported)
        self.assertIn("Schema invalide", outcome.export_error)


if __name__ == "__main__":
    unittest.main()
