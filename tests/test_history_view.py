"""Headless qualification of history presentation."""

import sys
import tempfile
import unittest

from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from history_view import (
    HistoryView,
    checked_path,
    filter_reports,
    parse_date,
    report_values,
    result_tag,
)

from report_index import ReportEntry
from dataclasses import replace
from ui import App


class HistoryViewTests(unittest.TestCase):

    def setUp(self):
        self.first = ReportEntry(
            path=Path("first.json"),
            report_id="VANWA-TEST-01",
            started_at=datetime(
                2026, 12, 22, 10, 30,
                tzinfo=timezone.utc,
            ),
            ended_at=datetime(
                2026, 12, 22, 11,
                tzinfo=timezone.utc,
            ),
            manufacturer="Samsung",
            model="SSD 980 PRO",
            serial="NVME-ABC",
            capacity_bytes=1000000000000,
            technology="NVMe",
            transport="nvme",
            system_disk=True,
            method="Simulation",
            result="SIMULATION",
            client="Société Alpha",
            technician="Éric",
            engine="Vanwa Eraser",
            engine_version="0.1.0-dev3",
            simulation=True,
        )

        self.second = replace(
            self.first,
            report_id="VANWA-TEST-02",
            model="BarraCuda",
            technology="HDD",
            result="ÉCHEC",
            serial="HDD-DEF",
        )

        self.reports = (self.first, self.second)

    def test_empty_date(self):
        self.assertIsNone(parse_date(""))

    def test_blank_date(self):
        self.assertIsNone(parse_date("   "))

    def test_valid_date(self):
        self.assertEqual(
            parse_date("2026-12-22"),
            date(2026, 12, 22),
        )

    def test_invalid_date(self):
        with self.assertRaises(ValueError):
            parse_date("2026-02-30")

    def test_french_date_rejected(self):
        with self.assertRaises(ValueError):
            parse_date("22/12/2026")

    def test_compact_date_rejected(self):
        with self.assertRaises(ValueError):
            parse_date("20261222")

    def test_all_reports(self):
        self.assertEqual(
            filter_reports(self.reports),
            self.reports,
        )

    def test_query(self):
        self.assertEqual(
            filter_reports(
                self.reports,
                query="980 pro",
            ),
            (self.first,),
        )

    def test_technology(self):
        self.assertEqual(
            filter_reports(
                self.reports,
                technology="HDD",
            ),
            (self.second,),
        )

    def test_result(self):
        self.assertEqual(
            filter_reports(
                self.reports,
                result="ÉCHEC",
            ),
            (self.second,),
        )

    def test_combined(self):
        self.assertEqual(
            filter_reports(
                self.reports,
                query="alpha",
                technology="NVMe",
                result="SIMULATION",
                start="2026-12-22",
                end="2026-12-22",
            ),
            (self.first,),
        )

    def test_invalid_period(self):
        with self.assertRaises(ValueError):
            filter_reports(
                self.reports,
                start="2026-12-23",
                end="2026-12-22",
            )

    def test_invalid_technology(self):
        with self.assertRaises(ValueError):
            filter_reports(
                self.reports,
                technology="USB",
            )

    def test_invalid_result(self):
        with self.assertRaises(ValueError):
            filter_reports(
                self.reports,
                result="SUCCESS",
            )

    def test_report_values(self):
        values = report_values(self.first)

        self.assertEqual(len(values), 8)
        self.assertEqual(values[0], "22/12/2026 10:30")
        self.assertEqual(values[2], "NVME-ABC")
        self.assertEqual(values[4], "1000 Go")
        self.assertEqual(values[5], "SIMULATION")

    def test_empty_intervention(self):
        values = report_values(
            replace(
                self.first,
                client="",
                technician="",
            )
        )

        self.assertEqual(values[-2:], ("—", "—"))

    def test_success_tag(self):
        self.assertEqual(
            result_tag("SIMULATION"), "success"
        )

    def test_failure_tag(self):
        self.assertEqual(
            result_tag("ÉCHEC"), "failure"
        )

    def test_cancelled_tag(self):
        self.assertEqual(
            result_tag("ANNULATION"), "cancelled"
        )

    def test_unknown_tag(self):
        self.assertEqual(
            result_tag("UNKNOWN"), "unknown"
        )

    def test_valid_path(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            directory = root / "2026-12-22"
            directory.mkdir()

            path = directory / "report.json"
            path.write_text("{}")

            self.assertEqual(
                checked_path(root, path, ".json"),
                path.resolve(),
            )

    def test_wrong_extension(self):
        with self.assertRaises(ValueError):
            checked_path(
                Path("/reports"),
                Path("/reports/date/report.exe"),
                ".pdf",
            )

    def test_outside_root(self):
        with self.assertRaises(ValueError):
            checked_path(
                Path("/reports"),
                Path("/other/date/report.json"),
                ".json",
            )

    def test_parent_traversal(self):
        with self.assertRaises(ValueError):
            checked_path(
                Path("/reports"),
                Path("/reports/../report.json"),
                ".json",
            )

    def test_symbolic_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            directory = root / "2026-12-22"
            directory.mkdir()

            path = directory / "report.json"
            path.write_text("{}")

            alias = directory / "alias.json"
            alias.symlink_to(path)

            with self.assertRaises(OSError):
                checked_path(root, alias, ".json")

    def test_symbolic_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            directory = root / "2026-12-22"
            directory.mkdir()

            path = directory / "report.json"
            path.write_text("{}")

            alias = root / "2026-12-21"
            alias.symlink_to(
                directory,
                target_is_directory=True,
            )

            with self.assertRaises(OSError):
                checked_path(
                    root,
                    alias / "report.json",
                    ".json",
                )

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            directory = root / "2026-12-22"
            directory.mkdir()

            with self.assertRaises(OSError):
                checked_path(
                    root,
                    directory / "missing.json",
                    ".json",
                )

    def test_history_integration(self):
        app = SimpleNamespace(
            running=False,
            shutdown_pending=False,
            clear=Mock(),
        )

        with patch("ui.HistoryView") as view:
            App.history(app)

        app.clear.assert_called_once()
        view.assert_called_once_with(app)

    def test_history_blocked_during_operation(self):
        app = SimpleNamespace(
            running=True,
            shutdown_pending=False,
            clear=Mock(),
        )

        with patch("ui.HistoryView") as view:
            App.history(app)

        app.clear.assert_not_called()
        view.assert_not_called()

    def test_history_blocked_during_shutdown(self):
        app = SimpleNamespace(
            running=False,
            shutdown_pending=True,
            clear=Mock(),
        )

        with patch("ui.HistoryView") as view:
            App.history(app)

        view.assert_not_called()

    def test_reset_filters(self):
        view = SimpleNamespace(
            query=Mock(),
            technology=Mock(),
            result=Mock(),
            start=Mock(),
            end=Mock(),
            apply_filters=Mock(),
        )

        HistoryView.reset_filters(view)

        view.query.set.assert_called_once_with("")
        view.technology.set.assert_called_once_with("Toutes")
        view.result.set.assert_called_once_with("Tous")
        view.start.set.assert_called_once_with("")
        view.end.set.assert_called_once_with("")
        view.apply_filters.assert_called_once()


if __name__ == "__main__":
    unittest.main()
