import sys
import json
import unittest
import subprocess
import os
import stat
from types import SimpleNamespace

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
            "mn": "SSD", "fr": "TESTFW", "cntlid": 1,
            "sanicap": 7,
            "oacs": 2,
            "fna": 4,
            "nn": 1,
        }

        self.geometry = (self.disk.major_minor, self.disk.size, 512)
        self.namespace = {"nsze": self.disk.size // 512, "ncap": self.disk.size // 512, "nuse": 123,
                          "flbas": 0, "dps": 0, "lbafs": [{"ms": 0, "ds": 9}],
                          "nguid": "0" * 32, "eui64": "0" * 16}

        for name, patcher in (
            ("open", patch.object(evidence.os, "open", return_value=42)),
            ("close", patch.object(evidence.os, "close")),
            ("descriptor", patch.object(evidence, "controller_descriptor", return_value=(1, 2, 3))),
            ("topology", patch.object(evidence, "validate_topology", return_value=("controller", "namespace", "nqn"))),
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

    def responses(self, identity=None, active=None, allocated=None, namespace=None):
        return [
            self.identity if identity is None else identity,
            {"nsid_list": [1] if active is None else active},
            {"nsid_list": [1] if allocated is None else allocated},
            self.namespace if namespace is None else namespace,
        ]

    def test_native_scope(self):
        self.native.side_effect = self.responses() * 2

        result = evidence.collect_evidence(self.disk, self.geometry)

        self.assertEqual(result.scope.nsid, 1)
        self.assertEqual(result.scope.controller, "/dev/nvme0")
        self.assertTrue(result.capabilities.sanitize_block)
        self.assertRegex(result.scope.identity_evidence, r"^[0-9a-f]{64}$")
        self.assertEqual(self.guard.call_count, 5)
        self.close.assert_called_once_with(42)

        self.assertEqual(
            self.native.call_args_list,
            [
                call("id-ctrl", "/dev/nvme0", controller_fd=42),
                call("list-ns", "/dev/nvme0", controller_fd=42),
                call("list-ns", "/dev/nvme0", "--all", controller_fd=42),
                call("id-ns", "/dev/nvme0", "--namespace-id=1", controller_fd=42),
            ] * 2,
        )

    def test_hidden_namespace_refused(self):
        self.native.side_effect = self.responses(
            allocated=[1, 2]
        )

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk, self.geometry)

    def test_multiple_active_namespaces_refused(self):
        self.native.side_effect = self.responses(active=[1, 2])

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk, self.geometry)

    def test_serial_mismatch(self):
        self.native.side_effect = self.responses(
            identity={**self.identity, "sn": "OTHER"}
        )

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk, self.geometry)

    def test_missing_serial(self):
        self.native.side_effect = self.responses(
            identity={"sanicap": 7, "oacs": 2, "fna": 4, "nn": 1}
        )

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk, self.geometry)

    def test_actual_nsid_required(self):
        self.nsid.return_value = 7
        self.native.side_effect = self.responses(
            active=[7], allocated=[7]
        ) * 2

        result = evidence.collect_evidence(self.disk, self.geometry)
        self.assertEqual(result.scope.nsid, 7)

    def test_scope_mismatch(self):
        self.nsid.return_value = 7
        self.native.side_effect = self.responses()

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk, self.geometry)

    def test_missing_inventory(self):
        self.native.side_effect = [self.identity, {}]

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk, self.geometry)

    def test_changed_evidence(self):
        self.native.side_effect = (
            self.responses()
            + self.responses(
                identity={**self.identity, "sanicap": 3}
            )
        )

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk, self.geometry)

    def test_guard_refusal(self):
        self.guard.side_effect = PermissionError("Protected")

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk, self.geometry)

        self.native.assert_not_called()

    def test_guard_change(self):
        self.native.side_effect = self.responses()
        self.guard.side_effect = [
            None, None, PermissionError("Device changed")
        ]

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk, self.geometry)

    def test_partition_refused(self):
        disk = replace(self.disk, path="/dev/nvme0n1p1")

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(disk, self.geometry)

        self.native.assert_not_called()

    def test_usb_refused(self):
        disk = replace(self.disk, transport="usb")

        with self.assertRaises(PermissionError):
            evidence.collect_evidence(disk, self.geometry)

        self.native.assert_not_called()

    def test_native_timeout(self):
        self.native.side_effect = subprocess.TimeoutExpired(
            ["nvme"], 30
        )

        with self.assertRaises(subprocess.TimeoutExpired):
            evidence.collect_evidence(self.disk, self.geometry)

    def test_native_failure(self):
        self.native.side_effect = subprocess.CalledProcessError(
            1, ["nvme"]
        )

        with self.assertRaises(subprocess.CalledProcessError):
            evidence.collect_evidence(self.disk, self.geometry)

    def test_controller_replacement_between_reads_refused(self):
        self.native.side_effect = self.responses()
        self.descriptor.side_effect = [(1, 2, 3), (1, 2, 3), (1, 4, 3)]
        with self.assertRaises(PermissionError): evidence.collect_evidence(self.disk, self.geometry)
        self.assertEqual(self.native.call_count, 1)
        self.close.assert_called_once_with(42)

    def test_namespace_capacity_mismatch(self):
        self.native.side_effect = self.responses(namespace={**self.namespace, "nsze": 1, "ncap": 1, "nuse": 0})
        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk, self.geometry)

    def test_namespace_sector_mismatch(self):
        self.native.side_effect = self.responses()
        with self.assertRaises(PermissionError):
            evidence.collect_evidence(self.disk, (self.disk.major_minor, self.disk.size, 4096))

    def test_changed_nguid_or_firmware_rejected(self):
        for changed in (self.responses(namespace={**self.namespace, "nguid": "a" * 32}),
                        self.responses(identity={**self.identity, "fr": "NEWFW"})):
            self.native.side_effect = self.responses() + changed
            with self.assertRaises(PermissionError):
                evidence.collect_evidence(self.disk, self.geometry)

    def test_utilization_not_bound_to_erase_scope(self):
        self.native.side_effect = self.responses() + self.responses(namespace={**self.namespace, "nuse": 0})
        result = evidence.collect_evidence(self.disk, self.geometry)
        self.assertRegex(result.scope.identity_evidence, r"^[0-9a-f]{64}$")

    def test_topology_change_refused(self):
        self.native.side_effect = self.responses()
        self.topology.side_effect = [('ctrl', 'ns', 'nqn'), ('ctrl-changed', 'ns', 'nqn')]
        with self.assertRaises(PermissionError): evidence.collect_evidence(self.disk, self.geometry)

    def test_missing_namespace_identifier_fails(self):
        invalid = dict(self.namespace)
        del invalid["nguid"]
        self.native.side_effect = self.responses(namespace=invalid)
        with self.assertRaises(PermissionError): evidence.collect_evidence(self.disk, self.geometry)



