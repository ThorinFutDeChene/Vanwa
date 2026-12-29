import unittest
from unittest.mock import patch, call
from core import fixtures
from hdd_preflight import parse_hpa, parse_dco, inspect_exclusive, hold_hdd_awake, read_capacity, verify_hdd_capacity, verify_hdd_target, query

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
    def test_duplicate_or_invalid_evidence_refused(self):
        for value in ("max sectors = 100/100\nmax sectors = 100/100", "max sectors = 100/100 trailing"):
            with self.assertRaises(ValueError):
                parse_hpa(value)
        for value in ("Real max sectors: 100\nReal max sectors: 200", "Real max sectors: 100\nchecksum invalid"):
            with self.assertRaises(ValueError):
                parse_dco(value)

    @patch("hdd_preflight.subprocess.check_output")
    def test_read_only_query_rejects_setter(self, command):
        with self.assertRaises(PermissionError):
            query(99,"--dco-restore")
        command.assert_not_called()

    @patch("hdd_preflight.identify_query", return_value=None)
    @patch("hdd_preflight.query", side_effect=["max sectors = 100/100", "Real max sectors: 100"])
    @patch("hdd_preflight.verify_hdd_target", return_value=("8:0",51200,512))
    def test_capacity_verified_around_each_read(self, target, request, identify):
        disk=object()
        evidence=read_capacity(99,disk)
        self.assertEqual(evidence["capacity"],51200)
        self.assertEqual(target.call_count,4)
        self.assertEqual(request.call_args_list,[call(99,"-N"),call(99,"--dco-identify")])

    @patch("hdd_preflight.identify_query", return_value=None)
    @patch("hdd_preflight.query", return_value="max sectors = 100/100")
    @patch("hdd_preflight.verify_hdd_target", side_effect=[("8:0",51200,512),("8:0",51200,512),("8:0",102400,512)])
    def test_geometry_change_blocks_dco_and_erase(self,target,request,identify):
        with self.assertRaises(PermissionError):
            read_capacity(99,object())
        request.assert_called_once_with(99,"-N")

    @patch("hdd_preflight.read_capacity",return_value={"capacity":102400})
    def test_final_capacity_must_match_previous_proof(self,request):
        with self.assertRaises(PermissionError):
            verify_hdd_capacity(99,object(),{"capacity":51200})

    @patch("hdd_preflight.validate_hdd")
    @patch("hdd_preflight.verify_path")
    @patch("hdd_preflight.authorize_execution")
    @patch("hdd_preflight.inspect_descriptor", return_value=("8:0",51200,512))
    def test_target_verified_before_and_after_inventory(self, descriptor, authorize, path, validated):
        disk=object()
        self.assertEqual(verify_hdd_target(99,disk,{"capacity":51200,"logical_sector_size":512}),("8:0",51200,512))
        self.assertEqual(path.call_args_list,[call(99,disk),call(99,disk)])
        self.assertEqual(descriptor.call_args_list,[call(99,disk),call(99,disk)])
        authorize.assert_called_once_with(disk)
        validated.assert_called_once_with(disk)

    @patch("hdd_preflight.validate_hdd")
    @patch("hdd_preflight.verify_path")
    @patch("hdd_preflight.authorize_execution")
    @patch("hdd_preflight.inspect_descriptor", side_effect=[("8:0",51200,512),("8:0",102400,512)])
    def test_descriptor_changed_while_inventory_checked(self, descriptor, authorize, path, validated):
        with self.assertRaises(PermissionError):
            verify_hdd_target(99,object())

    @patch("hdd_preflight.validate_hdd")
    @patch("hdd_preflight.authorize_execution")
    @patch("hdd_preflight.os.open", return_value=99)
    @patch("hdd_preflight.os.close")
    @patch("hdd_preflight.read_capacity", return_value={"capacity":51200,"logical_sector_size":512})
    @patch("hdd_preflight.hold_hdd_awake")
    @patch("hdd_preflight.verify_hdd_capacity", side_effect=PermissionError("changed after power prep"))
    def test_capacity_checked_after_awake_before_yield(self, final, awake, read, close, opened, auth, validate):
        from types import SimpleNamespace
        with self.assertRaises(PermissionError):
            with inspect_exclusive(SimpleNamespace(path="/dev/fake"),writable=True):
                self.fail("No descriptor can be yielded")
        final.assert_called_once()
        close.assert_called_once_with(99)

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

    @patch('hdd_preflight.power_command', side_effect=['timer=0','APM_level = 64','set','APM_level = 254'])
    def test_changed_device_never_gets_apm_restore(self, command):
        from unittest.mock import Mock
        check=Mock(side_effect=[None,None,None,None,PermissionError('device changed')])
        with hold_hdd_awake(99,check_target=check): pass
        self.assertEqual(command.call_args_list[-1],call(99,'-B'))
        self.assertEqual(command.call_count,4)

    @patch('hdd_preflight.power_command', side_effect=OSError('standby timer refused'))
    def test_timer_failure_prevents_physical_work(self, command):
        with self.assertRaises(OSError):
            with hold_hdd_awake(99): self.fail('unexpected erase')

    @patch('hdd_preflight.power_command', side_effect=['timer=0', 'APM_level = 80', 'set', 'APM_level = 80', 'restore', 'APM_level = 80'])
    def test_unconfirmed_apm_refuses_and_restores(self, command):
        with self.assertRaises(OSError):
            with hold_hdd_awake(99): self.fail('unexpected erase')
        self.assertEqual(command.call_args_list[-2:], [call(99, '-B', '80'), call(99, '-B')])
