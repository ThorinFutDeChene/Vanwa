"""Non-destructive qualification of Vanwa inventory filtering."""

import json
import sys
import unittest

from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from core import (
    discover,
    fixtures,
    inspect_tree,
    live_environment,
    visible_fixtures,
)


def partition(
    label=None,
    mount=None,
    partlabel=None,
):
    return {
        "type": "part",
        "label": label,
        "partlabel": partlabel,
        "mountpoints": [mount],
    }


def disk(
    number=0,
    children=None,
    label=None,
    transport="sata",
):
    return {
        "type": "disk",
        "path": f"/dev/test{number}",
        "kname": f"vanwa-test{number}",
        "vendor": "Test",
        "model": f"Test {number}",
        "serial": f"TEST-{number}",
        "size": 1000000000,
        "tran": transport,
        "rota": True,
        "ro": False,
        "rm": False,
        "maj:min": f"8:{number * 16}",
        "label": label,
        "children": children or [],
    }


def inventory(*devices, live=False):
    return inspect_tree(
        {"blockdevices": list(devices)},
        live=live,
    )


class ProtectedInventoryTests(unittest.TestCase):

    def test_normal_disk_preserved(self):
        result = inventory(disk())
        self.assertEqual(len(result), 1)
        self.assertFalse(result[0].blocked)

    def test_empty_inventory(self):
        self.assertEqual(inventory(), [])

    def test_vanwa_disk_hidden(self):
        self.assertEqual(
            inventory(disk(label="VANWA")),
            [],
        )

    def test_vanwa_partition_hidden(self):
        self.assertEqual(
            inventory(disk(children=[
                partition("VANWA")
            ])),
            [],
        )

    def test_multiple_partitions_hidden(self):
        self.assertEqual(
            inventory(disk(children=[
                partition("EFI"),
                partition("VANWA"),
                partition("DATA"),
            ])),
            [],
        )

    def test_legacy_partition_hidden(self):
        self.assertEqual(
            inventory(disk(children=[
                partition("TDE_DATA")
            ])),
            [],
        )

    def test_data_partition_hidden(self):
        self.assertEqual(
            inventory(disk(children=[
                partition("VANWA_DATA")
            ])),
            [],
        )

    def test_gpt_label_hidden(self):
        self.assertEqual(
            inventory(disk(children=[
                partition(partlabel="Vanwa")
            ])),
            [],
        )

    def test_case_insensitive_label(self):
        self.assertEqual(
            inventory(disk(label="vanwa")),
            [],
        )

    def test_other_disk_preserved(self):
        result = inventory(
            disk(0, label="VANWA"),
            disk(1),
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(
            result[0].path, "/dev/test1"
        )

    def test_similar_label_preserved(self):
        result = inventory(
            disk(label="VANWA_BACKUP")
        )
        self.assertEqual(len(result), 1)

    def test_usb_protection_preserved(self):
        result = inventory(
            disk(transport="usb")
        )
        self.assertEqual(len(result), 1)
        self.assertIn("USB", result[0].blocked)

    def test_mounted_protection_preserved(self):
        result = inventory(
            disk(children=[
                partition("OTHER", "/mnt/test")
            ])
        )
        self.assertIn(
            "Monté", result[0].blocked
        )

    def test_renamed_boot_disk_hidden(self):
        result = inventory(
            disk(children=[
                partition(
                    "RUFUS",
                    "/run/live/medium",
                )
            ])
        )
        self.assertEqual(result, [])

    def test_live_valid_inventory(self):
        result = inventory(
            disk(0, children=[
                partition(
                    "BOOT",
                    "/run/live/medium",
                ),
                partition(
                    "VANWA_DATA",
                    "/run/vanwa-data",
                ),
            ]),
            disk(1),
            live=True,
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(
            result[0].path, "/dev/test1"
        )

    def test_live_missing_boot_blocks(self):
        with self.assertRaises(RuntimeError):
            inventory(disk(), live=True)

    def test_live_separate_disks_blocks(self):
        with self.assertRaises(RuntimeError):
            inventory(
                disk(0, children=[
                    partition(
                        "BOOT",
                        "/run/live/medium",
                    )
                ]),
                disk(1, children=[
                    partition(
                        "VANWA_DATA",
                        "/run/vanwa-data",
                    )
                ]),
                live=True,
            )

    def test_invalid_protected_identity(self):
        device = disk(label="VANWA")
        device["maj:min"] = None

        with self.assertRaises(RuntimeError):
            inventory(device, disk(1))

    def test_discover_requests_labels(self):
        raw = json.dumps({
            "blockdevices": [disk()]
        })

        with (
            patch("core.run", return_value=raw) as run,
            patch(
                "core.live_environment",
                return_value=False,
            ),
        ):
            discover()

        args = run.call_args.args

        self.assertIn("--tree", args)
        self.assertIn("LABEL", args[-1].split(","))
        self.assertIn(
            "PARTLABEL", args[-1].split(",")
        )

    def test_discover_live_guard(self):
        raw = json.dumps({
            "blockdevices": [disk()]
        })

        with (
            patch("core.run", return_value=raw),
            patch(
                "core.live_environment",
                return_value=True,
            ),
        ):
            with self.assertRaises(RuntimeError):
                discover()

    def test_live_environment(self):
        with patch.object(
            Path,
            "read_text",
            return_value="quiet boot=live components",
        ):
            self.assertTrue(live_environment())

    def test_normal_environment(self):
        with patch.object(
            Path,
            "read_text",
            return_value="quiet splash",
        ):
            self.assertFalse(live_environment())

    def test_unreadable_environment(self):
        with patch.object(
            Path,
            "read_text",
            side_effect=OSError("Lecture impossible"),
        ):
            with self.assertRaises(OSError):
                live_environment()

    def test_demo_boot_hidden(self):
        self.assertEqual(len(visible_fixtures()), 3)
        self.assertNotIn(
            "/dev/demo-usb",
            [d.path for d in visible_fixtures()],
        )

    def test_original_fixtures_preserved(self):
        self.assertEqual(len(fixtures()), 4)
        self.assertTrue(fixtures()[-1].blocked)

    def test_gui_uses_filtered_fixtures(self):
        source = (
            ROOT / "app" / "ui.py"
        ).read_text(encoding="utf-8")

        self.assertIn(
            "discover() if self.inventory "
            "else visible_fixtures()",
            source,
        )


if __name__ == "__main__":
    unittest.main()
