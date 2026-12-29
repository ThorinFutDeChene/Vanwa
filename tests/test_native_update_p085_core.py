"""P08.5 native helper: regular-file fixtures only, no privileged I/O."""
from contextlib import contextmanager, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import native_iso_apply as native
from native_update_journal import Journal, JournalUnavailable, Cancelled, safe_exception

@unittest.skipUnless(os.name=='posix','Native ISO is Linux-only')
class JournalTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.base=Path(t.name)/'state'
    def journal(self, **kw):
        j=Journal(self.base,terminal=False,**kw)
        self.addCleanup(self.close,j)
        return j
    @staticmethod
    def close(j):
        j._stop.set();j._thread.join();j._file.close()
    @staticmethod
    def records(j):return [json.loads(l) for l in j.path.read_text().splitlines()]
    def test_phase_order_and_heartbeat_indeterminate(self):
        j=self.journal(interval=.015)
        with j.step(1):
            time.sleep(.06)
            j.progress('hash',0,123);j.progress('hash',123,123)
        self.assertTrue(j.finish('failed',1,error=ValueError('fixture')))
        rows=self.records(j);self.assertEqual(rows[1]['event'],'phase_start')
        heartbeats=[r for r in rows if r['event']=='heartbeat'];self.assertTrue(heartbeats)
        self.assertTrue(all(r['heartbeat_only'] and 'bytes_total' not in r for r in heartbeats))
        ps=[r for r in rows if r['event']=='progress'];self.assertEqual([r['bytes_done'] for r in ps],[0,123]);self.assertEqual(ps[0]['eta'],None)
        self.assertEqual(rows[-1],json.loads((j.folder/'result.json').read_text()))
        self.assertEqual(rows[-1]['completed'],1);self.assertFalse(rows[-1]['verified'])
        self.assertEqual(j.path.stat().st_mode & 0o777,0o600);self.assertEqual(j.folder.stat().st_mode & 0o777,0o700)
    def test_count_rejects_regression_or_overflow(self):
        j=self.journal()
        with j.step(1):
            j.progress('copy',100,100)
            with self.assertRaises(ValueError):j.progress('copy',99,100)
            with self.assertRaises(ValueError):j.progress('other',101,100)
    def test_independent_unique_journals(self):
        a=self.journal();b=self.journal();self.assertNotEqual(a.path,b.path)
        self.assertNotEqual(a.update_id,b.update_id)
    def test_insecure_directory_rejected(self):
        self.base.mkdir(mode=0o755)
        # Reproduce an insecure directory even under the private recipe umask.
        self.base.chmod(0o755)
        self.assertEqual(self.base.stat().st_mode & 0o777, 0o755)
        with self.assertRaises(JournalUnavailable):Journal(self.base,terminal=False)
    def test_no_write_without_durable_intent(self):
        j=self.journal()
        with patch('native_update_journal.os.fsync',side_effect=OSError('secret path')):
            with self.assertRaises(JournalUnavailable):j.begin_write()
        self.assertFalse(j.context['write_started']);self.assertTrue(j.loss)
    def test_removed_journal_blocks_write(self):
        j=self.journal();j.path.unlink()
        with self.assertRaises(JournalUnavailable):j.begin_write()
        self.assertFalse(j.context['write_started'])
    def test_post_intent_loss_does_not_stop_io(self):
        j=self.journal();j.begin_write()
        with patch('native_update_journal.os.fsync',side_effect=OSError('fixture')):
            j.emit('context',durable=True)
        self.assertTrue(j.loss);self.assertTrue(j.context['write_started'])
        with patch('native_update_journal.subprocess.run',return_value=subprocess.CompletedProcess(['fixture'],0)) as run:
            j.command(['fixture']);run.assert_called_once()
        self.assertFalse(j.finish('success',0,verified=True));self.assertFalse((j.folder/'result.json').exists())
    def test_result_write_failure_no_persistent_result(self):
        j=self.journal();j.completed=14;j.context.update(write_started=True,backup_verified=True,readback_verified=True,data_verified=True)
        with patch('native_update_journal.os.replace',side_effect=OSError('fixture')):
            self.assertFalse(j.finish('success',0,verified=True))
        self.assertFalse((j.folder/'result.json').exists())
    def test_directory_sync_failure_invalidates_visible_result(self):
        j=self.journal();j.completed=14;j.context.update(write_started=True,backup_verified=True,readback_verified=True,data_verified=True)
        with patch('native_update_journal.sync_directory',side_effect=OSError('fixture')):
            self.assertFalse(j.finish('success',0,verified=True))
        self.assertFalse((j.folder/'result.json').exists())
        self.assertEqual(self.records(j)[-1]['traceability'],False)
    def test_privacy_and_child_error_code(self):
        j=self.journal()
        exc=subprocess.CalledProcessError(27,['tar','secret-document'])
        with patch('native_update_journal.subprocess.run',side_effect=exc):
            with self.assertRaises(subprocess.CalledProcessError):j.command(['tar','secret-document'],check=True)
        self.assertEqual(native.exit_code(exc),27)
        self.assertEqual(native.exit_code(subprocess.CalledProcessError(-15,['x'])),143)
        self.assertNotIn('secret-document',j.path.read_text());self.assertNotIn('secret',json.dumps(safe_exception(OSError(5,'secret','/secret'))))
    def test_no_root_or_usb_host_journal(self):
        self.base.mkdir(mode=0o700)
        with self.assertRaises(JournalUnavailable):Journal(self.base/'state',root=self.base)
        with patch.object(native.os,'geteuid',return_value=0):
            with self.assertRaises(ValueError):native.apply(self.base,'fixture')

