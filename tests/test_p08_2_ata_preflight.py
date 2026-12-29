"""Public SSD preflight refusals, using the anonymous HP DEV5 log structure.

No real devices or commands are used; all process/worker I/O is synthetic.
"""
import io
import json
import subprocess
from contextlib import ExitStack
from dataclasses import asdict, replace
from pathlib import Path
import sys
import unittest
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from ata import parse_identify
from core import Disk
from ata_physical import ATAPlan
from physical_result import PhysicalResult
from ssd_preflight_error import SSDPreflightBlocked, classify
import live_ssd as worker
import live_ssd_client as client
import ssd_preflight
import ssd_capabilities

# Anonymized structure of actual hdparm -I, including tabs within a state.
HP_IDENTIFY = (
    "ATA device, with non-removable media\n"
    "\tModel Number:       SSD TEST\n"
    "\tSerial Number:      ANONYMOUS\n"
    "Commands/features:\n"
    "\tEnabled\tSupported:\n"
    "\t    \tSecurity Mode feature set\n"
    "Security: \n"
    "\tMaster password revision code = 65534\n"
    "\t\tsupported\n"
    "\tnot\tenabled\n"
    "\tnot\tlocked\n"
    "\t\tfrozen\n"
    "\tnot\texpired: security count\n"
    "\t\tsupported: enhanced erase\n"
    "\t2min for SECURITY ERASE UNIT. 2min for ENHANCED SECURITY ERASE UNIT.\n"
    "Logical Unit WWN Device Identifier: ANONYMOUS\n"
    "\tUnique ID: ANONYMOUS\n"
    "Device Sleep:\n"
    "\tMinimum DEVSLP Assertion Time (MDAT): 10 ms (drive)\n"
    "Checksum: correct\n"
)


class ATATerrainRegression(unittest.TestCase):
    def test_exact_tabbed_terrain(self):
        caps = parse_identify(HP_IDENTIFY)
        self.assertTrue(caps.security_known)
        self.assertTrue(caps.frozen)
        self.assertFalse(caps.locked)
        self.assertFalse(caps.security_enabled)
        self.assertFalse(caps.security_count_expired)
        self.assertEqual(caps.blockers, ("Support gele",))
        self.assertEqual(classify(caps, "SSD").code, "ATA_FROZEN")

    def test_tabbed_nonfrozen_explicit_state_admissible(self):
        caps = parse_identify(HP_IDENTIFY.replace("\t\tfrozen\n", "\tnot\tfrozen\n"))
        self.assertTrue(caps.security_known)
        self.assertFalse(caps.blockers)

    def test_whitespace_and_uppercase(self):
        caps = parse_identify(HP_IDENTIFY.upper().replace("NOT\t", "NOT  \t   "))
        self.assertTrue(caps.security_known)
        self.assertEqual(caps.blockers, ("Support gele",))

    def test_absence_or_contradiction_never_exposes_known_frozen(self):
        for changed in (
            HP_IDENTIFY.replace("\tnot\tenabled\n", ""),
            HP_IDENTIFY.replace("\tnot\tlocked\n", ""),
            HP_IDENTIFY.replace("\tnot\texpired: security count\n", ""),
            HP_IDENTIFY.replace("\t\tfrozen\n", ""),
            HP_IDENTIFY.replace("\t\tfrozen\n", "\t\tfrozen\n\tnot\tfrozen\n"),
            HP_IDENTIFY.replace("\tnot\tlocked\n", "\tnot\tlocked\n\t\tlocked\n"),
            HP_IDENTIFY.replace("\t\tsupported\n", "\t\tsupported\n\tnot\tsupported\n"),
            HP_IDENTIFY.replace("\tnot\texpired: security count\n",
                                "\tnot\texpired: security count\n\t\texpired: security count\n"),
            HP_IDENTIFY.replace("Security: \n", "Security: \nSecurity:\n"),
            HP_IDENTIFY.replace("\t\tsupported: enhanced erase\n",
                                "\t\tsupported: enhanced erase\n\tnot\tsupported: enhanced erase\n"),
        ):
            with self.subTest(changed=changed):
                caps = parse_identify(changed)
                self.assertFalse(caps.security_known)
                self.assertTrue(caps.blockers)
                self.assertEqual(classify(caps, "SSD").code, "ATA_SECURITY_UNKNOWN")

    def test_expired_counter_blocks_known_nonfrozen(self):
        caps = parse_identify(HP_IDENTIFY.replace("\t\tfrozen", "\tnot\tfrozen")
                              .replace("not\texpired", "expired"))
        self.assertTrue(caps.security_known)
        self.assertTrue(caps.security_count_expired)
        self.assertEqual(classify(caps, "SSD").code, "ATA_COUNT_EXPIRED")

    def test_locked_takes_precedence(self):
        caps = parse_identify(HP_IDENTIFY.replace("not\tenabled", "enabled")
                              .replace("not\tlocked", "locked"))
        self.assertTrue(caps.security_known)
        self.assertEqual(classify(caps, "SSD").code, "ATA_LOCKED")

    def test_security_fields_outside_section_not_recognized(self):
        caps = parse_identify(HP_IDENTIFY.replace("\tnot\tenabled\n", "")
                              + "\tnot\tenabled\n")
        self.assertFalse(caps.security_known)


