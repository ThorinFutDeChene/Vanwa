import sys
import unittest

from pathlib import Path
from unittest.mock import Mock

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from ata_physical import ATAPlan, ATAState
from ata_sanitize import (
    SanitizeState,
    SanitizeStatus,
    parse_status,
    supervise_sanitize,
)


IDLE = SanitizeStatus(SanitizeState.IDLE)

OLD_SUCCESS = SanitizeStatus(
    SanitizeState.IDLE, previous_success=True
)

RUNNING = SanitizeStatus(SanitizeState.RUNNING, 50)

DONE = SanitizeStatus(SanitizeState.COMPLETED)


class StatusTests(unittest.TestCase):

    def test_idle(self):
        self.assertEqual(
            parse_status("State: SD0 Sanitize Idle"),
            IDLE,
        )

    def test_idle_success(self):
        result = parse_status(
            "State: SD0 Sanitize Idle\n"
            "Last Sanitize Operation Completed Without Error"
        )
        self.assertEqual(result, OLD_SUCCESS)

    def test_running(self):
        result = parse_status(
            "State: SD2 Sanitize operation In Process\n"
            "Progress: 0x7fff (50%)"
        )
        self.assertEqual(result, RUNNING)

    def test_running_never_complete(self):
        result = parse_status(
            "State: SD2 Sanitize operation In Process\n"
            "Progress: 0xffff (100%)"
        )
        self.assertEqual(result.percent, 99)

    def test_progress_unknown(self):
        result = parse_status("State: SD2 Sanitize operation In Process")
        self.assertIsNone(result.percent)

    def test_inconsistent_progress(self):
        result = parse_status(
            "State: SD2 Sanitize operation In Process\n"
            "Progress: 0x0 (90%)"
        )
        self.assertIsNone(result.percent)

    def test_frozen(self):
        self.assertEqual(
            parse_status("State: SD1 Sanitize Frozen").state,
            SanitizeState.FROZEN,
        )

    def test_failed(self):
        self.assertEqual(
            parse_status("State: SD3 Sanitize Operation Failed").state,
            SanitizeState.FAILED,
        )

    def test_completed(self):
        self.assertEqual(
            parse_status("State: SD4 Sanitize Operation succeeded"),
            DONE,
        )

    def test_invalid_output(self):
        self.assertEqual(
            parse_status("Unknown output").state,
            SanitizeState.UNKNOWN,
        )

    def test_duplicate_states(self):
        self.assertEqual(
            parse_status("State: SD0\nState: SD4").state,
            SanitizeState.UNKNOWN,
        )

    def test_failed_command(self):
        self.assertEqual(
            parse_status("State: SD4", 1).state,
            SanitizeState.UNKNOWN,
        )

    def test_native_error_state(self):
        self.assertEqual(
            parse_status(
                "Drive in SD3 Sanitize Operation Failed state", 1
            ).state,
            SanitizeState.FAILED,
        )


class SupervisionTests(unittest.TestCase):

    def setUp(self):
        self.plan = ATAPlan(
            "/dev/sdb",
            "8:16",
            "TEST-SSD",
            512000,
            "ATA Sanitize Block Erase",
        )
        self.start = Mock(return_value=0)
        self.guard = Mock()
        self.progress = Mock()
        self.now = 0

    def pause(self, seconds):
        self.now += seconds

    def run_operation(self, statuses, **options):
        arguments = {
            "read_status": Mock(side_effect=statuses),
            "start_operation": self.start,
            "check_target": self.guard,
            "progress": self.progress,
            "clock": lambda: self.now,
            "pause": self.pause,
            "timeout": 20,
            "poll_interval": 5,
        }

        return supervise_sanitize(
            self.plan, **{**arguments, **options}
        )

    def test_confirmed_completion(self):
        result = self.run_operation(
            [IDLE, RUNNING, DONE]
        )

        self.assertTrue(result.successful)
        self.assertIsNone(result.bytes_erased)
        self.start.assert_called_once_with(self.plan)

    def test_fast_completion(self):
        result = self.run_operation([IDLE, OLD_SUCCESS])
        self.assertTrue(result.successful)

    def test_stale_success_refused(self):
        result = self.run_operation(
            [OLD_SUCCESS, OLD_SUCCESS]
        )
        self.assertEqual(result.state, ATAState.UNKNOWN)

    def test_new_operation_after_old_success(self):
        result = self.run_operation(
            [OLD_SUCCESS, RUNNING, OLD_SUCCESS]
        )
        self.assertTrue(result.successful)

    def test_initial_running_refused(self):
        result = self.run_operation([RUNNING])
        self.assertEqual(result.state, ATAState.FAILED)
        self.start.assert_not_called()

    def test_initial_frozen_refused(self):
        result = self.run_operation([
            SanitizeStatus(SanitizeState.FROZEN)
        ])
        self.assertEqual(result.state, ATAState.FAILED)
        self.start.assert_not_called()

    def test_native_failure(self):
        self.start.return_value = 1
        result = self.run_operation([IDLE])
        self.assertEqual(result.state, ATAState.UNKNOWN)
        self.start.assert_called_once()

    def test_firmware_failure(self):
        result = self.run_operation([
            IDLE,
            RUNNING,
            SanitizeStatus(SanitizeState.FAILED),
        ])
        self.assertEqual(result.state, ATAState.FAILED)

    def test_unknown_status(self):
        result = self.run_operation([
            IDLE,
            SanitizeStatus(SanitizeState.UNKNOWN),
        ])
        self.assertEqual(result.state, ATAState.UNKNOWN)

    def test_timeout(self):
        result = self.run_operation(
            [IDLE] + [RUNNING] * 4
        )
        self.assertEqual(result.state, ATAState.UNKNOWN)

    def test_cancel_before_start(self):
        result = self.run_operation(
            [IDLE], cancelled=lambda: True
        )
        self.assertEqual(result.state, ATAState.CANCELLED)
        self.start.assert_not_called()

    def test_cancel_during_operation(self):
        result = self.run_operation(
            [IDLE, RUNNING],
            cancelled=Mock(side_effect=[False, True]),
        )
        self.assertEqual(result.state, ATAState.UNKNOWN)

    def test_launch_timeout(self):
        self.start.side_effect = TimeoutError("Timeout")
        result = self.run_operation([IDLE])
        self.assertEqual(result.state, ATAState.UNKNOWN)
        self.start.assert_called_once()

    def test_identity_change(self):
        self.guard.side_effect = [
            None, None, PermissionError("Changed")
        ]
        result = self.run_operation([IDLE])
        self.assertEqual(result.state, ATAState.UNKNOWN)

    def test_no_completion_evidence(self):
        result = self.run_operation(
            [IDLE, RUNNING, IDLE]
        )
        self.assertFalse(result.successful)
        self.assertEqual(result.state, ATAState.UNKNOWN)


if __name__ == "__main__":
    unittest.main()
