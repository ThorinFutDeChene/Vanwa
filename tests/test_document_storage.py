"""Qualification of shared JSON storage."""

import json
import os
import sys
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from document_storage import (
    save_document,
    load_document,
    list_documents,
)


class DocumentStorageTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.base = Path(temp.name)
        self.root = self.base / "certificat"

        self.relative = Path(
            "2026-12-22/VANWA-TEST.json"
        )

        self.document = {
            "id": "VANWA-TEST",
            "simulation": True,
        }

        self.payload = json.dumps(
            self.document
        ).encode("utf-8")

    def validate(self, root):
        root.mkdir(parents=True, exist_ok=True)
        return root

    def load(self, path, strict_date=False):
        return load_document(
            path,
            deserialize=json.loads,
            relative_path=lambda doc: self.relative,
            strict_date=strict_date,
        )

    def save(self):
        return save_document(
            self.root,
            self.relative,
            self.payload,
            self.document,
            validate_destination=self.validate,
            loader=self.load,
        )

    def test_roundtrip(self):
        self.assertEqual(
            self.load(self.save()),
            self.document,
        )

    def test_no_overwrite(self):
        path = self.save()
        before = path.read_bytes()

        with self.assertRaises(FileExistsError):
            self.save()

        self.assertEqual(path.read_bytes(), before)

    def test_symbolic_root(self):
        target = self.base / "external"
        target.mkdir()

        self.root.symlink_to(
            target,
            target_is_directory=True,
        )

        with self.assertRaises(OSError):
            self.save()

        self.assertEqual(list(target.iterdir()), [])

    def test_symbolic_directory(self):
        self.root.mkdir()

        target = self.base / "external"
        target.mkdir()

        (self.root / self.relative.parent).symlink_to(
            target,
            target_is_directory=True,
        )

        with self.assertRaises(OSError):
            self.save()

        self.assertEqual(list(target.iterdir()), [])

    def test_symbolic_file(self):
        path = self.save()
        target = path.with_suffix(".backup")

        path.rename(target)
        path.symlink_to(target)

        with self.assertRaises(OSError):
            self.load(path)

    def test_symbolic_parent_on_read(self):
        path = self.save()

        alias = self.base / "alias"
        alias.symlink_to(
            path.parent,
            target_is_directory=True,
        )

        with self.assertRaises(OSError):
            self.load(alias / path.name)

    def test_directory_as_file(self):
        path = self.root / self.relative
        path.mkdir(parents=True)

        with self.assertRaises(OSError):
            self.load(path)

    def test_sync_file_failure(self):
        with patch(
            "document_storage.os.fsync",
            side_effect=OSError("Synchronisation impossible"),
        ):
            with self.assertRaises(OSError):
                self.save()

        self.assertFalse(
            (self.root / self.relative).exists()
        )

    def test_sync_directory_failure(self):
        with patch(
            "document_storage.sync_directory_fd",
            side_effect=OSError("Synchronisation impossible"),
        ):
            with self.assertRaises(OSError):
                self.save()

        self.assertFalse(
            (self.root / self.relative).exists()
        )

    def test_sync_root_and_date_directory(self):
        identities = []

        def capture(fd):
            metadata = os.fstat(fd)
            identities.append(
                (metadata.st_dev, metadata.st_ino)
            )

        with patch(
            "document_storage.sync_directory_fd",
            side_effect=capture,
        ):
            path = self.save()

        expected = []

        for directory in (path.parent, self.root):
            metadata = directory.stat()
            expected.append(
                (metadata.st_dev, metadata.st_ino)
            )

        self.assertEqual(identities, expected)

    def test_readback_failure(self):
        with patch.object(
            self,
            "load",
            return_value={},
        ):
            with self.assertRaises(OSError):
                self.save()

        self.assertFalse(
            (self.root / self.relative).exists()
        )

    def test_date_compatibility(self):
        path = self.save()

        other = self.root / "2026-12-23"
        other.mkdir()

        moved = other / path.name
        path.rename(moved)

        self.assertEqual(
            self.load(moved),
            self.document,
        )

        with self.assertRaises(ValueError):
            self.load(moved, strict_date=True)

    def test_symbolic_root_listing(self):
        self.save()

        alias = self.base / "alias"
        alias.symlink_to(
            self.root,
            target_is_directory=True,
        )

        self.assertEqual(
            list_documents(alias, lambda name: True),
            [],
        )

    def test_listing_filter(self):
        path = self.save()

        self.assertEqual(
            list_documents(
                self.root,
                lambda name: name.startswith("VANWA-"),
            ),
            [path],
        )

        self.assertEqual(
            list_documents(
                self.root,
                lambda name: name.startswith("TDE-"),
            ),
            [],
        )

    def test_relative_path_traversal(self):
        self.relative = Path("../VANWA-TEST.json")

        with self.assertRaises(ValueError):
            self.save()

        self.assertFalse(self.root.exists())


if __name__ == "__main__":
    unittest.main()
