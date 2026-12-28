import subprocess
import sys
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import ssd_capabilities as probe


ATA = """
Security:
        supported
        not enabled
        not locked
        not frozen
        not expired: security count
        supported: enhanced erase
"""


class SSDCapabilitiesTests(unittest.TestCase):

    def setUp(self):
        self.ata = SimpleNamespace(
            kind="SSD", transport="sata", path="/dev/sdb"
        )
        self.nvme = SimpleNamespace(
            kind="NVMe", transport="nvme", path="/dev/nvme0n1"
        )

        for name, patcher in (
            ("fixtures", patch.object(probe, "fixtures", return_value=[])),
            ("guard", patch.object(probe, "authorize_probe")),
            ("runner", patch.object(probe.subprocess, "run")),
        ):
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def test_ata_identify(self):
        self.runner.return_value.stdout = ATA
        result = probe.probe_capabilities(self.ata)
        self.assertTrue(result.security_known)
        self.assertTrue(result.security_supported)
        self.assertTrue(result.enhanced_erase)
        self.assertEqual(self.guard.call_count, 2)
        self.assertEqual(
            self.runner.call_args.args[0],
            ["hdparm", "-I", "/dev/sdb"],
        )

    def test_nvme_identify(self):
        self.runner.return_value.stdout = (
            '{"sanicap":7,"oacs":2,"fna":4,"nn":1}'
        )
        result = probe.probe_capabilities(self.nvme)
        self.assertTrue(result.known)
        self.assertTrue(result.sanitize_block)
        self.assertEqual(result.namespace_count, 1)
        self.assertEqual(self.guard.call_count, 2)
        self.assertEqual(
            self.runner.call_args.args[0],
            ["nvme", "id-ctrl", "/dev/nvme0n1", "-o", "json"],
        )

    def test_ata_frozen(self):
        self.runner.return_value.stdout = ATA.replace(
            "not frozen", "frozen"
        )
        self.assertTrue(probe.probe_capabilities(self.ata).blockers)

    def test_ata_unknown(self):
        self.runner.return_value.stdout = ""
        self.assertFalse(
            probe.probe_capabilities(self.ata).security_known
        )

    def test_nvme_invalid_json(self):
        self.runner.return_value.stdout = "invalid"
        self.assertFalse(probe.probe_capabilities(self.nvme).known)

    def test_fixture_refused(self):
        self.fixtures.return_value = [self.ata]
        with self.assertRaises(PermissionError):
            probe.probe_capabilities(self.ata)
        self.runner.assert_not_called()

    def test_usb_refused(self):
        self.ata.transport = "usb"
        with self.assertRaises(PermissionError):
            probe.probe_capabilities(self.ata)
        self.runner.assert_not_called()

    def test_ata_partition_refused(self):
        self.ata.path = "/dev/sdb1"
        with self.assertRaises(PermissionError):
            probe.probe_capabilities(self.ata)
        self.runner.assert_not_called()

    def test_nvme_partition_refused(self):
        self.nvme.path = "/dev/nvme0n1p1"
        with self.assertRaises(PermissionError):
            probe.probe_capabilities(self.nvme)
        self.runner.assert_not_called()

    def test_hdd_refused(self):
        self.ata.kind = "HDD"
        with self.assertRaises(ValueError):
            probe.probe_capabilities(self.ata)
        self.runner.assert_not_called()

    def test_initial_guard_failure(self):
        self.guard.side_effect = PermissionError("Protected")
        with self.assertRaises(PermissionError):
            probe.probe_capabilities(self.ata)
        self.runner.assert_not_called()

    def test_identity_change(self):
        self.runner.return_value.stdout = ATA
        self.guard.side_effect = [
            None, PermissionError("Identity changed")
        ]
        with self.assertRaises(PermissionError):
            probe.probe_capabilities(self.ata)

    def test_timeout(self):
        self.runner.side_effect = subprocess.TimeoutExpired(
            ["hdparm"], 30
        )
        with self.assertRaises(subprocess.TimeoutExpired):
            probe.probe_capabilities(self.ata)

    def test_native_command_failure(self):
        self.runner.side_effect = subprocess.CalledProcessError(
            1, ["nvme"]
        )
        with self.assertRaises(subprocess.CalledProcessError):
            probe.probe_capabilities(self.nvme)

    def test_subprocess_constraints(self):
        self.runner.return_value.stdout = ATA
        probe.probe_capabilities(self.ata)
        kwargs = self.runner.call_args.kwargs
        self.assertEqual(kwargs["timeout"], 30)
        self.assertTrue(kwargs["check"])
        self.assertTrue(kwargs["capture_output"])
        self.assertTrue(kwargs["text"])
        self.assertEqual(kwargs["env"]["LC_ALL"], "C")
        self.assertFalse(kwargs.get("shell", False))
