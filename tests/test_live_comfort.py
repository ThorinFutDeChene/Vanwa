import sys
import unittest
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from live_comfort import battery_display, disable_screen_sleep, check_sleep_policy, SLEEP_TARGETS


class BatteryTests(unittest.TestCase):
    def test_charging(self):
        b = battery_display({'BAT0': {'type': 'Battery', 'capacity': '62', 'status': 'Charging'}})
        self.assertEqual(b.percent, 62)
        self.assertIn('en charge', b.text)
        self.assertFalse(b.low)

    def test_low(self):
        b = battery_display({'BAT0': {'type': 'Battery', 'capacity': '12', 'status': 'Discharging'}})
        self.assertTrue(b.low)

    def test_zero_on_mains_is_critical_even_if_charging(self):
        b = battery_display({'ACAD': {'type': 'Mains', 'online': '1'},
                             'BAT1': {'type': 'Battery', 'capacity': '0',
                                      'status': 'Charging', 'current_now': '0'}})
        self.assertEqual(b.percent, 0)
        self.assertTrue(b.low)
        self.assertEqual(b.warning_code, 'LOW_RESERVE_ON_MAINS')
        self.assertIn('réserve critique', b.text)

    def test_missing_capacity_on_mains_is_not_invented(self):
        b = battery_display({'ACAD': {'type': 'Mains', 'online': '1'},
                             'BAT1': {'type': 'Battery', 'status': 'Charging'}})
        self.assertIsNone(b.percent)
        self.assertIsNone(b.warning_code)
        self.assertFalse(b.low)

    def test_healthy_battery_on_mains_has_no_warning(self):
        b = battery_display({'ACAD': {'type': 'Mains', 'online': '1'},
                             'BAT1': {'type': 'Battery', 'capacity': '80', 'status': 'Charging'}})
        self.assertFalse(b.low)
        self.assertIsNone(b.warning_code)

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


class SystemSleepTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        target = self.root / 'etc/systemd/system'; target.mkdir(parents=True)
        for unit in SLEEP_TARGETS:
            (target/unit).symlink_to('/dev/null')
        param = self.root/'sys/module/usbcore/parameters/autosuspend'; param.parent.mkdir(parents=True); param.write_text('-1')
        usb = self.root/'sys/devices/mock/usb1/1-1'; (usb/'power').mkdir(parents=True)
        (usb/'uevent').write_text('DEVTYPE=usb_device\n')
        (usb/'power/control').write_text('on\n')
        (self.root/'run').mkdir(); (self.root/'run/vanwa-usb-awake').write_text('/sys/devices/mock/usb1/1-1\n')

    def test_all_sleep_disabled(self):
        self.assertEqual(check_sleep_policy(True, root=self.root), [])

    def test_missing_mask_refused(self):
        (self.root/'etc/systemd/system/suspend.target').unlink()
        self.assertIn('suspend.target', [x['operation'] for x in check_sleep_policy(True, root=self.root)])

    def test_usb_driver_override_detected(self):
        (self.root/'sys/devices/mock/usb1/1-1/power/control').write_text('auto')
        self.assertIn('Vanwa USB', [x['operation'] for x in check_sleep_policy(True, root=self.root)])

    def test_no_host_check_in_simulation(self):
        self.assertEqual(check_sleep_policy(False, root=self.root/'missing'), [])

    def test_invalid_usb_path_refused(self):
        (self.root/'run/vanwa-usb-awake').write_text('/etc/shadow')
        self.assertIn('Vanwa USB', [x['operation'] for x in check_sleep_policy(True, root=self.root)])
