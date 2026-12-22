"""Non-destructive recap storage qualification."""

import sys
import tempfile
import unittest

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from recap_schema import create_recap, validate_recap
from recap_storage import (
    save_recap,
    load_recap,
    list_recaps,
    recap_relative_path,
)


class RecapStorageTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name) / "certificat"

        self.start = datetime(
            2026, 12, 22, 23, 59,
            tzinfo=timezone.utc,
        )

        self.end = self.start + timedelta(minutes=2)

        self.supports = [
            self.support("A", True),
            self.support("B", False),
        ]

        self.recap = self.create()

    def support(self, ident, primary):
        return {
            "manufacturer": "Fabricant test",
            "model": "Disque test",
            "serial": f"TEST-{ident}",
            "technology": "HDD",
            "transport": "sata",
            "capacity_bytes": 1000000000,
            "system_disk": primary,
            "method": "Simulation",
            "technical_result": "SIMULATION",
            "technical_detail": "Vérification simulée",
            "exported": True,
            "export_error": "",
            "report_id": (
                "VANWA-20261222-" + ident * 32
            ),
        }

    def create(self):
        return create_recap(
            self.supports,
            self.start,
            self.end,
            "Société test",
            "Technicien test",
        )

    def save(self):
        return save_recap(self.root, self.recap)

    def test_save(self):
        self.assertTrue(self.save().is_file())

    def test_roundtrip(self):
        self.assertEqual(
            load_recap(self.save()), self.recap
        )

    def test_filename(self):
        self.assertEqual(
            self.save().name,
            self.recap["recap_id"] + ".json",
        )

    def test_date_directory(self):
        self.assertEqual(
            self.save().parent.name, "2026-12-22"
        )

    def test_midnight_crossing(self):
        path = self.save()

        self.assertEqual(
            path.parent.name, "2026-12-22"
        )

        self.assertTrue(
            load_recap(path)["operation"]["ended_at"]
            .startswith("2026-12-23")
        )

    def test_total_capacity(self):
        self.assertEqual(
            self.recap["counts"]["total_capacity_bytes"],
            2000000000,
        )

    def test_invalid_total_capacity(self):
        self.recap["counts"]["total_capacity_bytes"] = 1

        with self.assertRaises(ValueError):
            validate_recap(self.recap)

    def test_relative_path(self):
        path = recap_relative_path(self.recap)

        self.assertFalse(path.is_absolute())
        self.assertEqual(len(path.parts), 2)

    def test_no_overwrite(self):
        path = self.save()
        before = path.read_bytes()

        with self.assertRaises(FileExistsError):
            self.save()

        self.assertEqual(path.read_bytes(), before)

    def test_multiple_recaps(self):
        first = self.save()
        second = save_recap(self.root, self.create())

        self.assertNotEqual(first, second)
        self.assertEqual(len(list_recaps(self.root)), 2)

    def test_empty_history(self):
        self.assertEqual(list_recaps(self.root), [])

    def test_invalid_schema(self):
        self.recap["schema_version"] = 999

        with self.assertRaises(ValueError):
            self.save()

    def test_invalid_identifier(self):
        self.recap["recap_id"] = "../invalid"

        with self.assertRaises(ValueError):
            self.save()

    def test_storage_unavailable(self):
        with patch(
            "recap_storage.validate_destination",
            side_effect=OSError("Stockage absent"),
        ):
            with self.assertRaises(OSError):
                self.save()

        self.assertEqual(list_recaps(self.root), [])

    def test_fsync_failure(self):
        self.root.mkdir()

        with (
            patch(
                "recap_storage.validate_destination",
                return_value=self.root,
            ),
            patch(
                "recap_storage.os.fsync",
                side_effect=OSError("Synchronisation impossible"),
            ),
        ):
            with self.assertRaises(OSError):
                self.save()

        self.assertEqual(list_recaps(self.root), [])

    def test_readback_failure(self):
        with patch(
            "recap_storage.load_recap",
            return_value={},
        ):
            with self.assertRaises(OSError):
                self.save()

        self.assertEqual(list_recaps(self.root), [])

    def test_invalid_json(self):
        path = self.save()
        path.write_text("{invalid", encoding="utf-8")

        with self.assertRaises(ValueError):
            load_recap(path)

    def test_filename_mismatch(self):
        path = self.save()
        wrong = path.with_name("incorrect.json")
        path.rename(wrong)

        with self.assertRaises(ValueError):
            load_recap(wrong)

    def test_directory_mismatch(self):
        path = self.save()
        directory = self.root / "2026-12-24"
        directory.mkdir()

        wrong = directory / path.name
        path.rename(wrong)

        with self.assertRaises(ValueError):
            load_recap(wrong)

    def test_symbolic_root(self):
        target = Path(self.temp.name) / "target"
        target.mkdir()
        self.root.symlink_to(target, target_is_directory=True)

        with self.assertRaises(OSError):
            self.save()

        self.assertEqual(list(target.iterdir()), [])

    def test_symbolic_directory(self):
        self.root.mkdir()

        target = Path(self.temp.name) / "target"
        target.mkdir()

        directory = self.root / "2026-12-22"
        directory.symlink_to(
            target, target_is_directory=True
        )

        with self.assertRaises(OSError):
            self.save()

        self.assertEqual(list(target.iterdir()), [])

    def test_symbolic_file(self):
        path = self.save()
        target = path.with_name("original.json")
        path.rename(target)
        path.symlink_to(target)

        with self.assertRaises(OSError):
            load_recap(path)

        self.assertEqual(list_recaps(self.root), [])

    def test_legacy_pdf_preserved(self):
        path = self.save()
        pdf = path.parent / "ancien-RECAP.pdf"
        pdf.write_bytes(b"PDF historique")

        save_recap(self.root, self.create())

        self.assertEqual(
            pdf.read_bytes(), b"PDF historique"
        )

    def test_individual_report_preserved(self):
        path = self.save()

        individual = path.parent / (
            self.supports[0]["report_id"] + ".json"
        )

        individual.write_bytes(b"Rapport individuel")

        save_recap(self.root, self.create())

        self.assertEqual(
            individual.read_bytes(),
            b"Rapport individuel",
        )

        self.assertNotIn(
            individual, list_recaps(self.root)
        )

    def test_unicode(self):
        path = self.save()

        self.assertIn(
            "Société test",
            path.read_text(encoding="utf-8"),
        )

    def test_export_failure_preserved(self):
        self.supports[0].update(
            exported=False,
            export_error="Stockage indisponible",
            report_id=None,
        )

        recap = self.create()
        path = save_recap(self.root, recap)

        loaded = load_recap(path)

        self.assertEqual(
            loaded["counts"]["export_failed"], 1
        )

        self.assertEqual(
            loaded["counts"]["successful"], 1
        )

    def test_no_report_mutation(self):
        before = deepcopy(self.recap)
        self.save()

        self.assertEqual(self.recap, before)


if __name__ == "__main__":
    unittest.main()
