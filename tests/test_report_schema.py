import sys
import unittest
from copy import deepcopy
from datetime import timedelta
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from core import fixtures, now
from recipe_bridge import method_label
from report_schema import (
    create_report,
    validate_report,
    serialize_report,
    deserialize_report,
)


class ReportSchemaTests(unittest.TestCase):

    def setUp(self):
        self.disk = fixtures()[0]
        self.start = now()

        self.report = create_report(
            self.disk,
            True,
            {
                "Marque": "Lenovo",
                "Modèle": "ThinkPad",
                "N° de série": "PC-TEST",
            },
            self.start,
            self.start + timedelta(seconds=42),
            method_label(self.disk),
            "SIMULATION",
            "Vérification simulée",
            "Client exemple",
            "Technicien exemple",
        )

    def test_uuid_snapshot_roundtrip(self):
        from computer_identity import capture_identity, identity_for_support
        ident = "12345678-1234-4321-8765-123456789abc"
        for primary in (True, False):
            with self.subTest(primary=primary):
                snapshot = capture_identity(True, {self.disk.path: primary},
                                            lambda: {"UUID système": ident})
                report = create_report(self.disk, primary,
                    identity_for_support(snapshot, primary), self.start, self.start,
                    "Simulation", "SIMULATION", "Test")
                metric = deserialize_report(serialize_report(report))["technical_metrics"]["system_uuid"]
                self.assertEqual(metric, {"status": "measured", "value": ident}
                    if primary else {"status": "not_applicable", "value": None})

    def test_uuid_invalid_values(self):
        for ident in ("", "unknown", "00000000-0000-0000-0000-000000000000",
                      "ffffffff-ffff-ffff-ffff-ffffffffffff"):
            with self.subTest(ident=ident):
                report = create_report(self.disk, True, {"UUID système": ident},
                    self.start, self.start, "Simulation", "SIMULATION", "Test")
                self.assertEqual(report["technical_metrics"]["system_uuid"],
                                 {"status": "unavailable", "value": None})

    def test_valid_report(self):
        self.assertEqual(
            validate_report(self.report),
            self.report,
        )

    def test_roundtrip(self):
        self.assertEqual(
            deserialize_report(
                serialize_report(self.report)
            ),
            self.report,
        )

    def test_schema_version(self):
        self.assertEqual(
            self.report["schema_version"], 2
        )

    def test_legacy_v1_roundtrip(self):
        self.report["schema_version"] = 1
        del self.report["technical_metrics"]
        self.assertEqual(deserialize_report(serialize_report(self.report)), self.report)

    def test_v2_missing_metrics(self):
        del self.report["technical_metrics"]
        with self.assertRaises(ValueError):
            validate_report(self.report)

    def test_v2_no_fictitious_physical_measurement(self):
        self.report["technical_metrics"]["bytes_erased"] = {
            "status": "measured", "value": self.disk.size,
        }
        with self.assertRaises(ValueError):
            validate_report(self.report)

    def test_v2_unknown_not_zero(self):
        self.assertEqual(self.report["technical_metrics"]["write_errors"],
                         {"status": "unavailable", "value": None})

    def test_v2_capacity_consistency(self):
        self.report["technical_metrics"]["apparent_capacity_bytes"]["value"] += 1
        with self.assertRaises(ValueError):
            validate_report(self.report)

    def test_simulation(self):
        self.assertIs(
            self.report["simulation"], True
        )

    def test_physical_verification(self):
        self.assertIs(
            self.report["physical_verified"], False
        )

    def test_physical_claim_rejected(self):
        self.report["physical_verified"] = True

        with self.assertRaises(ValueError):
            validate_report(self.report)

    def test_real_report_rejected(self):
        self.report["simulation"] = False

        with self.assertRaises(ValueError):
            validate_report(self.report)

    def test_serial(self):
        self.assertEqual(
            self.report["support"]["serial"],
            self.disk.serial,
        )

    def test_capacity(self):
        self.assertEqual(
            self.report["support"]["capacity_bytes"],
            self.disk.size,
        )

    def test_method(self):
        self.assertEqual(
            self.report["operation"]["method"],
            method_label(self.disk),
        )

    def test_duration(self):
        self.assertEqual(
            self.report["operation"]["duration_seconds"],
            42,
        )

    def test_primary_computer(self):
        self.assertEqual(
            self.report["computer"]["N° de série"],
            "PC-TEST",
        )

    def test_secondary_computer_absent(self):
        report = create_report(
            self.disk,
            False,
            {"Marque": "Lenovo"},
            self.start,
            self.start,
            method_label(self.disk),
            "SIMULATION",
            "Simulation uniquement",
        )

        self.assertIsNone(report["computer"])

    def test_secondary_computer_rejected(self):
        self.report["support"]["system_disk"] = False

        with self.assertRaises(ValueError):
            validate_report(self.report)

    def test_unknown_pc_fields(self):
        report = create_report(
            self.disk,
            True,
            {},
            self.start,
            self.start,
            method_label(self.disk),
            "SIMULATION",
            "Simulation uniquement",
        )

        self.assertEqual(
            report["computer"]["N° de série"],
            "Non disponible",
        )

    def test_failure_result(self):
        self.report["operation"]["result"] = "ÉCHEC"
        validate_report(self.report)

    def test_cancel_result(self):
        self.report["operation"]["result"] = "ANNULATION"
        validate_report(self.report)

    def test_unknown_result(self):
        self.report["operation"]["result"] = "SUCCÈS"

        with self.assertRaises(ValueError):
            validate_report(self.report)

    def test_invalid_capacity(self):
        self.report["support"]["capacity_bytes"] = -1

        with self.assertRaises(ValueError):
            validate_report(self.report)

    def test_invalid_duration(self):
        self.report["operation"]["duration_seconds"] = 99

        with self.assertRaises(ValueError):
            validate_report(self.report)

    def test_incompatible_schema(self):
        self.report["schema_version"] = 999

        with self.assertRaises(ValueError):
            validate_report(self.report)

    def test_missing_field(self):
        del self.report["support"]["serial"]

        with self.assertRaises(ValueError):
            validate_report(self.report)

    def test_invalid_json(self):
        with self.assertRaises(ValueError):
            deserialize_report("{invalid")

    def test_no_company_branding(self):
        for key in (
            "company",
            "logo",
            "color",
            "footer",
        ):
            self.assertNotIn(key, self.report)

    def test_unicode(self):
        text = serialize_report(self.report)
        self.assertIn("Vérification simulée", text)

    def test_unique_id(self):
        other = create_report(
            self.disk,
            False,
            {},
            self.start,
            self.start,
            method_label(self.disk),
            "SIMULATION",
            "Simulation uniquement",
        )

        self.assertNotEqual(
            self.report["report_id"],
            other["report_id"],
        )


if __name__ == "__main__":
    unittest.main()
