"""Deterministic tests without real waiting."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from progress_clock import ProgressClock, format_duration


class FakeClock:

    def __init__(self):
        self.value = 100

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class ProgressClockTests(unittest.TestCase):

    def setUp(self):
        self.time = FakeClock()
        self.clock = ProgressClock(self.time)

    def prepare_estimate(self):
        self.clock.start()
        self.clock.update(0)
        self.time.advance(10)
        self.clock.update(20)

    def test_initial_elapsed(self):
        self.assertEqual(self.clock.elapsed, 0)

    def test_initial_remaining(self):
        self.assertIsNone(self.clock.remaining)

    def test_elapsed_without_progress(self):
        self.clock.start()
        self.time.advance(42)
        self.assertEqual(self.clock.elapsed, 42)

    def test_format_zero(self):
        self.assertEqual(format_duration(0), "00:00:00")

    def test_format_minutes(self):
        self.assertEqual(format_duration(125), "00:02:05")

    def test_format_hours(self):
        self.assertEqual(format_duration(3661), "01:01:01")

    def test_format_long_duration(self):
        self.assertEqual(format_duration(90000), "25:00:00")

    def test_format_negative(self):
        self.assertEqual(format_duration(-5), "00:00:00")

    def test_remaining_estimate(self):
        self.prepare_estimate()
        self.assertEqual(self.clock.remaining, 40)

    def test_insufficient_time(self):
        self.clock.start()
        self.clock.update(0)
        self.time.advance(1)
        self.clock.update(20)
        self.assertIsNone(self.clock.remaining)

    def test_insufficient_progress(self):
        self.clock.start()
        self.clock.update(0)
        self.time.advance(10)
        self.clock.update(2)
        self.assertIsNone(self.clock.remaining)

    def test_indeterminate(self):
        self.prepare_estimate()
        self.clock.update(None)
        self.assertIsNone(self.clock.remaining)

    def test_indeterminate_recovery(self):
        self.prepare_estimate()
        self.clock.update(None)
        self.time.advance(10)
        self.clock.update(40)
        self.assertIsNone(self.clock.remaining)
        self.time.advance(10)
        self.clock.update(60)
        self.assertEqual(self.clock.remaining, 20)

    def test_regression_resets_estimate(self):
        self.prepare_estimate()
        self.clock.update(10)
        self.assertIsNone(self.clock.remaining)

    def test_stalled_progress(self):
        self.prepare_estimate()
        self.time.advance(16)
        self.clock.update(20)
        self.assertIsNone(self.clock.remaining)

    def test_completed_progress(self):
        self.prepare_estimate()
        self.clock.update(100)
        self.assertIsNone(self.clock.remaining)

    def test_stop_freezes_elapsed(self):
        self.clock.start()
        self.time.advance(30)
        self.clock.stop()
        self.time.advance(100)
        self.assertEqual(self.clock.elapsed, 30)

    def test_stop_is_idempotent(self):
        self.clock.start()
        self.time.advance(20)
        self.clock.stop()
        self.time.advance(10)
        self.clock.stop()
        self.assertEqual(self.clock.elapsed, 20)

    def test_stop_removes_estimate(self):
        self.prepare_estimate()
        self.clock.stop()
        self.assertIsNone(self.clock.remaining)

    def test_restart(self):
        self.prepare_estimate()
        self.clock.stop()
        self.clock.start()
        self.assertEqual(self.clock.elapsed, 0)
        self.assertIsNone(self.clock.remaining)

    def test_invalid_progress(self):
        self.clock.start()

        for value in (-1, 101, float("nan"), True, "50"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.clock.update(value)

    def test_display_estimate(self):
        self.prepare_estimate()
        self.assertIn(
            "00:00:40",
            self.clock.display(estimate_allowed=True),
        )

    def test_display_without_estimate(self):
        self.prepare_estimate()
        self.assertIn(
            "Non disponible",
            self.clock.display(),
        )

    def test_display_completed(self):
        self.clock.start()
        self.time.advance(42)
        self.clock.stop()

        self.assertEqual(
            self.clock.display(),
            "Durée totale : 00:00:42",
        )


if __name__ == "__main__":
    unittest.main()
