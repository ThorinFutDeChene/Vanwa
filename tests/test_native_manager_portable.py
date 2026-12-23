import os
import sys
import tempfile
import unittest
import subprocess
import shutil

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class NativeManagerPortableTests(unittest.TestCase):

    def test_documentary_contract_without_engines(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)

            for name in (
                "native_report",
                "physical_result",
                "native_methods",
            ):
                shutil.copy2(
                    ROOT / "app" / (name + ".py"),
                    directory,
                )

            code = """
import sys
from native_report import validate_native
from physical_result import PhysicalResult

assert 'ata_physical' not in sys.modules
assert 'nvme_backend' not in sys.modules
assert 'ssd_preflight' not in sys.modules
assert 'fcntl' not in sys.modules

result = PhysicalResult(
    technology='SSD',
    method='ATA Sanitize Block Erase',
    capacity=512000,
    state='completed',
    elapsed=5,
    native_return_code=0,
    completion_confirmed=True,
    verification_method='Firmware status',
    bytes_erased=None,
    bytes_verified=None,
    detail='Completed',
)

validated = validate_native(
    result.to_dict(),
    {
        'technology': 'SSD',
        'transport': 'sata',
        'capacity_bytes': 512000,
    },
)

assert validated.successful
assert 'ata_physical' not in sys.modules
assert 'nvme_backend' not in sys.modules
"""

            env = dict(os.environ)
            env["PYTHONPATH"] = str(directory)

            result = subprocess.run(
                [sys.executable, "-S", "-B", "-c", code],
                cwd=directory,
                env=env,
                capture_output=True,
                text=True,
            )

            self.assertEqual(
                result.returncode,
                0,
                result.stdout + result.stderr,
            )


if __name__ == "__main__":
    unittest.main()
