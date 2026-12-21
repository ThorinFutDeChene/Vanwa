import sys
import unittest
from pathlib import Path
from dataclasses import replace

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from core import fixtures
from batch_progress import BatchProgress


class BatchProgressTests(unittest.TestCase):

    def setUp(self):
        self.nvme, self.hdd, self.ssd, self.usb = fixtures()

        self.batch = BatchProgress(
            [self.nvme, self.hdd, self.ssd]
        )

    def test_initial_progress(self):
        self.assertEqual(self.batch.global_percent, 0)

    def test_initial_state(self):
        self.assertFalse(self.batch.finished)
        self.assertFalse(self.batch.successful)

    def test_weighted_progress(self):
        self.batch.update(self.hdd.path, 50)
        self.assertAlmostEqual(
            self.batch.global_percent,
            100 / 3.5,
        )

    def test_indeterminate(self):
        self.batch.update(self.nvme.path, None)
        self.assertIsNone(self.batch.global_percent)

    def test_indeterminate_resolution(self):
        self.batch.update(self.nvme.path, None)
        self.batch.finish(self.nvme.path, "TERMINE")
        self.assertAlmostEqual(
            self.batch.global_percent,
            100 / 3.5,
        )

    def test_no_premature_completion(self):
        self.batch.update(self.hdd.path, 100)
        self.assertEqual(
            self.batch.supports[self.hdd.path].percent,
            99,
        )

    def test_complete_success(self):
        for disk in (self.nvme, self.hdd, self.ssd):
            self.batch.finish(disk.path, "TERMINE")

        self.assertEqual(self.batch.global_percent, 100)
        self.assertTrue(self.batch.finished)
        self.assertTrue(self.batch.successful)

    def test_failed_support(self):
        self.batch.update(self.hdd.path, 90)
        self.batch.finish(self.hdd.path, "ECHEC")
        self.assertEqual(self.batch.global_percent, 0)

    def test_mixed_results(self):
        self.batch.finish(self.nvme.path, "TERMINE")
        self.batch.finish(self.hdd.path, "ECHEC")
        self.batch.finish(self.ssd.path, "TERMINE")

        self.assertTrue(self.batch.finished)
        self.assertFalse(self.batch.successful)
        self.assertAlmostEqual(
            self.batch.global_percent,
            150 / 3.5,
        )

    def test_cancelled_support(self):
        self.batch.finish(self.nvme.path, "ANNULE")
        self.assertEqual(self.batch.global_percent, 0)

    def test_snapshot(self):
        snapshot = self.batch.snapshot()
        self.assertEqual(len(snapshot), 3)
        self.assertEqual(snapshot[0][2], "EN ATTENTE")

    def test_snapshot_independent(self):
        snapshot = self.batch.snapshot()
        self.batch.update(self.nvme.path, 50)
        self.assertEqual(snapshot[0][1], 0)

    def test_negative_progress(self):
        with self.assertRaises(ValueError):
            self.batch.update(self.nvme.path, -1)

    def test_overflow_progress(self):
        with self.assertRaises(ValueError):
            self.batch.update(self.nvme.path, 101)

    def test_nan_progress(self):
        with self.assertRaises(ValueError):
            self.batch.update(
                self.nvme.path, float("nan")
            )

    def test_regression(self):
        self.batch.update(self.nvme.path, 50)

        with self.assertRaises(ValueError):
            self.batch.update(self.nvme.path, 20)

    def test_terminal_update_rejected(self):
        self.batch.finish(self.nvme.path, "TERMINE")

        with self.assertRaises(RuntimeError):
            self.batch.update(self.nvme.path, 20)

    def test_duplicate_disk(self):
        with self.assertRaises(ValueError):
            BatchProgress([self.hdd, self.hdd])

    def test_empty_batch(self):
        with self.assertRaises(ValueError):
            BatchProgress([])

    def test_invalid_capacity(self):
        with self.assertRaises(ValueError):
            BatchProgress([
                replace(self.hdd, size=0)
            ])

    def test_invalid_terminal_state(self):
        with self.assertRaises(ValueError):
            self.batch.finish(
                self.hdd.path, "INCONNU"
            )

    def test_duplicate_finish(self):
        self.batch.finish(self.hdd.path, "TERMINE")

        with self.assertRaises(RuntimeError):
            self.batch.finish(self.hdd.path, "TERMINE")


if __name__ == "__main__":
    unittest.main()
