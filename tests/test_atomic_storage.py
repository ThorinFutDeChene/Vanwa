"""Atomic document publication tests."""

import errno
import os
import json
import sys
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from document_storage import (
    save_document,
    publish_noreplace,
    list_documents,
)


class AtomicStorageTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name) / "certificat"
        self.relative = Path(
            "2026-12-22/VANWA-TEST.json"
        )
        self.destination = self.root / self.relative
        self.document = {"simulation": True}
        self.payload = json.dumps(
            self.document
        ).encode("utf-8")

    def validate(self, root):
        root.mkdir(parents=True, exist_ok=True)
        return root

    def load(self, path):
        return json.loads(
            path.read_text(encoding="utf-8")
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

    def pending(self):
        return list(
            self.root.rglob(".vanwa-pending-*")
        )

    def test_atomic_success(self):
        self.assertEqual(self.save(), self.destination)
        self.assertEqual(
            self.destination.read_bytes(),
            self.payload,
        )

    def test_no_temporary_after_success(self):
        self.save()
        self.assertEqual(self.pending(), [])

    def test_destination_absent_before_publication(self):
        def inspect(source, destination, **kwargs):
            self.assertFalse(self.destination.exists())
            self.assertEqual(
                Path(
                    f"/proc/self/fd/{kwargs['source_fd']}"
                ).joinpath(source).read_bytes(),
                self.payload,
            )
            publish_noreplace(source, destination, **kwargs)

        with patch(
            "document_storage.publish_noreplace",
            side_effect=inspect,
        ):
            self.save()

    def test_pending_not_listed(self):
        def inspect(source, destination, **kwargs):
            self.assertEqual(
                list_documents(
                    self.root,
                    lambda name: True,
                ),
                [],
            )
            publish_noreplace(source, destination, **kwargs)

        with patch(
            "document_storage.publish_noreplace",
            side_effect=inspect,
        ):
            self.save()

    def test_existing_document_preserved(self):
        self.save()
        before = self.destination.read_bytes()

        with self.assertRaises(FileExistsError):
            self.save()

        self.assertEqual(
            self.destination.read_bytes(),
            before,
        )

    def test_concurrent_destination_preserved(self):
        def concurrent(source, destination, **kwargs):
            self.destination.write_bytes(b"existing")
            publish_noreplace(source, destination, **kwargs)

        with patch(
            "document_storage.publish_noreplace",
            side_effect=concurrent,
        ):
            with self.assertRaises(FileExistsError):
                self.save()

        self.assertEqual(
            self.destination.read_bytes(),
            b"existing",
        )
        self.assertEqual(self.pending(), [])

    def test_publication_failure(self):
        with patch(
            "document_storage.publish_noreplace",
            side_effect=OSError(errno.EIO, "I/O error"),
        ):
            with self.assertRaises(OSError):
                self.save()

        self.assertFalse(self.destination.exists())
        self.assertEqual(self.pending(), [])

    def test_unsupported_atomic_publication(self):
        with patch(
            "document_storage.publish_noreplace",
            side_effect=OSError(
                errno.EOPNOTSUPP,
                "Unsupported",
            ),
        ):
            with self.assertRaises(OSError):
                self.save()

        self.assertFalse(self.destination.exists())
        self.assertEqual(self.pending(), [])

    def test_sync_failure_before_publication(self):
        with patch(
            "document_storage.os.fsync",
            side_effect=OSError("Sync failure"),
        ):
            with patch(
                "document_storage.publish_noreplace"
            ) as publish:
                with self.assertRaises(OSError):
                    self.save()

                publish.assert_not_called()

        self.assertFalse(self.destination.exists())
        self.assertEqual(self.pending(), [])

    def test_readback_failure_cleanup(self):
        with patch.object(
            self,
            "load",
            return_value={},
        ):
            with self.assertRaises(OSError):
                self.save()

        self.assertFalse(self.destination.exists())
        self.assertEqual(self.pending(), [])

    def test_directory_sync_failure_cleanup(self):
        with patch(
            "document_storage.sync_directory_fd",
            side_effect=OSError("Sync failure"),
        ):
            with self.assertRaises(OSError):
                self.save()

        self.assertFalse(self.destination.exists())
        self.assertEqual(self.pending(), [])

    def test_symbolic_destination_preserved(self):
        self.destination.parent.mkdir(parents=True)

        target = self.root / "external"
        target.write_bytes(b"protected")

        self.destination.symlink_to(target)

        with self.assertRaises(FileExistsError):
            self.save()

        self.assertTrue(self.destination.is_symlink())
        self.assertEqual(target.read_bytes(), b"protected")

    def test_dangling_symbolic_destination_preserved(self):
        self.destination.parent.mkdir(parents=True)

        target = self.root / "missing"
        self.destination.symlink_to(target)

        with self.assertRaises(FileExistsError):
            self.save()

        self.assertTrue(self.destination.is_symlink())
        self.assertFalse(target.exists())

    def test_publish_noreplace_direct(self):
        self.root.mkdir()

        source = self.root / "source"
        destination = self.root / "destination"

        source.write_bytes(b"new")
        destination.write_bytes(b"old")

        with self.assertRaises(FileExistsError):
            publish_noreplace(source, destination)

        self.assertEqual(source.read_bytes(), b"new")
        self.assertEqual(destination.read_bytes(), b"old")


if __name__ == "__main__":
    unittest.main()
