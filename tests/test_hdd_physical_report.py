import copy
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from report_schema import (
    create_report,
    validate_report,
    serialize_report,
    deserialize_report,
)


class PhysicalReportTests(unittest.TestCase):

    def report(self, state="completed"):
        disk = SimpleNamespace(
            brand="Seagate",
            model="Test HDD",
            serial="TEST-001",
            size=8192,
            kind="HDD",
            transport="sata",
        )

        now = datetime.now(timezone.utc)

        data = {
            "capacity": disk.size,
            "written": disk.size if state == "completed" else 4096,
            "verified": disk.size if state == "completed" else 0,
            "write_errors": int(state == "failed"),
            "sync_errors": 0,
            "verification_errors": 0,
            "elapsed": 2.0,
            "state": state,
            "detail": "Test automatise",
        }

        result = {
            "completed": "SUCCÈS",
            "failed": "ÉCHEC",
            "cancelled": "ANNULATION",
        }[state]

        return create_report(
            disk, False, {}, now, now,
            "Ecrasement integral et verification",
            result, data["detail"],
            physical_metrics=data,
        )

    def test_success(self):
        report = self.report()
        self.assertFalse(report["simulation"])
        self.assertTrue(report["physical_verified"])
        self.assertEqual(
            report["technical_metrics"]["bytes_erased"]["value"],
            8192,
        )

    def test_roundtrip(self):
        report = self.report()
        self.assertEqual(
            deserialize_report(serialize_report(report)),
            report,
        )

    def test_failure(self):
        report = self.report("failed")
        self.assertFalse(report["physical_verified"])
        self.assertEqual(report["operation"]["result"], "ÉCHEC")

    def test_cancelled(self):
        report = self.report("cancelled")
        self.assertFalse(report["physical_verified"])
        self.assertEqual(
            report["technical_metrics"]["percent_erased"]["value"],
            50,
        )

    def test_false_verification(self):
        report = self.report("failed")
        report["physical_verified"] = True
        with self.assertRaises(ValueError):
            validate_report(report)

    def test_false_success(self):
        report = self.report("cancelled")
        report["operation"]["result"] = "SUCCÈS"
        with self.assertRaises(ValueError):
            validate_report(report)

    def test_corrupted_counter(self):
        report = self.report()
        report["physical_hdd_metrics"]["verified"] = 4096
        with self.assertRaises(ValueError):
            validate_report(report)

    def test_corrupted_metric(self):
        report = self.report()
        report["technical_metrics"]["bytes_erased"]["value"] = 1
        with self.assertRaises(ValueError):
            validate_report(report)

    def test_simulation_confusion(self):
        report = self.report()
        report["simulation"] = True
        with self.assertRaises(ValueError):
            validate_report(report)

    def test_wrong_technology(self):
        report = self.report()
        report["support"]["technology"] = "SSD"
        with self.assertRaises(ValueError):
            validate_report(report)

    def test_wrong_transport(self):
        report = self.report()
        report["support"]["transport"] = "usb"
        with self.assertRaises(ValueError):
            validate_report(report)

    def test_legacy_schema(self):
        report = self.report()
        report["schema_version"] = 1
        with self.assertRaises(ValueError):
            validate_report(report)

    def test_missing_measurements(self):
        report = self.report()
        del report["physical_hdd_metrics"]
        with self.assertRaises(ValueError):
            validate_report(report)

    def test_virtual_physical_conflict(self):
        report = self.report()
        report["virtual_hdd_metrics"] = {}
        with self.assertRaises(ValueError):
            validate_report(report)


if __name__ == "__main__":
    unittest.main()
