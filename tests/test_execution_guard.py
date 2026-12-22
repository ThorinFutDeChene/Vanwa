"""Qualification of independent execution authorization."""

import sys
import unittest

from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from core import fixtures
from execution_guard import authorize_execution


class ExecutionGuardTests(unittest.TestCase):

    def setUp(self):
        self.fixture = fixtures()[0]

        self.disk = replace(
            self.fixture,
            path="/dev/test-disk",
            major_minor="259:99",
            serial="REAL-TEST-001",
            blocked="",
        )

    def authorize(self, inventory, disk=None):
        with patch(
            "execution_guard.discover",
            return_value=inventory,
        ):
            authorize_execution(
                self.disk if disk is None else disk
            )

    def test_known_fixture(self):
        with patch(
            "execution_guard.live_environment",
            return_value=False,
        ):
            authorize_execution(self.fixture)

    def test_live_fixture_rejected(self):
        with (
            patch(
                "execution_guard.live_environment",
                return_value=True,
            ),
            patch(
                "execution_guard.discover",
            ) as discover,
        ):
            with self.assertRaises(PermissionError):
                authorize_execution(self.fixture)

            discover.assert_not_called()

    def test_unknown_environment_rejects_fixture(self):
        with patch(
            "execution_guard.live_environment",
            side_effect=OSError("Lecture impossible"),
        ):
            with self.assertRaises(PermissionError):
                authorize_execution(self.fixture)

    def test_known_real_disk(self):
        self.authorize([self.disk])

    def test_missing_disk(self):
        with self.assertRaises(PermissionError):
            self.authorize([])

    def test_protected_vanwa_removed_from_inventory(self):
        with self.assertRaises(PermissionError):
            self.authorize([])

    def test_ambiguous_identity(self):
        with self.assertRaises(PermissionError):
            self.authorize([self.disk, self.disk])

    def test_blocked_selection(self):
        with self.assertRaises(PermissionError):
            self.authorize(
                [self.disk],
                replace(self.disk, blocked="Monté"),
            )

    def test_newly_blocked_disk(self):
        with self.assertRaises(PermissionError):
            self.authorize([
                replace(self.disk, blocked="Monté")
            ])

    def test_usb_rejected(self):
        with self.assertRaises(PermissionError):
            self.authorize(
                [],
                replace(self.disk, transport="usb"),
            )

    def test_usb_case_insensitive(self):
        with self.assertRaises(PermissionError):
            self.authorize(
                [],
                replace(self.disk, transport="USB"),
            )

    def test_changed_path(self):
        with self.assertRaises(PermissionError):
            self.authorize([
                replace(self.disk, path="/dev/other")
            ])

    def test_changed_device_id(self):
        with self.assertRaises(PermissionError):
            self.authorize([
                replace(self.disk, major_minor="8:16")
            ])

    def test_changed_serial(self):
        with self.assertRaises(PermissionError):
            self.authorize([
                replace(self.disk, serial="OTHER")
            ])

    def test_changed_model(self):
        with self.assertRaises(PermissionError):
            self.authorize([
                replace(self.disk, model="OTHER")
            ])

    def test_changed_brand(self):
        with self.assertRaises(PermissionError):
            self.authorize([
                replace(self.disk, brand="OTHER")
            ])

    def test_changed_capacity(self):
        with self.assertRaises(PermissionError):
            self.authorize([
                replace(self.disk, size=500000000)
            ])

    def test_changed_technology(self):
        with self.assertRaises(PermissionError):
            self.authorize([
                replace(self.disk, kind="HDD")
            ])

    def test_changed_transport(self):
        with self.assertRaises(PermissionError):
            self.authorize([
                replace(self.disk, transport="sata")
            ])

    def test_missing_serial(self):
        disk = replace(self.disk, serial="")

        with self.assertRaises(PermissionError):
            self.authorize([disk], disk)

    def test_inventory_failure(self):
        with patch(
            "execution_guard.discover",
            side_effect=OSError("lsblk indisponible"),
        ):
            with self.assertRaises(PermissionError):
                authorize_execution(self.disk)

    def test_modified_fixture_not_trusted(self):
        disk = replace(
            self.fixture,
            serial="MODIFIED",
        )

        with self.assertRaises(PermissionError):
            self.authorize([], disk)

    def test_engine_calls_guard(self):
        from recipe_bridge import execute_recipe

        with patch(
            "execution_guard.authorize_execution",
            side_effect=PermissionError("Vanwa protégé"),
        ) as guard:
            with self.assertRaises(PermissionError):
                execute_recipe(
                    self.fixture,
                    lambda *args: None,
                )

            guard.assert_called_once_with(self.fixture)


if __name__ == "__main__":
    unittest.main()
