"""Root-owned packaging/trust tests; never install or run the privileged helper."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import shutil
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    result = importlib.util.module_from_spec(spec)
    loader.exec_module(result)
    return result

builder = load("p085bis_build_helper", ROOT / "scripts/build-native-update-helper.py")
launcher = load("p085bis_helper_launcher", ROOT / "packaging/vanwa-native-update-helper")

class HelperPackagingTests(unittest.TestCase):
    def test_fixed_action_never_grants_implicit_or_cached_auth(self):
        data = (ROOT / "packaging/org.thorinux.vanwa.native-update.policy").read_bytes()
        builder.validate_policy(data)
        for old, new in ((b"auth_admin", b"auth_admin_keep"), (b"<allow_any>no", b"<allow_any>yes"),
                         (b"/usr/libexec/vanwa-native-update-helper", b"/bin/sh")):
            with self.subTest(new=new), self.assertRaises(AssertionError):
                builder.validate_policy(data.replace(old, new))
        self.assertIn(b"auth_admin", data)
        self.assertNotIn(b"allow_gui", data)

    def test_installed_launcher_requires_protected_regular_paths(self):
        for mode, uid, dirname in ((stat.S_IFREG | 0o644, 0, False),
                                   (stat.S_IFDIR | 0o755, 0, True)):
            with patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=mode, st_uid=uid)):
                launcher.protected(Path("/fixture"), dirname)
        for mode, uid, dirname in ((stat.S_IFLNK | 0o777, 0, False),
                                   (stat.S_IFREG | 0o666, 0, False),
                                   (stat.S_IFDIR | 0o775, 0, True),
                                   (stat.S_IFREG | 0o644, 1000, False),
                                   (stat.S_IFREG | 0o644, 0, True)):
            with self.subTest(mode=mode, uid=uid), patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=mode, st_uid=uid)):
                with self.assertRaises(PermissionError):
                    launcher.protected(Path("/fixture"), dirname)

    def test_launcher_refuses_arguments_and_nonroot_before_import(self):
        if not hasattr(os, "geteuid"):
            self.skipTest("Linux-only installed launcher")
        with patch.object(launcher.sys, "argv", ["fixture", "unexpected"]), patch.object(launcher.os, "geteuid", return_value=0):
            with self.assertRaises(PermissionError):
                launcher.main()
        with patch.object(launcher.sys, "argv", ["fixture"]), patch.object(launcher.os, "geteuid", return_value=1000):
            with self.assertRaises(PermissionError):
                launcher.main()

    @unittest.skipUnless(shutil.which("dpkg-deb"), "DEB tooling on Linux")
    def test_package_exact_no_scripts_no_services(self):
        with tempfile.TemporaryDirectory() as work:
            package = Path(work) / builder.NAME
            builder.build(package)
            builder.verify(package)
            self.assertTrue(package.is_file())
            with self.assertRaises(AssertionError):
                builder.build(package)

if __name__ == "__main__":
    unittest.main()
