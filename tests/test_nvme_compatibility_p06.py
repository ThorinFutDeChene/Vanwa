import sys
import json
import unittest
import subprocess

from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

import nvme_evidence as e


class NVMeCompatibility(unittest.TestCase):

    def setUp(self):
        self.identity = {
            "oacs": 0x17,
            "nn": 1,
            "sanicap": 0x60000002,
            "fna": 0,
        }

    def test_integer_format(self):
        self.assertEqual(
            e.namespace_inventory({"nsid_list": [1]}),
            (1,)
        )

    def test_object_format(self):
        self.assertEqual(
            e.namespace_inventory({
                "nsid_list": [{"nsid": 1}]
            }),
            (1,)
        )

    def test_invalid_formats(self):
        for values in (
            [{"nsid": 0}],
            [{"nsid": True}],
            [{"nsid": "1"}],
            [{"nsid": -1}],
            [{"nsid": 0xffffffff}],
            [{"nsid": 1}, {"nsid": 1}],
            [{"nsid": 1}, 2],
            [{"unknown": 1}],
        ):
            with self.subTest(values=values):
                with self.assertRaises(PermissionError):
                    e.namespace_inventory({
                        "nsid_list": values
                    })

    def unsupported(self):
        return subprocess.CalledProcessError(
            2, ["nvme"],
            output=json.dumps({
                "type": "nvme",
                "error": "Invalid Field in Command: unsupported",
            })
        )

    def check_scope(self, identity=None, active=(1,), nsid=1):
        with patch.object(
            e, "native_json", side_effect=self.unsupported()
        ):
            return e.allocated_inventory(
                "/dev/nvme0",
                self.identity if identity is None else identity,
                active, nsid,
            )

    def test_sn530_compatibility(self):
        self.assertEqual(self.check_scope(), (1,))

    def test_namespace_management_supported(self):
        with self.assertRaises(PermissionError):
            self.check_scope({
                **self.identity, "oacs": 0x1f
            })

    def test_multiple_namespace_capacity(self):
        with self.assertRaises(PermissionError):
            self.check_scope({
                **self.identity, "nn": 2
            })

    def test_inconsistent_mnan(self):
        with self.assertRaises(PermissionError):
            self.check_scope({
                **self.identity, "mnan": 2
            })

    def test_wrong_namespace(self):
        with self.assertRaises(PermissionError):
            self.check_scope(nsid=2)

    def test_missing_active_namespace(self):
        with self.assertRaises(PermissionError):
            self.check_scope(active=())

    def test_multiple_active_namespaces(self):
        with self.assertRaises(PermissionError):
            self.check_scope(active=(1, 2))

    def test_other_native_error(self):
        with patch.object(
            e, "native_json",
            side_effect=subprocess.CalledProcessError(
                1, ["nvme"], output="I/O error"
            )
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                e.allocated_inventory(
                    "/dev/nvme0", self.identity, (1,), 1
                )


if __name__ == "__main__":
    unittest.main()
