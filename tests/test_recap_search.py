"""Qualification of multisupport search."""

import sys
import unittest

from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "app"),
)

from recap_search import normalize, search_recaps


def support(brand, model, serial, technology, report_id):
    return SimpleNamespace(
        manufacturer=brand,
        model=model,
        serial=serial,
        technology=technology,
        transport="sata",
        method="Simulation",
        technical_result="SIMULATION",
        report_id=report_id,
    )


def entry(identifier, day, client, technician,
          supports, failure=0, cancelled=0, export_failed=0):

    return SimpleNamespace(
        recap_id=identifier,
        started_at=datetime(
            2026, 12, day, 10,
            tzinfo=timezone.utc,
        ),
        client=client,
        technician=technician,
        engine="Vanwa Eraser",
        engine_version="0.1.0-dev3",
        supports=tuple(supports),
        technical_failure=failure,
        cancelled=cancelled,
        export_failed=export_failed,
        successful_intervention=not (
            failure or cancelled or export_failed
        ),
    )


class RecapSearchTests(unittest.TestCase):

    def setUp(self):
        self.a = entry(
            "VANWA-RECAP-ALPHA", 22,
            "Societe Éléonore", "Rémi",
            (
                support(
                    "Samsung", "980 PRO",
                    "NVME-001", "NVMe", "REPORT-001",
                ),
                support(
                    "Seagate", "BarraCuda",
                    "HDD-002", "HDD", "REPORT-002",
                ),
            ),
        )

        self.b = entry(
            "VANWA-RECAP-BETA", 21,
            "Entreprise Beta", "Julie",
            (
                support(
                    "Crucial", "MX500",
                    "SSD-003", "SSD", "REPORT-003",
                ),
                support(
                    "Western Digital", "Blue",
                    "HDD-004", "HDD", None,
                ),
            ),
            export_failed=1,
        )

        self.c = entry(
            "VANWA-RECAP-GAMMA", 20,
            "Entreprise Gamma", "Julie",
            self.a.supports,
            failure=1,
        )

        self.d = entry(
            "VANWA-RECAP-DELTA", 19,
            "Entreprise Delta", "Rémi",
            self.b.supports,
            cancelled=1,
        )

        self.entries = (
            self.a, self.b, self.c, self.d
        )

    def search(self, **kwargs):
        return search_recaps(self.entries, **kwargs)

    def test_empty_search(self):
        self.assertEqual(self.search(), self.entries)

    def test_empty_index(self):
        self.assertEqual(search_recaps(()), ())

    def test_normalize(self):
        self.assertEqual(
            normalize("  ÉLÉONORE   Rémi "),
            "eleonore remi",
        )

    def test_recap_identifier(self):
        self.assertEqual(
            self.search(query="recap-alpha"),
            (self.a,),
        )

    def test_report_identifier(self):
        self.assertEqual(
            self.search(query="report-001"),
            (self.a, self.c),
        )

    def test_manufacturer(self):
        self.assertEqual(
            self.search(query="Samsung"),
            (self.a, self.c),
        )

    def test_model(self):
        self.assertEqual(
            self.search(query="MX500"),
            (self.b, self.d),
        )

    def test_serial(self):
        self.assertEqual(
            self.search(serial="NVME-001"),
            (self.a, self.c),
        )

    def test_partial_serial(self):
        self.assertEqual(
            self.search(serial="003"),
            (self.b, self.d),
        )

    def test_client(self):
        self.assertEqual(
            self.search(client="eleonore"),
            (self.a,),
        )

    def test_technician(self):
        self.assertEqual(
            self.search(technician="remi"),
            (self.a, self.d),
        )

    def test_nvme(self):
        self.assertEqual(
            self.search(technology="NVMe"),
            (self.a, self.c),
        )

    def test_ssd(self):
        self.assertEqual(
            self.search(technology="SSD"),
            (self.b, self.d),
        )

    def test_hdd(self):
        self.assertEqual(
            self.search(technology="HDD"),
            self.entries,
        )

    def test_same_support(self):
        self.assertEqual(
            self.search(
                serial="NVME-001",
                technology="HDD",
            ),
            (),
        )

    def test_matching_support(self):
        self.assertEqual(
            self.search(
                serial="NVME-001",
                technology="NVMe",
            ),
            (self.a, self.c),
        )

    def test_success(self):
        self.assertEqual(
            self.search(status="Succès"),
            (self.a,),
        )

    def test_anomalies(self):
        self.assertEqual(
            self.search(status="Anomalies"),
            (self.b, self.c, self.d),
        )

    def test_technical_failure(self):
        self.assertEqual(
            self.search(status="Échec technique"),
            (self.c,),
        )

    def test_export_failure(self):
        self.assertEqual(
            self.search(status="Échec export"),
            (self.b,),
        )

    def test_cancellation(self):
        self.assertEqual(
            self.search(status="Annulation"),
            (self.d,),
        )

    def test_date_from(self):
        self.assertEqual(
            self.search(date_from=date(2026, 12, 21)),
            (self.a, self.b),
        )

    def test_date_to(self):
        self.assertEqual(
            self.search(date_to=date(2026, 12, 20)),
            (self.c, self.d),
        )

    def test_inclusive_dates(self):
        self.assertEqual(
            self.search(
                date_from=date(2026, 12, 21),
                date_to=date(2026, 12, 21),
            ),
            (self.b,),
        )

    def test_invalid_dates(self):
        with self.assertRaises(ValueError):
            self.search(
                date_from=date(2026, 12, 22),
                date_to=date(2026, 12, 19),
            )

    def test_invalid_date_type(self):
        with self.assertRaises(ValueError):
            self.search(date_from="2026-12-22")

    def test_invalid_status(self):
        with self.assertRaises(ValueError):
            self.search(status="INCONNU")

    def test_invalid_technology(self):
        with self.assertRaises(ValueError):
            self.search(technology="INCONNUE")

    def test_combined_filters(self):
        self.assertEqual(
            self.search(
                query="Samsung Seagate",
                client="eleonore",
                technician="remi",
                technology="NVMe",
                status="Succès",
                date_from=date(2026, 12, 22),
            ),
            (self.a,),
        )

    def test_multiple_terms(self):
        self.assertEqual(
            self.search(query="Samsung BarraCuda"),
            (self.a, self.c),
        )

    def test_conflicting_filters(self):
        self.assertEqual(
            self.search(
                client="Beta",
                status="Succès",
            ),
            (),
        )

    def test_order_preserved(self):
        self.assertEqual(
            search_recaps((self.d, self.a, self.b)),
            (self.d, self.a, self.b),
        )


if __name__ == "__main__":
    unittest.main()
