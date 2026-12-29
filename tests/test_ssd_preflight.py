import os
import stat
import struct
import sys
import unittest

from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

import ssd_preflight as preflight

from core import Disk
from ata import ATACapabilities
from ssd_preflight_error import SSDPreflightBlocked
from nvme_caps import parse_controller
from nvme_scope import NVMeScope
from nvme_evidence import NVMeEvidence


class SSDPreflightTests(unittest.TestCase):

    def setUp(self):
        self.disk = Disk(
            "/dev/sdb",
            "Crucial",
            "MX500",
            "TEST-SSD",
            512000,
            "SSD",
            "sata",
            "8:16",
        )

        self.info = SimpleNamespace(
            st_mode=stat.S_IFBLK,
            st_rdev=os.makedev(8, 16),
            st_ino=100,
            st_dev=20,
        )

        self.caps = ATACapabilities(
            security_known=True,
            security_supported=True,
            enhanced_erase=True,
        )

        patches = (
            ("uid", preflight.os, "geteuid", 0),
            ("live", preflight, "live_environment", True),
            ("guard", preflight, "authorize_probe", None),
            ("opened", preflight.os, "open", 42),
            ("closed", preflight.os, "close", None),
            ("fstat", preflight.os, "fstat", self.info),
            ("pathstat", preflight.os, "stat", self.info),
            (
                "probe",
                preflight,
                "probe_capabilities",
                self.caps,
            ),
            (
                "nvme",
                preflight,
                "collect_evidence",
                None,
            ),
        )

        for name, module, attr, value in patches:
            patcher = patch.object(
                module, attr, return_value=value
            )
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

        patcher = patch.object(
            preflight.fcntl,
            "ioctl",
            side_effect=self.ioctl_result,
        )

        self.ioctl = patcher.start()
        self.addCleanup(patcher.stop)

    def ioctl_result(self, fd, command, buffer):
        if command == preflight.BLKGETSIZE64:
            return struct.pack("=Q", self.disk.size)

        if command == preflight.BLKSSZGET:
            return struct.pack("=I", 512)

        raise AssertionError("Unexpected ioctl")

    def inspect(self):
        with preflight.inspect_exclusive(self.disk) as result:
            return result

    def test_ata_preflight(self):
        result = self.inspect()

        self.assertEqual(result.capacity, self.disk.size)
        self.assertEqual(result.logical_sector_size, 512)
        self.assertEqual(result.capabilities, self.caps)
        self.assertIsNone(result.scope)
        self.closed.assert_called_once_with(42)

    def test_sanitize_evidence_required_and_freeze_not_overridden(self):
        self.probe.return_value=replace(self.caps,sanitize_supported=True,block_erase=True,frozen=True)
        with patch.object(preflight,'collect_ata_sanitize',return_value='idle-proof') as observed:
            with self.assertRaises(SSDPreflightBlocked) as cm:self.inspect()
            self.assertEqual(cm.exception.code,'ATA_FROZEN')
            observed.assert_called_once()
        self.probe.return_value=replace(self.probe.return_value,frozen=False)
        with patch.object(preflight,'collect_ata_sanitize',side_effect=SSDPreflightBlocked('ATA_SANITIZE_NOT_IDLE')):
            with self.assertRaises(SSDPreflightBlocked) as cm:self.inspect()
            self.assertEqual(cm.exception.code,'ATA_SANITIZE_NOT_IDLE')
        with patch.object(preflight,'collect_ata_sanitize',return_value='idle-proof'):
            self.assertEqual(self.inspect().scope,'idle-proof')

    def test_exclusive_read_only(self):
        self.inspect()

        self.opened.assert_called_once_with(
            self.disk.path,
            os.O_RDONLY
            | os.O_EXCL
            | os.O_NOFOLLOW
            | os.O_CLOEXEC,
        )

    def test_root_required(self):
        self.uid.return_value = 1000

        with self.assertRaises(PermissionError):
            self.inspect()

        self.opened.assert_not_called()

    def test_live_required(self):
        self.live.return_value = False

        with self.assertRaises(PermissionError):
            self.inspect()

        self.opened.assert_not_called()

    def test_usb_refused(self):
        self.disk = replace(self.disk, transport="usb")

        with self.assertRaises(PermissionError):
            self.inspect()

        self.opened.assert_not_called()

    def test_partition_refused(self):
        self.disk = replace(self.disk, path="/dev/sdb1")

        with self.assertRaises(PermissionError):
            self.inspect()

        self.opened.assert_not_called()

    def test_busy_device_refused(self):
        self.opened.side_effect = OSError("Device busy")

        with self.assertRaises(OSError):
            self.inspect()

        self.probe.assert_not_called()
        self.closed.assert_not_called()

    def test_regular_file_refused(self):
        self.info.st_mode = stat.S_IFREG

        with self.assertRaises(PermissionError):
            self.inspect()

        self.closed.assert_called_once_with(42)

    def test_identity_change(self):
        self.info.st_rdev = os.makedev(8, 32)

        with self.assertRaises(PermissionError):
            self.inspect()

        self.probe.assert_not_called()

    def test_capacity_change(self):
        self.ioctl.side_effect = None
        self.ioctl.return_value = struct.pack("=Q", 1024)

        with self.assertRaises(
            (PermissionError, struct.error)
        ):
            self.inspect()

        self.closed.assert_called_once_with(42)

    def test_invalid_sector(self):
        self.ioctl.side_effect = (
            lambda fd, command, buffer:
            struct.pack("=Q", self.disk.size)
            if command == preflight.BLKGETSIZE64
            else struct.pack("=I", 1000)
        )

        with self.assertRaises(PermissionError):
            self.inspect()

    def test_path_replaced(self):
        self.pathstat.return_value = SimpleNamespace(
            **{**vars(self.info), "st_ino": 999}
        )

        with self.assertRaises(PermissionError):
            self.inspect()

        self.probe.assert_not_called()

    def test_frozen_device_refused(self):
        self.probe.return_value = replace(
            self.caps, frozen=True
        )

        with self.assertRaises(SSDPreflightBlocked) as cm:
            self.inspect()
        self.assertEqual(cm.exception.code, "ATA_FROZEN")

        self.closed.assert_called_once_with(42)

    def test_guard_change(self):
        self.guard.side_effect = [
            None, PermissionError("Protected")
        ]

        with self.assertRaises(PermissionError):
            self.inspect()

        self.closed.assert_called_once_with(42)

    def test_lock_held_until_context_exit(self):
        with preflight.inspect_exclusive(self.disk):
            self.closed.assert_not_called()

        self.closed.assert_called_once_with(42)

    def test_close_on_consumer_failure(self):
        with self.assertRaises(RuntimeError):
            with preflight.inspect_exclusive(self.disk):
                raise RuntimeError("Failure")

        self.closed.assert_called_once_with(42)

    def test_nvme_preflight(self):
        self.disk = replace(
            self.disk,
            path="/dev/nvme0n1",
            kind="NVMe",
            transport="nvme",
            major_minor="259:0",
        )

        self.info.st_rdev = os.makedev(259, 0)

        scope = NVMeScope(
            "/dev/nvme0",
            self.disk.path,
            1,
            self.disk.serial,
            self.disk.major_minor,
        )

        capabilities = parse_controller({
            "sanicap": 7,
            "oacs": 2,
            "fna": 4,
            "nn": 1,
        })

        self.nvme.return_value = NVMeEvidence(
            scope, capabilities
        )

        result = self.inspect()

        self.assertEqual(result.scope, scope)
        self.probe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
