"""Finalization tests without physical disk operations."""

import sys
import unittest

from pathlib import Path
from dataclasses import FrozenInstanceError

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from core import fixtures
from operation_report import OperationReport
from intervention_result import (
    InterventionResult,
    pending_percent,
)


class InterventionResultTests(unittest.TestCase):

    def setUp(self):
        self.disks = fixtures()[:3]
        self.recap = Path("recap.json")

    def outcome(self, result="SIMULATION", exported=True):
        return OperationReport(
            technical_result=result,
            technical_detail="Simulation de recette",
            method="Recette",
            path=Path("rapport.json") if exported else None,
            export_error="" if exported else "Export impossible",
        )

    def records(self, count=3):
        return [
            (disk, self.outcome())
            for disk in self.disks[:count]
        ]

    def test_single_success(self):
        result = InterventionResult(self.records(1))
        self.assertTrue(result.successful)
        self.assertEqual(result.status, "SUCCESS")

    def test_multiple_success(self):
        result = InterventionResult(
            self.records(), self.recap
        )
        self.assertTrue(result.successful)
        self.assertEqual(result.status, "SUCCESS")

    def test_missing_recap(self):
        result = InterventionResult(self.records())
        self.assertFalse(result.successful)
        self.assertTrue(result.recap_failed)
        self.assertEqual(result.status, "EXPORT_FAILED")

    def test_recap_error(self):
        result = InterventionResult(
            self.records(), recap_error="USB indisponible"
        )
        self.assertTrue(result.recap_failed)
        self.assertEqual(result.exported, 3)
        self.assertFalse(result.successful)

    def test_technical_failure(self):
        records = [
            (self.disks[0], self.outcome("ÉCHEC"))
        ]
        result = InterventionResult(records)
        self.assertEqual(result.status, "FAILED")
        self.assertEqual(result.technical_failure, 1)

    def test_cancellation(self):
        records = [
            (self.disks[0], self.outcome("ANNULATION"))
        ]
        result = InterventionResult(records)
        self.assertEqual(result.status, "CANCELLED")
        self.assertEqual(result.cancelled, 1)

    def test_partial_cancellation(self):
        records = self.records(2)
        records[1] = (
            self.disks[1], self.outcome("ANNULATION")
        )
        result = InterventionResult(records, self.recap)
        self.assertEqual(result.status, "CANCELLED")
        self.assertEqual(result.successful_supports, 1)

    def test_individual_export_failure(self):
        records = [
            (self.disks[0], self.outcome(exported=False))
        ]
        result = InterventionResult(records)
        self.assertEqual(result.status, "EXPORT_FAILED")
        self.assertEqual(result.technical_success, 1)
        self.assertEqual(result.export_failed, 1)

    def test_mixed_results(self):
        records = [
            (self.disks[0], self.outcome()),
            (self.disks[1], self.outcome("ÉCHEC", False)),
            (self.disks[2], self.outcome("ANNULATION")),
        ]
        result = InterventionResult(
            records, recap_error="Export récapitulatif impossible"
        )
        self.assertEqual(result.status, "FAILED")
        self.assertEqual(result.technical_success, 1)
        self.assertEqual(result.technical_failure, 1)
        self.assertEqual(result.cancelled, 1)
        self.assertEqual(result.export_failed, 1)
        self.assertTrue(result.recap_failed)

    def test_export_priority_over_cancellation(self):
        records = [
            (self.disks[0], self.outcome("ANNULATION", False))
        ]
        result = InterventionResult(records)
        self.assertEqual(result.status, "EXPORT_FAILED")
        self.assertEqual(result.cancelled, 1)

    def test_total(self):
        result = InterventionResult(
            self.records(), self.recap
        )
        self.assertEqual(result.total, 3)

    def test_recap_not_required(self):
        result = InterventionResult(self.records(1))
        self.assertFalse(result.recap_required)
        self.assertFalse(result.recap_failed)

    def test_recap_exported(self):
        result = InterventionResult(
            self.records(), self.recap
        )
        self.assertTrue(result.recap_exported)

    def test_empty_records_rejected(self):
        with self.assertRaises(ValueError):
            InterventionResult([])

    def test_duplicate_support_rejected(self):
        records = self.records(1) * 2
        with self.assertRaises(ValueError):
            InterventionResult(records, self.recap)

    def test_invalid_result_rejected(self):
        records = [
            (self.disks[0], self.outcome("INCONNU"))
        ]
        with self.assertRaises(ValueError):
            InterventionResult(records)

    def test_contradictory_recap_rejected(self):
        with self.assertRaises(ValueError):
            InterventionResult(
                self.records(), self.recap, "Erreur"
            )

    def test_unexpected_recap_rejected(self):
        with self.assertRaises(ValueError):
            InterventionResult(self.records(1), self.recap)

    def test_immutable_result(self):
        result = InterventionResult(self.records(1))
        with self.assertRaises(FrozenInstanceError):
            result.recap_error = "Modification"

    def test_independent_records(self):
        records = self.records(1)
        result = InterventionResult(records)
        records.clear()
        self.assertEqual(result.total, 1)

    def test_final_hundred_percent(self):
        result = InterventionResult(
            self.records(), self.recap
        )
        self.assertEqual(result.final_percent, 100)

    def test_failed_recap_never_hundred_percent(self):
        result = InterventionResult(self.records())
        self.assertEqual(result.final_percent, 99)

    def test_weighted_final_progress(self):
        records = self.records()
        records[1] = (
            self.disks[1], self.outcome("ÉCHEC")
        )
        result = InterventionResult(records, self.recap)
        self.assertAlmostEqual(
            result.final_percent,
            100 * (
                self.disks[0].size + self.disks[2].size
            ) / sum(d.size for d in self.disks),
        )

    def test_pending_progress(self):
        for value, expected in (
            (None, None), (0, 0), (50, 50),
            (99, 99), (99.9, 99), (100, 99),
        ):
            with self.subTest(value=value):
                self.assertEqual(
                    pending_percent(value), expected
                )

    def test_invalid_pending_progress(self):
        for value in (
            -1, 101, float("nan"),
            float("inf"), True, "100",
        ):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    pending_percent(value)


if __name__ == "__main__":
    unittest.main()
