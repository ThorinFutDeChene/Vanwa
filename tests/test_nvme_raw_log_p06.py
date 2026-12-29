import sys
import struct
import unittest

from pathlib import Path
from unittest.mock import Mock

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

import nvme_backend as b


def raw_log(progress, status, action):
    return struct.pack(
        "<HHI", progress, status, action
    ) + bytes(504)


class RawSanitizeLogTests(unittest.TestCase):

    def test_idle(self):
        result = b.parse_sanitize_log(
            raw_log(65535, 0, 0)
        )
        self.assertEqual(result.state, b.NVMeState.IDLE)

    def test_running(self):
        result = b.parse_sanitize_log(
            raw_log(32768, 2, 2)
        )
        self.assertEqual(result.state, b.NVMeState.RUNNING)
        self.assertEqual(result.percent, 50)
        self.assertEqual(result.action, 2)

    def test_completed(self):
        result = b.parse_sanitize_log(
            raw_log(65535, 0x101, 2)
        )
        self.assertEqual(
            result.state, b.NVMeState.COMPLETED
        )
        self.assertTrue(result.global_data_erased)

    def test_completion_without_global_erase(self):
        result = b.parse_sanitize_log(
            raw_log(65535, 1, 2)
        )
        self.assertFalse(result.global_data_erased)

    def test_failed(self):
        result = b.parse_sanitize_log(
            raw_log(65535, 3, 2)
        )
        self.assertEqual(result.state, b.NVMeState.FAILED)

    def test_invalid_length(self):
        for size in (0, 8, 511, 513):
            self.assertEqual(
                b.parse_sanitize_log(bytes(size)).state,
                b.NVMeState.UNKNOWN,
            )

    def test_inconsistent_idle(self):
        self.assertEqual(
            b.parse_sanitize_log(bytes(512)).state,
            b.NVMeState.UNKNOWN,
        )

    def test_unknown_status(self):
        self.assertEqual(
            b.parse_sanitize_log(
                raw_log(65535, 7, 0)
            ).state,
            b.NVMeState.UNKNOWN,
        )

    def test_native_binary_read(self):
        runner = Mock()
        runner.return_value.returncode = 0
        runner.return_value.stderr = b""
        runner.return_value.stdout = raw_log(65535, 0, 0)

        native = b.NativeNVMe(
            42, 43, None, None, runner=runner
        )

        self.assertEqual(
            native.read_status().state,
            b.NVMeState.IDLE,
        )

        self.assertEqual(
            runner.call_args.args[0],
            [
                "/usr/sbin/nvme",
                "sanitize-log",
                "/proc/self/fd/43",
                "-b",
            ],
        )

        self.assertFalse(
            runner.call_args.kwargs["text"]
        )

        self.assertEqual(
            runner.call_args.kwargs["pass_fds"],
            (43,),
        )

    def test_native_error(self):
        runner = Mock()
        runner.return_value.returncode = 1

        native = b.NativeNVMe(
            42, 43, None, None, runner=runner
        )

        with self.assertRaises(OSError):
            native.read_status()

    def test_non_binary_refused(self):
        runner = Mock()
        runner.return_value.returncode = 0
        runner.return_value.stderr = b""
        runner.return_value.stdout = "{}"

        native = b.NativeNVMe(
            42, 43, None, None, runner=runner
        )

        with self.assertRaises(ValueError):
            native.read_status()


if __name__ == "__main__":
    unittest.main()
