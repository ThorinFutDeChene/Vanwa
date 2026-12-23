"""Combined ISO/Manager preparation, confined to temporary directories."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('prepare_data', ROOT / 'scripts/prepare-data.py')
preparer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preparer)


class PrepareDataTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        base = Path(work.name)
        self.iso = base / 'Vanwa-test.iso'
        self.iso.write_bytes(b'synthetic ISO')
        self.dest = base / 'USB Vanwa'
        self.payload = base / 'payload'
        self.dest.mkdir()
        for name in ('Manager/manager.py', 'Runtime/Windows/python.exe', 'LICENSE', 'NOTICE',
                     'Vanwa-Manager-Linux.sh', 'Vanwa-Manager-Windows.cmd'):
            path = self.payload / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'fixture\n')
        wheels = self.payload / 'Runtime/Linux/wheels'
        wheels.mkdir(parents=True)
        (wheels / 'reportlab-4.4.10-py3-none-any.whl').write_bytes(b'fixture')
        for version in ('310', '311', '312', '313', '314'):
            for name in ('pillow', 'charset_normalizer'):
                (wheels / f'{name}-1.0-cp{version}-cp{version}-manylinux_2_28_x86_64.whl').write_bytes(b'fixture')
        self.marker = '.vanwa-recette'

    def guard(self, root, *, require_marker=True):
        self.assertEqual(root, self.dest)
        if require_marker:
            self.assertTrue((root / self.marker).is_file())
        return ('fixture', self.marker)

    def prepare(self):
        return preparer.prepare(self.iso, self.dest, self.payload, guard=self.guard)

    def test_combined_preparation(self):
        self.assertEqual(self.prepare(), 17)
        self.assertEqual((self.dest / self.iso.name).read_bytes(), self.iso.read_bytes())
        self.assertTrue((self.dest / self.marker).is_file())
        self.assertTrue((self.dest / 'certificat').is_dir())
        self.assertEqual(preparer.installer.manifest(self.dest), preparer.installer.manifest(self.payload))

    def test_preserves_user_data(self):
        for name in ('certificat/report.json', 'configuration/entreprise.json', 'configuration/logo.png'):
            path = self.dest / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b'keep')
        self.prepare()
        for name in ('certificat/report.json', 'configuration/entreprise.json', 'configuration/logo.png'):
            self.assertEqual((self.dest / name).read_bytes(), b'keep')

    def test_legacy_marker(self):
        self.marker = '.thorinux-recette'
        self.prepare()
        self.assertTrue((self.dest / self.marker).is_file())
        self.assertFalse((self.dest / '.vanwa-recette').exists())

    def test_missing_wheel_refused_before_copy(self):
        next((self.payload / 'Runtime/Linux/wheels').glob('pillow-*-cp314-*')).unlink()
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_different_iso_refused(self):
        target = self.dest / self.iso.name
        target.write_bytes(b'previous image')
        with self.assertRaises(FileExistsError):
            self.prepare()
        self.assertEqual(target.read_bytes(), b'previous image')
        self.assertEqual(list(self.dest.iterdir()), [target])

    def test_retry_after_manager_failure(self):
        with patch.object(preparer.installer, 'install', side_effect=OSError('failure')):
            with self.assertRaises(OSError):
                self.prepare()
        self.assertEqual((self.dest / self.iso.name).read_bytes(), self.iso.read_bytes())
        self.assertTrue((self.dest / self.marker).exists())
        self.assertEqual(self.prepare(), 17)

    def test_existing_manager_refused(self):
        self.prepare()
        original = preparer.installer.manifest(self.dest)
        with self.assertRaises(FileExistsError):
            self.prepare()
        self.assertEqual(preparer.installer.manifest(self.dest), original)

    def test_iso_copy_failure_removes_partial(self):
        with patch.object(preparer.shutil, 'copyfileobj', side_effect=OSError('failure')):
            with self.assertRaises(OSError):
                self.prepare()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_user_symlink_refused(self):
        (self.dest / 'certificat').symlink_to(self.payload)
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertFalse((self.dest / self.iso.name).exists())

    def test_real_guard_rejects_directory(self):
        with self.assertRaises((ValueError, OSError, preparer.installer.subprocess.CalledProcessError)):
            preparer.prepare(self.iso, self.dest, self.payload)
        self.assertEqual(list(self.dest.iterdir()), [])
