"""Non-destructive Live inventory qualification."""

import sys
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from ui import App


class LiveInventoryLockTests(unittest.TestCase):

    def test_live_cannot_toggle(self):
        app = SimpleNamespace(
            live_mode=True,
            inventory=True,
            home=Mock(),
        )

        App.toggle_inventory(app)

        self.assertTrue(app.inventory)
        app.home.assert_not_called()

    def test_live_restores_inventory_flag(self):
        app = SimpleNamespace(
            live_mode=True,
            inventory=False,
            home=Mock(),
        )

        App.toggle_inventory(app)

        self.assertTrue(app.inventory)
        app.home.assert_not_called()

    def test_local_can_enable_inventory(self):
        app = SimpleNamespace(
            live_mode=False,
            inventory=False,
            home=Mock(),
        )

        App.toggle_inventory(app)

        self.assertTrue(app.inventory)
        app.home.assert_called_once_with()

    def test_local_can_enable_fixtures(self):
        app = SimpleNamespace(
            live_mode=False,
            inventory=True,
            home=Mock(),
        )

        App.toggle_inventory(app)

        self.assertFalse(app.inventory)
        app.home.assert_called_once_with()

    def test_launcher_forces_inventory(self):
        source = (
            ROOT / "scripts" / "live-launch.sh"
        ).read_text()

        self.assertIn(
            "exec python3 /opt/vanwa/ui.py --inventory",
            source,
        )

    def test_ui_forces_live_inventory(self):
        source = (
            ROOT / "app" / "ui.py"
        ).read_text()

        self.assertIn(
            "self.inventory = bool(inventory or self.live_mode)",
            source,
        )

    def test_ui_hides_toggle_in_live(self):
        source = (
            ROOT / "app" / "ui.py"
        ).read_text()

        self.assertIn(
            "if not self.live_mode:",
            source,
        )


if __name__ == "__main__":
    unittest.main()
