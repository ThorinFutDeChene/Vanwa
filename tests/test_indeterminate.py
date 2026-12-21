import sys
import unittest
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

from PIL import Image
from ui import radial_image, LOGO
from core import fixtures
from recipe_bridge import execute_recipe


class IndeterminateTests(unittest.TestCase):

    def setUp(self):
        self.logo = Image.open(LOGO).convert("RGBA")
        self.nvme, self.hdd, self.ssd, self.usb = fixtures()

    def test_indeterminate_image(self):
        image = radial_image(self.logo, None, 200)
        self.assertIsNotNone(image)

    def test_rotation(self):
        a = radial_image(self.logo, None, 200, 0)
        b = radial_image(self.logo, None, 200, 90)
        self.assertNotEqual(a.tobytes(), b.tobytes())

    def test_full_rotation(self):
        a = radial_image(self.logo, None, 200, 0)
        b = radial_image(self.logo, None, 200, 360)
        self.assertEqual(a.tobytes(), b.tobytes())

    def test_transparency(self):
        a = radial_image(self.logo, None, 200, 90)
        b = radial_image(self.logo, 100, 200)
        self.assertEqual(
            a.getchannel("A").tobytes(),
            b.getchannel("A").tobytes(),
        )

    def test_not_empty(self):
        a = radial_image(self.logo, None, 200)
        b = radial_image(self.logo, 0, 200)
        self.assertNotEqual(a.tobytes(), b.tobytes())

    def test_not_complete(self):
        a = radial_image(self.logo, None, 200)
        b = radial_image(self.logo, 100, 200)
        self.assertNotEqual(a.tobytes(), b.tobytes())

    def test_nvme_unknown_progress(self):
        values = []
        execute_recipe(
            self.nvme,
            lambda p, _: values.append(p),
            delay=0,
            indeterminate=True,
        )
        self.assertIn(None, values)

    def test_nvme_completion(self):
        values = []
        execute_recipe(
            self.nvme,
            lambda p, _: values.append(p),
            delay=0,
            indeterminate=True,
        )
        self.assertEqual(values[-1], 100)
        self.assertEqual(values.count(100), 1)

    def test_ata_known_progress(self):
        values = []
        execute_recipe(
            self.ssd,
            lambda p, _: values.append(p),
            delay=0,
        )
        self.assertNotIn(None, values)
        self.assertEqual(values, sorted(values))

    def test_cancel_no_false_completion(self):
        values = []

        with self.assertRaises(InterruptedError):
            execute_recipe(
                self.nvme,
                lambda p, _: values.append(p),
                cancelled=lambda: None in values,
                delay=0,
                indeterminate=True,
            )

        self.assertNotIn(100, values)


if __name__ == "__main__":
    unittest.main()
