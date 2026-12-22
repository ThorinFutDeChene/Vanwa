import unittest
from unittest.mock import patch
from core import fixtures
from hdd_preflight import parse_hpa, parse_dco, inspect_exclusive

class HDDPreflightTests(unittest.TestCase):
    def test_hpa_normal(self):
        self.assertEqual(parse_hpa("max sectors = 100/100, HPA is disabled"), (100,100))
    def test_hpa_hidden(self):
        self.assertEqual(parse_hpa("max sectors = 90/100, HPA is enabled"), (90,100))
    def test_hpa_invalid(self):
        for value in ("", "max sectors = 100/90", "max sectors = 0/100"):
            with self.assertRaises(ValueError):
                parse_hpa(value)
    def test_dco(self):
        self.assertEqual(parse_dco("Real max sectors: 100"), 100)
    def test_dco_unknown(self):
        for value in ("", "Real max sectors: 0"):
            with self.assertRaises(ValueError):
                parse_dco(value)
    @patch("hdd_preflight.live_environment", return_value=False)
    @patch("hdd_preflight.os.open")
    def test_non_live(self, opened, live):
        with self.assertRaises(PermissionError):
            with inspect_exclusive(fixtures()[1]):
                pass
        opened.assert_not_called()
    @patch("hdd_preflight.live_environment", return_value=True)
    @patch("hdd_preflight.os.open")
    def test_fixture(self, opened, live):
        with self.assertRaises(PermissionError):
            with inspect_exclusive(fixtures()[1]):
                pass
        opened.assert_not_called()
