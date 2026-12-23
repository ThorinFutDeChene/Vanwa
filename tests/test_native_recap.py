import sys
import unittest

from pathlib import Path
from dataclasses import replace
from datetime import datetime, timezone, timedelta
from copy import deepcopy

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from core import Disk
from physical_result import PhysicalResult
from native_report import NATIVE_STATES
from report_schema import create_report, serialize_report
from report_detail import build_sections
from operation_report import OperationReport
from recap_bridge import build_support
from recap_schema import (
    create_recap,
    validate_recap,
    serialize_recap,
    deserialize_recap,
)


class NativeRecapTests(unittest.TestCase):

    def setUp(self):
        self.start = datetime.now(timezone.utc)
        self.end = self.start + timedelta(seconds=10)

        self.disk = Disk(
            "/dev/sdb",
            "Crucial",
            "MX500",
            "TEST-SATA",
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

    def report(self, disk=None, native=None):
        disk = disk or self.disk
        native = native or self.native

        return create_report(
            disk,
            False,
            {},
            self.start,
            self.end,
            native.method,
            NATIVE_STATES[native.state],
            native.detail,
            native_metrics=native.to_dict(),
        )

    def support(self, disk=None, native=None, exported=True):
        disk = disk or self.disk
        native = native or self.native

        report = self.report(disk, native)

        outcome = OperationReport(
            technical_result=NATIVE_STATES[native.state],
            technical_detail=native.detail,
            method=native.method,
            path=(
                Path(report["report_id"] + ".json")
                if exported else None
            ),
            export_error="" if exported else "Storage error",
            payload=serialize_report(report).encode("utf-8"),
        )

        return build_support(disk, outcome, False)

    def second_support(self):
        disk = replace(
            self.disk,
            path="/dev/nvme0n1",
            serial="TEST-NVME",
            kind="NVMe",
            transport="nvme",
            major_minor="259:0",
        )

        native = replace(
            self.native,
            technology="NVMe",
            method="NVMe Sanitize Block Erase",
        )

        return self.support(disk, native)

    def recap(self, first=None, second=None):
        return create_recap(
            [
                first if first is not None else self.support(),
                second if second is not None else self.second_support(),
            ],
            self.start,
            self.end,
        )

    def test_native_payload_preserved(self):
        support = self.support()

        self.assertIn("native_ssd_metrics", support)
        self.assertNotIn("physical_hdd_metrics", support)

    def test_mixed_sata_nvme(self):
        recap = self.recap()

        self.assertFalse(recap["simulation"])
        self.assertTrue(recap["physical_verified"])

        self.assertEqual(
            recap["counts"]["successful"], 2
        )

    def test_recap_roundtrip(self):
        recap = self.recap()

        self.assertEqual(
            deserialize_recap(serialize_recap(recap)),
            recap,
        )

    def test_unknown_result(self):
        native = replace(
            self.native,
            state="unknown",
            completion_confirmed=False,
        )

        recap = self.recap(
            first=self.support(native=native)
        )

        self.assertFalse(recap["physical_verified"])
        self.assertFalse(recap["simulation"])

        self.assertEqual(
            recap["supports"][0]["technical_result"],
            "INDÉTERMINÉ",
        )

        self.assertEqual(
            recap["counts"]["successful"], 1
        )

        self.assertEqual(
            recap["counts"]["technical_failure"], 1
        )

    def test_export_failure(self):
        recap = self.recap(
            first=self.support(exported=False)
        )

        self.assertFalse(recap["physical_verified"])

        self.assertEqual(
            recap["counts"]["export_failed"], 1
        )

    def test_false_verification_refused(self):
        recap = self.recap()
        recap["physical_verified"] = False

        with self.assertRaises(ValueError):
            validate_recap(recap)

    def test_false_simulation_refused(self):
        recap = self.recap()
        recap["simulation"] = True

        with self.assertRaises(ValueError):
            validate_recap(recap)

    def test_missing_native_evidence(self):
        recap = self.recap()

        del recap["supports"][0]["native_ssd_metrics"]

        with self.assertRaises(ValueError):
            validate_recap(recap)

    def test_conflicting_native_evidence(self):
        recap = self.recap()

        recap["supports"][0]["physical_hdd_metrics"] = {}

        with self.assertRaises(ValueError):
            validate_recap(recap)

    def test_method_mismatch(self):
        recap = self.recap()
        recap["supports"][0]["method"] = "Other method"

        with self.assertRaises(ValueError):
            validate_recap(recap)

    def test_physical_report_display(self):
        sections = build_sections(self.report())

        rows = {
            label: value
            for title, entries in sections
            for label, value in entries
        }

        self.assertEqual(rows["Simulation"], "Non")

        self.assertEqual(
            rows["Effacement physique vérifié"],
            "Oui",
        )

        self.assertEqual(
            rows["Méthode physique"],
            self.native.method,
        )

        self.assertNotIn("Méthode simulée", rows)

    def test_unknown_report_display(self):
        native = replace(
            self.native,
            state="unknown",
            completion_confirmed=False,
        )

        rows = {
            label: value
            for title, entries in build_sections(
                self.report(native=native)
            )
            for label, value in entries
        }

        self.assertEqual(
            rows["Effacement physique vérifié"],
            "Non",
        )

        self.assertEqual(
            rows["Résultat technique"],
            "INDÉTERMINÉ",
        )


if __name__ == "__main__":
    unittest.main()
