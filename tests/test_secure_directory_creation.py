"""Non-destructive qualification of secure directory creation."""

import json
import os
import sys
import tempfile
import unittest

from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from document_storage import (
    open_directory_chain,
    save_document,
)


class SecureDirectoryCreationTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.base = Path(temporary.name)
        self.root = self.base / "certificat"
        self.relative = Path("2026-12-22/VANWA-TEST.json")
        self.document = {"simulation": True}
        self.payload = json.dumps(self.document).encode()

    def validate(self, root):
        root.mkdir(parents=True, exist_ok=True)
        return root

    def load(self, path):
        return json.loads(path.read_text())

    def save(self, validator=None):
        return save_document(
            self.root,
            self.relative,
            self.payload,
            self.document,
            validate_destination=validator or self.validate,
            loader=self.load,
        )

    def test_create_single_directory(self):
        fd = open_directory_chain(self.root, create=True)
        try:
            self.assertTrue(self.root.is_dir())
            self.assertEqual(
                os.fstat(fd).st_ino,
                self.root.stat().st_ino,
            )
        finally:
            os.close(fd)

    def test_create_nested_directories(self):
        target = self.root / "a" / "b"
        fd = open_directory_chain(target, create=True)
        os.close(fd)
        self.assertTrue(target.is_dir())

    def test_existing_directory(self):
        self.root.mkdir()
        fd = open_directory_chain(self.root, create=True)
        os.close(fd)
        self.assertTrue(self.root.is_dir())

    def test_missing_without_creation(self):
        with self.assertRaises(FileNotFoundError):
            open_directory_chain(self.root)
        self.assertFalse(self.root.exists())

    def test_symbolic_ancestor_creation(self):
        target = self.base / "external"
        target.mkdir()
        alias = self.base / "alias"
        alias.symlink_to(target, target_is_directory=True)

        with self.assertRaises(OSError):
            open_directory_chain(alias / "new", create=True)

        self.assertEqual(list(target.iterdir()), [])

    def test_parent_traversal_creation(self):
        with self.assertRaises(ValueError):
            open_directory_chain(
                self.root / ".." / "external",
                create=True,
            )

        self.assertFalse(self.root.exists())

    def test_regular_file_as_directory(self):
        self.root.write_bytes(b"protected")

        with self.assertRaises(OSError):
            open_directory_chain(self.root, create=True)

        self.assertEqual(self.root.read_bytes(), b"protected")

    def test_symbolic_root_before_validation(self):
        target = self.base / "external"
        target.mkdir()
        self.root.symlink_to(target, target_is_directory=True)

        validator = Mock(side_effect=self.validate)

        with self.assertRaises(OSError):
            self.save(validator)

        validator.assert_not_called()
        self.assertEqual(list(target.iterdir()), [])

    def test_symbolic_ancestor_before_validation(self):
        target = self.base / "external"
        target.mkdir()
        alias = self.base / "alias"
        alias.symlink_to(target, target_is_directory=True)
        self.root = alias / "certificat"

        validator = Mock(side_effect=self.validate)

        with self.assertRaises(OSError):
            self.save(validator)

        validator.assert_not_called()
        self.assertEqual(list(target.iterdir()), [])

    def test_missing_nested_root(self):
        self.root = self.base / "new" / "certificat"
        path = self.save()
        self.assertEqual(path.read_bytes(), self.payload)

    def test_symbolic_date_directory(self):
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

    def test_regular_file_as_date_directory(self):
        self.root.mkdir()
        date = self.root / self.relative.parent
        date.write_bytes(b"protected")

        with self.assertRaises(OSError):
            self.save()

        self.assertEqual(date.read_bytes(), b"protected")

    def test_symbolic_root_returned_by_validator(self):
        target = self.base / "external"
        target.mkdir()
        alias = self.base / "alias"
        alias.symlink_to(target, target_is_directory=True)

        with self.assertRaises(OSError):
            self.save(lambda root: alias)

        self.assertEqual(list(target.iterdir()), [])

    def test_creation_failure(self):
        with patch(
            "document_storage.os.mkdir",
            side_effect=PermissionError("Creation interdite"),
        ):
            with self.assertRaises(PermissionError):
                open_directory_chain(self.root, create=True)

        self.assertFalse(self.root.exists())


if __name__ == "__main__":
    unittest.main()
