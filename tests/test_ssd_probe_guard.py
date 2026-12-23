import sys
import unittest

from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

import execution_guard as guard
from core import Disk, fixtures


class SSDProbeGuardTests(unittest.TestCase):

    def setUp(self):
        self.ata = Disk(
            "/dev/sdb", "Crucial", "MX500",
            "TEST-SSD-01", 500000000000,
            "SSD", "sata", "8:16",
            "Commande native non qualifi\u00e9e",
        )
        self.nvme = replace(
            self.ata,
            path="/dev/nvme0n1",
            kind="NVMe",
            transport="nvme",
            major_minor="259:0",
            blocked=(
                "Commande native non qualifi\u00e9e; "
                "Transport non qualifi\u00e9"
            ),
        )

    def verify(self, disk, inventory=None):
        with patch.object(
            guard, "discover",
            return_value=(
                [disk] if inventory is None else inventory
            ),
        ):
            guard.authorize_probe(disk)

    def test_ata_probe_allowed(self):
        self.verify(self.ata)

    def test_nvme_probe_allowed(self):
        self.verify(self.nvme)

    def test_physical_execution_still_refused(self):
        for disk in (self.ata, self.nvme):
            with self.assertRaises(PermissionError):
                guard.authorize_execution(disk)

    def test_fixture_refused(self):
        for disk in fixtures():
            with self.assertRaises(PermissionError):
                self.verify(disk)

    def test_usb_refused(self):
        with self.assertRaises(PermissionError):
            self.verify(replace(self.ata, transport="usb"))

    def test_protected_absent_device(self):
        with self.assertRaises(PermissionError):
            self.verify(self.ata, [])

    def test_ambiguous_identity(self):
        with self.assertRaises(PermissionError):
            self.verify(self.ata, [self.ata, self.ata])

    def test_missing_serial(self):
        for serial in ("", "Non disponible"):
            with self.assertRaises(PermissionError):
                self.verify(replace(self.ata, serial=serial))

    def test_invalid_capacity(self):
        with self.assertRaises(PermissionError):
            self.verify(replace(self.ata, size=0))

    def test_identity_change(self):
        for field, value in (
            ("path", "/dev/sdc"),
            ("serial", "OTHER"),
            ("size", 100),
            ("model", "OTHER"),
            ("transport", "usb"),
        ):
            with self.subTest(field=field):
                with self.assertRaises(PermissionError):
                    self.verify(
                        self.ata,
                        [replace(self.ata, **{field: value})],
                    )

    def test_other_blockers_preserved(self):
        for reason in (
            "USB protected",
            "Mounted",
            "Read only",
            "RAID/LVM",
            "Unknown protection",
        ):
            with self.subTest(reason=reason):
                disk = replace(
                    self.ata,
                    blocked=self.ata.blocked + "; " + reason,
                )
                with self.assertRaises(PermissionError):
                    self.verify(disk)

    def test_new_blocker_refused(self):
        changed = replace(
            self.ata,
            blocked=self.ata.blocked + "; Mounted",
        )
        with self.assertRaises(PermissionError):
            self.verify(self.ata, [changed])


if __name__ == "__main__":
    unittest.main()
