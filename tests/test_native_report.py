import sys
import unittest

from datetime import datetime, timezone, timedelta
from dataclasses import replace
from pathlib import Path
from copy import deepcopy

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from core import Disk, fixtures
from physical_result import PhysicalResult
from native_report import NATIVE_STATES
from report_schema import (
    create_report,
    validate_report,
    serialize_report,
    deserialize_report,
)
from live_admission import admissible


class NativeReportTests(unittest.TestCase):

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

        self.native = PhysicalResult(
            technology="SSD",
            method="ATA Sanitize Block Erase",
            capacity=self.disk.size,
            state="completed",
            elapsed=5,
            native_return_code=0,
            completion_confirmed=True,
            verification_method="Firmware status",
            bytes_erased=None,
            bytes_verified=None,
            detail="Completed",
        )

    def report(self, native=None):
        if native is None:
            native = self.native

        start = datetime.now(timezone.utc)

        return create_report(
            self.disk,
            False,
            {},
            start,
            start + timedelta(seconds=5),
            native.method,
            NATIVE_STATES[native.state],
            native.detail,
            native_metrics=native.to_dict(),
        )

    def test_native_report(self):
        report = self.report()
        self.assertFalse(report["simulation"])
        self.assertTrue(report["physical_verified"])

    def test_roundtrip(self):
        report = self.report()
        self.assertEqual(
            deserialize_report(serialize_report(report)),
            report,
        )

    def test_unknown_byte_count(self):
        metrics = self.report()["technical_metrics"]

        self.assertEqual(
            metrics["bytes_erased"],
            {"status": "unavailable", "value": None},
        )

    def test_unknown_percentage(self):
        metrics = self.report()["technical_metrics"]

        self.assertIsNone(metrics["percent_erased"]["value"])

    def test_unknown_state(self):
        report = self.report(replace(
            self.native,
            state="unknown",
            completion_confirmed=False,
        ))

        self.assertFalse(report["physical_verified"])

        self.assertEqual(
            report["operation"]["result"],
            "INDÉTERMINÉ",
        )

    def test_fake_success_refused(self):
        report = self.report()
        report["native_ssd_metrics"]["state"] = "unknown"

        with self.assertRaises(ValueError):
            validate_report(report)

    def test_fake_measurement_refused(self):
        report = self.report()

        report["technical_metrics"]["bytes_erased"] = {
            "status": "measured",
            "value": self.disk.size,
        }

        with self.assertRaises(ValueError):
            validate_report(report)

    def test_wrong_method_refused(self):
        report = self.report()
        report["operation"]["method"] = "Other method"

        with self.assertRaises(ValueError):
            validate_report(report)

    def test_simulation_flag_refused(self):
        report = self.report()
        report["simulation"] = True
        report["physical_verified"] = False

        with self.assertRaises(ValueError):
            validate_report(report)

    def test_nvme_report(self):
        self.disk = replace(
            self.disk,
            kind="NVMe",
            transport="nvme",
        )

        native = replace(
            self.native,
            technology="NVMe",
            method="NVMe Sanitize Block Erase",
        )

        self.assertTrue(
            self.report(native)["physical_verified"]
        )

    def test_native_admission(self):
        self.assertTrue(admissible(self.disk))

    def test_native_qualification_blocker(self):
        self.assertTrue(admissible(replace(
            self.disk,
            blocked="Commande native non qualifiée",
        )))

    def test_mounted_device_refused(self):
        self.assertFalse(admissible(replace(
            self.disk,
            blocked="Support monte",
        )))

    def test_usb_refused(self):
        self.assertFalse(admissible(replace(
            self.disk,
            transport="usb",
        )))

    def test_fixtures_refused(self):
        for disk in fixtures():
            self.assertFalse(admissible(disk))


if __name__ == "__main__":
    unittest.main()
