"""Explicit logical CLEAR worker and full I/O algorithm on anonymous images only."""
from contextlib import contextmanager
from dataclasses import replace,asdict
import io
import json
import os
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch,Mock

from core import Disk
from ata_clear_preflight import ATAClearPlan
from native_methods import ATA_CLEAR_METHOD, ATA_CLEAR_VERIFICATION
from hdd_engine import HDDResult
from physical_result import PhysicalResult
import ata_clear
import hdd_physical
import physical_dispatch
import live_ssd

DISK=Disk("/dev/sdb","ATA","SYNTHETIC SATA SSD","TEST-ATA-SSD",8192,"SSD","sata","8:16")
PLAN=ATAClearPlan(DISK.path,DISK.major_minor,DISK.serial,DISK.size,ATA_CLEAR_METHOD,512,"a"*64)
EVIDENCE={"capacity":DISK.size,"logical_sector_size":512}
RESULT=PhysicalResult("SSD",ATA_CLEAR_METHOD,DISK.size,"completed",1.0,None,True,
                      ATA_CLEAR_VERIFICATION,DISK.size,DISK.size,"Synthetic CLEAR completion")


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.image=tempfile.TemporaryFile(buffering=0)
        self.addCleanup(self.image.close)
        self.image.write(b"\xff"*DISK.size)
        self.events=[]
        self.store=Mock(spec=live_ssd.ATARecoveryStore)
        self.plan=PLAN
        @contextmanager
        def preflight(disk,*,writable=False):
            self.assertTrue(writable)
            self.assertEqual(disk,DISK)
            yield self.image.fileno(),self.plan,EVIDENCE,("8:16",DISK.size,512),("/fixture",())
        self.patches=(patch.object(ata_clear,"live_environment",return_value=True),
                      patch.object(ata_clear.os,"geteuid",return_value=0),
                      patch.object(ata_clear,"inspect_clear",preflight),
                      patch.object(ata_clear,"check_target"),
                      patch.object(ata_clear,"collect_plan",return_value=(PLAN,EVIDENCE)),
                      patch.object(hdd_physical.fcntl,"ioctl",return_value=0),
                      patch.object(hdd_physical,"CHUNK",4096))
        self.mocks=[]
        for p in self.patches:
            self.mocks.append(p.start())
            self.addCleanup(p.stop)

    def execute(self,cancelled=lambda:False):
        return ata_clear.execute_clear(DISK,PLAN,recovery_store=self.store,
                                      progress=lambda p,phase:self.events.append((p,phase)),cancelled=cancelled)

    def test_all_bytes_write_sync_cache_flush_readback_and_revalidate(self):
        result=self.execute()
        self.assertEqual(result.state,"completed")
        self.assertEqual((result.written,result.verified),(DISK.size,DISK.size))
        self.assertIn("CLEAR",result.detail)
        self.image.seek(0)
        self.assertEqual(self.image.read(),bytes(DISK.size))
        self.store.assert_clear_safe.assert_has_calls([unittest.mock.call(DISK),unittest.mock.call(DISK)])
        self.mocks[4].assert_called_once() # final evidence
        self.mocks[5].assert_called_once_with(self.image.fileno(),hdd_physical.BLKFLSBUF)
        self.assertLess(self.events[-1][0],100)

    def test_history_refusal_and_plan_substitution_no_writes(self):
        self.store.assert_clear_safe.side_effect=PermissionError("native pending")
        self.assertEqual(self.execute().written,0)
        self.store.assert_clear_safe.side_effect=None
        self.plan=replace(PLAN,identity_evidence="b"*64)
        self.assertEqual(self.execute().written,0)
        self.image.seek(0)
        self.assertEqual(self.image.read(),b"\xff"*DISK.size)

    def test_write_sync_flush_and_read_errors_never_complete(self):
        for obj,name,value in ((hdd_physical.os,"pwrite",OSError("I/O")),
                               (hdd_physical.os,"fsync",OSError("sync")),
                               (hdd_physical.fcntl,"ioctl",OSError("flush")),
                               (hdd_physical.os,"pread",OSError("read"))):
            with self.subTest(name=name),patch.object(obj,name,side_effect=value):
                self.assertEqual(self.execute().state,"failed")
        for value in (b"",b"\xff"*4096):
            with patch.object(hdd_physical.os,"pread",return_value=value):
                result=self.execute()
                self.assertEqual(result.state,"failed")
                self.assertEqual(result.verified,0)

    def test_partial_aligned_writes_accounted_exactly(self):
        original=os.pwrite
        def short(fd,data,offset):
            return original(fd,data[:512],offset)
        with patch.object(hdd_physical.os,"pwrite",side_effect=short):
            result=self.execute()
        self.assertEqual((result.state,result.written,result.verified),("completed",DISK.size,DISK.size))

    def test_cancel_partial_write_and_readback(self):
        result=self.execute(lambda:bool(self.events))
        self.assertEqual((result.state,result.written,result.verified),("cancelled",4096,0))
        self.events.clear()
        result=self.execute(lambda:bool(self.events and self.events[-1][0]>=49))
        self.assertEqual((result.state,result.written,result.verified),("cancelled",DISK.size,0))

    def test_final_geometry_identity_change_never_claims_completion(self):
        self.mocks[4].return_value=(replace(PLAN,identity_evidence="c"*64),EVIDENCE)
        result=self.execute()
        self.assertEqual((result.state,result.written,result.verified),("failed",DISK.size,DISK.size))
        self.assertGreater(result.verification_errors,0)

    def test_dispatch_measured_result_and_no_native_engine(self):
        # Integration: actual report validator, I/O on a temporary image.
        with patch.object(physical_dispatch,"live_environment",return_value=True), \
             patch.object(physical_dispatch,"execute_ata") as native, \
             patch.object(physical_dispatch,"execute_nvme") as nvme:
            result=physical_dispatch.execute(DISK,expected_plan=PLAN,recovery_store=self.store)
            native.assert_not_called();nvme.assert_not_called()
            self.assertEqual(result.method,ATA_CLEAR_METHOD)
            self.assertEqual(result.verification_method,ATA_CLEAR_VERIFICATION)
            self.assertTrue(result.completion_confirmed)
            self.assertIsNone(result.native_return_code)
            self.assertEqual(result.bytes_erased,DISK.size)
            self.assertEqual(result.bytes_verified,DISK.size)
            self.assertTrue(result.successful)


