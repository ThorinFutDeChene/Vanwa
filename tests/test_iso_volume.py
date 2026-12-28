"""Qualification of the Vanwa ISO volume identity."""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from boot_protection import (
    PROTECTED_LABELS,
    identify_protection,
)


class IsoVolumeTests(unittest.TestCase):

    def setUp(self):
        self.build = (
            ROOT / "scripts/build-inside.sh"
        ).read_text(encoding="utf-8")

    def test_iso_volume_configured(self):
        self.assertRegex(
            self.build,
            r"--iso-volume\s+VANWA\b",
        )

    def test_unique_iso_volume(self):
        self.assertEqual(
            self.build.count("--iso-volume"),
            1,
        )

    def test_hybrid_iso_preserved(self):
        self.assertRegex(
            self.build,
            r"--binary-images\s+iso-hybrid\b",
        )

    def test_iso_filename_preserved(self):
        self.assertIn(
            "Vanwa-v0.1.0-dev11-amd64.iso",
            self.build,
        )

    def test_stable_volume_identity(self):
        labels = re.findall(
            r"--iso-volume\s+(\S+)",
            self.build,
        )
        self.assertEqual(labels, ["VANWA"])

    def test_volume_is_protected(self):
        self.assertIn("VANWA", PROTECTED_LABELS)

    def test_data_volume_is_protected(self):
        self.assertIn(
            "VANWA_DATA",
            PROTECTED_LABELS,
        )

    def test_legacy_volume_is_protected(self):
        self.assertIn(
            "TDE_DATA",
            PROTECTED_LABELS,
        )

    def test_iso_partition_protects_physical_disk(self):
        tree = {
            "blockdevices": [{
                "type": "disk",
                "maj:min": "8:16",
                "children": [{
                    "type": "part",
                    "maj:min": "8:17",
                    "label": "VANWA",
                    "fstype": "iso9660",
                }],
            }],
        }

        result = identify_protection(tree)

        self.assertTrue(result.allowed)
        self.assertTrue(result.protects("8:16"))

    def test_multiple_partitions_protect_disk(self):
        tree = {
            "blockdevices": [{
                "type": "disk",
                "maj:min": "8:16",
                "children": [
                    {
                        "type": "part",
                        "maj:min": "8:17",
                        "label": "VANWA",
                    },
                    {
                        "type": "part",
                        "maj:min": "8:18",
                        "label": "VANWA_DATA",
                    },
                    {
                        "type": "part",
                        "maj:min": "8:19",
                        "label": "EFI",
                    },
                ],
            }],
        }

        result = identify_protection(tree)

        self.assertTrue(result.allowed)
        self.assertEqual(
            result.protected_ids,
            frozenset({"8:16"}),
        )


if __name__ == "__main__":
    unittest.main()