class SSDRefusalProtocol(unittest.TestCase):
    def setUp(self):
        self.disk = Disk("/dev/sdb", "TEST", "SSD TEST", "FIXTURE",
                         512000, "SSD", "sata", "8:16")
        self.refusal = classify(parse_identify(HP_IDENTIFY), self.disk.kind)

    def wire(self):
        source = io.StringIO(json.dumps({
            "action": "prepare", "disk": asdict(self.disk), "method": None,
        }) + "\n")
        emitted = []
        executor = Mock()
        with patch("diagnostic_journal.smart_snapshot"):
            rc = worker.run_session(source, emitted.append, guard=Mock(),
                                    planner=Mock(side_effect=self.refusal),
                                    executor=executor)
        executor.assert_not_called()
        self.assertEqual(rc, 1)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["type"], "error")
        self.assertEqual(emitted[0]["error"], "SSDPreflightBlocked")
        self.assertEqual(emitted[0]["blocked"], self.refusal.public())
        return emitted[0]

    def make_proc(self, events, rc):
        proc = Mock()
        proc.stdin = io.StringIO()
        proc.stdout = io.StringIO("".join(json.dumps(e) + "\n" for e in events))
        proc.wait.return_value = rc
        proc.__enter__ = Mock(return_value=proc)
        proc.__exit__ = Mock(return_value=False)
        return proc

    def execute(self, proc):
        confirm = Mock()
        try:
            with patch.object(client, "live_environment", return_value=True), \
                 patch.object(client.subprocess, "Popen", return_value=proc):
                return client.execute(self.disk, confirm, Mock(), Mock(return_value=False))
        finally:
            confirm.assert_not_called()

    def test_terrain_probe_planner_worker_client_full_refusal(self):
        # Actual parser and planner; only descriptor/discovery/command I/O
        # and the client process transport are mocked. No block device I/O.
        source = io.StringIO(json.dumps({
            "action": "prepare", "disk": asdict(self.disk), "method": None,
        }) + "\n")
        emitted = []
        executor = Mock()
        geometry = (self.disk.major_minor, self.disk.size, 512)
        with ExitStack() as stack:
            for obj, attr, result in (
                (worker, "authorize_probe", None),
                (ssd_preflight.os, "geteuid", 0),
                (ssd_preflight, "live_environment", True),
                (ssd_preflight, "authorize_probe", None),
                (ssd_preflight.os, "open", 42),
                (ssd_preflight.os, "close", None),
                (ssd_preflight, "inspect_descriptor", geometry),
                (ssd_preflight, "verify_path", None),
                (ssd_capabilities, "authorize_probe", None),
            ):
                stack.enter_context(patch.object(obj, attr, return_value=result))
            runner = stack.enter_context(patch.object(
                ssd_capabilities.subprocess, "run",
                return_value=subprocess.CompletedProcess(
                    ["hdparm", "-I", self.disk.path], 0,
                    stdout=HP_IDENTIFY, stderr="",
                ),
            ))
            stack.enter_context(patch("diagnostic_journal.smart_snapshot"))
            rc = worker.run_session(source, emitted.append, guard=Mock(),
                                    executor=executor)
            runner.assert_called_once()
            self.assertEqual(runner.call_args.args[0],
                             ["hdparm", "-I", self.disk.path])
            self.assertEqual(runner.call_args.kwargs["env"]["LC_ALL"], "C")
        self.assertEqual(rc, 1)
        executor.assert_not_called()
        proc = self.make_proc(emitted, rc)
        with self.assertRaises(SSDPreflightBlocked) as cm:
            self.execute(proc)
        self.assertEqual(cm.exception.code, "ATA_FROZEN")

    def test_worker_client_refusal_roundtrip(self):
        event = self.wire()
        proc = self.make_proc([event], 1)
        with self.assertRaises(SSDPreflightBlocked) as cm:
            self.execute(proc)
        self.assertEqual(cm.exception.code, "ATA_FROZEN")
        self.assertEqual(cm.exception.phase, "preflight")
        self.assertEqual(str(cm.exception), "SSD gelé : effacement natif non démarré.")

    def test_refusal_rejects_untrusted_details_and_invalid_terminal(self):
        response = self.wire()
        for bad, rc in (
            ({**response, "blocked": {**response["blocked"], "code": "OTHER"}}, 1),
            ({**response, "blocked": {**response["blocked"], "phase": "execute"}}, 1),
            ({**response, "blocked": {**response["blocked"], "reason": "forged"}}, 1),
            ({**response, "blocked": SSDPreflightBlocked("NVME_NO_METHOD").public()}, 1),
            (response, 0),
        ):
            with self.subTest(bad=bad, rc=rc):
                with self.assertRaises(RuntimeError):
                    self.execute(self.make_proc([bad], rc))

    def test_worker_refusal_with_additional_result_rejected(self):
        with self.assertRaises(RuntimeError):
            self.execute(self.make_proc([self.wire(), {"type": "result"}], 1))

    def test_worker_client_normal_result_roundtrip(self):
        plan = ATAPlan(self.disk.path, self.disk.major_minor, self.disk.serial,
                       self.disk.size, "ATA Secure Erase")
        result = PhysicalResult(
            technology="SSD", method=plan.method, capacity=self.disk.size,
            state="completed", elapsed=20, native_return_code=0,
            completion_confirmed=True, verification_method="Native",
            bytes_erased=None, bytes_verified=None, detail="Fixture",
        )
        token = "b" * 64
        source = io.StringIO(
            json.dumps({"action": "prepare", "disk": asdict(self.disk),
                        "method": None}) + "\n"
            + json.dumps({"action": "execute", "confirmation_token": token,
                          "plan": asdict(plan)}) + "\n"
        )
        emitted = []
        storage=tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        base=Path(storage.name)
        root=base/'certificat';root.mkdir();(base/'diagnostics').mkdir()
        guard=Mock(root=root,identity=SimpleNamespace(device=root.stat().st_dev))
        with patch("diagnostic_journal.smart_snapshot"), \
             patch.object(worker.secrets, "token_hex", return_value=token):
            rc = worker.run_session(source, emitted.append, guard=guard,
                                    planner=Mock(return_value=plan),
                                    executor=Mock(return_value=result))
        self.assertIsNone(rc)
        self.assertEqual([e["type"] for e in emitted], ["prepared", "result"])
        proc = self.make_proc(emitted, 0)
        confirm = Mock(return_value=True)
        with patch.object(client, "live_environment", return_value=True), \
             patch.object(client.subprocess, "Popen", return_value=proc):
            self.assertEqual(client.execute(self.disk, confirm, Mock(),
                                            Mock(return_value=False)), result)
        confirm.assert_called_once_with(asdict(plan))

    def test_post_confirmation_error_never_claims_not_started(self):
        plan = ATAPlan(self.disk.path, self.disk.major_minor, self.disk.serial,
                       self.disk.size, "ATA Secure Erase")
        proc = self.make_proc([
            {"type": "prepared", "plan": asdict(plan), "confirmation_token": "a" * 64},
            self.wire(),
        ], 1)
        with patch.object(client, "live_environment", return_value=True), \
             patch.object(client.subprocess, "Popen", return_value=proc):
            with self.assertRaises(RuntimeError):
                client.execute(self.disk, Mock(return_value=True), Mock(),
                               Mock(return_value=False))

    def test_legacy_generic_error_never_claims_not_started(self):
        with self.assertRaises(RuntimeError):
            self.execute(self.make_proc([{"type": "error", "error": "PermissionError"}], 1))


if __name__ == "__main__":
    unittest.main()
