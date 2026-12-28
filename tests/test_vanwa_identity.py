import copy
import re
import sys
import unittest

from datetime import datetime, timezone, timedelta
from pathlib import Path

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "app")
)

from identity import (
    APP_NAME,
    ERASER_NAME,
    MANAGER_NAME,
    VERSION,
    CHECKPOINT,
    PUBLISHER,
)

from core import fixtures, new_id

from report_schema import (
    create_report,
    validate_report,
    serialize_report,
    deserialize_report,
)


class VanwaIdentityTests(unittest.TestCase):

    def report(self):
        start = datetime.now(timezone.utc)

        return create_report(
            fixtures()[1],
            False,
            {},
            start,
            start + timedelta(seconds=10),
            "Ecrasement simule",
            "SIMULATION",
            "Aucun effacement physique",
        )

    def legacy_report(self):
        report = self.report()

        report["report_id"] = (
            report["report_id"].replace(
                "VANWA-", "TDE-", 1
            )
        )

        report["engine"]["name"] = (
            "Thorinux Disk Eraser"
        )

        return report

    def test_identity(self):
        self.assertEqual(APP_NAME, "Vanwa")
        self.assertEqual(ERASER_NAME, "Vanwa Eraser")
        self.assertEqual(MANAGER_NAME, "Vanwa Manager")
        self.assertEqual(PUBLISHER, "Thorinux Systems")
        self.assertEqual(VERSION, "0.1.0-dev12")
        self.assertEqual(CHECKPOINT, "P08.5bis")

    def test_new_identifier(self):
        self.assertRegex(
            new_id(),
            r"^VANWA-[0-9]{8}-[0-9A-F]{32}$"
        )

    def test_new_report_identity(self):
        report = self.report()
        self.assertEqual(
            report["engine"]["name"],
            ERASER_NAME,
        )
        self.assertTrue(
            report["report_id"].startswith("VANWA-")
        )

    def test_legacy_report(self):
        report = self.legacy_report()
        self.assertEqual(
            validate_report(report),
            report,
        )

    def test_legacy_roundtrip(self):
        report = self.legacy_report()
        original = copy.deepcopy(report)

        restored = deserialize_report(
            serialize_report(report)
        )

        self.assertEqual(restored, original)
        self.assertEqual(report, original)

    def test_invalid_identifier(self):
        for ident in (
            "VANWA-",
            "VANWA-20261222-invalid",
            "VANWA-../report",
            "UNKNOWN-20261222-" + "A" * 32,
        ):
            with self.subTest(ident=ident):
                report = self.report()
                report["report_id"] = ident

                with self.assertRaises(ValueError):
                    validate_report(report)

    def test_mixed_identity_rejected(self):
        report = self.report()

        report["engine"]["name"] = (
            "Thorinux Disk Eraser"
        )

        with self.assertRaises(ValueError):
            validate_report(report)

        report = self.legacy_report()
        report["engine"]["name"] = ERASER_NAME

        with self.assertRaises(ValueError):
            validate_report(report)

    def test_simulation_protection(self):
        for factory in (
            self.report,
            self.legacy_report,
        ):
            report = factory()

            self.assertTrue(report["simulation"])
            self.assertFalse(report["physical_verified"])

            report["simulation"] = False

            with self.assertRaises(ValueError):
                validate_report(report)


if __name__ == "__main__":
    unittest.main()
