import sys
import unittest
from pathlib import Path
from threading import Thread

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from core import fixtures
from batch_control import BatchControl
from batch_progress import BatchProgress
from recipe_bridge import execute_recipe


class BatchControlTests(unittest.TestCase):

    def setUp(self):
        self.control = BatchControl()
        self.nvme, self.hdd, self.ssd, self.usb = fixtures()

    def test_initial_state(self):
        self.assertFalse(self.control.cancelled())

    def test_request_cancel(self):
        self.control.request_cancel()
        self.assertTrue(self.control.cancelled())

    def test_reset(self):
        self.control.request_cancel()
        self.control.reset()
        self.assertFalse(self.control.cancelled())

    def test_checkpoint_active(self):
        self.control.checkpoint()

    def test_checkpoint_cancelled(self):
        self.control.request_cancel()

        with self.assertRaises(InterruptedError):
            self.control.checkpoint()

    def test_status_active(self):
        self.assertEqual(self.control.status, "ACTIF")

    def test_status_cancelled(self):
        self.control.request_cancel()
        self.assertEqual(
            self.control.status,
            "ANNULATION DEMANDEE",
        )

    def test_repeated_cancel(self):
        self.control.request_cancel()
        self.control.request_cancel()
        self.assertTrue(self.control.cancelled())

    def test_thread_signal(self):
        thread = Thread(
            target=self.control.request_cancel
        )

        thread.start()
        thread.join()

        self.assertTrue(self.control.cancelled())

    def test_cancel_ata(self):
        self.control.request_cancel()

        with self.assertRaises(InterruptedError):
            execute_recipe(
                self.ssd,
                lambda *_: None,
                cancelled=self.control.cancelled,
                delay=0,
            )

    def test_cancel_nvme(self):
        self.control.request_cancel()

        with self.assertRaises(InterruptedError):
            execute_recipe(
                self.nvme,
                lambda *_: None,
                cancelled=self.control.cancelled,
                delay=0,
            )

    def test_cancel_hdd(self):
        self.control.request_cancel()

        with self.assertRaises(InterruptedError):
            execute_recipe(
                self.hdd,
                lambda *_: None,
                cancelled=self.control.cancelled,
                delay=0,
            )

    def test_cancel_during_simulation(self):
        values = []

        def progress(percent, phase):
            values.append(percent)

            if percent is None:
                self.control.request_cancel()

        with self.assertRaises(InterruptedError):
            execute_recipe(
                self.nvme,
                progress,
                cancelled=self.control.cancelled,
                delay=0,
                indeterminate=True,
            )

        self.assertNotIn(100, values)

    def test_preserve_completed_support(self):
        batch = BatchProgress([
            self.nvme, self.hdd, self.ssd
        ])

        batch.finish(self.nvme.path, "TERMINE")

        self.control.request_cancel()

        batch.finish(self.hdd.path, "ANNULE")
        batch.finish(self.ssd.path, "ANNULE")

        self.assertEqual(
            batch.supports[self.nvme.path].percent,
            100,
        )

        self.assertTrue(batch.finished)
        self.assertFalse(batch.successful)
        self.assertLess(batch.global_percent, 100)

    def test_new_batch_after_cancel(self):
        self.control.request_cancel()
        self.control.reset()

        detail = execute_recipe(
            self.ssd,
            lambda *_: None,
            cancelled=self.control.cancelled,
            delay=0,
        )

        self.assertIn("supervision validee", detail)


class FinalizationLockTests(unittest.TestCase):

    def setUp(self):
        self.control = BatchControl()

    def test_initially_not_finalizing(self):
        self.assertFalse(self.control.finalizing())

    def test_begin_finalization(self):
        self.control.begin_finalization()
        self.assertTrue(self.control.finalizing())

    def test_cancel_before_finalization(self):
        self.assertTrue(self.control.request_cancel())
        self.assertTrue(self.control.cancelled())

    def test_cancel_after_finalization_rejected(self):
        self.control.begin_finalization()
        self.assertFalse(self.control.request_cancel())
        self.assertFalse(self.control.cancelled())

    def test_existing_cancellation_preserved(self):
        self.control.request_cancel()
        self.control.begin_finalization()
        self.assertTrue(self.control.cancelled())

    def test_reset_unlocks_finalization(self):
        self.control.begin_finalization()
        self.control.reset()
        self.assertFalse(self.control.finalizing())
        self.assertTrue(self.control.request_cancel())

    def test_repeated_finalization(self):
        self.control.begin_finalization()
        self.control.begin_finalization()
        self.assertTrue(self.control.finalizing())

    def test_threaded_cancel_rejected(self):
        self.control.begin_finalization()
        results = []
        thread = Thread(
            target=lambda: results.append(
                self.control.request_cancel()
            )
        )
        thread.start()
        thread.join()
        self.assertEqual(results, [False])
        self.assertFalse(self.control.cancelled())


if __name__ == "__main__":
    unittest.main()
