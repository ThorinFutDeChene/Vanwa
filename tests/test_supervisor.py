import sys
import unittest
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from core import fixtures
from ata import ATACapabilities
from nvme_caps import parse_controller
from native_sim import State, Event, Result
from supervisor import (
    Supervisor,
    SupervisionError,
    run_supervised,
)


class FakeClock:

    def __init__(self):
        self.value = 0

    def __call__(self):
        return self.value


class SupervisorTests(unittest.TestCase):

    def setUp(self):
        self.nvme, self.hdd, self.ssd, self.usb = fixtures()

        self.ata = ATACapabilities(
            security_supported=True,
            security_known=True,
        )

        self.nvcaps = parse_controller({
            "sanicap": 7,
            "oacs": 2,
            "fna": 4,
            "nn": 1,
        })

    def run_ata(self, **options):
        return run_supervised(
            self.ssd, self.ata, **options
        )

    def running(self):
        s = Supervisor()
        s.accept(Event(State.PREPARING, 0, ""))
        s.accept(Event(State.RUNNING, 10, ""))
        return s

    def test_ata_success(self):
        self.assertTrue(self.run_ata().successful)

    def test_nvme_success(self):
        report = run_supervised(
            self.nvme, self.nvcaps
        )
        self.assertTrue(report.successful)

    def test_journal(self):
        self.assertGreater(
            len(self.run_ata().journal), 3
        )

    def test_journal_initial(self):
        self.assertEqual(
            self.run_ata().journal[0].event.state,
            State.PREPARING,
        )

    def test_journal_final(self):
        self.assertEqual(
            self.run_ata().journal[-1].event.state,
            State.COMPLETED,
        )

    def test_duration(self):
        self.assertGreaterEqual(
            self.run_ata().duration, 0
        )

    def test_indeterminate(self):
        self.assertTrue(
            self.run_ata(indeterminate=True).successful
        )

    def test_engine_failure(self):
        report = self.run_ata(
            fail_at=State.RUNNING
        )
        self.assertEqual(
            report.error_code, "ENGINE_FAILED"
        )
        self.assertFalse(report.successful)

    def test_cancelled(self):
        report = self.run_ata(
            cancelled=lambda: True
        )
        self.assertEqual(
            report.error_code, "CANCELLED"
        )
        self.assertFalse(report.successful)

    def test_invalid_timeout(self):
        with self.assertRaises(ValueError):
            Supervisor(timeout=0)

    def test_timeout(self):
        clock = FakeClock()

        def observer(event):
            clock.value += 10

        report = self.run_ata(
            timeout=15,
            clock=clock,
            observer=observer,
        )

        self.assertEqual(report.error_code, "TIMEOUT")
        self.assertFalse(report.successful)

    def test_invalid_initial_state(self):
        s = Supervisor()

        with self.assertRaises(SupervisionError):
            s.accept(Event(State.COMPLETED, 100, ""))

    def test_skip_verification(self):
        s = self.running()

        with self.assertRaises(SupervisionError):
            s.accept(Event(State.COMPLETED, 100, ""))

    def test_regression(self):
        s = self.running()

        with self.assertRaises(SupervisionError):
            s.accept(Event(State.RUNNING, 5, ""))

    def test_negative_progress(self):
        s = self.running()

        with self.assertRaises(SupervisionError):
            s.accept(Event(State.RUNNING, -1, ""))

    def test_overflow_progress(self):
        s = self.running()

        with self.assertRaises(SupervisionError):
            s.accept(Event(State.RUNNING, 101, ""))

    def test_nan_progress(self):
        s = self.running()

        with self.assertRaises(SupervisionError):
            s.accept(Event(State.RUNNING, float("nan"), ""))

    def test_premature_completion(self):
        s = self.running()

        with self.assertRaises(SupervisionError):
            s.accept(Event(State.RUNNING, 100, ""))

    def test_incomplete_completion(self):
        s = self.running()
        s.accept(Event(State.VERIFYING, 95, ""))

        with self.assertRaises(SupervisionError):
            s.accept(Event(State.COMPLETED, 99, ""))

    def test_after_terminal(self):
        s = self.running()
        s.accept(Event(State.FAILED, None, ""))

        with self.assertRaises(SupervisionError):
            s.accept(Event(State.RUNNING, 20, ""))

    def test_false_success(self):

        def engine(*args, **kwargs):
            return Result(State.COMPLETED, "ATA", "")

        report = self.run_ata(engine=engine)

        self.assertEqual(
            report.error_code, "INVALID_STATE"
        )
        self.assertFalse(report.successful)

    def test_engine_exception(self):

        def engine(*args, **kwargs):
            raise OSError("Erreur fictive")

        report = self.run_ata(engine=engine)

        self.assertEqual(
            report.error_code, "ENGINE_EXCEPTION"
        )

    def test_observer_exception(self):

        def observer(event):
            raise RuntimeError("Interface indisponible")

        report = self.run_ata(observer=observer)

        self.assertFalse(report.successful)
        self.assertEqual(
            report.error_code, "ENGINE_EXCEPTION"
        )

    def test_physical_claim_rejected(self):

        def engine(*args, **kwargs):
            emit = kwargs["progress"]
            emit(Event(State.PREPARING, 0, ""))
            emit(Event(State.RUNNING, 50, ""))
            emit(Event(State.VERIFYING, 95, ""))
            emit(Event(State.COMPLETED, 100, ""))

            return Result(
                State.COMPLETED,
                "ATA",
                "",
                physical_verified=True,
            )

        report = self.run_ata(engine=engine)

        self.assertEqual(
            report.error_code, "INVALID_STATE"
        )
        self.assertFalse(report.successful)

    def test_unknown_capabilities(self):
        report = run_supervised(self.nvme, None)
        self.assertFalse(report.successful)

    def test_observer(self):
        events = []
        report = self.run_ata(observer=events.append)
        self.assertTrue(report.successful)
        self.assertEqual(
            len(events), len(report.journal)
        )


if __name__ == "__main__":
    unittest.main()
