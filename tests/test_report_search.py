"""Search and filtering qualification."""

import sys
import unittest

from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "app"),
)

from report_index import ReportEntry
from report_search import normalize, search_reports


class ReportSearchTests(unittest.TestCase):

    def setUp(self):
        self.first = ReportEntry(
            path=Path("first.json"),
            report_id="VANWA-TEST-01",
            started_at=datetime(
                2026, 12, 22, 10,
                tzinfo=timezone.utc,
            ),
            ended_at=datetime(
                2026, 12, 22, 11,
                tzinfo=timezone.utc,
            ),
            manufacturer="Samsung",
            model="SSD 980 PRO",
            serial="NVME-ABC-123",
            capacity_bytes=1000000000000,
            technology="NVMe",
            transport="nvme",
            system_disk=True,
            method="Sanitize Block Erase",
            result="SIMULATION",
            client="Société Alpha",
            technician="Éric",
            engine="Vanwa Eraser",
            engine_version="0.1.0-dev3",
            simulation=True,
        )

        self.second = replace(
            self.first,
            path=Path("second.json"),
            report_id="TDE-TEST-02",
            started_at=datetime(
                2026, 12, 21, 10,
                tzinfo=timezone.utc,
            ),
            ended_at=datetime(
                2026, 12, 21, 11,
                tzinfo=timezone.utc,
            ),
            manufacturer="Seagate",
            model="BarraCuda",
            serial="HDD-DEF-456",
            technology="HDD",
            transport="sata",
            result="ÉCHEC",
            client="Entreprise Beta",
            technician="Julie",
        )

        self.reports = (self.first, self.second)

    def search(self, **filters):
        return search_reports(
            self.reports,
            **filters,
        )

    def test_normalize_accents(self):
        self.assertEqual(
            normalize("ÉCHEC"),
            "echec",
        )

    def test_normalize_spaces(self):
        self.assertEqual(
            normalize("  Société   Alpha  "),
            "societe alpha",
        )

    def test_empty_search(self):
        self.assertEqual(
            self.search(),
            self.reports,
        )

    def test_manufacturer(self):
        self.assertEqual(
            self.search(query="SAMSUNG"),
            (self.first,),
        )

    def test_model(self):
        self.assertEqual(
            self.search(query="980 pro"),
            (self.first,),
        )

    def test_identifier(self):
        self.assertEqual(
            self.search(query="tde-test"),
            (self.second,),
        )

    def test_partial_serial(self):
        self.assertEqual(
            self.search(serial="abc-123"),
            (self.first,),
        )

    def test_technology(self):
        self.assertEqual(
            self.search(technology="hdd"),
            (self.second,),
        )

    def test_exact_technology(self):
        self.assertEqual(
            self.search(technology="hd"),
            (),
        )

    def test_result(self):
        self.assertEqual(
            self.search(result="echec"),
            (self.second,),
        )

    def test_client(self):
        self.assertEqual(
            self.search(client="societe"),
            (self.first,),
        )

    def test_technician(self):
        self.assertEqual(
            self.search(technician="ERIC"),
            (self.first,),
        )

    def test_multiple_terms(self):
        self.assertEqual(
            self.search(query="samsung alpha eric"),
            (self.first,),
        )

    def test_multiple_terms_mismatch(self):
        self.assertEqual(
            self.search(query="samsung julie"),
            (),
        )

    def test_date_from(self):
        self.assertEqual(
            self.search(
                date_from=date(2026, 12, 22)
            ),
            (self.first,),
        )

    def test_date_to(self):
        self.assertEqual(
            self.search(
                date_to=date(2026, 12, 21)
            ),
            (self.second,),
        )

    def test_inclusive_date_range(self):
        self.assertEqual(
            self.search(
                date_from=date(2026, 12, 21),
                date_to=date(2026, 12, 22),
            ),
            self.reports,
        )

    def test_invalid_date_range(self):
        with self.assertRaises(ValueError):
            self.search(
                date_from=date(2026, 12, 22),
                date_to=date(2026, 12, 21),
            )

    def test_invalid_date_type(self):
        with self.assertRaises(TypeError):
            self.search(date_from="2026-12-22")

    def test_combined_filters(self):
        self.assertEqual(
            self.search(
                query="samsung",
                technology="nvme",
                result="simulation",
                client="alpha",
                technician="eric",
                serial="123",
                date_from=date(2026, 12, 22),
            ),
            (self.first,),
        )

    def test_conflicting_filters(self):
        self.assertEqual(
            self.search(
                technology="nvme",
                result="echec",
            ),
            (),
        )

    def test_no_match(self):
        self.assertEqual(
            self.search(query="inexistant"),
            (),
        )


if __name__ == "__main__":
    unittest.main()