@unittest.skipUnless(os.name=='posix','Native ISO is Linux-only')
class ApplySimulation(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.host=Path(t.name);self.root=self.host/'USB';self.root.mkdir()
        self.source=self.root/'Vanwa.iso';data=bytearray(4096);data[510:512]=b'\x55\xaa'
        native.ENTRY.pack_into(data,446,0x80,b'\0'*3,0,b'\0'*3,1,7)
        native.ENTRY.pack_into(data,462,0,b'\0'*3,0xef,b'\0'*3,2,2)
        self.source.write_bytes(data);self.old=bytearray(data)
        native.ENTRY.pack_into(self.old,478,0,b'\0'*3,0x0c,b'\0'*3,2048,2048)
        sha=hashlib.sha256(data).hexdigest();self.meta=dict(iso_version='0.1.0-dev8',iso_sha256=sha,iso_bytes=len(data),usb_serial='fixture',data_start_sector=2048,capacity_bytes=4096*512)
        self.ticket=dict(version='0.1.0-dev10',sha256=sha,size=len(data));self.calls=[];self.written=[];self.fail_phase=None
    def run_stub(self,*args,capture=False):
        self.calls.append(args)
        if args[:2]==('sudo','dd'):
            self.written.append(args)
        if args[0]=='tar' and '-cf' in args:
            Path(args[args.index('-cf')+1]).write_bytes(b'archive fixture')
        if args[0]=='lsblk':return '/dev/fake disk\n/dev/fake3 part' if 'NAME,TYPE' in args else ''
        if args[0]=='findmnt':return str(self.root)+'\n'
        return ''
    def child_stub(self,args,**kw):
        self.calls.append(tuple(args))
        if args[:2]==['sudo','dd']:kw['stdout'].write(self.old)
        return subprocess.CompletedProcess(args,1 if args[0]=='findmnt' else 0)
    def simulate(self,*,fail=None,cancel=False,journal_break=False):
        j=Journal(self.host/'state',terminal=True,interval=999)
        original=j.step
        @contextmanager
        def injected(n):
            with original(n):
                if n==fail:raise subprocess.CalledProcessError(31,['fixture'])
                if journal_break and n==10:
                    j.loss=True
                yield
        def fake_validate(*a):
            j.set_context(source_version=self.meta['iso_version'],target_version=self.ticket['version'],serial='fixture')
            return dict(self.meta),dict(self.ticket),self.source
        real_is_dir=Path.is_dir
        def is_dir(path):return True if path==Path('/sys/class/block') else real_is_dir(path)
        with patch.object(Path,'is_dir',is_dir),patch.object(native,'validate',side_effect=fake_validate),patch.object(native,'verify_public_asset'),patch.object(native,'identify',return_value=(Path('/dev/fake'),Path('/dev/fake3'),lambda:None)),patch.object(native,'run',side_effect=self.run_stub),patch.object(native,'observed_run',side_effect=self.child_stub),patch.object(native.Path,'home',return_value=self.host),patch.object(native.os,'geteuid',return_value=1000),patch('builtins.input',return_value='no' if cancel else 'METTRE A JOUR fixture'),patch.object(j,'step',side_effect=injected),redirect_stdout(io.StringIO()) as out:
            try:native.apply(self.root,'fixture',journal=j,gui=False)
            except BaseException as e:self.err=e
            else:self.err=None
        return j,out.getvalue()
    def test_full_fixture_precise_order_and_terminal(self):
        j,out=self.simulate();self.assertIsNone(self.err)
        rows=[json.loads(l) for l in j.path.read_text().splitlines()]
        self.assertEqual([r['phase'] for r in rows if r['event']=='phase_start'],list(range(1,15)))
        self.assertEqual(len(self.written),1);args=self.written[0]
        self.assertIn('conv=fsync',args);self.assertIn('of=/dev/fake',args)
        self.assertTrue(any(c[:3]==('sudo','cmp','-n') and c[3]=='4096' for c in self.calls))
        end=rows[-1];self.assertTrue(end['verified'] and end['backup_verified'] and end['readback_verified'] and end['data_verified']);self.assertEqual(end['completed'],14)
        self.assertIn('VANWA_NATIVE_ISO_UPDATE_OK=1',out)
        self.assertEqual(json.loads((self.root/'.vanwa-native.json').read_text())['iso_version'],'0.1.0-dev10')
        self.assertTrue((Path(end['backup_path'])/'VANWA_DATA.tar').exists())
    def test_each_boundary_failure_refuses_later_actions(self):
        for phase in range(1,15):
            with self.subTest(phase=phase):
                self.written.clear();j,out=self.simulate(fail=phase)
                self.assertIsInstance(self.err,subprocess.CalledProcessError)
                final=json.loads((j.folder/'result.json').read_text())
                self.assertEqual(final['phase'],phase);self.assertEqual(final['exit_code'],31)
                self.assertFalse(final['verified']);self.assertNotIn('VANWA_NATIVE_ISO_UPDATE_OK=1',out)
                self.assertEqual(bool(self.written),phase>10);self.assertEqual(final['write_started'],phase>10)
    def test_cancel_before_write(self):
        j,out=self.simulate(cancel=True);self.assertIsInstance(self.err,Cancelled);self.assertFalse(self.written)
        self.assertEqual(json.loads((j.folder/'result.json').read_text())['status'],'cancelled')
    def test_journal_loss_prior_to_write(self):
        j,out=self.simulate(journal_break=True);self.assertIsInstance(self.err,JournalUnavailable);self.assertFalse(self.written)
        self.assertNotIn('VANWA_NATIVE_ISO_UPDATE_OK=1',out)

if __name__=='__main__':unittest.main()