class NativeJSONTests(unittest.TestCase):

    def test_native_command_constraints(self):
        with patch.object(evidence.subprocess, "run") as runner:
            runner.return_value.returncode = 0
            runner.return_value.stderr = ""
            runner.return_value.stdout = '{"nsid_list":[1]}'

            result = evidence.native_json("list-ns", "/dev/nvme0")

            self.assertEqual(result, {"nsid_list": [1]})
            self.assertEqual(
                runner.call_args.args[0],
                ["/usr/sbin/nvme", "list-ns", "/dev/nvme0", "-o", "json"],
            )
            kwargs = runner.call_args.kwargs
            self.assertTrue(kwargs["check"])
            self.assertEqual(kwargs["timeout"], 30)
            self.assertEqual(kwargs["env"]["LC_ALL"], "C")
            self.assertFalse(kwargs.get("shell", False))

    def test_controller_descriptor_must_match_kernel_and_node(self):
        held = SimpleNamespace(st_mode=stat.S_IFCHR, st_dev=42, st_ino=5, st_rdev=os.makedev(242, 0))
        with patch.object(evidence.os, "fstat", return_value=held), patch.object(evidence.os, "stat", return_value=held) as current, patch.object(Path, "read_text", return_value="242:0\n") as sysdev:
            self.assertEqual(evidence.controller_descriptor(42, "/dev/nvme0"), (42, 5, held.st_rdev))
            sysdev.return_value = "242:1\n"
            with self.assertRaises(PermissionError): evidence.controller_descriptor(42, "/dev/nvme0")
            sysdev.return_value = "242:0\n"
            current.return_value = SimpleNamespace(**{**vars(held), "st_ino": 6})
            with self.assertRaises(PermissionError): evidence.controller_descriptor(42, "/dev/nvme0")

    def test_only_read_commands_and_pinned_descriptor(self):
        with patch.object(evidence.subprocess, "run") as runner:
            runner.return_value.returncode = 0
            runner.return_value.stderr = ""
            runner.return_value.stdout = '{"nsid_list":[1]}'
            self.assertEqual(evidence.native_json("list-ns", "/dev/nvme0", controller_fd=42), {"nsid_list": [1]})
            self.assertEqual(runner.call_args.args[0], ["/usr/sbin/nvme", "list-ns", "/proc/self/fd/42", "-o", "json"])
            self.assertEqual(runner.call_args.kwargs["pass_fds"], (42,))
            runner.reset_mock()
            for args in (("format", "/dev/nvme0"), ("id-ctrl", "/dev/sda"), ("list-ns", "/dev/nvme0", "--wrong")):
                with self.assertRaises(PermissionError): evidence.native_json(*args, controller_fd=42)
            runner.assert_not_called()

    def test_invalid_json(self):
        with patch.object(evidence.subprocess, "run") as runner:
            runner.return_value.returncode = 0
            runner.return_value.stderr = ""
            runner.return_value.stdout = "invalid"

            with self.assertRaises(json.JSONDecodeError):
                evidence.native_json("list-ns", "/dev/nvme0")

    def test_duplicate_nonfinite_or_stderr_refused(self):
        with patch.object(evidence.subprocess, "run") as runner:
            runner.return_value.returncode = 0
            runner.return_value.stderr = ""
            for raw in ('{"nn":1,"nn":2}', '{"x":[{"k":1,"k":2}]}', '{"n":NaN}', '{"n":1e999}'):
                runner.return_value.stdout = raw
                with self.assertRaises(ValueError):
                    evidence.native_json("list-ns", "/dev/nvme0")
            runner.return_value.stdout = '{"nsid_list":[1]}'
            runner.return_value.stderr = "warning"
            with self.assertRaises(PermissionError): evidence.native_json("list-ns", "/dev/nvme0")

    def test_invalid_inventory_types(self):
        for value in (None, {}, "1", [True], [1, 1]):
            with self.subTest(value=value):
                with self.assertRaises(PermissionError):
                    evidence.namespace_inventory(
                        {"nsid_list": value}
                    )


if __name__ == "__main__":
    unittest.main()
