import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from tcg_discovery import DiscoveryError, decode

ROOT = Path(__file__).resolve().parents[1]


def desc(code, body, version=1, minor=0):
    return code.to_bytes(2, 'big') + bytes([version * 16 + minor, len(body)]) + body


def capture(*descriptors, padding=b''):
    body = b'\x00\x00\x00\x01' + bytes(8) + b'SYNTHETIC PRIVATE HEADER'.ljust(32, b'!') + b''.join(descriptors)
    return len(body).to_bytes(4, 'big') + body + padding


TPER = desc(1, b'\x11' + bytes(11))
LOCK = desc(2, b'\x09' + bytes(11), 3)
OPAL = desc(0x203, b'\x10\x00\x00\x01' + bytes(12), 2, 3)
ENTERPRISE = desc(0x100, b'\x07\xfe\x00\x02' + bytes(12))
OPAL1 = desc(0x200, b'\x10\x00\x00\x01' + bytes(12))


class TCGDiscovery(unittest.TestCase):
    def test_opal_claim_never_authorizes(self):
        t = decode(capture(TPER, LOCK, OPAL, OPAL1, padding=bytes(256)))
        self.assertEqual([x.family for x in t.ssc_claims], ['opal-2', 'opal-1'])
        self.assertTrue(t.media_encryption)
        self.assertFalse(t.locked)
        self.assertEqual(t.authorization, 'none')
        self.assertIsNone(t.removal)

    def test_enterprise(self):
        self.assertEqual(decode(capture(TPER, LOCK, ENTERPRISE)).ssc_claims[0].family, 'enterprise-1')

    def test_removal_state_is_not_result(self):
        r = desc(0x404, bytes([0, 3, 0x24]) + bytes(29), 2)
        t = decode(capture(TPER, LOCK, OPAL, r))
        self.assertEqual(t.removal.mechanisms, ('crypto', 'vendor-specific'))
        self.assertTrue(t.removal.processing)
        self.assertTrue(t.removal.interrupted)
        self.assertEqual(t.authorization, 'none')
        self.assertEqual(t.removal.reserved_bits, 0)

    def test_unknown_not_assumed_absent(self):
        t = decode(capture(desc(0x404, bytes(32)), desc(0xbeef, b'PRIVATE')))
        self.assertIsNone(t.locking_supported)
        self.assertIsNone(t.removal)
        self.assertEqual(t.uninterpreted_codes, (0x404, 0xbeef))
        self.assertEqual(t.ssc_claims, ())

    def test_truncation_and_duplicate(self):
        packet = capture(TPER, LOCK, OPAL)
        for data in (packet[:-1], packet[:-4], packet[:47], capture(TPER, TPER), capture(b'\x00\x01\x10'), bytes(65537)):
            with self.subTest(length=len(data)), self.assertRaises(DiscoveryError):
                decode(data)

    def test_claim_contradictions(self):
        for data in (capture(OPAL), capture(TPER, LOCK, desc(0x203, bytes(16), 2)),
                     capture(TPER, desc(2, bytes([4])+bytes(11)), OPAL),
                     capture(TPER, desc(2, bytes([1])+bytes(11)), OPAL),
                     capture(TPER, LOCK, desc(0x203, bytes(16), 9))):
            with self.subTest(data=data[:4]), self.assertRaises(DiscoveryError):
                decode(data)

    @unittest.skipUnless(hasattr(os, "O_PATH"), "Linux offline capture inspection")
    def test_actual_offline_entry_point(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'capture.bin'
            path.write_bytes(capture(TPER, LOCK, OPAL, desc(0xbeef, b'SECRET FIXTURE')))
            command = [sys.executable, str(ROOT / 'scripts/inspect-tcg-discovery.py')]
            result = subprocess.run(command + [str(path)], capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['authorization'], 'none')
            self.assertNotIn('SECRET', result.stdout)
            link = Path(d) / 'symlink'
            link.symlink_to(path)
            for bad in (link, Path(d), Path('/dev/null')):
                result = subprocess.run(command + [str(bad)], capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 2)
            if hasattr(os, 'mkfifo'):
                fifo = Path(d) / 'fifo'
                os.mkfifo(fifo)
                self.assertEqual(subprocess.run(command+[str(fifo)], capture_output=True, timeout=5).returncode, 2)
