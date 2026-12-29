import os
import tempfile
import unittest

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import hdd_physical as engine


class HDDPhysicalTests(unittest.TestCase):

    def setUp(self):
        self.size = 8192
        self.disk = SimpleNamespace(size=self.size)
        self.stream = tempfile.TemporaryFile(buffering=0)
        self.addCleanup(self.stream.close)
        self.stream.write(b"\xff" * self.size)
        self.events = []

        @contextmanager
        def fake_preflight(disk, *, writable=False):
            self.assertTrue(writable)
            yield self.stream.fileno(), {
                "capacity": self.size,
                "logical_sector_size": 512,
                "hpa_present": False,
                "dco_present": False,
            }

        target_patch = patch.object(engine, "verify_hdd_target")
        capacity_patch = patch.object(engine, "verify_hdd_capacity")
        self.target_check = target_patch.start()
        self.capacity_check = capacity_patch.start()
        self.addCleanup(target_patch.stop)
        self.addCleanup(capacity_patch.stop)
        for mock in (
            patch.object(engine, "inspect_exclusive", fake_preflight),
            patch.object(engine.os, "geteuid", return_value=0),
            patch.object(engine.fcntl, "ioctl", return_value=0),
            patch.object(engine, "CHUNK", 4096),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def progress(self, percent, phase):
        self.events.append((percent, phase))

    def execute(self, cancelled=lambda: False):
        return engine.execute_hdd(
            self.disk, self.progress, cancelled
        )

    def test_complete(self):
        result = self.execute()
        self.assertEqual(result.state, "completed")
        self.assertEqual(result.written, self.size)
        self.assertEqual(result.verified, self.size)
        self.assertEqual(result.write_errors, 0)
        self.assertEqual(result.sync_errors, 0)
        self.assertEqual(result.verification_errors, 0)
        self.stream.seek(0)
        self.assertEqual(self.stream.read(), bytes(self.size))

    def test_target_rechecked_before_io_and_final_capacity_before_success(self):
        result = self.execute()
        self.assertEqual(result.state, "completed")
        self.assertGreaterEqual(self.target_check.call_count, 4)
        self.capacity_check.assert_called_once()
        args = self.capacity_check.call_args.args
        self.assertEqual(args[0], self.stream.fileno())
        self.assertIs(args[1], self.disk)
        self.assertEqual(args[2]["capacity"], self.size)

    def test_lost_target_before_first_byte_blocks_erase(self):
        self.target_check.side_effect = PermissionError("fixture target lost")
        result = self.execute()
        self.assertEqual((result.state,result.written,result.verified),("failed",0,0))
        self.capacity_check.assert_not_called()
        self.stream.seek(0)
        self.assertEqual(self.stream.read(), b"\xff" * self.size)

    def test_lost_target_at_sync_refuses_success(self):
        self.target_check.side_effect = [None, PermissionError("fixture target changed")]
        result = self.execute()
        self.assertEqual(result.state,"failed")
        self.assertEqual(result.verified,0)
        self.capacity_check.assert_not_called()

    def test_final_capacity_change_never_reports_success_after_full_io(self):
        self.capacity_check.side_effect = PermissionError("fixture capacity changed")
        result = self.execute()
        self.assertEqual((result.written,result.verified),(self.size,self.size))
        self.assertEqual(result.state,"failed")
        self.assertGreater(result.verification_errors,0)

    def test_progress(self):
        self.execute()
        values = [event[0] for event in self.events]
        self.assertEqual(values, sorted(values))
        self.assertEqual(values[-1], 99)

    def test_cancel_before_write(self):
        result = self.execute(lambda: True)
        self.assertEqual(result.state, "cancelled")
        self.assertEqual(result.written, 0)

    def test_cancel_partial_write(self):
        result = self.execute(lambda: bool(self.events))
        self.assertEqual(result.state, "cancelled")
        self.assertEqual(result.written, 4096)
        self.assertEqual(result.verified, 0)

    def test_cancel_verification(self):
        result = self.execute(
            lambda: bool(self.events)
            and self.events[-1][0] >= 49
        )
        self.assertEqual(result.state, "cancelled")
        self.assertEqual(result.written, self.size)
        self.assertEqual(result.verified, 0)

    def test_write_failure(self):
        with patch.object(engine.os, "pwrite",
                          side_effect=OSError("I/O")):
            result = self.execute()
        self.assertEqual(result.state, "failed")
        self.assertEqual(result.write_errors, 1)

    def test_invalid_write_count(self):
        with patch.object(engine.os, "pwrite", return_value=1):
            result = self.execute()
        self.assertEqual(result.state, "failed")
        self.assertEqual(result.write_errors, 1)

    def test_sync_failure(self):
        with patch.object(engine.os, "fsync",
                          side_effect=OSError("Sync")):
            result = self.execute()
        self.assertEqual(result.state, "failed")
        self.assertEqual(result.sync_errors, 1)

    def test_cache_flush_failure(self):
        with patch.object(engine.fcntl, "ioctl",
                          side_effect=OSError("Cache")):
            result = self.execute()
        self.assertEqual(result.state, "failed")
        self.assertEqual(result.sync_errors, 1)

    def test_verification_failure(self):
        with patch.object(engine.os, "pread",
                          return_value=b"\xff" * 4096):
            result = self.execute()
        self.assertEqual(result.state, "failed")
        self.assertEqual(result.verification_errors, 1)

    def test_short_read(self):
        with patch.object(engine.os, "pread", return_value=b""):
            result = self.execute()
        self.assertEqual(result.state, "failed")
        self.assertEqual(result.verification_errors, 1)

    def test_unprivileged(self):
        with patch.object(engine.os, "geteuid", return_value=1000):
            result = self.execute()
        self.assertEqual(result.state, "failed")
        self.assertEqual(result.written, 0)

    def test_preflight_refusal(self):
        with patch.object(engine, "inspect_exclusive",
                          side_effect=PermissionError("Protected")):
            result = self.execute()
        self.assertEqual(result.state, "failed")
        self.assertEqual(result.written, 0)


if __name__ == "__main__":
    unittest.main()
