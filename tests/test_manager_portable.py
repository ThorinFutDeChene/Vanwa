"""Non-destructive packaging and relocation checks."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('build_manager', ROOT / 'scripts/build-manager.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class PortableManagerTests(unittest.TestCase):
    def test_source_payload_and_relocation(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            payload = builder.assemble(root / 'initial')
            moved = root / 'USB Vanwa test'
            payload.rename(moved)
            self.assertTrue((moved / 'certificat').is_dir())
            self.assertTrue((moved / 'Manager/assets/thorinux_logo.png').is_file())
            self.assertFalse((moved / 'Manager/live_hdd.py').exists())
            result = subprocess.run([sys.executable, '-B', str(moved / 'Manager/manager.py'), '--self-test'],
                                    cwd=root, capture_output=True, text=True, check=True)
            self.assertIn('VANWA_MANAGER_SELF_TEST_OK=1', result.stdout)
            self.assertFalse((moved / 'configuration').exists())
            self.assertEqual(list((moved / 'certificat').iterdir()), [])

    def test_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / 'payload'
            builder.assemble(root)
            existing = root / 'certificat/keep.txt'
            existing.write_text('keep')
            with self.assertRaises(FileExistsError):
                builder.assemble(root)
            self.assertEqual(existing.read_text(), 'keep')

    @unittest.skipIf(os.name == 'nt', 'Non-Windows build guard')
    def test_windows_build_requires_windows(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / 'payload'
            with self.assertRaises(RuntimeError):
                builder.assemble(root, windows=True)
            self.assertFalse(root.exists())
