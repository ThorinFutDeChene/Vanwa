import ctypes as C
from dataclasses import replace
import platform
import os
import runpy
import io
from contextlib import redirect_stdout, redirect_stderr
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from core import Disk
from tcg_discovery import DiscoveryError, decode
from tcg_ata_probe import _SG, _receive, collect, SG_IO, TRANSFER
from test_p0811_tcg_discovery import capture, TPER, LOCK, OPAL

D = Disk('/dev/sdz', 'Fixture', 'SSD fixture', 'FIXTURE', 4096, 'SSD', 'sata', '8:240')
GEO = (D.major_minor, D.size, 512)
PAYLOAD = capture(TPER, LOCK, OPAL)


@unittest.skipUnless(platform.system() == 'Linux' and platform.machine() == 'x86_64', 'Linux AMD64 SG ABI')
class ReceiveTests(unittest.TestCase):
    def run_receive(self, **changed):
        def fake(fd, opcode, wire, mutate):
            self.assertEqual((fd, opcode, mutate), (42, SG_IO, True))
            hdr = _SG.from_buffer(wire)
            self.assertEqual(C.string_at(hdr.cmdp, 12), bytes.fromhex('a20100018000000000080000'))
            self.assertEqual((hdr.dxfer_direction, hdr.dxfer_len, hdr.timeout, hdr.flags), (-3, TRANSFER, 15000, 0))
            C.memmove(hdr.dxferp, PAYLOAD, len(PAYLOAD))
            hdr.resid = TRANSFER - len(PAYLOAD)
            for k, v in changed.items():
                setattr(hdr, k, v)
            return 0
        with patch('tcg_ata_probe.fcntl.ioctl', side_effect=fake):
            return _receive(42)

    def test_exact_receive_only(self):
        self.assertEqual(self.run_receive(), decode(PAYLOAD))

    def test_transport_refusals(self):
        for field in ('status', 'masked_status', 'msg_status', 'host_status', 'driver_status', 'sb_len_wr', 'info'):
            with self.subTest(field=field), self.assertRaises(DiscoveryError):
                self.run_receive(**{field: 1})
        for resid in (-1, TRANSFER+1, TRANSFER-len(PAYLOAD)+4):
            with self.subTest(resid=resid), self.assertRaises(DiscoveryError):
                self.run_receive(resid=resid)


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        self.root = patch('tcg_ata_probe.os.geteuid', return_value=0).start()
        self.live = patch('core.live_environment', return_value=True).start()
        self.valid = patch('ssd_preflight.validate_target').start()
        self.auth = patch('execution_guard.authorize_probe').start()
        self.inspect = patch('ssd_preflight.inspect_descriptor', return_value=GEO).start()
        self.path = patch('ssd_preflight.verify_path').start()
        self.open = patch('tcg_ata_probe.os.open', return_value=42).start()
        self.close = patch('tcg_ata_probe.os.close').start()
        self.receive = patch('tcg_ata_probe._receive', return_value=decode(PAYLOAD)).start()

    def test_two_reads_identity(self):
        result = collect(D)
        self.assertEqual(result.serial, D.serial)
        self.assertEqual(result.authorization, 'none')
        self.assertEqual(self.receive.call_count, 2)
        self.assertEqual(self.auth.call_count, 4)
        self.assertEqual(self.open.call_args.args[1] & os.O_ACCMODE, os.O_RDONLY)
        self.assertTrue(self.open.call_args.args[1] & os.O_EXCL)
        self.close.assert_called_once_with(42)

    def test_no_live_or_usb_never_opens(self):
        self.live.return_value = False
        with self.assertRaises(PermissionError): collect(D)
        self.live.return_value = True
        with self.assertRaises(PermissionError): collect(replace(D, transport='usb'))
        self.open.assert_not_called()
        self.receive.assert_not_called()

    def test_changed_device_between_receives_refused(self):
        self.inspect.side_effect = [GEO, GEO, (D.major_minor, 8192, 512)]
        with self.assertRaises(PermissionError): collect(D)
        self.assertEqual(self.receive.call_count, 1)
        self.close.assert_called_once_with(42)

    def test_changed_claim_refused(self):
        self.receive.side_effect = [decode(PAYLOAD), decode(capture(TPER, LOCK))]
        with self.assertRaises(DiscoveryError): collect(D)
        self.close.assert_called_once_with(42)

    def test_protected_device_prevents_open(self):
        self.auth.side_effect = PermissionError('Protected or busy device')
        with self.assertRaises(PermissionError): collect(D)
        self.open.assert_not_called()
        self.receive.assert_not_called()

    def test_diagnostic_entrypoint_requires_exact_identity(self):
        argv = ['probe-tcg-ata.py', '--path', D.path, '--serial', D.serial, '--major-minor', D.major_minor]
        with patch('core.discover', return_value=[D]) as inventory:
            main = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/probe-tcg-ata.py'))['main']
            with patch('sys.argv', argv), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(), 0)
            self.assertIn('current-read-only-device-claim', out.getvalue())
            self.receive.reset_mock()
            inventory.return_value = [replace(D, serial='OTHER')]
            with patch('sys.argv', argv), redirect_stderr(io.StringIO()) as out:
                self.assertEqual(main(), 2)
            self.assertEqual(out.getvalue().strip(), 'TCG_ATA_DISCOVERY_UNVERIFIED=1')
            self.receive.assert_not_called()
