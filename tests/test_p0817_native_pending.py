import io
import json
from dataclasses import asdict,replace
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from core import Disk
from ata_physical import ATAPlan
from nvme_backend import NVMePlan
from physical_result import PhysicalResult
from native_pending import NativePendingStore,NAME
from ata_clear_history import native_uncertain
from test_p08_7_ata_clear_history import stream,NAME as JOURNAL
import live_ssd

ATA=Disk('/dev/sdb','ATA','SSD','FIXTURE-SERIAL',8192,'SSD','sata','8:16')
NVME=Disk('/dev/nvme0n1','Fixture','NVME','TEST-NVME',8192,'NVMe','nvme','259:0')
PLAN=ATAPlan(ATA.path,ATA.major_minor,ATA.serial,ATA.size,'ATA Sanitize Block Erase')
SUCCESS=PhysicalResult('SSD',PLAN.method,ATA.size,'completed',1,0,True,'native completion',None,None,'fixture')


class PendingTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.base=Path(t.name);root=self.base/'certificat';root.mkdir()
        (self.base/'diagnostics').mkdir()
        self.guard=Mock(root=root,identity=SimpleNamespace(device=root.stat().st_dev))
        self.store=NativePendingStore(self.guard)

    def test_interrupted_operation_remains_and_blocks_changed_geometry(self):
        m=self.store.begin(ATA,PLAN)
        self.assertNotIn(ATA.serial.encode(),m.payload)
        self.assertEqual(json.loads(m.payload)['state'],'pending')
        for d in (ATA,replace(ATA,path='/dev/sdc',size=ATA.size+512,major_minor='8:32')):
            with self.assertRaises(PermissionError):NativePendingStore(self.guard).assert_safe(d)
        # Another independently identified serial is not this pending attempt.
        self.store.assert_safe(replace(ATA,serial='SEPARATE'))
        with self.assertRaises(FileExistsError):self.store.begin(ATA,PLAN)
        self.assertTrue((self.base/NAME/m.name).exists())

    def test_only_exact_success_removes_owned_marker(self):
        m=self.store.begin(ATA,PLAN)
        for result in (replace(SUCCESS,state='unknown',completion_confirmed=False,native_return_code=None),
                       replace(SUCCESS,method='ATA Secure Erase'),
                       replace(SUCCESS,capacity=ATA.size*2)):
            with self.assertRaises((ValueError,PermissionError)):self.store.complete(ATA,PLAN,m,result)
            self.assertTrue((self.base/NAME/m.name).exists())
        self.store.complete(ATA,PLAN,m,SUCCESS)
        self.assertFalse((self.base/NAME/m.name).exists())
        self.store.assert_safe(ATA)

    def test_marker_replacement_never_deleted(self):
        m=self.store.begin(ATA,PLAN)
        p=self.base/NAME/m.name
        p.rename(p.with_suffix('.saved'))
        p.write_bytes(m.payload)
        with self.assertRaises(PermissionError):self.store.complete(ATA,PLAN,m,SUCCESS)
        self.assertEqual(p.read_bytes(),m.payload)

    def test_failed_fsync_preserves_marker(self):
        # Create folder first, then force file durability failure.
        (self.base/NAME).mkdir()
        with patch('native_pending.os.fsync',side_effect=OSError('fixture power loss')):
            with self.assertRaises(OSError):self.store.begin(ATA,PLAN)
        with self.assertRaises(PermissionError):self.store.assert_safe(ATA)

    def test_symlink_or_unexpected_entry_refused(self):
        p=self.base/NAME;p.mkdir()
        victim=self.base/'victim';victim.write_text('fixture')
        (p/self.store.filename(ATA)).symlink_to(victim)
        with self.assertRaises(PermissionError):self.store.assert_safe(ATA)
        with self.assertRaises(FileExistsError):self.store.begin(ATA,PLAN)
        self.assertEqual(victim.read_text(),'fixture')

    def session(self,disk,plan,executor,confirm=True,emit=None):
        token='a'*64
        msgs=[{'action':'prepare','disk':asdict(disk),'method':plan.method}]
        if confirm is True:msgs.append({'action':'execute','confirmation_token':token,'plan':asdict(plan)})
        elif confirm is False:msgs.append({'action':'cancel'})
        src=io.StringIO(''.join(json.dumps(m)+'\n' for m in msgs))
        out=[] if emit is None else emit
        with patch('live_ssd.secrets.token_hex',return_value=token),patch('diagnostic_journal.smart_snapshot'):
            rc=live_ssd.run_session(src,out.append,guard=self.guard,planner=Mock(return_value=plan),executor=executor)
        return rc,out

    def test_worker_marker_exists_before_native_executor_and_retained_on_unknown(self):
        def execute(*args,**kwargs):
            with self.assertRaises(PermissionError):self.store.assert_safe(ATA)
            return replace(SUCCESS,state='unknown',completion_confirmed=False,native_return_code=None)
        rc,out=self.session(ATA,PLAN,Mock(side_effect=execute))
        self.assertEqual(out[-1]['type'],'result')
        retry=Mock()
        rc,out=self.session(ATA,PLAN,retry,confirm=None)
        self.assertEqual(rc,1);self.assertEqual(out[0]['blocked']['code'],'SSD_RECOVERY_PENDING')
        retry.assert_not_called()

    def test_cancel_before_confirm_does_not_create_marker(self):
        executor=Mock()
        rc,out=self.session(ATA,PLAN,executor,confirm=False)
        self.assertEqual(out[-1]['type'],'cancelled')
        executor.assert_not_called()
        self.assertFalse((self.base/NAME).exists())

    def test_worker_exception_keeps_marker(self):
        with self.assertRaises(RuntimeError):self.session(ATA,PLAN,Mock(side_effect=RuntimeError('fixture')))
        with self.assertRaises(PermissionError):self.store.assert_safe(ATA)

    def test_worker_success_releases_marker(self):
        rc,out=self.session(ATA,PLAN,Mock(return_value=SUCCESS))
        self.assertEqual(out[-1]['type'],'result')
        self.store.assert_safe(ATA)

    def test_nvme_unknown_marker_blocks_alternative(self):
        plan=NVMePlan(NVME.path,'/dev/nvme0',1,NVME.serial,NVME.major_minor,NVME.size,'NVMe Sanitize Block Erase','a'*64)
        self.store.begin(NVME,plan)
        executor=Mock()
        rc,out=self.session(NVME,replace(plan,method='NVMe Format User Data Erase'),executor,confirm=None)
        self.assertEqual(rc,1)
        self.assertEqual(out[0]['blocked']['code'],'SSD_RECOVERY_PENDING')
        executor.assert_not_called()


