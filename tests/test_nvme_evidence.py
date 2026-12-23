import sys
import json
import unittest
import subprocess

from pathlib import Path
from dataclasses import replace
from unittest.mock import patch, call

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

import nvme_evidence as evidence
from core import Disk


class NVMeEvidenceTests(unittest.TestCase):

    def setUp(self):
        self.disk = Disk(
            "/dev/nvme0n1", "Samsung", "SSD",
            "TEST-NVME", 1000000000000,
            "NVMe", "nvme", "259:0",
        )

        self.identity = {
            "sn": "TEST-NVME",
            "sanicap": 7,
            "oacs": 2,
            "fna": 4,
            "nn": 1,
        }

        for name, patcher in (
            (
                "guard",
                patch.object(evidence, "authorize_probe"),
            ),
            (
                "nsid",
                patch.object(
                    evidence,
                    "read_namespace_id",
                    return_value=1,
                ),
            ),
            (
                "native",
                patch.object(evidence, "native_json"),
            ),
        ):
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def responses(self, identity=None, active=None, allocated=None):
        return [
            self.identity if identity is None else identity,
            {"nsid_list": [1] if active is None else active},
            {"nsid_list": [1] if allocated is None else allocated},
        ]

    def test_native_scope(self):
        self.native.side_effect = self.responses() * 2

        result = evidence.collect_evidence(self.disk)

        self.assertEqual(result.scope.nsid, 1)
        self.assertEqual(result.scope.controller, "/dev/nvme0")
        self.assertTrue(result.capabilities.sanitize_block)
        self.assertEqual(self.guard.call_count, 4)

        self.assertEqual(
            self.native.call_args_list,
            [
                call("id-ctrl", "/dev/nvme0"),
                call("list-ns", "/dev/nvme0"),
                call("list-ns", "/dev/nvme0", "--all"),
            ] * 2,
        )

    def test_hidden_namespace_refused(self):
        self.native.side_effect = self.responses(
            allocated=[1, 2]
        )

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk)

    def test_multiple_active_namespaces_refused(self):
        self.native.side_effect = self.responses(active=[1, 2])

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk)

    def test_serial_mismatch(self):
        self.native.side_effect = self.responses(
            identity={**self.identity, "sn": "OTHER"}
        )

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk)

    def test_missing_serial(self):
        self.native.side_effect = self.responses(
            identity={"sanicap": 7, "oacs": 2, "fna": 4, "nn": 1}
        )

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk)

    def test_actual_nsid_required(self):
        self.nsid.return_value = 7
        self.native.side_effect = self.responses(
            active=[7], allocated=[7]
        ) * 2

        result = evidence.collect_evidence(self.disk)
        self.assertEqual(result.scope.nsid, 7)

    def test_scope_mismatch(self):
        self.nsid.return_value = 7
        self.native.side_effect = self.responses()

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk)

    def test_missing_inventory(self):
        self.native.side_effect = [self.identity, {}]

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk)

    def test_changed_evidence(self):
        self.native.side_effect = (
            self.responses()
            + self.responses(
                identity={**self.identity, "sanicap": 3}
            )
        )

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk)

    def test_guard_refusal(self):
        self.guard.side_effect = PermissionError("Protected")

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk)

        self.native.assert_not_called()

    def test_guard_change(self):
        self.native.side_effect = self.responses()
        self.guard.side_effect = [
            None, PermissionError("Device changed")
        ]

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk)

    def test_partition_refused(self):
        disk = replace(self.disk, path="/dev/nvme0n1p1")

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(disk)

        self.native.assert_not_called()

    def test_usb_refused(self):
        disk = replace(self.disk, transport="usb")

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(disk)

        self.native.assert_not_called()

    def test_native_timeout(self):
        self.native.side_effect = subprocess.TimeoutExpired(
            ["nvme"], 30
        )

        with self.assertRaises(subprocess.TimeoutExpired):
            evidence.collect_evidence(self.disk)

    def test_native_failure(self):
        self.native.side_effect = subprocess.CalledProcessError(
            1, ["nvme"]
        )

        with self.assertRaises(subprocess.CalledProcessError):
            evidence.collect_evidence(self.disk)


class NativeJSONTests(unittest.TestCase):

    def test_native_command_constraints(self):
        with patch.object(evidence.subprocess, "run") as runner:
            runner.return_value.stdout = '{"nsid_list":[1]}'

            result = evidence.native_json("list-ns", "/dev/nvme0")

            self.assertEqual(result, {"nsid_list": [1]})
            self.assertEqual(
                runner.call_args.args[0],
                ["nvme", "list-ns", "/dev/nvme0", "-o", "json"],
            )
            kwargs = runner.call_args.kwargs
            self.assertTrue(kwargs["check"])
            self.assertEqual(kwargs["timeout"], 30)
            self.assertEqual(kwargs["env"]["LC_ALL"], "C")
            self.assertFalse(kwargs.get("shell", False))

    def test_invalid_json(self):
        with patch.object(evidence.subprocess, "run") as runner:
            runner.return_value.stdout = "invalid"

            with self.assertRaises(json.JSONDecodeError):
                evidence.native_json("list-ns", "/dev/nvme0")

    def test_invalid_inventory_types(self):
        for value in (None, {}, "1", [True], [1, 1]):
            with self.subTest(value=value):
                with self.assertRaises(PermissionError):
                    evidence.namespace_inventory(
                        {"nsid_list": value}
                    )


if __name__ == "__main__":
    unittest.main()
