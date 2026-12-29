import sys
import unittest
import tempfile

from pathlib import Path
from dataclasses import replace

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from core import Disk
from nvme_caps import parse_controller
from nvme_scope import validate_scope, validate_topology


class NVMeScopeTests(unittest.TestCase):

    def setUp(self):
        self.disk = Disk(
            "/dev/nvme0n1", "Samsung", "SSD",
            "TEST-NVME", 1000000000000,
            "NVMe", "nvme", "259:0",
        )

        self.caps = parse_controller({
            "sanicap": 7,
            "oacs": 2,
            "fna": 4,
            "nn": 1,
        })

        self.args = {
            "controller": "/dev/nvme0",
            "controller_serial": "TEST-NVME",
            "namespace_id": 1,
            "active_ids": [1],
            "allocated_ids": [1],
        }

    def validate(self, **changes):
        return validate_scope(
            self.disk,
            self.caps,
            **{**self.args, **changes},
        )

    def test_single_namespace(self):
        result = self.validate()
        self.assertEqual(result.nsid, 1)
        self.assertEqual(result.controller, "/dev/nvme0")
        self.assertEqual(result.namespace, "/dev/nvme0n1")

    def test_controller_mismatch(self):
        with self.assertRaises(PermissionError):
            self.validate(controller="/dev/nvme1")

    def test_serial_mismatch(self):
        with self.assertRaises(PermissionError):
            self.validate(controller_serial="OTHER")

    def test_serial_missing(self):
        self.disk = replace(self.disk, serial="")
        with self.assertRaises(PermissionError):
            self.validate(controller_serial="")

    def test_multiple_namespaces(self):
        self.caps = replace(self.caps, namespace_count=2)
        with self.assertRaises(PermissionError):
            self.validate()

    def test_unknown_capabilities(self):
        self.caps = parse_controller({})
        with self.assertRaises(PermissionError):
            self.validate()

    def test_hidden_allocated_namespace(self):
        with self.assertRaises(PermissionError):
            self.validate(allocated_ids=[1, 2])

    def test_multiple_active_namespaces(self):
        with self.assertRaises(PermissionError):
            self.validate(active_ids=[1, 2])

    def test_missing_active_namespace(self):
        with self.assertRaises(PermissionError):
            self.validate(active_ids=[])

    def test_missing_allocated_namespace(self):
        with self.assertRaises(PermissionError):
            self.validate(allocated_ids=[])

    def test_incomplete_inventory(self):
        with self.assertRaises(PermissionError):
            self.validate(allocated_ids=None)

    def test_duplicate_namespace(self):
        with self.assertRaises(PermissionError):
            self.validate(active_ids=[1, 1])

    def test_invalid_namespace_ids(self):
        for value in (0, -1, True, "1", 0xffffffff):
            with self.subTest(value=value):
                with self.assertRaises(PermissionError):
                    self.validate(namespace_id=value)

    def test_partition_refused(self):
        self.disk = replace(
            self.disk, path="/dev/nvme0n1p1"
        )
        with self.assertRaises(PermissionError):
            self.validate()

    def test_non_nvme_refused(self):
        self.disk = replace(
            self.disk, kind="SSD", transport="sata"
        )
        with self.assertRaises(PermissionError):
            self.validate()

    def test_invalid_major_minor(self):
        self.disk = replace(self.disk, major_minor="")
        with self.assertRaises(PermissionError):
            self.validate()

    def test_invalid_capacity(self):
        self.disk = replace(self.disk, size=0)
        with self.assertRaises(PermissionError):
            self.validate()

    def test_namespace_id_not_inferred_from_path(self):
        result = self.validate(
            namespace_id=7,
            active_ids=[7],
            allocated_ids=[7],
        )
        self.assertEqual(result.nsid, 7)

    def test_native_topology_and_multiple_controller_refusal(self):
        scope = self.validate()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            ctrls = root / 'class/nvme'; ctrls.mkdir(parents=True)
            blocks = root / 'class/block'; blocks.mkdir(parents=True)
            phys = root / 'devices/pci/nvme0'; phys.mkdir(parents=True)
            ns = phys / 'nvme0n1'; ns.mkdir()
            (phys / 'transport').write_text('pcie\n')
            (phys / 'subsysnqn').write_text('nqn.example\n')
            (ctrls / 'nvme0').symlink_to(phys)
            (blocks / 'nvme0n1').symlink_to(ns)
            self.assertEqual(validate_topology(self.disk, scope, sysroot=root), (str(phys), str(ns), 'nqn.example'))
            extra = ctrls / 'nvme1'; extra.mkdir()
            (extra / 'subsysnqn').write_text('nqn.example\n')
            with self.assertRaises(PermissionError): validate_topology(self.disk, scope, sysroot=root)
            (extra / 'subsysnqn').write_text('nqn.other\n')
            (phys / 'transport').write_text('tcp\n')
            with self.assertRaises(PermissionError): validate_topology(self.disk, scope, sysroot=root)



if __name__ == "__main__":
    unittest.main()
