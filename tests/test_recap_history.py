"""Headless qualification of multisupport history."""

import sys
import unittest

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from history_view import (
    HistoryView,
    filter_recaps,
    recap_values,
    recap_tag,
    ISSUE_LABELS,
)


class RecapHistoryTests(unittest.TestCase):

    def setUp(self):
        self.entry = SimpleNamespace(
            recap_id="VANWA-RECAP-TEST",
            started_at=datetime(
                2026, 12, 22, 10, 30,
                tzinfo=timezone.utc,
            ),
            client="Société Alpha",
            technician="Éric",
            engine="Vanwa Eraser",
            engine_version="0.1.0-dev3",
            total=2,
            total_capacity_bytes=1500000000000,
            duration_seconds=90,
            exported=2,
            export_failed=0,
            technical_failure=0,
            cancelled=0,
            successful_intervention=True,
            simulation=True,
            supports=(
                SimpleNamespace(
                    manufacturer="Samsung",
                    model="980 PRO",
                    serial="NVME-ABC",
                    technology="NVMe",
                    transport="nvme",
                    method="Simulation",
                    technical_result="SIMULATION",
                    report_id="VANWA-TEST",
                ),
            ),
        )

    def test_columns(self):
        self.assertEqual(len(recap_values(self.entry)), 8)

    def test_date(self):
        self.assertEqual(
            recap_values(self.entry)[0],
            "22/12/2026 10:30",
        )

    def test_client(self):
        self.assertEqual(
            recap_values(self.entry)[1], "Société Alpha"
        )

    def test_technician(self):
        self.assertEqual(recap_values(self.entry)[2], "Éric")

    def test_total(self):
        self.assertEqual(recap_values(self.entry)[3], 2)

    def test_capacity_to(self):
        self.assertEqual(recap_values(self.entry)[4], "1.5 To")

    def test_capacity_go(self):
        self.entry.total_capacity_bytes = 500000000000
        self.assertEqual(recap_values(self.entry)[4], "500 Go")

    def test_duration(self):
        self.assertEqual(
            recap_values(self.entry)[5], "00 h 01 min 30 s"
        )

    def test_success(self):
        self.assertEqual(
            recap_values(self.entry)[6], "SIMULATION OK"
        )

    def test_physical_success_label(self):
        self.entry.simulation = False
        self.assertEqual(recap_values(self.entry)[6], "TRAITEMENT OK")

    def test_anomalies(self):
        self.entry.successful_intervention = False
        self.assertEqual(
            recap_values(self.entry)[6], "ANOMALIES"
        )

    def test_export_count(self):
        self.entry.exported = 1
        self.assertEqual(recap_values(self.entry)[7], "1/2")

    def test_empty_identity(self):
        self.entry.client = ""
        self.entry.technician = ""
        self.assertEqual(recap_values(self.entry)[1:3], ("—", "—"))

    def test_success_tag(self):
        self.assertEqual(recap_tag(self.entry), "success")

    def test_failure_tag(self):
        self.entry.successful_intervention = False
        self.assertEqual(recap_tag(self.entry), "failure")

    def test_all_recaps(self):
        self.assertEqual(
            filter_recaps((self.entry,)), (self.entry,)
        )

    def test_query(self):
        self.assertEqual(
            filter_recaps((self.entry,), query="alpha"),
            (self.entry,),
        )

    def test_technology(self):
        self.assertEqual(
            filter_recaps((self.entry,), technology="NVMe"),
            (self.entry,),
        )

    def test_excluded_technology(self):
        self.assertEqual(
            filter_recaps((self.entry,), technology="HDD"), ()
        )

    def test_success_filter(self):
        self.assertEqual(
            filter_recaps((self.entry,), result="SUCCÈS"),
            (self.entry,),
        )

    def test_anomaly_filter(self):
        self.assertEqual(
            filter_recaps((self.entry,), result="ANOMALIES"), ()
        )

    def test_export_failure_filter(self):
        self.entry.export_failed = 1
        self.entry.successful_intervention = False
        self.assertEqual(
            filter_recaps((self.entry,), result="ÉCHEC EXPORT"),
            (self.entry,),
        )

    def test_invalid_result(self):
        with self.assertRaises(ValueError):
            filter_recaps((self.entry,), result="UNKNOWN")

    def test_invalid_technology(self):
        with self.assertRaises(ValueError):
            filter_recaps((self.entry,), technology="USB")

    def test_invalid_period(self):
        with self.assertRaises(ValueError):
            filter_recaps(
                (self.entry,),
                start="2026-12-23",
                end="2026-12-22",
            )

    def test_date_filter(self):
        self.assertEqual(
            filter_recaps(
                (self.entry,),
                start="2026-12-22",
                end="2026-12-22",
            ),
            (self.entry,),
        )

    def test_issue_labels(self):
        for code in (
            "INVALID_RECAP",
            "DUPLICATE_RECAP_ID",
            "MISSING_REPORT_REFERENCE",
            "INCONSISTENT_REPORT_REFERENCE",
        ):
            self.assertIn(code, ISSUE_LABELS)

    def test_open_recap_enabled(self):
        view = SimpleNamespace(
            tabs=Mock(),
            recap_tab="recap",
            issue_tab="issue",
            open_button=Mock(),
        )
        view.tabs.select.return_value = "recap"

        HistoryView.update_open_button(view)

        view.open_button.configure.assert_called_once_with(
            state="normal"
        )

    def test_open_individual_enabled(self):
        view = SimpleNamespace(
            tabs=Mock(),
            recap_tab="recap",
            issue_tab="issue",
            open_button=Mock(),
        )
        view.tabs.select.return_value = "report"

        HistoryView.update_open_button(view)

        view.open_button.configure.assert_called_once_with(
            state="normal"
        )


if __name__ == "__main__":
    unittest.main()
