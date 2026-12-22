import unittest

from hdd_engine import HDDResult
from hdd_measurements import (
    measurements,
    operation_result,
    physical_verified,
    completion_percent,
)


class HDDMeasurementTests(unittest.TestCase):

    def result(self, **changes):
        values = {
            "capacity": 8192,
            "written": 8192,
            "verified": 8192,
            "elapsed": 2.0,
            "state": "completed",
            "detail": "Verification integrale",
        }
        values.update(changes)
        return HDDResult(**values)

    def test_success(self):
        result = self.result()
        self.assertTrue(physical_verified(result))
        self.assertEqual(operation_result(result), "SUCCÈS")
        self.assertEqual(completion_percent(result), 100)

    def test_partial(self):
        result = self.result(
            written=4096,
            verified=0,
            state="cancelled",
        )
        self.assertFalse(physical_verified(result))
        self.assertEqual(operation_result(result), "ANNULATION")
        self.assertEqual(completion_percent(result), 50)

    def test_failure(self):
        result = self.result(
            written=8192,
            verified=4096,
            verification_errors=1,
            state="failed",
        )
        self.assertFalse(physical_verified(result))
        self.assertEqual(operation_result(result), "ÉCHEC")

    def test_false_success(self):
        with self.assertRaises(ValueError):
            measurements(self.result(verified=4096))

    def test_success_with_errors(self):
        with self.assertRaises(ValueError):
            measurements(self.result(write_errors=1))

    def test_excessive_volume(self):
        with self.assertRaises(ValueError):
            measurements(self.result(written=16384))

    def test_negative_counter(self):
        with self.assertRaises(ValueError):
            measurements(self.result(sync_errors=-1))

    def test_invalid_duration(self):
        with self.assertRaises(ValueError):
            measurements(self.result(elapsed=float("nan")))

    def test_unknown_state(self):
        with self.assertRaises(ValueError):
            measurements(self.result(state="unknown"))


if __name__ == "__main__":
    unittest.main()
