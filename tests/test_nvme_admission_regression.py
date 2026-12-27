import sys
import unittest

from pathlib import Path
from dataclasses import replace

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from core import Disk, fixtures
from live_admission import admissible


class NVMeAdmissionRegression(unittest.TestCase):

    def setUp(self):
        self.disk = Disk(
            path="/dev/nvme99n1",
            brand="WD",
            model="SN530",
            serial="TEST-NVME-001",
            size=256000000000,
            kind="NVMe",
            transport="nvme",
            major_minor="259:99",
        )

    def test_combined_native_blockers(self):
        self.assertTrue(admissible(replace(
            self.disk,
            blocked="Commande native non qualifiée; Transport non qualifié"
        )))

    def test_unaccented_blockers(self):
        self.assertTrue(admissible(replace(
            self.disk,
            blocked="Commande native non qualifiee; Transport non qualifie"
        )))

    def test_real_blockers_preserved(self):
        for reason in (
            "USB protégé (recette)",
            "Lecture seule",
            "Amovible",
            "Monté / utilisé",
            "RAID/LVM/chiffrement actif",
            "Support utilisé",
            "Identité incomplète",
            "Motif inconnu",
        ):
            with self.subTest(reason=reason):
                self.assertFalse(admissible(replace(
                    self.disk,
                    blocked=(
                        "Commande native non qualifiée; "
                        "Transport non qualifié; " + reason
                    )
                )))

    def test_wrong_transport(self):
        self.assertFalse(admissible(replace(
            self.disk, transport="usb"
        )))

    def test_missing_identity(self):
        self.assertFalse(admissible(replace(
            self.disk, serial=""
        )))
        self.assertFalse(admissible(replace(
            self.disk, major_minor=""
        )))
        self.assertFalse(admissible(replace(
            self.disk, size=0
        )))

    def test_fixtures_refused(self):
        for disk in fixtures():
            self.assertFalse(admissible(disk))


if __name__ == "__main__":
    unittest.main()
