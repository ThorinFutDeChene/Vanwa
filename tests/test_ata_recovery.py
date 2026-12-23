import os
import sys
import json
import stat
import tempfile
import unittest

from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from ata_physical import ATAPlan
from ata_recovery import ATARecoveryStore


class RecoveryTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        certificates = self.root / "certificat"
        certificates.mkdir()

        self.guard = SimpleNamespace(
            root=certificates,
            identity=SimpleNamespace(
                device=certificates.stat().st_dev
            ),
            check=Mock(),
        )

        self.store = ATARecoveryStore(self.guard)

        self.plan = ATAPlan(
            "/dev/sdb",
            "8:16",
            "TEST-SSD",
            512000,
            "ATA Secure Erase",
        )

        self.password = "a" * 32

        self.directory = (
            self.root / ".vanwa-ata-recovery"
        )

        self.path = (
            self.directory
            / self.store.filename(self.plan)
        )

    def save(self):
        self.store.save(
            self.plan, self.password
        )

    def test_persistent_recovery(self):
        self.save()

        reopened = ATARecoveryStore(self.guard)

        self.assertEqual(
            reopened.load(self.plan),
            self.password,
        )

    def test_permissions(self):
        self.save()

        self.assertEqual(
            stat.S_IMODE(self.directory.stat().st_mode),
            0o700,
        )

        self.assertEqual(
            stat.S_IMODE(self.path.stat().st_mode),
            0o600,
        )

    def test_no_overwrite(self):
        self.save()

        with self.assertRaises(FileExistsError):
            self.store.save(self.plan, "b" * 32)

        self.assertEqual(
            self.store.load(self.plan),
            self.password,
        )

    def test_clear_after_completion(self):
        self.save()

        self.store.clear(self.plan)

        self.assertFalse(self.path.exists())

    def test_invalid_password(self):
        with self.assertRaises(ValueError):
            self.store.save(self.plan, "invalid")

        self.assertFalse(self.path.exists())

    def test_other_serial(self):
        self.save()

        with self.assertRaises(FileNotFoundError):
            self.store.load(
                replace(self.plan, serial="OTHER")
            )

    def test_changed_plan_refused(self):
        self.save()

        with self.assertRaises(PermissionError):
            self.store.load(
                replace(self.plan, path="/dev/sdc")
            )

    def test_directory_symlink_refused(self):
        target = self.root / "other"
        target.mkdir()

        self.directory.symlink_to(target)

        with self.assertRaises(OSError):
            self.save()

        self.assertEqual(list(target.iterdir()), [])

    def test_file_symlink_refused(self):
        self.directory.mkdir(mode=0o700)

        target = self.root / "other.txt"
        target.write_text("unchanged")

        self.path.symlink_to(target)

        with self.assertRaises(OSError):
            self.save()

        self.assertEqual(
            target.read_text(), "unchanged"
        )

    def test_storage_changed(self):
        self.guard.check.side_effect = (
            OSError("Storage changed")
        )

        with self.assertRaises(OSError):
            self.save()

        self.assertFalse(self.path.exists())

    def test_corrupted_record(self):
        self.save()

        self.path.write_text("invalid")

        with self.assertRaises(json.JSONDecodeError):
            self.store.load(self.plan)

    def test_unsafe_permissions_refused(self):
        self.save()

        self.path.chmod(0o644)

        with self.assertRaises(PermissionError):
            self.store.load(self.plan)

    def test_no_certificate_export(self):
        self.save()

        self.assertEqual(
            list(self.guard.root.iterdir()),
            [],
        )

    def test_missing_recovery_not_silently_cleared(self):
        with self.assertRaises(FileNotFoundError):
            self.store.clear(self.plan)

    def test_wrong_device_refused(self):
        self.guard.identity.device = -1

        with self.assertRaises(PermissionError):
            self.save()

    def test_sync_failure_refused(self):
        with patch(
            "ata_recovery.os.fsync",
            side_effect=OSError("Sync failed"),
        ):
            with self.assertRaises(OSError):
                self.save()


if __name__ == "__main__":
    unittest.main()
