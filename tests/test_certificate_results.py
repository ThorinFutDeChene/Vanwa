import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from pypdf import PdfReader
from core import fixtures, now, VERSION
from certificates import generate, summary, result_label


class CertificateResultTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name) / "certificat"
        self.disk = fixtures()[0]

    def report(self, result, demo=True):
        return generate(
            self.root,
            self.disk,
            False,
            {},
            now(),
            now(),
            result,
            "Contrôle de recette",
            demo,
        )

    def contents(self, path):
        return " ".join(
            " ".join(
                page.extract_text().split()
            )
            for page in PdfReader(path).pages
        )

    def test_success_label(self):
        self.assertEqual(
            result_label("SIMULATION"),
            "SIMULATION RÉUSSIE",
        )

    def test_failure_label(self):
        self.assertEqual(
            result_label("ÉCHEC"),
            "ÉCHEC DE LA SIMULATION",
        )

    def test_cancel_label(self):
        self.assertEqual(
            result_label("ANNULATION"),
            "SIMULATION ANNULÉE",
        )

    def test_export_failure_label(self):
        self.assertEqual(
            result_label("ÉCHEC EXPORT"),
            "ÉCHEC D'EXPORT",
        )

    def test_unknown_result(self):
        with self.assertRaises(ValueError):
            result_label("INCONNU")

    def test_physical_label_rejected(self):
        with self.assertRaises(PermissionError):
            result_label("SUCCÈS", False)

    def test_success_pdf(self):
        text = self.contents(
            self.report("SIMULATION")
        )

        self.assertIn("SIMULATION RÉUSSIE", text)
        self.assertIn("NON VALABLE", text)

    def test_failure_pdf(self):
        text = self.contents(
            self.report("ÉCHEC")
        )

        self.assertIn("ÉCHEC DE LA SIMULATION", text)
        self.assertNotIn("SIMULATION RÉUSSIE", text)
        self.assertIn("NON VALABLE", text)

    def test_cancel_pdf(self):
        text = self.contents(
            self.report("ANNULATION")
        )

        self.assertIn("SIMULATION ANNULÉE", text)
        self.assertNotIn("SIMULATION RÉUSSIE", text)
        self.assertIn("NON VALABLE", text)

    def test_export_failure_pdf(self):
        text = self.contents(
            self.report("ÉCHEC EXPORT")
        )

        self.assertIn("ÉCHEC D'EXPORT", text)

    def test_physical_pdf_rejected(self):
        with self.assertRaises(PermissionError):
            self.report("SUCCÈS", False)

        self.assertFalse(self.root.exists())

    def test_unknown_pdf_rejected(self):
        with self.assertRaises(ValueError):
            self.report("INCONNU")

        self.assertFalse(self.root.exists())

    def test_summary_success(self):
        report = self.report("SIMULATION")

        recap = summary(
            self.root,
            [(self.disk, "SIMULATION", report)],
        )

        text = self.contents(recap)

        self.assertIn("SIMULATION RÉUSSIE", text)
        self.assertIn("NON VALABLE", text)

    def test_summary_mixed_results(self):
        disks = fixtures()[:3]

        recap = summary(
            self.root,
            [
                (disks[0], "SIMULATION", None),
                (disks[1], "ÉCHEC", None),
                (disks[2], "ANNULATION", None),
            ],
        )

        text = self.contents(recap)

        self.assertIn("SIMULATION RÉUSSIE", text)
        self.assertIn("ÉCHEC DE LA SIMULATION", text)
        self.assertIn("SIMULATION ANNULÉE", text)

    def test_summary_physical_rejected(self):
        with self.assertRaises(PermissionError):
            summary(self.root, [], demo=False)

        self.assertFalse(self.root.exists())

    def test_summary_unknown_rejected(self):
        with self.assertRaises(ValueError):
            summary(
                self.root,
                [(self.disk, "INCONNU", None)],
            )

        self.assertFalse(self.root.exists())

    def test_version(self):
        self.assertEqual(VERSION, "0.1.0-dev13")

        text = self.contents(
            self.report("SIMULATION")
        )

        self.assertIn("v0.1.0-dev13", text)
        self.assertNotIn("v0.1.0-dev2", text)

    def test_no_physical_claim(self):
        text = self.contents(
            self.report("SIMULATION")
        )

        self.assertIn(
            "Aucun effacement physique effectué",
            text,
        )


if __name__ == "__main__":
    unittest.main()
