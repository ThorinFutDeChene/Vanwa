import sys
import unittest

from pathlib import Path
from dataclasses import replace
from unittest.mock import Mock, patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

import nvme_backend as backend

from core import Disk
from nvme_caps import parse_controller
from nvme_scope import NVMeScope
from ssd_preflight import SSDPreflight


class NVMeBackendTests(unittest.TestCase):

    def setUp(self):
        self.disk = Disk(
            "/dev/nvme0n1",
            "Samsung",
            "SSD",
            "TEST-NVME",
            512000,
            "NVMe",
            "nvme",
            "259:0",
        )

        self.scope = NVMeScope(
            "/dev/nvme0",
            self.disk.path,
            1,
            self.disk.serial,
            self.disk.major_minor,
            "a" * 64,
        )

        self.caps = parse_controller({
            "sanicap": 7,
            "oacs": 2,
            "fna": 4,
            "nn": 1,
        })

        self.preflight = SSDPreflight(
            path=self.disk.path,
            major_minor=self.disk.major_minor,
            serial=self.disk.serial,
            capacity=self.disk.size,
            logical_sector_size=512,
            technology="NVMe",
            capabilities=self.caps,
            scope=self.scope,
        )

        self.plan = backend.prepare_operation(
            self.preflight
        )

        self.runner = Mock()
        self.runner.return_value.returncode = 0
        self.runner.return_value.stderr = ""

        self.native = backend.NativeNVMe(
            42,
            43,
            self.disk,
            self.scope,
            runner=self.runner,
        )

        self.native.check_target = Mock(
            return_value=self.caps
        )

    def test_priority(self):
        self.assertEqual(
            self.plan.method,
            "NVMe Sanitize Block Erase",
        )

    def test_all_methods(self):
        for method in backend.NVME_PRIORITY:
            with self.subTest(method=method):
                plan = backend.prepare_operation(
                    self.preflight, method
                )

                self.assertEqual(plan.method, method)

    def test_unknown_scope_refused(self):
        with self.assertRaises(PermissionError):
            backend.prepare_operation(
                replace(self.preflight, scope=None)
            )

    def test_multiple_namespaces_refused(self):
        with self.assertRaises(PermissionError):
            backend.prepare_operation(
                replace(
                    self.preflight,
                    capabilities=replace(
                        self.caps, namespace_count=2
                    ),
                )
            )

    def test_wrong_scope_refused(self):
        with self.assertRaises(PermissionError):
            backend.prepare_operation(
                replace(
                    self.preflight,
                    scope=replace(
                        self.scope, serial="OTHER"
                    ),
                )
            )

    def test_missing_confirmation_scope_proof_refused(self):
        with self.assertRaises(PermissionError):
            backend.prepare_operation(replace(self.preflight, scope=replace(self.scope, identity_evidence="")))
        self.assertEqual(self.plan.identity_evidence, self.scope.identity_evidence)
        with self.assertRaises(PermissionError):
            self.native.start_sanitize(replace(self.plan, identity_evidence="b" * 64))
        self.runner.assert_not_called()

    def test_native_sanitize_actions(self):
        for method, action in backend.SANITIZE_ACTIONS.items():
            with self.subTest(method=method):
                plan = replace(self.plan, method=method)

                self.assertEqual(
                    self.native.start_sanitize(plan), 0
                )

                args = self.runner.call_args.args[0]

                self.assertEqual(args[:3], [
                    "/usr/sbin/nvme",
                    "sanitize",
                    "/proc/self/fd/43",
                ])

                self.assertIn(f"--sanact={action}", args)

    def test_descriptor_inherited(self):
        self.native.start_sanitize(self.plan)

        self.assertEqual(
            self.runner.call_args.kwargs["pass_fds"],
            (43,),
        )

    def test_changed_identity_refused(self):
        with self.assertRaises(PermissionError):
            self.native.start_sanitize(
                replace(self.plan, nsid=2)
            )

        self.runner.assert_not_called()

    def test_changed_capability_refused(self):
        self.native.check_target.return_value = replace(
            self.caps, sanitize_block=False
        )

        with self.assertRaises(PermissionError):
            self.native.start_sanitize(self.plan)

        self.runner.assert_not_called()

    def test_format_geometry_preserved(self):
        geometry = (1, 0, 0, 0, 4096, 0)

        self.native.read_geometry = Mock(
            return_value=geometry
        )

        plan = replace(
            self.plan,
            method="NVMe Format User Data Erase",
        )

        self.native.start_format(plan, geometry)

        args = self.runner.call_args.args[0]

        for option in (
            "--namespace-id=1",
            "--ses=1",
            "--lbaf=1",
            "--ms=0",
            "--pi=0",
            "--pil=0",
        ):
            self.assertIn(option, args)

    def test_format_crypto(self):
        geometry = (0, 0, 0, 0, 512, 0)

        self.native.read_geometry = Mock(
            return_value=geometry
        )

        plan = replace(
            self.plan,
            method="NVMe Format Crypto Erase",
        )

        self.native.start_format(plan, geometry)

        self.assertIn(
            "--ses=2",
            self.runner.call_args.args[0],
        )

    def test_changed_geometry_refused(self):
        self.native.read_geometry = Mock(
            return_value=(1, 0, 0, 0, 4096, 0)
        )

        plan = replace(
            self.plan,
            method="NVMe Format User Data Erase",
        )

        with self.assertRaises(PermissionError):
            self.native.start_format(
                plan,
                (0, 0, 0, 0, 512, 0),
            )

        self.runner.assert_not_called()

    def test_root_required(self):
        with patch.object(
            backend.os, "geteuid", return_value=1000
        ):
            with self.assertRaises(PermissionError):
                backend.execute_nvme(self.disk, self.plan)

    def test_live_required(self):
        with patch.object(
            backend.os, "geteuid", return_value=0
        ):
            with patch.object(
                backend,
                "live_environment",
                return_value=False,
            ):
                with self.assertRaises(PermissionError):
                    backend.execute_nvme(
                        self.disk, self.plan
                    )


