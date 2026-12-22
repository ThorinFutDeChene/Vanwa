"""Non-destructive multisupport schema tests."""

import sys
import unittest

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from recap_schema import (
    create_recap,
    validate_recap,
    serialize_recap,
    deserialize_recap,
)


class RecapSchemaTests(unittest.TestCase):

    def setUp(self):
        self.start = datetime.now(timezone.utc)
        self.end = self.start + timedelta(seconds=42)

        self.supports = [
            self.support("A", True),
            self.support("B", False),
        ]

        self.recap = self.create()

    def support(self, ident, primary=False):
        return {
            "manufacturer": "Fabricant test",
            "model": "Disque test",
            "serial": f"TEST-{ident}",
            "technology": "HDD",
            "transport": "sata",
            "capacity_bytes": 1000000000,
            "system_disk": primary,
            "method": "Simulation",
            "technical_result": "SIMULATION",
            "technical_detail": "Vérification simulée",
            "exported": True,
            "export_error": "",
            "report_id": (
                f"VANWA-{self.start:%Y%m%d}-"
                + ident * 32
            ),
        }

    def create(self):
        return create_recap(
            self.supports,
            self.start,
            self.end,
            "Client test",
            "Technicien test",
        )

    def invalid(self, change):
        recap = deepcopy(self.recap)
        change(recap)

        with self.assertRaises(ValueError):
            validate_recap(recap)

    def test_valid(self):
        self.assertEqual(
            validate_recap(self.recap), self.recap
        )

    def test_roundtrip(self):
        self.assertEqual(
            deserialize_recap(serialize_recap(self.recap)),
            self.recap,
        )

    def test_schema_version(self):
        self.assertEqual(self.recap["schema_version"], 1)

    def test_document_type(self):
        self.assertEqual(
            self.recap["document_type"],
            "disk_erasure_recap",
        )

    def test_unique_id(self):
        self.assertNotEqual(
            self.recap["recap_id"],
            self.create()["recap_id"],
        )

    def test_simulation(self):
        self.assertIs(self.recap["simulation"], True)

    def test_physical_verified(self):
        self.assertIs(self.recap["physical_verified"], False)

    def test_success_count(self):
        self.assertEqual(
            self.recap["counts"]["successful"], 2
        )

    def test_total_count(self):
        self.assertEqual(self.recap["counts"]["total"], 2)

    def test_duration(self):
        self.assertEqual(
            self.recap["operation"]["duration_seconds"], 42
        )

    def test_failure(self):
        self.supports[0]["technical_result"] = "ÉCHEC"
        counts = self.create()["counts"]

        self.assertEqual(counts["technical_failure"], 1)
        self.assertEqual(counts["successful"], 1)
        self.assertEqual(counts["exported"], 2)

    def test_cancellation(self):
        self.supports[0]["technical_result"] = "ANNULATION"
        counts = self.create()["counts"]

        self.assertEqual(counts["cancelled"], 1)
        self.assertEqual(counts["successful"], 1)

    def test_export_failure(self):
        self.supports[0].update(
            exported=False,
            export_error="Stockage indisponible",
            report_id=None,
        )

        counts = self.create()["counts"]

        self.assertEqual(counts["technical_success"], 2)
        self.assertEqual(counts["export_failed"], 1)
        self.assertEqual(counts["successful"], 1)

    def test_all_exports_failed(self):
        for support in self.supports:
            support.update(
                exported=False,
                export_error="Stockage indisponible",
                report_id=None,
            )

        counts = self.create()["counts"]

        self.assertEqual(counts["export_failed"], 2)
        self.assertEqual(counts["successful"], 0)

    def test_single_support_rejected(self):
        self.supports.pop()

        with self.assertRaises(ValueError):
            self.create()

    def test_empty_rejected(self):
        self.supports.clear()

        with self.assertRaises(ValueError):
            self.create()

    def test_duplicate_reference(self):
        self.invalid(
            lambda r: r["supports"][1].update(
                report_id=r["supports"][0]["report_id"]
            )
        )

    def test_multiple_primary(self):
        self.invalid(
            lambda r: r["supports"][1].update(
                system_disk=True
            )
        )

    def test_invalid_reference(self):
        self.invalid(
            lambda r: r["supports"][0].update(
                report_id="../invalid.json"
            )
        )

    def test_missing_reference(self):
        self.invalid(
            lambda r: r["supports"][0].update(
                report_id=None
            )
        )

    def test_false_export_error(self):
        self.invalid(
            lambda r: r["supports"][0].update(
                export_error="Erreur"
            )
        )

    def test_missing_export_error(self):
        self.invalid(
            lambda r: r["supports"][0].update(
                exported=False,
                report_id=None,
            )
        )

    def test_failed_export_with_reference(self):
        self.invalid(
            lambda r: r["supports"][0].update(
                exported=False,
                export_error="Erreur",
            )
        )

    def test_invalid_capacity(self):
        self.invalid(
            lambda r: r["supports"][0].update(
                capacity_bytes=-1
            )
        )

    def test_invalid_result(self):
        self.invalid(
            lambda r: r["supports"][0].update(
                technical_result="SUCCÈS"
            )
        )

    def test_inconsistent_counts(self):
        self.invalid(
            lambda r: r["counts"].update(successful=99)
        )

    def test_boolean_count(self):
        self.invalid(
            lambda r: r["counts"].update(
                export_failed=False
            )
        )

    def test_real_claim_rejected(self):
        self.invalid(
            lambda r: r.update(simulation=False)
        )

    def test_physical_claim_rejected(self):
        self.invalid(
            lambda r: r.update(physical_verified=True)
        )

    def test_invalid_duration(self):
        self.invalid(
            lambda r: r["operation"].update(
                duration_seconds=-1
            )
        )

    def test_invalid_schema(self):
        self.invalid(
            lambda r: r.update(schema_version=999)
        )

    def test_invalid_engine(self):
        self.invalid(
            lambda r: r["engine"].update(name="Autre")
        )

    def test_missing_field(self):
        self.invalid(
            lambda r: r["supports"][0].pop("serial")
        )

    def test_invalid_json(self):
        with self.assertRaises(ValueError):
            deserialize_recap("{invalid")

    def test_unicode(self):
        self.assertIn(
            "Vérification simulée",
            serialize_recap(self.recap),
        )

    def test_no_branding(self):
        for key in ("company", "logo", "color", "footer"):
            self.assertNotIn(key, self.recap)


if __name__ == "__main__":
    unittest.main()
