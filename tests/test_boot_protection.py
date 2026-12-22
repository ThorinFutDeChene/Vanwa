"""Qualification using synthetic block-device trees."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from boot_protection import (
    identify_protection,
    normalize_label,
    valid_id,
)


def partition(label=None, mount=None, partlabel=None):
    return {
        "type": "part",
        "label": label,
        "partlabel": partlabel,
        "mountpoints": [mount],
    }


def disk(device_id="8:0", children=None, label=None):
    return {
        "type": "disk",
        "maj:min": device_id,
        "label": label,
        "children": children or [],
    }


def identify(*disks, live=False):
    return identify_protection(
        {"blockdevices": list(disks)},
        live=live,
    )


class BootProtectionTests(unittest.TestCase):

    def test_normalize_label(self):
        self.assertEqual(
            normalize_label(" Vanwa "), "VANWA"
        )

    def test_null_label(self):
        self.assertEqual(normalize_label(None), "")

    def test_valid_device_id(self):
        self.assertTrue(valid_id("259:12"))

    def test_invalid_device_id(self):
        self.assertFalse(valid_id("/dev/sda"))

    def test_missing_device_id(self):
        self.assertFalse(valid_id(None))

    def test_empty_inventory(self):
        result = identify()
        self.assertTrue(result.allowed)
        self.assertFalse(result.protected_ids)

    def test_normal_disk(self):
        result = identify(
            disk(children=[partition("WINDOWS")])
        )
        self.assertFalse(result.protected_ids)

    def test_whole_disk_label(self):
        result = identify(disk(label="Vanwa"))
        self.assertTrue(result.protects("8:0"))

    def test_single_partition(self):
        result = identify(
            disk(children=[partition("VANWA")])
        )
        self.assertTrue(result.protects("8:0"))

    def test_multiple_partitions(self):
        result = identify(
            disk(children=[
                partition("EFI"),
                partition("VANWA"),
                partition("DATA"),
            ])
        )
        self.assertEqual(
            result.protected_ids,
            frozenset({"8:0"}),
        )

    def test_data_label(self):
        result = identify(
            disk(children=[partition("VANWA_DATA")])
        )
        self.assertTrue(result.protects("8:0"))

    def test_legacy_label(self):
        result = identify(
            disk(children=[partition("TDE_DATA")])
        )
        self.assertTrue(result.protects("8:0"))

    def test_gpt_partition_label(self):
        result = identify(
            disk(children=[
                partition(partlabel="Vanwa")
            ])
        )
        self.assertTrue(result.protects("8:0"))

    def test_case_insensitive(self):
        result = identify(
            disk(children=[partition("vanwa_data")])
        )
        self.assertTrue(result.protects("8:0"))

    def test_exact_label(self):
        result = identify(
            disk(children=[partition("VANWA_BACKUP")])
        )
        self.assertFalse(result.protected_ids)

    def test_other_disk_not_protected(self):
        result = identify(
            disk("8:0", [partition("VANWA")]),
            disk("8:16", [partition("WINDOWS")]),
        )
        self.assertTrue(result.protects("8:0"))
        self.assertFalse(result.protects("8:16"))

    def test_multiple_vanwa_devices(self):
        result = identify(
            disk("8:0", [partition("VANWA")]),
            disk("8:16", [partition("VANWA_DATA")]),
        )
        self.assertEqual(
            result.protected_ids,
            frozenset({"8:0", "8:16"}),
        )

    def test_renamed_boot_volume(self):
        result = identify(
            disk(children=[
                partition(
                    "RUFUS",
                    "/run/live/medium",
                ),
            ])
        )
        self.assertTrue(result.protects("8:0"))
        self.assertEqual(
            result.boot_ids, frozenset({"8:0"})
        )

    def test_legacy_boot_mount(self):
        result = identify(
            disk(children=[
                partition(
                    "BOOT",
                    "/lib/live/mount/medium",
                ),
            ])
        )
        self.assertTrue(result.protects("8:0"))

    def test_data_mount_without_label(self):
        result = identify(
            disk(children=[
                partition(
                    "OTHER",
                    "/run/vanwa-data",
                ),
            ])
        )
        self.assertTrue(result.protects("8:0"))

    def test_legacy_data_mount(self):
        result = identify(
            disk(children=[
                partition(
                    None,
                    "/run/thorinux-data",
                ),
            ])
        )
        self.assertTrue(result.protects("8:0"))

    def test_missing_identity_blocks(self):
        result = identify(
            disk(None, [partition("VANWA")])
        )
        self.assertFalse(result.allowed)

    def test_live_valid(self):
        result = identify(
            disk(children=[
                partition(
                    "BOOT",
                    "/run/live/medium",
                ),
                partition(
                    "VANWA_DATA",
                    "/run/vanwa-data",
                ),
            ]),
            live=True,
        )
        self.assertTrue(result.allowed)
        self.assertTrue(result.protects("8:0"))

    def test_live_missing_boot(self):
        result = identify(
            disk(children=[
                partition(
                    "VANWA_DATA",
                    "/run/vanwa-data",
                ),
            ]),
            live=True,
        )
        self.assertFalse(result.allowed)

    def test_live_missing_data(self):
        result = identify(
            disk(children=[
                partition(
                    "VANWA",
                    "/run/live/medium",
                ),
            ]),
            live=True,
        )
        self.assertFalse(result.allowed)

    def test_live_ambiguous_boot(self):
        result = identify(
            disk("8:0", [
                partition("VANWA", "/run/live/medium"),
                partition("VANWA_DATA", "/run/vanwa-data"),
            ]),
            disk("8:16", [
                partition("BOOT", "/run/live/medium"),
            ]),
            live=True,
        )
        self.assertFalse(result.allowed)

    def test_live_ambiguous_data(self):
        result = identify(
            disk("8:0", [
                partition("VANWA", "/run/live/medium"),
                partition("VANWA_DATA", "/run/vanwa-data"),
            ]),
            disk("8:16", [
                partition("TDE_DATA", "/run/thorinux-data"),
            ]),
            live=True,
        )
        self.assertFalse(result.allowed)

    def test_live_separate_disks(self):
        result = identify(
            disk("8:0", [
                partition("VANWA", "/run/live/medium"),
            ]),
            disk("8:16", [
                partition("VANWA_DATA", "/run/vanwa-data"),
            ]),
            live=True,
        )
        self.assertFalse(result.allowed)
        self.assertEqual(
            result.protected_ids,
            frozenset({"8:0", "8:16"}),
        )

    def test_live_empty_inventory(self):
        self.assertFalse(
            identify(live=True).allowed
        )

    def test_nested_partition(self):
        child = partition("EFI")
        child["children"] = [
            partition("VANWA_DATA")
        ]

        result = identify(
            disk(children=[child])
        )

        self.assertTrue(result.protects("8:0"))


if __name__ == "__main__":
    unittest.main()