class NVMeHistoryTests(unittest.TestCase):
    def test_native_unknown_or_subtype_mismatch_blocks(self):
        method='NVMe Sanitize Block Erase'
        start=('ssd.worker.engine.start',{'method':method})
        cmd=('command.start',{'argv':['/usr/sbin/nvme','sanitize','/proc/self/fd/8','--sanact=2']})
        wrong=('command.start',{'argv':['/usr/sbin/nvme','sanitize','/proc/self/fd/8','--sanact=3']})
        done=('ssd.worker.engine.result',{'method':method,'state':'completed','confirmed':True})
        report=('engine.result',{'result':'SUCCÈS','physical_attempt':None,'native_metrics':{'method':method,'technology':'NVMe',
                 'capacity':NVME.size,'state':'completed','completion_confirmed':True,'native_return_code':0,
                 'verification_method':'fixture native status'}})
        end=('intervention.end',{'success':True})
        for events in ((start,),(cmd,),(start,cmd),(start,wrong,done,report,end),(start,cmd,done,report)):
            self.assertTrue(native_uncertain(stream(*events,disk=NVME),NVME,JOURNAL))
        self.assertFalse(native_uncertain(stream(start,cmd,done,report,end,disk=NVME),NVME,JOURNAL))

    def test_duplicate_json_key_not_considered_valid_history(self):
        raw=stream(disk=NVME).getvalue().replace(b'"schema": 1',b'"schema": 1, "schema": 1')
        with self.assertRaises(PermissionError):native_uncertain(io.BytesIO(raw),NVME,JOURNAL)

if __name__=='__main__':unittest.main()
