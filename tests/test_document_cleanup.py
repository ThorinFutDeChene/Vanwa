"""Non-destructive qualification of document cleanup."""

import os
import sys
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from document_storage import (
    descriptor_identity,
    open_directory_chain,
    unlink_owned_at,
    cleanup_failed_document,
    list_pending_documents,
)


class DocumentCleanupTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)
        self.directory = self.root / "2026-12-22"
        self.directory.mkdir()

        self.fd = open_directory_chain(self.directory)
        self.addCleanup(os.close, self.fd)

        self.name = ".vanwa-pending-" + "a" * 32 + ".tmp"
        self.path = self.directory / self.name
        self.path.write_bytes(b"Vanwa")

        self.file_fd = os.open(self.path, os.O_RDONLY)
        self.addCleanup(os.close, self.file_fd)

        self.identity = descriptor_identity(self.file_fd)

    def test_owned_file_removed(self):
        self.assertTrue(
            unlink_owned_at(self.fd, self.name, self.identity)
        )
        self.assertFalse(self.path.exists())

    def test_missing_file(self):
        self.path.unlink()

        self.assertFalse(
            unlink_owned_at(self.fd, self.name, self.identity)
        )

    def test_wrong_identity_preserved(self):
        self.assertFalse(
            unlink_owned_at(self.fd, self.name, (-1, -1))
        )
        self.assertEqual(self.path.read_bytes(), b"Vanwa")

    def test_replacement_preserved(self):
        self.path.rename(self.directory / "original")
        self.path.write_bytes(b"Protected")

        self.assertFalse(
            unlink_owned_at(self.fd, self.name, self.identity)
        )
        self.assertEqual(self.path.read_bytes(), b"Protected")

    def test_symbolic_replacement_preserved(self):
        target = self.directory / "protected.json"
        target.write_bytes(b"Protected")

        self.path.unlink()
        self.path.symlink_to(target)

        self.assertFalse(
            unlink_owned_at(self.fd, self.name, self.identity)
        )
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(target.read_bytes(), b"Protected")

    def test_directory_preserved(self):
        self.path.unlink()
        self.path.mkdir()

        self.assertFalse(
            unlink_owned_at(self.fd, self.name, self.identity)
        )
        self.assertTrue(self.path.is_dir())

    def test_parent_traversal_rejected(self):
        with self.assertRaises(ValueError):
            unlink_owned_at(
                self.fd,
                "../protected.json",
                self.identity,
            )

    def test_absolute_path_rejected(self):
        with self.assertRaises(ValueError):
            unlink_owned_at(
                self.fd,
                str(self.path),
                self.identity,
            )

    def test_cleanup_synchronizes_directory(self):
        error = OSError("Initial failure")

        with patch(
            "document_storage.sync_directory_fd"
        ) as sync:
            self.assertTrue(
                cleanup_failed_document(
                    self.fd,
                    self.name,
                    self.identity,
                    error,
                )
            )

        sync.assert_called_once_with(self.fd)
        self.assertFalse(self.path.exists())

    def test_cleanup_error_preserves_initial_failure(self):
        error = OSError("Initial failure")

        with patch(
            "document_storage.os.unlink",
            side_effect=PermissionError("Cleanup denied"),
        ):
            self.assertFalse(
                cleanup_failed_document(
                    self.fd,
                    self.name,
                    self.identity,
                    error,
                )
            )

        self.assertEqual(str(error), "Initial failure")
        self.assertIn("Cleanup denied", error.__notes__[0])
        self.assertTrue(self.path.exists())

    def test_cleanup_sync_failure_reported(self):
        error = OSError("Initial failure")

        with patch(
            "document_storage.sync_directory_fd",
            side_effect=OSError("Sync failed"),
        ):
            self.assertFalse(
                cleanup_failed_document(
                    self.fd,
                    self.name,
                    self.identity,
                    error,
                )
            )

        self.assertIn("Sync failed", error.__notes__[0])
        self.assertFalse(self.path.exists())

    def test_uncertain_identity_reported(self):
        error = OSError("Initial failure")

        self.assertFalse(
            cleanup_failed_document(
                self.fd,
                self.name,
                (-1, -1),
                error,
            )
        )

        self.assertTrue(error.__notes__)
        self.assertTrue(self.path.exists())

    def test_pending_detection(self):
        self.assertEqual(
            list_pending_documents(self.root),
            (self.path,),
        )

    def test_pending_detection_read_only(self):
        before = self.path.read_bytes()

        list_pending_documents(self.root)

        self.assertEqual(self.path.read_bytes(), before)

    def test_unrelated_files_ignored(self):
        (self.directory / "report.json").write_bytes(b"Report")
        (self.directory / ".vanwa-pending-invalid.tmp").touch()

        self.assertEqual(
            list_pending_documents(self.root),
            (self.path,),
        )

    def test_symbolic_pending_ignored(self):
        alias = self.directory / (
            ".vanwa-pending-" + "b" * 32 + ".tmp"
        )
        alias.symlink_to(self.path)

        self.assertEqual(
            list_pending_documents(self.root),
            (self.path,),
        )

    def test_pending_directory_ignored(self):
        directory = self.directory / (
            ".vanwa-pending-" + "b" * 32 + ".tmp"
        )
        directory.mkdir()

        self.assertEqual(
            list_pending_documents(self.root),
            (self.path,),
        )

    def test_missing_root(self):
        self.assertEqual(
            list_pending_documents(self.root / "missing"),
            (),
        )


if __name__ == "__main__":
    unittest.main()
