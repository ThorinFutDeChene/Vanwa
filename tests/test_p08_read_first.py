"""Headless fixture: retrieval stays available while real update worker is pending."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from update_view import UpdatePanel
from update_service import MARKER, Candidate
from diagnostic_journal import Journal
from diagnostic_view import entries, summary, export_file
from core import fixtures, now
from certificates import generate
from pypdf import PdfReader

class ReadFirstTests(unittest.TestCase):
    def fixture(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        base=Path(t.name);root=base/'key';root.mkdir();(root/MARKER).touch()
        output=root/'certificat'
        journal=Journal(output,'fixture',{'model':'FICTIF','serial':'FIXTURE'}, {'version':'fixture'})
        journal.emit('fixture.warning','WARNING');journal.finish(False)
        j=journal.root/journal.name
        pdf=generate(output,fixtures()[0],False,{},now(),now(),'SIMULATION','FICTIF',True)
        return base,root,j,pdf

    def retrieval(self,base,root,j,pdf):
        self.assertIn(j,entries(root))
        self.assertIn('Anomalie',summary(j)[3])
        self.assertEqual(export_file(j,base/'export.jsonl').read_bytes(),j.read_bytes())
        text=' '.join(page.extract_text() for page in PdfReader(pdf).pages)
        self.assertIn('SIMULATION',text)
        self.assertTrue(pdf.exists())

    def perform(self,offline):
        base,root,j,pdf=self.fixture()
        started=threading.Event();release=threading.Event();finished=threading.Event()
        current={'manager':'0.1.0-dev5','iso':'0.1.0-dev4'}
        candidate=Candidate('manager','0.1.0-dev6','v0.1.0-dev6','fixture.zip',512,'a'*64,'https://github.com')
        def check(*args,**kwargs):
            started.set()
            try:
                if not release.wait(5):raise TimeoutError('fixture')
                if offline:raise OSError('offline fixture')
                return current,{'manager':candidate}
            finally:finished.set()
        window=Mock()
        status=Mock()
        # Real UpdatePanel thread and queue; only Tk widgets are substituted (no display).
        with patch('update_view.tk.StringVar',return_value=status),patch('update_view.ttk.Label'),patch('update_service.check_updates',side_effect=check),patch('update_preparation.state_base',return_value=base/'journal'),patch('update_view.messagebox.showerror') as error,patch('update_service.download_asset') as download,patch('portable_update.activate') as activate:
            panel=UpdatePanel(window,root)
            try:
                panel.start_check()
                self.assertTrue(started.wait(2))
                self.assertTrue(panel.busy)
                self.retrieval(base,root,j,pdf)
                self.assertFalse(finished.is_set())
                self.assertEqual(panel.available,{})
                release.set();self.assertTrue(finished.wait(2))
                deadline=time.monotonic()+2
                while panel.results.empty() and time.monotonic()<deadline:time.sleep(.01)
                panel._poll()
                self.assertFalse(panel.busy)
                if offline:self.assertIn('consultation toujours disponible',status.set.call_args.args[0])
                else:
                    self.assertEqual(panel.current,current)
                    self.assertEqual(panel.available,{'manager':candidate})
                error.assert_not_called();download.assert_not_called();activate.assert_not_called()
            finally:release.set()

    def test_read_during_slow_successful_update_check(self):
        self.perform(False)
    def test_read_during_offline_update_check(self):
        self.perform(True)

if __name__=='__main__':unittest.main()