class ProtocolTests(unittest.TestCase):
    def session(self,method,plan,confirm=None,action="prepare",history_error=None):
        token="a"*64
        emit=Mock()
        executor=Mock(return_value=RESULT)
        planner=Mock(return_value=plan)
        from types import SimpleNamespace
        storage=tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        base=Path(storage.name);root=base/'certificat'
        root.mkdir();(base/'diagnostics').mkdir()
        guard=Mock(root=root,identity=SimpleNamespace(device=root.stat().st_dev))
        store=Mock(spec=live_ssd.ATARecoveryStore)
        if history_error:
            store.assert_clear_safe.side_effect=history_error
        request={"action":action,"disk":asdict(DISK),"method":method}
        messages=[request]
        if confirm is not None:
            messages.append(confirm)
        source=io.StringIO("".join(json.dumps(m)+"\n" for m in messages))
        with patch.object(live_ssd,"ATARecoveryStore",return_value=store),              patch.object(live_ssd.secrets,"token_hex",return_value=token),              patch("diagnostic_journal.smart_snapshot"):
            error=None
            try:
                code=live_ssd.run_session(source,emit,guard=guard,planner=planner,executor=executor)
            except Exception as exc:
                error=exc
        return code if error is None else None,error,emit,executor,planner,store

    def test_explicit_confirmation_transmits_exact_seven_fields(self):
        confirm={"action":"execute","confirmation_token":"a"*64,"plan":asdict(PLAN)}
        _,error,emit,executor,_,store=self.session(ATA_CLEAR_METHOD,PLAN,confirm)
        self.assertIsNone(error)
        store.assert_clear_safe.assert_called_once_with(DISK)
        executor.assert_called_once()
        self.assertEqual(executor.call_args.kwargs["expected_plan"],PLAN)
        self.assertEqual(emit.call_args_list[0].args[0]["plan"],asdict(PLAN))

    def test_cancel_or_changed_evidence_never_starts(self):
        for confirmation in ({"action":"cancel"},{"action":"execute","confirmation_token":"a"*64,
                                                  "plan":asdict(replace(PLAN,identity_evidence="b"*64))}):
            _,_,_,executor,_,_=self.session(ATA_CLEAR_METHOD,PLAN,confirmation)
            executor.assert_not_called()

    def test_pending_history_blocked_before_token_or_plan(self):
        code,error,emit,executor,planner,_=self.session(ATA_CLEAR_METHOD,PLAN,
            history_error=PermissionError("pending"))
        self.assertEqual(code,1)
        self.assertIsNone(error)
        self.assertEqual(emit.call_args.args[0]["blocked"]["code"],"ATA_CLEAR_REFUSED")
        self.assertEqual(emit.call_count,1)
        executor.assert_not_called()
        planner.assert_not_called()

    def test_implicit_clear_or_probe_clear_never_returns_token(self):
        for method,action in ((None,"prepare"),(None,"probe"),(ATA_CLEAR_METHOD,"probe")):
            _,error,emit,executor,_,_=self.session(method,PLAN,action=action)
            self.assertIsInstance(error,PermissionError)
            executor.assert_not_called()
            emit.assert_not_called()


if __name__=="__main__":
    unittest.main()
