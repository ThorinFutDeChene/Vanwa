"""Persistent native-uncertainty guard on isolated regular files, never hardware."""
from dataclasses import asdict,replace
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from ata_clear_history import native_uncertain, assert_no_native_history
from ata_recovery import ATARecoveryStore
from native_methods import ATA_CLEAR_METHOD
from core import Disk

DISK=Disk("/dev/sdb","ATA","SYNTHETIC SATA SSD","TEST-ATA-SSD",8192,"SSD","sata","8:16")
NAME="VANWA-DIAG-11111111-2222-4333-8444-555555555555.jsonl"
METHOD="ATA Secure Erase"


def stream(*events,disk=DISK,environment=None):
    rows=[("intervention.start",{"disk":asdict(disk) if isinstance(disk,Disk) else disk,
                                 "environment":environment or {}}),*events]
    return io.BytesIO(b"".join((json.dumps({"schema":1,"sequence":i,"journal_id":NAME,
        "intervention_id":"fixture","event":event,"data":data})+"\n").encode()
        for i,(event,data) in enumerate(rows,1)))


START=("ssd.worker.engine.start",{"method":METHOD})
COMMAND=("command.start",{"argv":["/usr/sbin/hdparm","--security-erase","[REDACTED]"]})
SET_PASS=("command.start",{"argv":["/usr/sbin/hdparm","--security-set-pass","[REDACTED]"]})
DONE=("ssd.worker.engine.result",{"method":METHOD,"state":"completed","confirmed":True})
REPORT=("engine.result",{"result":"SUCCÈS","physical_attempt":None,"native_metrics":{
    "method":METHOD,"technology":"SSD","capacity":DISK.size,"state":"completed",
    "completion_confirmed":True,"native_return_code":0,"verification_method":"native status"}})
END=("intervention.end",{"success":True,"retained":True})


class HistoryTests(unittest.TestCase):
    def uncertain(self,*events,**kwargs):
        return native_uncertain(stream(*events,**kwargs),DISK,NAME)

    def test_native_frozen_before_token_is_not_native_attempt(self):
        self.assertFalse(self.uncertain(("ssd.worker.preflight",{}),
            ("command.start",{"argv":["hdparm","-I"]}),
            ("engine.result",{"result":"BLOQUÉ","physical_attempt":{"status":"not_started","code":"ATA_FROZEN"}}),
            ("intervention.end",{"success":False})))

    def test_native_start_unknown_or_interrupted_refused(self):
        for events in ((START,),(START,SET_PASS),(START,COMMAND),
                       (START,COMMAND,("ssd.worker.engine.result",{"method":METHOD,"state":"unknown"})),
                       (COMMAND,), (START,COMMAND,("intervention.end",{"success":False}))):
            with self.subTest(events=events):
                self.assertTrue(self.uncertain(*events))

    def test_actual_complete_native_terminal_report_can_resolve(self):
        self.assertFalse(self.uncertain(START,SET_PASS,COMMAND,DONE,REPORT,END))
        for events in ((START,DONE,REPORT,END),
                       (START,SET_PASS,DONE,REPORT,END),(START,COMMAND,DONE,END),
                       (START,COMMAND,DONE,REPORT),
                       (START,COMMAND,("ssd.worker.engine.result",{"method":"ATA Sanitize Block Erase","state":"completed","confirmed":True}),REPORT,END),
                       (START,COMMAND,DONE,REPORT,END,START)):
            with self.subTest(events=events):
                self.assertTrue(self.uncertain(*events))

    def test_manual_shutdown_known_and_other_target_ignored(self):
        self.assertFalse(self.uncertain(START,COMMAND,disk=replace(DISK,serial="OTHER")))
        self.assertFalse(self.uncertain(disk={"serial":"Sans objet","model":"Arrêt manuel"},
                                        environment={"journal_kind":"manual_shutdown"}))
        for disk in (replace(DISK,size=DISK.size+512),replace(DISK,model="OTHER"),{"serial":"Non disponible"},{"serial":"[HEX-REDACTED]"}):
            with self.assertRaises(PermissionError):
                self.uncertain(disk=disk)

    def test_explicit_clear_history_barrier_separate_from_native_attempt(self):
        marker=("ata.clear.execution.confirmed",{"method":ATA_CLEAR_METHOD,
            "capacity":DISK.size,"plan_evidence_sha256":"a"*64})
        self.assertFalse(self.uncertain(marker))
        self.assertTrue(self.uncertain(START,COMMAND,marker))

    def test_invalid_or_truncated_identity_refused(self):
        for content in (b"",b'{"event":"intervention.start"}\n',stream().getvalue()+b'{"bad"'):
            with self.assertRaises(PermissionError):
                native_uncertain(io.BytesIO(content),DISK,NAME)

    def test_storage_scan_safe_and_refuses_symlink_or_unresolved(self):
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work)
            root=folder/"certificat"
            root.mkdir()
            diag=folder/"diagnostics"
            diag.mkdir()
            file=diag/NAME
            guard=SimpleNamespace(root=root,identity=SimpleNamespace(device=root.stat().st_dev),check=Mock())
            file.write_bytes(stream().getvalue())
            assert_no_native_history(guard,DISK)
            file.write_bytes(stream(START,COMMAND).getvalue())
            with self.assertRaises(PermissionError):
                assert_no_native_history(guard,DISK)
            file.unlink()
            target=folder/"foreign"
            target.write_bytes(b"fixture")
            file.symlink_to(target)
            with self.assertRaises(OSError):
                assert_no_native_history(guard,DISK)
            self.assertEqual(target.read_bytes(),b"fixture")

    def test_pending_recovery_detection_never_loads_password_or_creates(self):
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work)
            root=folder/"certificat"
            root.mkdir()
            guard=SimpleNamespace(root=root,identity=SimpleNamespace(device=root.stat().st_dev),check=Mock())
            store=ATARecoveryStore(guard)
            directory=folder/".vanwa-ata-recovery"
            self.assertFalse(store.has_pending())
            self.assertFalse(directory.exists())
            directory.mkdir()
            self.assertFalse(store.has_pending())
            (directory/"unknown-record.json").write_text("fixture, never read")
            with patch.object(store,"load",side_effect=AssertionError("secret read")):
                self.assertTrue(store.has_pending())
                with self.assertRaises(PermissionError):
                    store.assert_clear_safe(DISK)


if __name__=="__main__":
    unittest.main()