class LogTests(unittest.TestCase):

    def parse(self, status, progress=0, action=2):
        return backend.parse_sanitize_log({
            "sstat": status,
            "sprog": progress,
            "scdw10": action,
        })

    def test_idle(self):
        self.assertEqual(
            self.parse(0).state,
            backend.NVMeState.IDLE,
        )

    def test_running(self):
        result = self.parse(2, 32768)
        self.assertEqual(result.percent, 50)
        self.assertEqual(
            result.state, backend.NVMeState.RUNNING
        )

    def test_running_not_complete(self):
        self.assertLess(self.parse(2, 65535).percent, 100)

    def test_success(self):
        result = self.parse(0x101, 65535)
        self.assertTrue(result.global_data_erased)

        self.assertEqual(
            result.state, backend.NVMeState.COMPLETED
        )

    def test_failure(self):
        self.assertEqual(
            self.parse(3).state,
            backend.NVMeState.FAILED,
        )

    def test_invalid_log(self):
        for data in ({}, None, "invalid"):
            with self.subTest(data=data):
                self.assertEqual(
                    backend.parse_sanitize_log(data).state,
                    backend.NVMeState.UNKNOWN,
                )

    def test_format_geometry(self):
        geometry = backend.parse_format_geometry({
            "flbas": 1,
            "dps": 0,
            "lbafs": [
                {"ms": 0, "ds": 9},
                {"ms": 0, "ds": 12},
            ],
        })

        self.assertEqual(
            geometry, (1, 0, 0, 0, 4096, 0)
        )

    def test_invalid_format_geometry(self):
        with self.assertRaises(PermissionError):
            backend.parse_format_geometry({
                "flbas": 2,
                "dps": 0,
                "lbafs": [{"ms": 0, "ds": 9}],
            })


