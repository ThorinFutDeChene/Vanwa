import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from diagnostic_journal import Journal, exception_data, WIRE, trace_command, CURRENT
from diagnostic_view import entries, export_file, summary


class DiagnosticJournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.output=self.root/'certificat'

    def journal(self):
        j=Journal(self.output,'batch-1',{'model':'HDD','serial':'SERIAL'}, {'version':'test'})
        self.addCleanup(j.close)
        return j

    def test_clean_success_removes_only_own_file(self):
        older=self.journal(); older.finish(False)
        current=self.journal(); self.assertTrue(current.finish(True))
        self.assertEqual(entries(self.root),[older.root/older.name])

    def test_nonblocking_warning_keeps_journal(self):
        j=self.journal(); j.emit('probe.warning','WARNING',reason='test'); j.finish(True)
        path=j.root/j.name
        self.assertTrue(path.exists()); self.assertGreaterEqual(summary(path)[4],1)

    def test_failure_retains_complete_stack_and_redacts(self):
        j=self.journal()
        try: raise FileNotFoundError(2,'missing','certificat')
        except OSError as exc: j.emit('exception','ERROR',exception=exception_data(exc),confirmation_token='sensitive')
        j.finish(False)
        events=[json.loads(line) for line in (j.root/j.name).read_text().splitlines()]
        e=events[1]['data']; self.assertEqual(e['exception'][0]['errno'],2)
        self.assertEqual(e['exception'][0]['filename'],'certificat')
        self.assertTrue(e['exception'][0]['frames']); self.assertEqual(e['confirmation_token'],'[REDACTED]')

    def test_interruption_and_partial_line_export(self):
        j=self.journal();j.emit('engine.start');j.close()
        path=j.root/j.name
        with path.open('ab') as stream: stream.write(b'{"event":')
        self.assertIn('Interrompu',summary(path)[3]);self.assertIn('1 lignes',summary(path)[3])
        dest=self.root/'export.jsonl';export_file(path,dest);self.assertEqual(path.read_bytes(),dest.read_bytes())
        with self.assertRaises(FileExistsError): export_file(path,dest)

    def test_initial_sync_failure_blocks(self):
        with patch('diagnostic_journal.os.fsync',side_effect=OSError('no storage')):
            with self.assertRaises(OSError): self.journal()

    def test_write_failure_never_deletes(self):
        j=self.journal()
        with patch('diagnostic_journal.os.write',side_effect=OSError('disk full')):
            self.assertFalse(j.emit('progress'))
        self.assertFalse(j.finish(True));self.assertTrue((j.root/j.name).exists())

    def test_symlink_storage_refused(self):
        other=self.root/'elsewhere';other.mkdir();(self.root/'diagnostics').symlink_to(other,target_is_directory=True)
        with self.assertRaises(OSError): self.journal()

    def test_live_requires_usb_destination(self):
        with self.assertRaises(OSError): Journal(self.output,'x',{}, {},live=True)

    def test_native_command_capture_and_redaction(self):
        import subprocess
        packets=[]
        token=WIRE.set(packets.append)
        self.addCleanup(WIRE.reset,token)
        secret='a'*32
        def runner(argv, **kwargs):
            self.assertEqual(argv[2],secret)
            return subprocess.CompletedProcess(argv,0,'password: '+secret,'private '+secret)
        result=trace_command(runner,['hdparm','--security-erase',secret,'/dev/fake'])
        self.assertEqual(result.returncode,0)
        text=json.dumps(packets)
        self.assertNotIn(secret,text);self.assertNotIn('private ',text)
        self.assertIn('ATA PASSWORD REDACTED',text);self.assertIn('command.end',text)

    def test_command_output_complete_and_nonzero_keeps(self):
        import subprocess
        j=self.journal(); token=CURRENT.set(j);self.addCleanup(CURRENT.reset,token)
        original='abc '*4000
        def runner(argv, **kwargs): return subprocess.CompletedProcess(argv,1,original,'error')
        result=trace_command(runner,['nvme','id-ctrl','/dev/fake'])
        self.assertEqual(result.returncode,1);j.finish(True)
        rows=[json.loads(line) for line in (j.root/j.name).read_text().splitlines()]
        pieces=[row['data']['text'] for row in rows if row['event']=='command.output' and row['data']['stream']=='stdout']
        self.assertEqual(''.join(pieces),original)
        self.assertTrue(any(row['event']=='command.end' and row['severity']=='WARNING' for row in rows))

    def test_source_hash_preserved(self):
        j=Journal(self.output,'x',{}, {'source_sha256':{'ui.py':'a'*64}})
        self.addCleanup(j.close);j.finish(False)
        first=json.loads((j.root/j.name).read_text().splitlines()[0])
        self.assertEqual(first['data']['environment']['source_sha256']['ui.py'],'a'*64)


if __name__=='__main__': unittest.main()
