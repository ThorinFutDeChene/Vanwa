import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('install_manager', ROOT / 'scripts/install-manager.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallManagerTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        base = Path(self.work.name)
        self.payload = base / 'payload'
        self.dest = base / 'USB Vanwa'
        for d in ('Manager', 'Runtime/Windows', 'certificat', 'configuration'):
            (self.payload / d).mkdir(parents=True, exist_ok=True)
        for f in ('Manager/manager.py', 'Runtime/Windows/python.exe', 'LICENSE', 'NOTICE',
                  'Vanwa-Manager-Linux.sh', 'Vanwa-Manager-Windows.cmd', 'certificat/unwanted'):
            (self.payload / f).write_bytes(b'test\n')
        self.dest.mkdir()
        for d in ('certificat', 'configuration'):
            (self.dest / d).mkdir()
        self.protected = {'certificat/report.json': b'report', 'configuration/entreprise.json': b'config',
                          'configuration/logo.png': b'logo', 'Vanwa.iso': b'iso', '.vanwa-recette': b''}
        for f, data in self.protected.items():
            (self.dest / f).write_bytes(data)

    def install(self):
        return installer.install(self.payload, self.dest, guard=lambda _: 'fixture')

    def assert_preserved(self):
        for f, data in self.protected.items():
            self.assertEqual((self.dest / f).read_bytes(), data)

    def test_install(self):
        self.assertEqual(self.install(), 6)
        self.assert_preserved()
        self.assertFalse((self.dest / 'certificat/unwanted').exists())
        for name in installer.ENTRIES:
            self.assertTrue((self.dest / name).exists())

    def test_existing_manager_refused(self):
        self.install()
        with self.assertRaises(FileExistsError):
            self.install()
        self.assert_preserved()

    def test_case_collision(self):
        (self.dest / 'manager').mkdir()
        with self.assertRaises(FileExistsError):
            self.install()
        self.assert_preserved()

    def test_crlf_refused(self):
        (self.payload / 'Vanwa-Manager-Linux.sh').write_bytes(b'set -eu\r\n')
        with self.assertRaises(ValueError):
            self.install()
        self.assertFalse((self.dest / 'Manager').exists())

    def test_symlink_refused(self):
        (self.payload / 'Manager/link').symlink_to(self.dest)
        with self.assertRaises(ValueError):
            self.install()
        self.assertFalse((self.dest / 'Manager').exists())

    def test_missing_runtime_refused(self):
        (self.payload / 'Runtime/Windows/python.exe').unlink()
        with self.assertRaises(ValueError):
            self.install()

    def test_copy_failure_rolls_back(self):
        with patch.object(installer.shutil, 'copyfileobj', side_effect=OSError('failure')):
            with self.assertRaises(OSError):
                self.install()
        self.assert_preserved()
        self.assertFalse((self.dest / 'Manager').exists())

    def test_real_guard_rejects_directory(self):
        with self.assertRaises((ValueError, OSError, installer.subprocess.CalledProcessError)):
            installer.install(self.payload, self.dest)
        self.assert_preserved()

    def test_no_global_sync(self):
        with patch.object(installer.os, 'sync', side_effect=AssertionError('Global sync forbidden')):
            with patch.object(installer, 'sync_directory', wraps=installer.sync_directory) as sync:
                self.assertEqual(self.install(), 6)
        self.assertEqual([call.args[0] for call in sync.call_args_list], [
            self.dest / 'Runtime/Windows', self.dest / 'Runtime',
            self.dest / 'Manager', self.dest])
        self.assert_preserved()

    def test_directory_sync_failure_rolls_back(self):
        with patch.object(installer, 'sync_directory', side_effect=OSError('sync failure')):
            with self.assertRaises(OSError):
                self.install()
        self.assert_preserved()
        for name in installer.ENTRIES:
            self.assertFalse((self.dest / name).exists())
