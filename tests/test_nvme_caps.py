import sys
import json
import unittest
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from nvme_caps import parse_controller


SAMPLE = {
    "sanicap": 7,
    "oacs": 2,
    "fna": 4,
    "nn": 1,
}


class NVMeTests(unittest.TestCase):

    def caps(self, **changes):
        return parse_controller({**SAMPLE, **changes})

    def test_known(self):
        self.assertTrue(self.caps().known)

    def test_crypto(self):
        self.assertTrue(self.caps().sanitize_crypto)

    def test_block(self):
        self.assertTrue(self.caps().sanitize_block)

    def test_overwrite(self):
        self.assertTrue(self.caps().sanitize_overwrite)

    def test_format(self):
        self.assertTrue(self.caps().format_supported)

    def test_format_crypto(self):
        self.assertTrue(self.caps().format_crypto)

    def test_methods(self):
        self.assertEqual(len(self.caps().methods), 5)

    def test_crypto_only(self):
        caps = self.caps(sanicap=1, oacs=0)
        self.assertEqual(
            caps.methods,
            ("NVMe Sanitize Crypto Erase",)
        )

    def test_block_only(self):
        caps = self.caps(sanicap=2, oacs=0)
        self.assertEqual(
            caps.methods,
            ("NVMe Sanitize Block Erase",)
        )

    def test_overwrite_only(self):
        caps = self.caps(sanicap=4, oacs=0)
        self.assertEqual(
            caps.methods,
            ("NVMe Sanitize Overwrite",)
        )

    def test_format_only(self):
        caps = self.caps(sanicap=0, fna=0)
        self.assertEqual(
            caps.methods,
            ("NVMe Format User Data Erase",)
        )

    def test_format_unsupported(self):
        caps = self.caps(sanicap=0, oacs=0)
        self.assertFalse(caps.methods)

    def test_format_scope(self):
        self.assertTrue(
            self.caps(fna=1).format_all_namespaces
        )

    def test_erase_scope(self):
        self.assertTrue(
            self.caps(fna=2).erase_all_namespaces
        )

    def test_namespace_count(self):
        self.assertEqual(
            self.caps(nn=4).namespace_count, 4
        )

    def test_zero_namespace(self):
        self.assertTrue(self.caps(nn=0).blockers)

    def test_json(self):
        self.assertTrue(
            parse_controller(json.dumps(SAMPLE)).known
        )

    def test_hexadecimal(self):
        self.assertTrue(
            self.caps(sanicap="0x07").sanitize_block
        )

    def test_missing_fields(self):
        self.assertFalse(parse_controller({}).known)

    def test_invalid_json(self):
        self.assertFalse(parse_controller("{").known)

    def test_negative_value(self):
        self.assertFalse(self.caps(sanicap=-1).known)

    def test_invalid_type(self):
        self.assertFalse(self.caps(sanicap=True).known)

    def test_overflow(self):
        self.assertFalse(self.caps(sanicap=2**32).known)

    def test_reserved_bits(self):
        caps = self.caps(sanicap=8, oacs=0)
        self.assertFalse(caps.methods)

    def test_valid_controller(self):
        self.assertFalse(self.caps().blockers)


if __name__ == "__main__":
    unittest.main()
