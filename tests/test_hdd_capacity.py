import unittest
from hdd_capacity import validate_capacity

class HDDCapacityTests(unittest.TestCase):
    def evidence(self):
        return dict(capacity=51200, visible_sectors=100, native_sectors=100,
                    real_sectors=100, hpa_present=False, dco_present=False)
    def test_valid(self):
        self.assertEqual(validate_capacity(self.evidence(),512),51200)
    def test_4kn(self):
        self.assertEqual(validate_capacity(dict(self.evidence(),capacity=409600),4096),409600)
    def test_hidden(self):
        for changes in (dict(native_sectors=101),dict(real_sectors=101),
                        dict(hpa_present=True),dict(dco_present=True)):
            with self.assertRaises(PermissionError):
                validate_capacity(dict(self.evidence(),**changes),512)
    def test_mismatch(self):
        with self.assertRaises(PermissionError):
            validate_capacity(self.evidence(),4096)
    def test_unknown(self):
        with self.assertRaises(ValueError):
            validate_capacity(self.evidence(),0)
