import sys
import unittest

from pathlib import Path
from dataclasses import replace
from unittest.mock import patch, Mock

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

import physical_dispatch as dispatch

from core import Disk, fixtures
from ata_physical import ATAPlan, ATAResult, ATAState
from nvme_backend import NVMePlan, NVMeResult, NVMeState
from physical_result import (
    PhysicalResult,
    from_native,
    validate,
    report_measurements,
)


class PhysicalContractTests(unittest.TestCase):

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

        self.plan = ATAPlan(
            self.disk.path,
            self.disk.major_minor,
            self.disk.serial,
            self.disk.size,
            "ATA Sanitize Block Erase",
        )

        self.native = ATAResult(
            self.plan,
            ATAState.COMPLETED,
            native_return_code=0,
            completion_confirmed=True,
            verification_method="Firmware status",
        )

        self.result = from_native(
            self.native, self.disk, 15
        )

    def test_native_completed(self):
        self.assertTrue(self.result.successful)

    def test_missing_bytes_preserved(self):
        self.assertIsNone(self.result.bytes_erased)
        self.assertIsNone(self.result.bytes_verified)

    def test_no_invented_percentage(self):
        metrics = report_measurements(self.result)

        self.assertEqual(
            metrics["percent_erased"],
            {
                "value": None,
                "availability": "unavailable",
            },
        )

    def test_native_code_measured(self):
        metrics = report_measurements(self.result)

        self.assertEqual(
            metrics["native_return_code"],
            {
                "value": 0,
                "availability": "measured",
            },
        )

    def test_identity_mismatch(self):
        with self.assertRaises(ValueError):
            from_native(
                self.native,
                replace(self.disk, serial="OTHER"),
                10,
            )

    def test_unconfirmed_success_refused(self):
        with self.assertRaises(ValueError):
            validate(replace(
                self.result,
                completion_confirmed=False,
            ))

    def test_nonzero_return_refused(self):
        with self.assertRaises(ValueError):
            validate(replace(
                self.result,
                native_return_code=1,
            ))

    def test_unknown_not_successful(self):
        result = validate(replace(
            self.result,
            state="unknown",
            completion_confirmed=False,
        ))

        self.assertFalse(result.successful)

    def test_non_terminal_refused(self):
        with self.assertRaises(ValueError):
            validate(replace(
                self.result, state="running"
            ))

    def test_contradictory_evidence(self):
        with self.assertRaises(ValueError):
            validate(replace(
                self.result, state="failed"
            ))

    def test_invalid_measurement(self):
        for value in (-1, True, 512001, "512000"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate(replace(
                        self.result,
                        bytes_erased=value,
                    ))

    def test_invalid_duration(self):
        for value in (-1, float("nan"), float("inf")):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate(replace(
                        self.result,
                        elapsed=value,
                    ))

    def test_hdd_incomplete_refused(self):
        with self.assertRaises(ValueError):
            validate(PhysicalResult(
                technology="HDD",
                method="Overwrite",
                capacity=512000,
                state="completed",
                elapsed=10,
                native_return_code=None,
                completion_confirmed=True,
                verification_method="Full readback",
                bytes_erased=512000,
                bytes_verified=100,
                detail="",
            ))


class DispatchTests(PhysicalContractTests):

    def setUp(self):
        super().setUp()

        patches = (
            ("uid", dispatch.os, "geteuid", 0),
            ("live", dispatch, "live_environment", True),
            ("ata", dispatch, "execute_ata", self.native),
            ("nvme", dispatch, "execute_nvme", None),
            ("hdd", dispatch, "execute_hdd", None),
            ("guard", dispatch, "authorize_execution", None),
        )

        for name, module, attr, value in patches:
            patcher = patch.object(
                module, attr, return_value=value
            )
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def test_ata_dispatch(self):
        result = dispatch.execute(
            self.disk,
            expected_plan=self.plan,
        )

        self.assertTrue(result.successful)
        self.ata.assert_called_once()
        self.nvme.assert_not_called()
        self.hdd.assert_not_called()

    def test_root_required(self):
        self.uid.return_value = 1000

        with self.assertRaises(PermissionError):
            dispatch.execute(
                self.disk, expected_plan=self.plan
            )

        self.ata.assert_not_called()

    def test_live_required(self):
        self.live.return_value = False

        with self.assertRaises(PermissionError):
            dispatch.execute(
                self.disk, expected_plan=self.plan
            )

        self.ata.assert_not_called()

    def test_confirmation_required(self):
        with self.assertRaises(PermissionError):
            dispatch.execute(self.disk)

        self.ata.assert_not_called()

    def test_fixtures_refused(self):
        for disk in fixtures():
            with self.assertRaises(PermissionError):
                dispatch.execute(
                    disk, expected_plan=self.plan
                )

        self.ata.assert_not_called()
        self.hdd.assert_not_called()
        self.nvme.assert_not_called()

    def test_nvme_dispatch(self):
        disk = replace(
            self.disk,
            path="/dev/nvme0n1",
            major_minor="259:0",
            kind="NVMe",
            transport="nvme",
        )

        plan = NVMePlan(
            disk.path,
            "/dev/nvme0",
            1,
            disk.serial,
            disk.major_minor,
            disk.size,
            "NVMe Sanitize Block Erase",
        )

        self.nvme.return_value = NVMeResult(
            plan,
            NVMeState.COMPLETED,
            native_return_code=0,
            completion_confirmed=True,
            verification_method="Sanitize log",
        )

        result = dispatch.execute(
            disk, expected_plan=plan
        )

        self.assertTrue(result.successful)
        self.nvme.assert_called_once()
        self.ata.assert_not_called()

    def test_hdd_dispatch(self):
        disk = replace(self.disk, kind="HDD")

        self.hdd.return_value = Mock(
            state="completed",
            written=disk.size,
            verified=disk.size,
            elapsed=5,
            detail="Full readback",
        )

        result = dispatch.execute(disk)

        self.assertTrue(result.successful)
        self.assertEqual(
            result.bytes_verified, disk.size
        )
        self.guard.assert_called_once_with(disk)


if __name__ == "__main__":
    unittest.main()
