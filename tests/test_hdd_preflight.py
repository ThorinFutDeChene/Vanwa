import unittest
from unittest.mock import patch, call
from core import fixtures
from hdd_preflight import parse_hpa, parse_dco, inspect_exclusive, hold_hdd_awake

class HDDPreflightTests(unittest.TestCase):
    def test_hpa_normal(self):
        self.assertEqual(parse_hpa("max sectors = 100/100, HPA is disabled"), (100,100))
    def test_hpa_hidden(self):
        self.assertEqual(parse_hpa("max sectors = 90/100, HPA is enabled"), (90,100))
    def test_hpa_invalid(self):
        for value in ("", "max sectors = 100/90", "max sectors = 0/100"):
            with self.assertRaises(ValueError):
                parse_hpa(value)
    def test_dco(self):
        self.assertEqual(parse_dco("Real max sectors: 100"), 100)
    def test_dco_unknown(self):
        for value in ("", "Real max sectors: 0"):
            with self.assertRaises(ValueError):
                parse_dco(value)
    @patch("hdd_preflight.live_environment", return_value=False)
    @patch("hdd_preflight.os.open")
    def test_non_live(self, opened, live):
        with self.assertRaises(PermissionError):
            with inspect_exclusive(fixtures()[1]):
                pass
        opened.assert_not_called()
    @patch("hdd_preflight.live_environment", return_value=True)
    @patch("hdd_preflight.os.open")
    def test_fixture(self, opened, live):
        with self.assertRaises(PermissionError):
            with inspect_exclusive(fixtures()[1]):
                pass
        opened.assert_not_called()


class PowerPolicyTests(unittest.TestCase):
    @patch('hdd_preflight.power_command', side_effect=['timer=0', 'APM_level = 64', 'set', 'APM_level = 254', 'restore', 'APM_level = 64'])
    def test_selected_disk_only_and_restore(self, command):
        with hold_hdd_awake(99):
            self.assertEqual(command.call_args_list, [call(99, '-S', '0'), call(99, '-B'), call(99, '-B', '254'), call(99, '-B')])
        self.assertEqual(command.call_args_list[-2:], [call(99, '-B', '64'), call(99, '-B')])

    @patch('hdd_preflight.power_command', side_effect=['timer=0', 'APM_level = 64', 'set', 'APM_level = off', 'restore', 'APM_level = 64'])
    def test_drive_disables_apm_at_high_value(self, command):
        with hold_hdd_awake(99): pass
        self.assertEqual(command.call_args_list[-2:], [call(99, '-B', '64'), call(99, '-B')])

    @patch('hdd_preflight.power_command', side_effect=['timer=0', 'APM_level = not supported'])
    def test_unsupported_apm_not_changed(self, command):
        with hold_hdd_awake(99): pass
        self.assertEqual(command.call_args_list, [call(99, '-S', '0'), call(99, '-B')])

    @patch('hdd_preflight.power_command', side_effect=OSError('standby timer refused'))
    def test_timer_failure_prevents_physical_work(self, command):
        with self.assertRaises(OSError):
            with hold_hdd_awake(99): self.fail('unexpected erase')

    @patch('hdd_preflight.power_command', side_effect=['timer=0', 'APM_level = 80', 'set', 'APM_level = 80', 'restore', 'APM_level = 80'])
    def test_unconfirmed_apm_refuses_and_restores(self, command):
        with self.assertRaises(OSError):
            with hold_hdd_awake(99): self.fail('unexpected erase')
        self.assertEqual(command.call_args_list[-2:], [call(99, '-B', '80'), call(99, '-B')])
