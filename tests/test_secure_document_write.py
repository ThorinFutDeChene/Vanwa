"""Non-destructive qualification of anchored document writes."""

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
    publish_noreplace,
    verify_directory_identity,
)


class SecureDocumentWriteTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.base = Path(temporary.name)
        self.root = self.base / "certificat"
        self.relative = Path("2026-12-22/VANWA-TEST.json")
        self.destination = self.root / self.relative
        self.document = {"simulation": True}
        self.payload = json.dumps(self.document).encode()

    def validate(self, root):
        root.mkdir(parents=True, exist_ok=True)
        return root

    def load(self, path):
        return json.loads(path.read_text())

    def save(self):
        return save_document(
            self.root,
            self.relative,
            self.payload,
            self.document,
            validate_destination=self.validate,
            loader=self.load,
        )

    def test_anchored_roundtrip(self):
        self.assertEqual(self.save(), self.destination)
        self.assertEqual(
            self.destination.read_bytes(),
            self.payload,
        )

    def test_publication_uses_directory_descriptors(self):
        def capture(source, destination, **kwargs):
            self.assertGreaterEqual(kwargs["source_fd"], 0)
            self.assertEqual(
                kwargs["source_fd"],
                kwargs["destination_fd"],
            )
            self.assertEqual(Path(source).name, source)
            self.assertEqual(Path(destination).name, destination)

            publish_noreplace(
                source,
                destination,
                **kwargs,
            )

        with patch(
            "document_storage.publish_noreplace",
            side_effect=capture,
        ):
            self.save()

    def test_date_substitution_before_publication(self):
        moved = self.root / "moved"
        external = self.base / "external"
        external.mkdir()

        calls = 0

        def substitute(path, fd):
            nonlocal calls
            calls += 1

            if calls == 4:
                path.rename(moved)
                path.symlink_to(
                    external,
                    target_is_directory=True,
                )

            verify_directory_identity(path, fd)

        with patch(
            "document_storage.verify_directory_identity",
            side_effect=substitute,
        ):
            with self.assertRaises(OSError):
                self.save()

        self.assertEqual(list(external.iterdir()), [])
        self.assertEqual(list(moved.iterdir()), [])

    def test_date_substitution_during_publication(self):
        moved = self.root / "moved"
        external = self.base / "external"
        external.mkdir()

        def substitute(source, destination, **kwargs):
            self.destination.parent.rename(moved)
            self.destination.parent.symlink_to(
                external,
                target_is_directory=True,
            )

            publish_noreplace(
                source,
                destination,
                **kwargs,
            )

        with patch(
            "document_storage.publish_noreplace",
            side_effect=substitute,
        ):
            with self.assertRaises(OSError):
                self.save()

        self.assertEqual(list(external.iterdir()), [])
        self.assertEqual(list(moved.iterdir()), [])

    def test_root_substitution_during_publication(self):
        moved = self.base / "moved"
        external = self.base / "external"
        external.mkdir()

        def substitute(source, destination, **kwargs):
            self.root.rename(moved)
            self.root.symlink_to(
                external,
                target_is_directory=True,
            )

            publish_noreplace(
                source,
                destination,
                **kwargs,
            )

        with patch(
            "document_storage.publish_noreplace",
            side_effect=substitute,
        ):
            with self.assertRaises(OSError):
                self.save()

        self.assertEqual(list(external.iterdir()), [])
        self.assertFalse((moved / self.relative).exists())

    def test_concurrent_file_preserved(self):
        def concurrent(source, destination, **kwargs):
            self.destination.write_bytes(b"protected")

            publish_noreplace(
                source,
                destination,
                **kwargs,
            )

        with patch(
            "document_storage.publish_noreplace",
            side_effect=concurrent,
        ):
            with self.assertRaises(FileExistsError):
                self.save()

        self.assertEqual(
            self.destination.read_bytes(),
            b"protected",
        )

    def test_replacement_not_removed_on_failure(self):
        def replace(path):
            original = path.with_suffix(".backup")
            path.rename(original)
            path.write_bytes(b"protected")
            raise OSError("Readback failure")

        with patch.object(
            self,
            "load",
            side_effect=replace,
        ):
            with self.assertRaises(OSError):
                self.save()

        self.assertEqual(
            self.destination.read_bytes(),
            b"protected",
        )

    def test_no_pending_after_success(self):
        self.save()

        self.assertEqual(
            list(self.root.rglob(".vanwa-pending-*")),
            [],
        )

    def test_no_pending_after_sync_failure(self):
        with patch(
            "document_storage.os.fsync",
            side_effect=OSError("Sync failure"),
        ):
            with self.assertRaises(OSError):
                self.save()

        self.assertEqual(
            list(self.root.rglob(".vanwa-pending-*")),
            [],
        )

    def test_descriptor_leak_after_success(self):
        before = len(os.listdir("/proc/self/fd"))
        self.save()
        after = len(os.listdir("/proc/self/fd"))

        self.assertEqual(before, after)

    def test_descriptor_leak_after_failure(self):
        before = len(os.listdir("/proc/self/fd"))

        with patch(
            "document_storage.publish_noreplace",
            side_effect=OSError("Publication failure"),
        ):
            with self.assertRaises(OSError):
                self.save()

        after = len(os.listdir("/proc/self/fd"))

        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
