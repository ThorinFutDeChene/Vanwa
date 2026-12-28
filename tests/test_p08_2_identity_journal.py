"""Non-destructive P08.2 DMI snapshot and journal severity regression."""
import errno
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import host_identity
import diagnostic_journal as diag
import core

class HostIdentityTests(unittest.TestCase):
    def test_collect_only_known_fields_and_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'product_serial').write_text('FAKE-BOARD\n')
            (root/'password').write_text('must not collect')
            result=host_identity.collect(root)
            self.assertEqual(result['values'],{'product_serial':'FAKE-BOARD'})
            self.assertEqual(result['unavailable'],{'product_uuid':'NOT_EXPOSED'})
            self.assertEqual(host_identity.parse_snapshot(json.dumps(result)),result)

    def test_reject_arbitrary_and_malformed_records(self):
        for bad in (
            {'schema':1,'values':{'extra':'x'},'unavailable':{}},
            {'schema':1,'values':{'product_serial':'x\n'},'unavailable':{'product_uuid':'NOT_EXPOSED'}},
            {'schema':True,'values':{},'unavailable':{'product_serial':'x','product_uuid':'y'}},
            {'schema':1,'values':{'product_serial':'e'},'unavailable':{'product_serial':'x','product_uuid':'y'}},
        ):
            with self.assertRaises(ValueError):
                host_identity.parse_snapshot(json.dumps(bad))

    def test_nonlive_and_untrusted_file_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'snapshot'
            path.write_text(json.dumps({'schema':1,'values':{'product_serial':'DEMO','product_uuid':'00000000-0000-0000-0000-000000000001'},'unavailable':{}}))
            self.assertEqual(host_identity.read_live_snapshot(path,is_live=lambda:False),{})
            os.chmod(path,0o666)
            self.assertEqual(host_identity.read_live_snapshot(path,is_live=lambda:True),{})
            alias=path.with_name('alias');alias.symlink_to(path)
            self.assertEqual(host_identity.read_live_snapshot(alias,is_live=lambda:True),{})

    def test_snapshot_root_metadata_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'snapshot'
            record={'schema':1,'values':{'product_serial':'DEMO'},'unavailable':{'product_uuid':'NOT_EXPOSED'}}
            path.write_text(json.dumps(record))
            os.chmod(path,0o640)
            actual=path.stat()
            fake=SimpleNamespace(st_mode=actual.st_mode,st_uid=0,st_size=actual.st_size)
            with patch.object(host_identity.os,'fstat',return_value=fake):
                self.assertEqual(host_identity.read_live_snapshot(path,is_live=lambda:True),record)

    def test_fallback_only_for_missing_field(self):
        snap={'values':{'product_serial':'FAKE','product_uuid':'00000000-0000-0000-0000-000000000009'}}
        actual={'sys_vendor':'Vendor','product_name':'Model','product_serial':'DIRECT','product_uuid':''}
        with patch.object(core,'read',side_effect=lambda p:actual.get(p.name,'')),patch.object(host_identity,'read_live_snapshot',return_value=snap):
            result=core.pc_info()
        self.assertEqual(result['N° de série'],'DIRECT')
        self.assertEqual(result['UUID système'],snap['values']['product_uuid'])

    def test_journal_recovers_restricted_fields_from_trusted_snapshot(self):
        original = Path.read_text
        def read(path, *args, **kwargs):
            if str(path) in ('/sys/class/dmi/id/product_serial','/sys/class/dmi/id/product_uuid'):
                raise PermissionError(errno.EACCES,'denied')
            return original(path,*args,**kwargs)
        snap = {'values':{'product_serial':'FAKE','product_uuid':'00000000-0000-0000-0000-000000000009'},'unavailable':{}}
        with patch.object(Path,'read_text',read),patch.object(host_identity,'read_live_snapshot',return_value=snap):
            result=diag.hardware_snapshot()
        self.assertEqual(result['product_serial'],'FAKE')
        self.assertEqual(set(result['dmi_from_live_snapshot']),set(host_identity.FIELDS))
        self.assertFalse(any(x.get('source')=='dmi' and x.get('field') in host_identity.FIELDS for x in result['collection_warnings']))

    def test_capture_not_allowed_outside_root_live(self):
        with patch.object(host_identity,'live_boot',return_value=False):
            with self.assertRaises(PermissionError):
                host_identity.capture_live()

class JournalClassificationTests(unittest.TestCase):
    def journal(self):
        work=tempfile.TemporaryDirectory();self.addCleanup(work.cleanup)
        with patch.object(diag,'runtime_snapshot',return_value={}),patch.object(diag,'power_snapshot',return_value={}):
            j=diag.Journal(Path(work.name)/'certificat','test',{}, {})
        self.addCleanup(j.close)
        return j

    def rows(self,j):
        return [json.loads(x) for x in (j.root/j.name).read_text().splitlines()]

    def test_normal_spawn_not_anomaly_and_clean_success_removed(self):
        j=self.journal()
        token=diag.CURRENT.set(j)
        try:
            diag._audit_hook('os.posix_spawn',('/usr/bin/python3',['python3','demo'],{}))
        finally:
            diag.CURRENT.reset(token)
        self.assertEqual(self.rows(j)[-1]['severity'],'INFO')
        self.assertFalse(j.anomaly)
        self.assertTrue(j.finish(True))
        self.assertFalse((j.root/j.name).exists())

    def test_failure_retained_even_without_second_warning(self):
        j=self.journal()
        self.assertTrue(j.finish(False,status='BLOCKED'))
        end=self.rows(j)[-1]
        self.assertEqual(end['severity'],'INFO')
        self.assertTrue(end['data']['retained'])
        self.assertFalse(end['data']['success'])

    def test_initial_optional_sensor_unavailability_no_false_warning_then_transition(self):
        j=self.journal()
        unavailable={'hwmon_unavailable':[{'source':'hwmon.runtime','device':'hwmon2','field':'temp1_input','reason':'CHANNEL_UNAVAILABLE','errno':errno.EINVAL}]}
        j.record_hwmon_availability(unavailable)
        j.record_hwmon_availability(unavailable)
        self.assertFalse(j.anomaly)
        self.assertEqual(len([r for r in self.rows(j) if r['event']=='runtime.hwmon.unavailable']),1)
        j.record_hwmon_availability({'hwmon_readable':[('hwmon2','temp1_input')]})
        j.record_hwmon_availability(unavailable)
        self.assertTrue(j.anomaly)
        self.assertEqual(self.rows(j)[-1]['severity'],'WARNING')
        j.finish(True)
        self.assertTrue((j.root/j.name).exists())

    def test_actual_collection_warning_still_keeps_success(self):
        j=self.journal()
        j.record_collection_warnings('runtime',[{'source':'hwmon.runtime','exception':[{'errno':errno.EIO}]}])
        self.assertTrue(j.anomaly)
        j.finish(True)
        self.assertTrue((j.root/j.name).exists())

if __name__ == '__main__': unittest.main()
