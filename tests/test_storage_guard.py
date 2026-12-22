"""Non-destructive storage availability qualification."""

import errno
import os
import sys
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "app"),
)

from storage_guard import StorageGuard, inspect_storage


class StorageGuardTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name) / "certificat"
        self.guard = StorageGuard.capture(self.root)

    def test_available(self):
        self.assertEqual(
            self.guard.check(),
            self.root,
        )

    def test_missing_directory(self):
        self.root.rmdir()

        with self.assertRaises(OSError):
            self.guard.check()

        self.assertFalse(self.root.exists())

    def test_replaced_directory(self):
        previous = self.root.with_name("previous")
        self.root.rename(previous)
        self.root.mkdir()

        with self.assertRaises(OSError) as caught:
            self.guard.check()

        self.assertEqual(
            caught.exception.errno,
            errno.ESTALE,
        )

    def test_original_directory_restored(self):
        previous = self.root.with_name("previous")
        self.root.rename(previous)

        with self.assertRaises(OSError):
            self.guard.check()

        previous.rename(self.root)

        self.assertEqual(
            self.guard.check(),
            self.root,
        )

    def test_mount_changed(self):
        with patch(
            "storage_guard.mount_id",
            return_value=self.guard.identity.mount + 1,
        ):
            with self.assertRaises(OSError) as caught:
                self.guard.check()

        self.assertEqual(
            caught.exception.errno,
            errno.ESTALE,
        )

    def test_readonly(self):
        original = os.statvfs(self.root)
        values = list(original)
        values[8] |= os.ST_RDONLY

        with patch(
            "storage_guard.os.fstatvfs",
            return_value=os.statvfs_result(values),
        ):
            with self.assertRaises(OSError) as caught:
                self.guard.check()

        self.assertEqual(
            caught.exception.errno,
            errno.EROFS,
        )

    def test_full_storage(self):
        original = os.statvfs(self.root)
        values = list(original)
        values[4] = 0

        with patch(
            "storage_guard.os.fstatvfs",
            return_value=os.statvfs_result(values),
        ):
            with self.assertRaises(OSError) as caught:
                self.guard.check()

        self.assertEqual(
            caught.exception.errno,
            errno.ENOSPC,
        )

    def test_io_failure(self):
        with patch(
            "storage_guard.validate_destination",
            side_effect=OSError(errno.EIO, "Erreur E/S"),
        ):
            with self.assertRaises(OSError) as caught:
                self.guard.check()

        self.assertEqual(
            caught.exception.errno,
            errno.EIO,
        )

    def test_replacement_during_probe(self):
        def replace_directory(root):
            root.rename(root.with_name("previous"))
            root.mkdir()
            return root

        with patch(
            "storage_guard.validate_destination",
            side_effect=replace_directory,
        ):
            with self.assertRaises(OSError) as caught:
                self.guard.check()

        self.assertEqual(
            caught.exception.errno,
            errno.ESTALE,
        )

    def test_identity_stable_after_write(self):
        (self.root / "test.txt").write_text("Vanwa")

        self.assertEqual(
            inspect_storage(self.root),
            self.guard.identity,
        )


if __name__ == "__main__":
    unittest.main()
