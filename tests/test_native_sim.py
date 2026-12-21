import sys
import unittest
from pathlib import Path
from dataclasses import replace

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from core import fixtures
from ata import ATACapabilities
from nvme_caps import parse_controller
from native_sim import State, simulate_native


class NativeSimulationTests(unittest.TestCase):

    def setUp(self):
        self.nvme, self.hdd, self.ssd, self.usb = fixtures()

        self.ata = ATACapabilities(
            security_supported=True,
            security_known=True,
            sanitize_supported=True,
            block_erase=True,
        )

        self.nvcaps = parse_controller({
            "sanicap": 7,
            "oacs": 2,
            "fna": 4,
            "nn": 1,
        })

    def test_ata_success(self):
        result = simulate_native(self.ssd, self.ata)
        self.assertTrue(result.successful)

    def test_nvme_success(self):
        result = simulate_native(self.nvme, self.nvcaps)
        self.assertTrue(result.successful)

    def test_ata_method(self):
        result = simulate_native(self.ssd, self.ata)
        self.assertEqual(
            result.method, "ATA Sanitize Block Erase"
        )

    def test_nvme_method(self):
        result = simulate_native(self.nvme, self.nvcaps)
        self.assertEqual(
            result.method, "NVMe Sanitize Block Erase"
        )

    def test_initial_state(self):
        events = []
        simulate_native(
            self.ssd, self.ata, events.append
        )
        self.assertEqual(
            events[0].state, State.PREPARING
        )

    def test_final_state(self):
        events = []
        simulate_native(
            self.ssd, self.ata, events.append
        )
        self.assertEqual(
            events[-1].state, State.COMPLETED
        )
        self.assertEqual(events[-1].percent, 100)

    def test_verification_state(self):
        events = []
        simulate_native(
            self.ssd, self.ata, events.append
        )
        self.assertIn(
            State.VERIFYING, [e.state for e in events]
        )

    def test_monotonic_progress(self):
        events = []
        simulate_native(
            self.nvme, self.nvcaps, events.append
        )
        values = [e.percent for e in events]
        self.assertEqual(values, sorted(values))

    def test_indeterminate(self):
        events = []
        simulate_native(
            self.nvme,
            self.nvcaps,
            events.append,
            indeterminate=True,
        )
        running = [
            e for e in events
            if e.state == State.RUNNING
        ]
        self.assertTrue(running)
        self.assertTrue(
            all(e.percent is None for e in running)
        )

    def test_indeterminate_completion(self):
        events = []
        simulate_native(
            self.nvme,
            self.nvcaps,
            events.append,
            indeterminate=True,
        )
        self.assertEqual(events[-1].percent, 100)

    def test_prepare_failure(self):
        result = simulate_native(
            self.ssd,
            self.ata,
            fail_at=State.PREPARING,
        )
        self.assertEqual(result.state, State.FAILED)

    def test_running_failure(self):
        result = simulate_native(
            self.ssd,
            self.ata,
            fail_at=State.RUNNING,
        )
        self.assertEqual(result.state, State.FAILED)

    def test_verify_failure(self):
        result = simulate_native(
            self.nvme,
            self.nvcaps,
            fail_at=State.VERIFYING,
        )
        self.assertFalse(result.successful)

    def test_failure_no_completion(self):
        events = []
        simulate_native(
            self.nvme,
            self.nvcaps,
            events.append,
            fail_at=State.VERIFYING,
        )
        self.assertNotIn(
            State.COMPLETED, [e.state for e in events]
        )

    def test_cancel_before_start(self):
        result = simulate_native(
            self.ssd,
            self.ata,
            cancelled=lambda: True,
        )
        self.assertEqual(result.state, State.CANCELLED)

    def test_cancel_during_operation(self):
        events = []
        result = simulate_native(
            self.ssd,
            self.ata,
            events.append,
            cancelled=lambda: len(events) >= 5,
        )
        self.assertEqual(result.state, State.CANCELLED)

    def test_cancel_no_completion(self):
        events = []
        simulate_native(
            self.ssd,
            self.ata,
            events.append,
            cancelled=lambda: True,
        )
        self.assertNotIn(
            State.COMPLETED, [e.state for e in events]
        )

    def test_blocked_disk(self):
        disk = replace(self.ssd, blocked="Monte")
        result = simulate_native(disk, self.ata)
        self.assertFalse(result.successful)

    def test_locked_ata(self):
        caps = replace(self.ata, locked=True)
        result = simulate_native(self.ssd, caps)
        self.assertFalse(result.successful)

    def test_unknown_nvme(self):
        result = simulate_native(self.nvme, None)
        self.assertFalse(result.successful)

    def test_reject_hdd(self):
        with self.assertRaises(ValueError):
            simulate_native(self.hdd, None)

    def test_reject_usb(self):
        with self.assertRaises(ValueError):
            simulate_native(self.usb, None)

    def test_simulation_flag(self):
        result = simulate_native(self.ssd, self.ata)
        self.assertTrue(result.simulation)

    def test_no_physical_verification(self):
        result = simulate_native(self.nvme, self.nvcaps)
        self.assertFalse(result.physical_verified)


if __name__ == "__main__":
    unittest.main()
