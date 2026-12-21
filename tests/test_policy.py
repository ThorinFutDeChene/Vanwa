import sys
import unittest
from pathlib import Path
from dataclasses import replace

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from core import fixtures
from ata import ATACapabilities
from nvme_caps import parse_controller
from policy import select_method


class PolicyTests(unittest.TestCase):

    def setUp(self):
        self.nvme, self.hdd, self.ssd, self.usb = fixtures()

        self.ata = ATACapabilities(
            security_supported=True,
            security_known=True,
            enhanced_erase=True,
            sanitize_supported=True,
            block_erase=True,
            crypto_scramble=True,
            overwrite=True,
        )

        self.nvcaps = parse_controller({
            "sanicap": 7,
            "oacs": 2,
            "fna": 4,
            "nn": 1,
        })

    def test_hdd(self):
        self.assertTrue(select_method(self.hdd).allowed)

    def test_ata_priority(self):
        self.assertEqual(
            select_method(self.ssd, self.ata).method,
            "ATA Sanitize Block Erase",
        )

    def test_ata_crypto(self):
        caps = replace(self.ata, block_erase=False)
        self.assertEqual(
            select_method(self.ssd, caps).method,
            "ATA Sanitize Crypto Scramble",
        )

    def test_ata_overwrite(self):
        caps = replace(
            self.ata,
            block_erase=False,
            crypto_scramble=False,
        )
        self.assertEqual(
            select_method(self.ssd, caps).method,
            "ATA Sanitize Overwrite",
        )

    def test_ata_enhanced(self):
        caps = replace(
            self.ata, sanitize_supported=False
        )
        self.assertEqual(
            select_method(self.ssd, caps).method,
            "ATA Enhanced Secure Erase",
        )

    def test_ata_secure(self):
        caps = replace(
            self.ata,
            sanitize_supported=False,
            enhanced_erase=False,
        )
        self.assertEqual(
            select_method(self.ssd, caps).method,
            "ATA Secure Erase",
        )

    def test_ata_locked(self):
        caps = replace(self.ata, locked=True)
        self.assertFalse(
            select_method(self.ssd, caps).allowed
        )

    def test_ata_frozen(self):
        caps = replace(self.ata, frozen=True)
        self.assertFalse(
            select_method(self.ssd, caps).allowed
        )

    def test_ata_enabled(self):
        caps = replace(
            self.ata, security_enabled=True
        )
        self.assertFalse(
            select_method(self.ssd, caps).allowed
        )

    def test_ata_unknown(self):
        self.assertFalse(
            select_method(self.ssd).allowed
        )

    def test_nvme_priority(self):
        self.assertEqual(
            select_method(self.nvme, self.nvcaps).method,
            "NVMe Sanitize Block Erase",
        )

    def test_nvme_crypto(self):
        caps = replace(
            self.nvcaps, sanitize_block=False
        )
        self.assertEqual(
            select_method(self.nvme, caps).method,
            "NVMe Sanitize Crypto Erase",
        )

    def test_nvme_overwrite(self):
        caps = replace(
            self.nvcaps,
            sanitize_block=False,
            sanitize_crypto=False,
        )
        self.assertEqual(
            select_method(self.nvme, caps).method,
            "NVMe Sanitize Overwrite",
        )

    def test_nvme_format(self):
        caps = replace(
            self.nvcaps,
            sanitize_block=False,
            sanitize_crypto=False,
            sanitize_overwrite=False,
        )
        self.assertEqual(
            select_method(self.nvme, caps).method,
            "NVMe Format User Data Erase",
        )

    def test_nvme_unknown(self):
        self.assertFalse(
            select_method(self.nvme).allowed
        )

    def test_nvme_no_namespace(self):
        caps = replace(
            self.nvcaps, namespace_count=0
        )
        self.assertFalse(
            select_method(self.nvme, caps).allowed
        )

    def test_usb(self):
        self.assertFalse(
            select_method(self.usb).allowed
        )

    def test_usb_transport(self):
        disk = replace(self.hdd, transport="usb")
        self.assertFalse(select_method(disk).allowed)

    def test_blocked(self):
        disk = replace(self.hdd, blocked="Monte")
        self.assertFalse(select_method(disk).allowed)

    def test_empty_serial(self):
        disk = replace(self.hdd, serial="")
        self.assertFalse(select_method(disk).allowed)

    def test_invalid_capacity(self):
        disk = replace(self.hdd, size=0)
        self.assertFalse(select_method(disk).allowed)

    def test_wrong_capabilities(self):
        self.assertFalse(
            select_method(self.ssd, self.nvcaps).allowed
        )

    def test_unknown_technology(self):
        disk = replace(self.hdd, kind="Inconnu")
        self.assertFalse(select_method(disk).allowed)

    def test_simulation_only(self):
        for disk, caps in (
            (self.hdd, None),
            (self.ssd, self.ata),
            (self.nvme, self.nvcaps),
        ):
            decision = select_method(disk, caps)
            self.assertTrue(decision.allowed)
            self.assertTrue(decision.simulation_only)


if __name__ == "__main__":
    unittest.main()
