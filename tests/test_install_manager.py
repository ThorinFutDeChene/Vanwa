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

    def update(self):
        return installer.update(self.payload, self.dest, guard=lambda _: 'fixture')

    def recover(self):
        return installer.recover(self.dest, guard=lambda _: 'fixture')

    def change_payload(self):
        (self.payload / 'Manager/manager.py').write_bytes(b'new manager\n')
        (self.payload / 'Runtime/Windows/python.exe').write_bytes(b'new runtime\n')

    def assert_no_transaction(self):
        self.assertFalse((self.dest / installer.TRANSACTION).exists())

    def test_update_preserves_user_data(self):
        self.install()
        (self.dest / 'Manager/obsolete.py').write_bytes(b'old')
        self.change_payload()
        self.assertEqual(self.update(), 6)
        self.assertEqual(installer.manifest(self.dest), installer.manifest(self.payload))
        self.assertFalse((self.dest / 'Manager/obsolete.py').exists())
        self.assert_preserved()
        self.assert_no_transaction()

    def test_update_identical_noop(self):
        self.install()
        self.assertEqual(self.update(), 0)
        self.assert_preserved()
        self.assert_no_transaction()

    def test_update_missing_original_refused(self):
        self.install()
        (self.dest / 'NOTICE').unlink()
        self.change_payload()
        with self.assertRaises(ValueError):
            self.update()
        self.assert_preserved()
        self.assert_no_transaction()

    def test_update_stage_failure_preserves_old(self):
        self.install()
        original = installer.manifest(self.dest)
        self.change_payload()
        with patch.object(installer.shutil, 'copyfileobj', side_effect=OSError('copy failure')):
            with self.assertRaises(OSError):
                self.update()
        self.assertEqual(installer.manifest(self.dest), original)
        self.assert_preserved()
        self.assert_no_transaction()

    def test_update_publish_failure_restores_old(self):
        self.install()
        original = installer.manifest(self.dest)
        self.change_payload()
        real_move = installer.move_entry
        def fail(source, target, check):
            if source.parent.name == 'stage' and target.parent == self.dest and target.name == 'Runtime':
                raise OSError('publish failure')
            return real_move(source, target, check)
        with patch.object(installer, 'move_entry', side_effect=fail):
            with self.assertRaises(OSError):
                self.update()
        self.assertEqual(installer.manifest(self.dest), original)
        self.assert_preserved()
        self.assert_no_transaction()

    def test_update_interruption_recovery(self):
        self.install()
        original = installer.manifest(self.dest)
        self.change_payload()
        real_move = installer.move_entry
        def fail(source, target, check):
            real_move(source, target, check)
            if source.parent.name == 'stage' and target.name == 'Manager':
                raise OSError('interrupted after rename')
        with patch.object(installer, 'move_entry', side_effect=fail), patch.object(
                installer, 'recover', side_effect=OSError('unplugged')):
            with self.assertRaises(OSError):
                self.update()
        with self.assertRaises(FileExistsError):
            self.update()
        self.assertEqual(self.recover(), 'restored')
        self.assertEqual(installer.manifest(self.dest), original)
        self.assert_preserved()
        self.assert_no_transaction()

    def test_update_committed_cleanup_retry(self):
        self.install()
        self.change_payload()
        with patch.object(installer.shutil, 'rmtree', side_effect=OSError('cleanup interrupted')):
            with self.assertRaises(OSError):
                self.update()
        self.assertEqual(self.recover(), 'committed')
        self.assertEqual(installer.manifest(self.dest), installer.manifest(self.payload))
        self.assert_preserved()
        self.assert_no_transaction()

    def test_update_symlink_refused(self):
        self.install()
        (self.dest / 'Manager/link').symlink_to(self.dest / 'configuration')
        self.change_payload()
        with self.assertRaises(ValueError):
            self.update()
        self.assert_preserved()
        self.assert_no_transaction()

    def test_update_global_sync_forbidden(self):
        self.install()
        self.change_payload()
        with patch.object(installer.os, 'sync', side_effect=AssertionError('Global sync forbidden')):
            self.update()
        self.assert_preserved()
        self.assert_no_transaction()
