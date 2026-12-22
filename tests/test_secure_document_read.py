"""Secure directory traversal and document reading."""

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
    open_directory_chain,
    read_regular_at,
    load_document,
    list_documents,
)


class SecureDocumentReadTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.base = Path(temporary.name)
        self.root = self.base / "certificat"
        self.relative = Path("2026-12-22/VANWA-TEST.json")
        self.path = self.root / self.relative
        self.path.parent.mkdir(parents=True)
        self.document = {"simulation": True}
        self.path.write_text(json.dumps(self.document))

    def load(self, path):
        return load_document(
            path,
            deserialize=json.loads,
            relative_path=lambda doc: self.relative,
            strict_date=True,
        )

    def test_normal_read(self):
        self.assertEqual(self.load(self.path), self.document)

    def test_normal_listing(self):
        self.assertEqual(
            list_documents(self.root, lambda name: True),
            [self.path],
        )

    def test_symbolic_ancestor_read(self):
        alias = self.base / "alias"
        alias.symlink_to(self.base, target_is_directory=True)

        with self.assertRaises(OSError):
            self.load(alias / "certificat" / self.relative)

    def test_symbolic_ancestor_listing(self):
        alias = self.base / "alias"
        alias.symlink_to(self.base, target_is_directory=True)

        self.assertEqual(
            list_documents(
                alias / "certificat",
                lambda name: True,
            ),
            [],
        )

    def test_parent_traversal_rejected(self):
        with self.assertRaises(ValueError):
            open_directory_chain(self.root / "..")

    def test_symbolic_date_directory(self):
        original = self.path.parent
        moved = self.root / "original"
        original.rename(moved)
        original.symlink_to(moved, target_is_directory=True)

        with self.assertRaises(OSError):
            self.load(self.path)

    def test_symbolic_document(self):
        target = self.path.with_suffix(".backup")
        self.path.rename(target)
        self.path.symlink_to(target)

        with self.assertRaises(OSError):
            self.load(self.path)

    def test_fifo_rejected_without_blocking(self):
        self.path.unlink()
        os.mkfifo(self.path)

        with self.assertRaises(OSError):
            self.load(self.path)

    def test_fifo_not_listed(self):
        self.path.unlink()
        os.mkfifo(self.path)

        self.assertEqual(
            list_documents(self.root, lambda name: True),
            [],
        )

    def test_anchored_directory_after_rename(self):
        fd = open_directory_chain(self.path.parent)

        try:
            original = self.path.parent
            moved = self.root / "moved"
            original.rename(moved)

            original.mkdir()
            self.path.write_bytes(b"substituted")

            payload = read_regular_at(fd, self.path.name)

            self.assertEqual(
                json.loads(payload),
                self.document,
            )

        finally:
            os.close(fd)

    def test_invalid_filename(self):
        fd = open_directory_chain(self.path.parent)

        try:
            with self.assertRaises(ValueError):
                read_regular_at(fd, "../external.json")
        finally:
            os.close(fd)

    def test_relative_directory(self):
        fd = open_directory_chain(".")
        try:
            self.assertEqual(
                os.fstat(fd).st_ino,
                Path.cwd().stat().st_ino,
            )
        finally:
            os.close(fd)

    def test_descriptor_closed_after_read_error(self):
        real_open = open_directory_chain
        descriptors = []

        def capture(path):
            fd = real_open(path)
            descriptors.append(fd)
            return fd

        with patch(
            "document_storage.open_directory_chain",
            side_effect=capture,
        ):
            with self.assertRaises(FileNotFoundError):
                self.load(self.path.with_name("missing.json"))

        self.assertEqual(len(descriptors), 1)

        with self.assertRaises(OSError):
            os.fstat(descriptors[0])

    def test_missing_root(self):
        self.assertEqual(
            list_documents(
                self.base / "missing",
                lambda name: True,
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main()
