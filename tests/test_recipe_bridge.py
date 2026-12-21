import sys
import unittest
from pathlib import Path
from dataclasses import replace

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from core import fixtures
from recipe_bridge import (
    fixture_capabilities,
    recipe_decision,
    method_label,
    execute_recipe,
)


class RecipeBridgeTests(unittest.TestCase):

    def setUp(self):
        self.nvme, self.hdd, self.ssd, self.usb = fixtures()

    def test_ata_capabilities(self):
        self.assertTrue(
            fixture_capabilities(self.ssd).block_erase
        )

    def test_nvme_capabilities(self):
        self.assertTrue(
            fixture_capabilities(self.nvme).sanitize_block
        )

    def test_real_ata_no_fake_capabilities(self):
        disk = replace(self.ssd, path="/dev/sda")
        self.assertIsNone(fixture_capabilities(disk))
        self.assertFalse(recipe_decision(disk).allowed)

    def test_real_nvme_no_fake_capabilities(self):
        disk = replace(
            self.nvme, path="/dev/nvme0n1"
        )
        self.assertIsNone(fixture_capabilities(disk))
        self.assertFalse(recipe_decision(disk).allowed)

    def test_ata_method(self):
        self.assertEqual(
            method_label(self.ssd),
            "ATA Sanitize Block Erase",
        )

    def test_nvme_method(self):
        self.assertEqual(
            method_label(self.nvme),
            "NVMe Sanitize Block Erase",
        )

    def test_ata_execution(self):
        detail = execute_recipe(
            self.ssd, lambda *_: None, delay=0
        )
        self.assertIn("supervision validee", detail)

    def test_nvme_execution(self):
        detail = execute_recipe(
            self.nvme, lambda *_: None, delay=0
        )
        self.assertIn("supervision validee", detail)

    def test_progress(self):
        values = []

        execute_recipe(
            self.ssd,
            lambda p, phase: values.append(p),
            delay=0,
        )

        self.assertEqual(values[0], 0)
        self.assertEqual(values[-1], 100)
        self.assertEqual(values, sorted(values))

    def test_usb_rejected(self):
        with self.assertRaises(RuntimeError):
            execute_recipe(
                self.usb, lambda *_: None, delay=0
            )

    def test_blocked_disk(self):
        disk = replace(self.ssd, blocked="Monte")

        with self.assertRaises(RuntimeError):
            execute_recipe(
                disk, lambda *_: None, delay=0
            )

    def test_hdd_recipe(self):
        detail = execute_recipe(
            self.hdd, lambda *_: None, delay=0
        )
        self.assertIn("32 Mio", detail)

    def test_cancel_native(self):
        with self.assertRaises(InterruptedError):
            execute_recipe(
                self.ssd,
                lambda *_: None,
                cancelled=lambda: True,
                delay=0,
            )

    def test_cancel_hdd(self):
        with self.assertRaises(InterruptedError):
            execute_recipe(
                self.hdd,
                lambda *_: None,
                cancelled=lambda: True,
                delay=0,
            )


if __name__ == "__main__":
    unittest.main()
