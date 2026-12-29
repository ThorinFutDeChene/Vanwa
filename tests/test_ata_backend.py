import os
import sys
import unittest

from pathlib import Path
from dataclasses import replace
from unittest.mock import Mock, patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

import ata_backend as backend

from ata import ATACapabilities
from ata_physical import ATAPlan, ATAState
from core import Disk


class ATABackendTests(unittest.TestCase):

    def setUp(self):
        self.disk = Disk(
            "/dev/sdb",
            "Crucial",
            "MX500",
            "TEST-SSD",
            512000,
            "SSD",
            "sata",
            "8:16",
        )

        self.caps = ATACapabilities(
            security_known=True,
            security_supported=True,
            enhanced_erase=True,
            sanitize_supported=True,
            block_erase=True,
            crypto_scramble=True,
            overwrite=True,
        )

        self.plan = ATAPlan(
            self.disk.path,
            self.disk.major_minor,
            self.disk.serial,
            self.disk.size,
            "ATA Sanitize Block Erase",
        )

        self.runner = Mock()
        self.runner.return_value.returncode = 0

        self.native = backend.NativeATA(
            42, self.disk, runner=self.runner
        )

        self.native.check_target = Mock()
        self.native.identify = Mock(return_value=self.caps)
        from ata_sanitize import SanitizeStatus, SanitizeState
        self.read_status = self.native.read_status
        self.native.read_status = Mock(return_value=SanitizeStatus(SanitizeState.IDLE))

    def test_sanitize_methods(self):
        for method, options in backend.SANITIZE_COMMANDS.items():
            with self.subTest(method=method):
                plan = replace(self.plan, method=method)

                self.assertEqual(
                    self.native.start_sanitize(plan), 0
                )

                command = self.runner.call_args.args[0]

                self.assertEqual(
                    command,
                    [
                        "/usr/sbin/hdparm",
                        "--yes-i-know-what-i-am-doing",
                        *options,
                        "/proc/self/fd/42",
                    ],
                )

    def test_status_success_with_stderr_is_not_idle(self):
        from ata_sanitize import SanitizeState
        self.runner.return_value.stdout='State: SD0'
        self.runner.return_value.stderr='Unexpected warning'
        self.assertEqual(self.read_status().state,SanitizeState.UNKNOWN)

    def test_changed_independent_status_refuses_native_command(self):
        from ata_sanitize import SanitizeState, SanitizeStatus
        self.native.read_status.return_value=SanitizeStatus(SanitizeState.RUNNING)
        with self.assertRaises(PermissionError):self.native.start_sanitize(self.plan)
        self.runner.assert_not_called()

    def test_descriptor_inherited(self):
        self.native.start_sanitize(self.plan)

        self.assertEqual(
            self.runner.call_args.kwargs["pass_fds"],
            (42,),
        )

    def test_wrong_identity_refused(self):
        with self.assertRaises(PermissionError):
            self.native.start_sanitize(
                replace(self.plan, serial="OTHER")
            )

        self.runner.assert_not_called()

    def test_changed_capabilities_refused(self):
        self.native.identify.return_value = replace(
            self.caps, frozen=True
        )

        with self.assertRaises(PermissionError):
            self.native.start_sanitize(self.plan)

        self.runner.assert_not_called()

    def test_invalid_security_option(self):
        with self.assertRaises(PermissionError):
            self.native.security_command(
                "--unsupported", "a" * 32
            )

        self.runner.assert_not_called()

    def test_invalid_password(self):
        with self.assertRaises(ValueError):
            self.native.security_command(
                "--security-set-pass", "invalid"
            )

        self.runner.assert_not_called()

    def test_root_required(self):
        with patch.object(backend.os, "geteuid", return_value=1000):
            with self.assertRaises(PermissionError):
                backend.execute_ata(self.disk, self.plan)

    def test_live_required(self):
        with patch.object(backend.os, "geteuid", return_value=0):
            with patch.object(
                backend, "live_environment", return_value=False
            ):
                with self.assertRaises(PermissionError):
                    backend.execute_ata(self.disk, self.plan)


class SecuritySupervisionTests(unittest.TestCase):

    def setUp(self):
        self.plan = ATAPlan(
            "/dev/sdb",
            "8:16",
            "TEST-SSD",
            512000,
            "ATA Secure Erase",
        )

        self.initial = ATACapabilities(
            security_known=True,
            security_supported=True,
            enhanced_erase=True,
        )

        self.enabled = replace(
            self.initial, security_enabled=True
        )

        self.native = Mock()
        self.native.identify.side_effect = [
            self.initial,
            self.enabled,
            self.initial,
        ]

        self.native.security_command.return_value = 0
        self.store = Mock()

    def execute(self, **kwargs):
        return backend.supervise_security(
            self.plan,
            self.native,
            recovery_store=self.store,
            **kwargs,
        )

    def test_complete_secure_erase(self):
        result = self.execute()
        self.assertTrue(result.successful)
        self.assertIsNone(result.bytes_erased)
        self.store.clear.assert_called_once_with(self.plan)

    def test_complete_enhanced_erase(self):
        self.plan = replace(
            self.plan,
            method="ATA Enhanced Secure Erase",
        )

        self.assertTrue(self.execute().successful)

        self.assertEqual(
            self.native.security_command.call_args.args[0],
            "--security-erase-enhanced",
        )

    def test_persistent_recovery_required(self):
        self.store.save.side_effect = OSError("Storage failure")

        result = self.execute()

        self.assertEqual(result.state, ATAState.FAILED)
        self.native.security_command.assert_not_called()

    def test_cancel_before_password(self):
        result = self.execute(cancelled=lambda: True)

        self.assertEqual(result.state, ATAState.CANCELLED)
        self.store.save.assert_not_called()

    def test_password_activation_failure(self):
        self.native.security_command.return_value = 1

        result = self.execute()

        self.assertEqual(result.state, ATAState.UNKNOWN)
        self.store.clear.assert_not_called()

    def test_erase_timeout(self):
        self.native.security_command.side_effect = [
            0, TimeoutError("Timeout")
        ]

        result = self.execute()

        self.assertEqual(result.state, ATAState.UNKNOWN)
        self.store.clear.assert_not_called()

    def test_security_still_enabled(self):
        self.native.identify.side_effect = [
            self.initial,
            self.enabled,
            self.enabled,
        ]

        result = self.execute()

        self.assertFalse(result.successful)
        self.store.clear.assert_not_called()

    def test_no_password_in_result(self):
        secret = "a" * 32

        with patch.object(
            backend.secrets,
            "token_hex",
            return_value=secret,
        ):
            self.native.security_command.side_effect = (
                RuntimeError(secret)
            )

            result = self.execute()

        self.assertNotIn(secret, result.detail)

    def test_no_automatic_retry(self):
        self.native.security_command.side_effect = [0, 1]

        result = self.execute()

        self.assertEqual(result.state, ATAState.UNKNOWN)
        self.assertEqual(
            self.native.security_command.call_count, 2
        )

    def test_frozen_device_refused(self):
        self.native.identify.side_effect = [
            replace(self.initial, frozen=True)
        ]

        result = self.execute()

        self.assertFalse(result.successful)
        self.native.security_command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
