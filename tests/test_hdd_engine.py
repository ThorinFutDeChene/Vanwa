import tempfile
import unittest
from unittest.mock import patch
from hdd_engine import run_hdd

class HDDEngineTests(unittest.TestCase):
    def target(self):
        f = tempfile.TemporaryFile(buffering=0)
        self.addCleanup(f.close)
        f.write(b"x"*4097)
        return f

    def test_complete(self):
        f = self.target()
        events = []
        r = run_hdd(f,4097,lambda p,s: events.append(p),chunk=1024)
        self.assertEqual(r.state,"completed")
        self.assertEqual((r.written,r.verified),(4097,4097))
        self.assertEqual(events,sorted(events))
        self.assertEqual(events[-1],100)
        f.seek(0)
        self.assertEqual(f.read(),bytes(4097))

    def test_cancel_before_write(self):
        f = self.target()
        r = run_hdd(f,4097,cancelled=lambda:True)
        self.assertEqual(r.state,"cancelled")
        self.assertEqual(r.written,0)

    def test_cancel_during_verification(self):
        f = self.target()
        stop = []
        r = run_hdd(f,4097,lambda p,s: stop.append(p) if p>50 else None,
                    cancelled=lambda:bool(stop),chunk=1024)
        self.assertEqual(r.state,"cancelled")
        self.assertEqual(r.written,4097)
        self.assertLess(r.verified,4097)

    def test_sync_failure(self):
        f = self.target()
        with patch("hdd_engine.os.fsync",side_effect=OSError("sync")):
            r = run_hdd(f,4097)
        self.assertEqual(r.state,"failed")
        self.assertEqual(r.sync_errors,1)
        self.assertEqual(r.verified,0)

    def test_wrong_capacity(self):
        with self.assertRaises(ValueError):
            run_hdd(self.target(),4096)

    def test_non_regular_rejected(self):
        with open("/dev/null","rb") as f:
            with self.assertRaises(PermissionError):
                run_hdd(f,4097)

    def test_corruption(self):
        f = self.target()
        def corrupt(p,s):
            if p==49:
                f.seek(0)
                f.write(b"x")
        r = run_hdd(f,4097,corrupt,chunk=1024)
        self.assertEqual(r.state,"failed")
        self.assertEqual(r.verification_errors,1)
