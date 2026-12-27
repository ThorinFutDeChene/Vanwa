import sys
import unittest
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from live_comfort import battery_display, disable_screen_sleep


class BatteryTests(unittest.TestCase):
    def test_charging(self):
        b = battery_display({'BAT0': {'type': 'Battery', 'capacity': '62', 'status': 'Charging'}})
        self.assertEqual(b.percent, 62)
        self.assertIn('en charge', b.text)
        self.assertFalse(b.low)

    def test_low(self):
        b = battery_display({'BAT0': {'type': 'Battery', 'capacity': '12', 'status': 'Discharging'}})
        self.assertTrue(b.low)

    def test_mains(self):
        b = battery_display({'AC': {'type': 'Mains', 'online': '1'}})
        self.assertIsNone(b.percent)
        self.assertIn('Secteur', b.text)

    def test_multi(self):
        b = battery_display({'BAT0': {'type': 'Battery', 'capacity': '70'}, 'BAT1': {'type': 'Battery', 'capacity': '25'}})
        self.assertEqual(b.percent, 25)
        self.assertIn('min.', b.text)

    def test_invalid_missing(self):
        for value in ('101', '-1', 'invalid', None):
            with self.subTest(value=value):
                self.assertIsNone(battery_display({'BAT0': {'type': 'Battery', 'capacity': value}}).percent)

    def test_missing_multi(self):
        self.assertIsNone(battery_display({'BAT0': {'type': 'Battery', 'capacity': '70'}, 'BAT1': {'type': 'Battery'}}).percent)

    def test_absent_and_peripheral_ignored(self):
        b = battery_display({'BAT0': {'type': 'Battery', 'present': '0', 'capacity': '0'}, 'mouse': {'type': 'Battery', 'scope': 'Device', 'capacity': '2'}, '_collection_warnings': []})
        self.assertIsNone(b.percent)
        self.assertFalse(b.low)


class ScreenTests(unittest.TestCase):
    def test_nonlive_never_runs(self):
        run, locate = Mock(), Mock()
        self.assertEqual(disable_screen_sleep(False, runner=run, locate=locate), [])
        run.assert_not_called()
        locate.assert_not_called()

    def test_xset_missing(self):
        self.assertTrue(disable_screen_sleep(True, runner=Mock(), locate=lambda x: None))

    def test_disabled(self):
        def run(args, **kw):
            return CompletedProcess(args, 0, 'timeout: 0\nDPMS is Disabled\n' if args[-1] == 'q' else '', '')
        mock = Mock(side_effect=run)
        self.assertEqual(disable_screen_sleep(True, runner=mock, locate=lambda x: '/usr/bin/xset'), [])
        self.assertIn(['/usr/bin/xset', '-dpms'], [x.args[0] for x in mock.call_args_list])

    def test_no_extension(self):
        mock = Mock(side_effect=lambda args, **kw: CompletedProcess(args, 0, 'timeout: 0\nServer does not have the DPMS Extension' if args[-1] == 'q' else '', ''))
        self.assertEqual(disable_screen_sleep(True, runner=mock, locate=lambda x: '/usr/bin/xset'), [])
        self.assertNotIn(['/usr/bin/xset', '-dpms'], [x.args[0] for x in mock.call_args_list])

    def test_verification_failure(self):
        mock = Mock(side_effect=lambda args, **kw: CompletedProcess(args, 0, 'timeout: 600\nDPMS is Enabled' if args[-1] == 'q' else '', ''))
        self.assertEqual(len(disable_screen_sleep(True, runner=mock, locate=lambda x: '/usr/bin/xset')), 2)

    def test_timeout_and_failure(self):
        mock = Mock(side_effect=TimeoutExpired('xset', 3))
        self.assertTrue(disable_screen_sleep(True, runner=mock, locate=lambda x: '/usr/bin/xset'))
        mock = Mock(side_effect=lambda args, **kw: CompletedProcess(args, 1, '', 'bad display'))
        self.assertTrue(disable_screen_sleep(True, runner=mock, locate=lambda x: '/usr/bin/xset'))
