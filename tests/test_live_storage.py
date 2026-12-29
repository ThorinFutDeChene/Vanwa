"""Non-destructive qualification of Vanwa live storage."""

import shutil
import subprocess
import sys
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch, MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from certificates import validate_destination


class LiveStorageTests(unittest.TestCase):

    NEW = Path("/run/vanwa-data/certificat")
    OLD = Path("/run/thorinux-data/certificat")

    def check_destination(self, root, mounted, markers):
        def is_file(path):
            return path.name in markers

        with (
            patch("certificates.os.path.ismount",
                  return_value=mounted),
            patch.object(Path, "is_file", is_file),
            patch.object(Path, "mkdir") as mkdir,
            patch("certificates.shutil.disk_usage",
                  return_value=shutil._ntuple_diskusage(
                      100 * 1024**2,
                      10 * 1024**2,
                      90 * 1024**2,
                  )),
            patch("certificates.tempfile.NamedTemporaryFile",
                  return_value=MagicMock()),
            patch("certificates.os.fsync"),
        ):
            if not mounted or not markers:
                with self.assertRaises(OSError):
                    validate_destination(root)

                mkdir.assert_not_called()
            else:
                self.assertEqual(
                    validate_destination(root),
                    root,
                )

    def test_new_mount_absent(self):
        self.check_destination(
            self.NEW, False, {".vanwa-recette"}
        )

    def test_legacy_mount_absent(self):
        self.check_destination(
            self.OLD, False, {".thorinux-recette"}
        )

    def test_new_marker_absent(self):
        self.check_destination(
            self.NEW, True, set()
        )

    def test_legacy_marker_absent(self):
        self.check_destination(
            self.OLD, True, set()
        )

    def test_new_marker(self):
        self.check_destination(
            self.NEW, True, {".vanwa-recette"}
        )

    def test_legacy_marker_on_new_mount(self):
        self.check_destination(
            self.NEW, True, {".thorinux-recette"}
        )

    def test_legacy_marker_on_legacy_mount(self):
        self.check_destination(
            self.OLD, True, {".thorinux-recette"}
        )

    def test_insufficient_space(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch(
                "certificates.shutil.disk_usage",
                return_value=shutil._ntuple_diskusage(
                    100 * 1024**2,
                    99 * 1024**2,
                    1024**2,
                ),
            ):
                with self.assertRaises(OSError):
                    validate_destination(tmp)

    def test_local_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "certificat"

            with patch(
                "certificates.shutil.disk_usage",
                return_value=shutil._ntuple_diskusage(
                    100 * 1024**2,
                    10 * 1024**2,
                    90 * 1024**2,
                ),
            ):
                self.assertEqual(
                    validate_destination(root),
                    root,
                )

            self.assertTrue(root.is_dir())

    def test_write_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch(
                    "certificates.shutil.disk_usage",
                    return_value=shutil._ntuple_diskusage(
                        100 * 1024**2,
                        10 * 1024**2,
                        90 * 1024**2,
                    ),
                ),
                patch(
                    "certificates.tempfile.NamedTemporaryFile",
                    side_effect=PermissionError(
                        "Destination non accessible"
                    ),
                ),
            ):
                with self.assertRaises(PermissionError):
                    validate_destination(tmp)


class LiveScriptTests(unittest.TestCase):

    def source(self, name):
        return (
            ROOT / "scripts" / name
        ).read_text(encoding="utf-8")

    def test_shell_syntax(self):
        for script in sorted(
            (ROOT / "scripts").glob("*.sh")
        ):
            with self.subTest(script=script.name):
                subprocess.run(
                    ["bash", "-n", str(script)],
                    check=True,
                )

    def test_iso_identity(self):
        source = self.source("build-inside.sh")

        self.assertIn(
            "Vanwa-v0.1.0-dev13-amd64.iso",
            source,
        )

        self.assertNotIn(
            "0.1.0-dev2",
            source,
        )

    def test_live_service_identity(self):
        source = self.source("build-inside.sh")

        self.assertIn("vanwa-data.service", source)
        self.assertIn("vanwa-live-data", source)
        self.assertIn("vanwa-live-launch", source)
        self.assertIn("/opt/vanwa", source)

    def test_live_mount_identity(self):
        source = self.source("live-data.sh")

        self.assertIn("/run/vanwa-data", source)
        self.assertIn("VANWA_DATA", source)
        self.assertIn("TDE_DATA", source)
        self.assertIn(".vanwa-recette", source)
        self.assertIn(".thorinux-recette", source)

    def test_ambiguous_partition_guard(self):
        source = self.source("live-data.sh")

        self.assertIn(
            '${#devices[@]} == 1',
            source,
        )

    def test_launcher_requires_mount(self):
        source = self.source("live-launch.sh")

        self.assertIn(
            "mountpoint -q /run/vanwa-data",
            source,
        )

        self.assertIn(
            "--output /run/vanwa-data/certificat",
            source,
        )

    def test_prepare_legacy_support(self):
        source = self.source("prepare-data.sh")

        self.assertIn("VANWA_DATA|TDE_DATA", source)
        self.assertIn(".thorinux-recette", source)
        self.assertIn(".vanwa-recette", source)

    def test_prepare_no_overwrite_guard(self):
        source = self.source("prepare-data.sh")

        self.assertIn(
            '! -e "$dest/$(basename "$iso")"',
            source,
        )

        self.assertIn(
            'cmp -- "$iso"',
            source,
        )


if __name__ == "__main__":
    unittest.main()