class SupervisionTests(unittest.TestCase):

    def setUp(self):
        self.plan = backend.NVMePlan(
            "/dev/nvme0n1",
            "/dev/nvme0",
            1,
            "TEST-NVME",
            "259:0",
            512000,
            "NVMe Sanitize Block Erase",
        )

        self.native = Mock()
        self.native.start_sanitize.return_value = 0
        self.native.start_format.return_value = 0
        self.native.read_geometry.return_value = (
            0, 0, 0, 0, 512, 0
        )

        self.idle = backend.SanitizeLog(
            backend.NVMeState.IDLE
        )

        self.running = backend.SanitizeLog(
            backend.NVMeState.RUNNING,
            50, 2,
        )

        self.done = backend.SanitizeLog(
            backend.NVMeState.COMPLETED,
            action=2,
            global_data_erased=True,
        )

        self.now = 0

    def pause(self, seconds):
        self.now += seconds

    def execute(self, statuses, **kwargs):
        self.native.read_status.side_effect = statuses

        options = {
            "clock": lambda: self.now,
            "pause": self.pause,
            "timeout": 20,
            "poll_interval": 5,
        }

        return backend.supervise(
            self.plan,
            self.native,
            **{**options, **kwargs},
        )

    def test_complete_sanitize(self):
        result = self.execute([
            self.idle, self.running, self.done
        ])

        self.assertTrue(result.successful)
        self.assertIsNone(result.bytes_erased)

    def test_stale_success_refused(self):
        result = self.execute([self.done, self.done])
        self.assertEqual(
            result.state, backend.NVMeState.UNKNOWN
        )

    def test_initial_running_refused(self):
        result = self.execute([self.running])

        self.assertEqual(
            result.state, backend.NVMeState.FAILED
        )

        self.native.start_sanitize.assert_not_called()

    def test_missing_global_erase_evidence(self):
        result = self.execute([
            self.idle,
            self.running,
            replace(self.done, global_data_erased=False),
        ])

        self.assertFalse(result.successful)

    def test_wrong_action_refused(self):
        result = self.execute([
            self.idle,
            replace(self.running, action=4),
        ])

        self.assertEqual(
            result.state, backend.NVMeState.UNKNOWN
        )

    def test_firmware_failure(self):
        result = self.execute([
            self.idle,
            self.running,
            backend.SanitizeLog(
                backend.NVMeState.FAILED
            ),
        ])

        self.assertEqual(
            result.state, backend.NVMeState.FAILED
        )

    def test_native_error(self):
        self.native.start_sanitize.return_value = 1

        result = self.execute([self.idle])

        self.assertEqual(
            result.state, backend.NVMeState.UNKNOWN
        )

    def test_no_retry_after_error(self):
        self.native.start_sanitize.side_effect = TimeoutError()

        self.execute([self.idle])

        self.native.start_sanitize.assert_called_once()

    def test_timeout(self):
        result = self.execute(
            [self.idle] + [self.running] * 4
        )

        self.assertEqual(
            result.state, backend.NVMeState.UNKNOWN
        )

    def test_cancel_before_start(self):
        result = self.execute(
            [], cancelled=lambda: True
        )

        self.assertEqual(
            result.state, backend.NVMeState.CANCELLED
        )

        self.native.start_sanitize.assert_not_called()

    def test_cancel_during_sanitize(self):
        result = self.execute(
            [self.idle, self.running],
            cancelled=Mock(
                side_effect=[False, False, True]
            ),
        )

        self.assertEqual(
            result.state, backend.NVMeState.UNKNOWN
        )

    def test_complete_format(self):
        self.plan = replace(
            self.plan,
            method="NVMe Format User Data Erase",
        )

        result = self.execute([])

        self.assertTrue(result.successful)

    def test_format_geometry_changed(self):
        self.plan = replace(
            self.plan,
            method="NVMe Format User Data Erase",
        )

        self.native.read_geometry.side_effect = [
            (0, 0, 0, 0, 512, 0),
            (1, 0, 0, 0, 4096, 0),
        ]

        self.assertFalse(self.execute([]).successful)

    def test_format_error(self):
        self.plan = replace(
            self.plan,
            method="NVMe Format Crypto Erase",
        )

        self.native.start_format.return_value = 1

        result = self.execute([])

        self.assertEqual(
            result.state, backend.NVMeState.UNKNOWN
        )


if __name__ == "__main__":
    unittest.main()
