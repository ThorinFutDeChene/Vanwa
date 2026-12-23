import sys
import unittest

from pathlib import Path
from dataclasses import replace

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from ata import ATACapabilities
from ssd_preflight import SSDPreflight
from ata_physical import (
    ATAState,
    ATAResult,
    prepare_operation,
    validate_result,
)


class ATAPhysicalTests(unittest.TestCase):

    def setUp(self):
        self.caps = ATACapabilities(
            security_known=True,
            security_supported=True,
            enhanced_erase=True,
            sanitize_supported=True,
            block_erase=True,
            crypto_scramble=True,
            overwrite=True,
        )

        self.preflight = SSDPreflight(
            path="/dev/sdb",
            major_minor="8:16",
            serial="TEST-SSD",
            capacity=512000,
            logical_sector_size=512,
            technology="SSD",
            capabilities=self.caps,
        )

    def plan(self, **changes):
        return prepare_operation(
            replace(self.preflight, **changes)
        )

    def test_priority_block_erase(self):
        self.assertEqual(
            self.plan().method,
            "ATA Sanitize Block Erase",
        )

    def test_crypto_fallback_before_launch(self):
        caps = replace(self.caps, block_erase=False)

        self.assertEqual(
            self.plan(capabilities=caps).method,
            "ATA Sanitize Crypto Scramble",
        )

    def test_enhanced_secure_erase(self):
        caps = replace(
            self.caps, sanitize_supported=False
        )

        self.assertEqual(
            self.plan(capabilities=caps).method,
            "ATA Enhanced Secure Erase",
        )

    def test_secure_erase(self):
        caps = replace(
            self.caps,
            sanitize_supported=False,
            enhanced_erase=False,
        )

        self.assertEqual(
            self.plan(capabilities=caps).method,
            "ATA Secure Erase",
        )

    def test_explicit_supported_method(self):
        plan = prepare_operation(
            self.preflight,
            "ATA Sanitize Crypto Scramble",
        )

        self.assertEqual(
            plan.method,
            "ATA Sanitize Crypto Scramble",
        )

    def test_unsupported_method(self):
        with self.assertRaises(PermissionError):
            prepare_operation(
                self.preflight,
                "NVMe Sanitize Block Erase",
            )

    def test_frozen_refused(self):
        with self.assertRaises(PermissionError):
            self.plan(
                capabilities=replace(self.caps, frozen=True)
            )

    def test_locked_refused(self):
        with self.assertRaises(PermissionError):
            self.plan(
                capabilities=replace(self.caps, locked=True)
            )

    def test_security_enabled_refused(self):
        with self.assertRaises(PermissionError):
            self.plan(
                capabilities=replace(
                    self.caps, security_enabled=True
                )
            )

    def test_unknown_security_refused(self):
        with self.assertRaises(PermissionError):
            self.plan(
                capabilities=replace(
                    self.caps, security_known=False
                )
            )

    def test_nvme_refused(self):
        with self.assertRaises(PermissionError):
            self.plan(technology="NVMe")

    def test_no_preflight_refused(self):
        with self.assertRaises(PermissionError):
            prepare_operation(None)

    def test_no_method_refused(self):
        with self.assertRaises(PermissionError):
            self.plan(
                capabilities=ATACapabilities(
                    security_known=True
                )
            )

    def test_success_confirmed(self):
        result = ATAResult(
            self.plan(),
            ATAState.COMPLETED,
            native_return_code=0,
            completion_confirmed=True,
            verification_method="Native completion status",
        )

        self.assertTrue(validate_result(result).successful)

    def test_return_code_not_sufficient(self):
        result = ATAResult(
            self.plan(),
            ATAState.COMPLETED,
            native_return_code=0,
        )

        self.assertFalse(result.successful)

        with self.assertRaises(ValueError):
            validate_result(result)

    def test_accepted_is_not_completed(self):
        result = ATAResult(
            self.plan(),
            ATAState.ACCEPTED,
            native_return_code=0,
        )

        self.assertFalse(validate_result(result).successful)

    def test_unknown_is_not_success(self):
        result = ATAResult(
            self.plan(), ATAState.UNKNOWN
        )

        self.assertFalse(validate_result(result).successful)

    def test_failed_is_not_success(self):
        result = ATAResult(
            self.plan(), ATAState.FAILED,
            native_return_code=1,
        )

        self.assertFalse(validate_result(result).successful)

    def test_unmeasured_bytes_remain_unknown(self):
        result = ATAResult(
            self.plan(), ATAState.UNKNOWN
        )

        self.assertIsNone(
            validate_result(result).bytes_erased
        )

    def test_invalid_erased_bytes(self):
        for value in (-1, 512001, True, "512000"):
            with self.subTest(value=value):
                result = ATAResult(
                    self.plan(),
                    ATAState.UNKNOWN,
                    bytes_erased=value,
                )

                with self.assertRaises(ValueError):
                    validate_result(result)


if __name__ == "__main__":
    unittest.main()
