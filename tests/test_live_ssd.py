import io
import json
import sys
import unittest
import tempfile
from types import SimpleNamespace

from pathlib import Path
from dataclasses import asdict, replace
from unittest.mock import Mock, patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "app")
)

import live_ssd as worker
import live_ssd_client as client

from core import Disk
from ata_physical import ATAPlan
from physical_result import PhysicalResult


class ProtocolTests(unittest.TestCase):

    def setUp(self):
        self.disk = Disk(
            "/dev/sdb",
            "Crucial",
            "MX500",
            "TEST-SSD",
            512000,
            "SSD",
            "sata",
            "8:16",
        )

        self.plan = ATAPlan(
            self.disk.path,
            self.disk.major_minor,
            self.disk.serial,
            self.disk.size,
            "ATA Sanitize Block Erase",
        )

        self.result = PhysicalResult(
            technology="SSD",
            method=self.plan.method,
            capacity=self.disk.size,
            state="completed",
            elapsed=20,
            native_return_code=0,
            completion_confirmed=True,
            verification_method="Firmware status",
            bytes_erased=None,
            bytes_verified=None,
            detail="Completed",
        )

        self.guard = Mock()
        storage=tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        base=Path(storage.name)
        self.guard.root=base/'certificat'
        self.guard.root.mkdir()
        (base/'diagnostics').mkdir()
        self.guard.identity=SimpleNamespace(device=self.guard.root.stat().st_dev)
        self.planner = Mock(return_value=self.plan)
        self.executor = Mock(return_value=self.result)
        self.emit = Mock()
        self.token = "a" * 64

    def request(self):
        return {
            "action": "prepare",
            "disk": asdict(self.disk),
            "method": None,
        }

    def confirmation(self):
        return {
            "action": "execute",
            "confirmation_token": self.token,
            "plan": asdict(self.plan),
        }

    def run_session(self, *messages):
        stream = io.StringIO(
            "".join(
                json.dumps(message) + "\n"
                for message in messages
            )
        )

        with patch.object(
            worker.secrets,
            "token_hex",
            return_value=self.token,
        ):
            worker.run_session(
                stream,
                self.emit,
                guard=self.guard,
                planner=self.planner,
                executor=self.executor,
            )

    def test_confirmed_operation(self):
        self.run_session(
            self.request(),
            self.confirmation(),
        )

        self.executor.assert_called_once()

        self.assertEqual(
            self.executor.call_args.kwargs[
                "expected_plan"
            ],
            self.plan,
        )

        self.assertEqual(
            self.emit.call_args.args[0]["type"],
            "result",
        )
        self.assertEqual(sum(call.args[0]["type"] == "result"
                             for call in self.emit.call_args_list), 1)

    def test_cancel_before_execution(self):
        self.run_session(
            self.request(),
            {"action": "cancel"},
        )

        self.executor.assert_not_called()

    def test_invalid_confirmation_token(self):
        confirmation = self.confirmation()
        confirmation["confirmation_token"] = "wrong"

        with self.assertRaises(PermissionError):
            self.run_session(
                self.request(),
                confirmation,
            )

        self.executor.assert_not_called()

    def test_changed_operation_refused(self):
        confirmation = self.confirmation()

        confirmation["plan"]["serial"] = "OTHER"

        with self.assertRaises(PermissionError):
            self.run_session(
                self.request(),
                confirmation,
            )

        self.executor.assert_not_called()

    def test_no_direct_execution(self):
        request = self.request()
        request["action"] = "execute"

        with self.assertRaises(PermissionError):
            self.run_session(request)

        self.executor.assert_not_called()

    def test_storage_failure(self):
        self.guard.check.side_effect = OSError()

        with self.assertRaises(OSError):
            self.run_session(self.request())

        self.executor.assert_not_called()

    def test_missing_confirmation(self):
        with self.assertRaises(ValueError):
            self.run_session(self.request())

        self.executor.assert_not_called()

    def test_oversized_request(self):
        with self.assertRaises(ValueError):
            worker.read_message(
                io.StringIO("a" * 20000)
            )

    def test_client_plan_identity(self):
        self.assertEqual(
            client.validate_plan(
                self.disk,
                asdict(self.plan),
                None,
            ),
            asdict(self.plan),
        )

    def test_nvme_client_requires_scope_proof(self):
        disk = replace(self.disk, path="/dev/nvme0n1", kind="NVMe", transport="nvme")
        plan = {"path": disk.path, "serial": disk.serial, "major_minor": disk.major_minor,
                "capacity": disk.size, "method": "NVMe Sanitize Block Erase", "controller": "/dev/nvme0",
                "nsid": 1, "identity_evidence": "b" * 64}
        self.assertEqual(client.validate_plan(disk, plan, None), plan)
        for changed in ({**plan, "identity_evidence": ""}, {**plan, "controller": "/dev/nvme1"},
                        {**plan, "nsid": True}):
            with self.assertRaises(PermissionError): client.validate_plan(disk, changed, None)
        missing = dict(plan); del missing["identity_evidence"]
        with self.assertRaises(PermissionError): client.validate_plan(disk, missing, None)

    def test_client_wrong_serial(self):
        with self.assertRaises(PermissionError):
            client.validate_plan(
                self.disk,
                asdict(replace(
                    self.plan, serial="OTHER"
                )),
                None,
            )

    def test_client_method_mismatch(self):
        with self.assertRaises(PermissionError):
            client.validate_plan(
                self.disk,
                asdict(self.plan),
                "ATA Secure Erase",
            )

    def test_client_result_validation(self):
        result = client.validate_result(
            self.disk,
            asdict(self.plan),
            self.result.to_dict(),
        )

        self.assertTrue(result.successful)

    def test_client_result_mismatch(self):
        with self.assertRaises(ValueError):
            client.validate_result(
                self.disk,
                asdict(self.plan),
                replace(
                    self.result,
                    capacity=1024,
                ).to_dict(),
            )

    def test_indeterminate_progress(self):
        self.assertEqual(
            client.validate_progress({
                "percent": None,
                "phase": "Firmware",
            }),
            (None, "Firmware"),
        )

    def test_invalid_progress(self):
        for value in (-1, 101, True, float("nan")):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    client.validate_progress({
                        "percent": value,
                        "phase": "Firmware",
                    })


if __name__ == "__main__":
    unittest.main()
