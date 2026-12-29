"""Measured preparation and real Manager-entry fixtures, no physical devices."""
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
import zipfile
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))

import update_service as service
import portable_update as portable
import update_preparation as prep

VERSION='0.1.0-dev99'
OLD='0.1.0-dev4'


def candidate(component,data):
    name=service.asset_name(VERSION,component);tag='v'+VERSION
    return service.Candidate(component,VERSION,tag,name,len(data),
                             hashlib.sha256(data).hexdigest(),
                             f'https://github.com/{service.REPO}/releases/download/{tag}/{name}')


def package():
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for name in sorted(portable.REQUIRED):
            data=b'fixture'
            if name=='Manager/identity.py':data=f'VERSION="{VERSION}"\n'.encode()
            if name=='Runtime/Windows/python.exe':data=b'MZfixture'
            z.writestr(name,data)
        z.writestr('Runtime/Linux/wheels/fixture.whl',b'wheel')
        z.writestr('Manager/extra.fixture',b'B'*2048)
    return out.getvalue()


class Recorder(prep.Preparation):
    def __init__(self,*args,cancel_phase=None,**kwargs):
        super().__init__(*args,**kwargs)
        self.phases=[]
        self.counts=[]
        self.cancel_phase=cancel_phase
    def phase(self,name,total=None):
        super().phase(name,total);self.phases.append((name,total))
        if self.cancel_phase==name and total is None:self.cancel()
    def advance(self,done):
        super().advance(done);self.counts.append((self.phase_name,done,self.total))
        if self.cancel_phase==self.phase_name:self.cancel()


class Fixture(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.base=Path(temp.name);self.root=self.base/'key';self.root.mkdir()
        self.journal=self.base/'journals'
        (self.root/'certificat').mkdir();(self.root/'certificat'/'diag.jsonl').write_text('private fixture')
        (self.root/'configuration').mkdir();(self.root/'configuration'/'entreprise.json').write_text('customer fixture')
        (self.root/'Manager').mkdir();(self.root/'Manager'/'manager.py').write_bytes(b'old manager')
        (self.root/service.MARKER).touch()
        (self.root/service.NATIVE).write_text(json.dumps({'schema':1,'layout':'native-mbr','iso_version':OLD,
            'iso_sha256':'a'*64,'iso_bytes':512,'data_start_sector':8388608,'capacity_bytes':16000000000,
            'usb_serial':'secret-fixture-serial'}))
        self.native_before=(self.root/service.NATIVE).read_bytes()
    def guard(self,root):
        self.assertEqual(root,self.root);return 'same'
    def execute(self,c,data,progress,**kwargs):
        return prep.execute_preparation(c,self.root,OLD,progress,base=self.journal,
                   **{'guard':self.guard,'opener':lambda _:io.BytesIO(data),'smoke':lambda _:None,**kwargs})
    def assert_user_data(self):
        self.assertEqual((self.root/'certificat'/'diag.jsonl').read_text(),'private fixture')
        self.assertEqual((self.root/'configuration'/'entreprise.json').read_text(),'customer fixture')
        self.assertEqual((self.root/'Manager'/'manager.py').read_bytes(),b'old manager')
        self.assertEqual((self.root/service.NATIVE).read_bytes(),self.native_before)


class CorePreparationTests(Fixture):
    def test_manager_measured_all_phases_and_durable_result(self):
        data=package();c=candidate('manager',data);p=Recorder('manager',VERSION)
        component,payload=self.execute(c,data,p)
        self.assertEqual(component,'manager')
        self.assertEqual(portable.active_payload(self.root),payload)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            extracted=sum(i.file_size for i in z.infolist() if not i.is_dir())
        phases=dict(p.phases)
        self.assertEqual(phases['download'],len(data))
        self.assertEqual(phases['sha_download'],len(data))
        self.assertEqual(phases['sha_final'],len(data))
        self.assertEqual(phases['sha_archive'],len(data))
        self.assertEqual(phases['extract'],extracted)
        self.assertEqual(phases['verify_files'],2*extracted)
        self.assertIn('smoke',phases)
        for phase in ('download','sha_download','sha_final','sha_archive','extract','verify_files','verify_critical','sha_archive_after'):
            counts=[d for n,d,t in p.counts if n==phase]
            self.assertEqual(counts,sorted(counts))
            self.assertEqual(counts[-1],phases[phase])
        self.assertEqual(p.snapshot()['outcome'],'prepared_manager')
        source,result=prep.latest_preparation(self.journal)
        self.assertEqual(source,p.path)
        self.assertEqual(result['outcome'],'prepared_manager')
        self.assertTrue(result['commit'])
        self.assertIn('prochain lancement',prep.outcome_text(result))
        self.assert_user_data()

    def test_iso_ticket_cached_download_and_no_boot_write(self):
        data=b'I'*2048;c=candidate('iso',data)
        first=Recorder('iso',VERSION);self.execute(c,data,first)
        target=self.root/service.STATE/'downloads'/c.name
        ticket=target.with_suffix('.ticket.json')
        self.assertTrue(ticket.is_file())
        self.assertEqual(json.loads(ticket.read_bytes())['sha256'],c.digest)
        self.assertEqual(dict(first.phases)['iso_verify'],len(data))
        self.assertEqual(first.snapshot()['outcome'],'prepared_iso')
        second=Recorder('iso',VERSION)
        self.execute(c,data,second,opener=lambda _:self.fail('Cached download should not open network'))
        self.assertEqual(dict(second.phases)['sha_existing'],len(data))
        self.assertNotIn('download',dict(second.phases))
        self.assert_user_data()

    def test_cancel_during_download_sha_extract_verify_and_before_commit(self):
        for phase in ('download','sha_download','sha_final','sha_archive','extract','verify_files','smoke','sha_archive_after','manager_ready','manager_commit'):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as temp:
                # Fresh independent volume fixture for each phase.
                folder=Path(temp);root=folder/'usb';root.mkdir();(root/'certificat').mkdir()
                (root/'certificat'/'keep').write_bytes(b'cert');(root/service.MARKER).touch()
                data=package();c=candidate('manager',data);p=Recorder('manager',VERSION,cancel_phase=phase)
                with self.assertRaises(prep.PreparationCancelled):
                    prep.execute_preparation(c,root,OLD,p,base=folder/'journal',
                         guard=lambda _: 'same',opener=lambda _:io.BytesIO(data),smoke=lambda _:None)
                self.assertEqual(p.snapshot()['outcome'],'cancelled')
                self.assertFalse(p.snapshot()['commit'])
                self.assertIsNone(portable.active_payload(root))
                self.assertFalse((root/service.STATE/'manager'/VERSION).exists())
                self.assertEqual((root/'certificat'/'keep').read_bytes(),b'cert')
                self.assertEqual(prep.latest_preparation(folder/'journal')[1]['outcome'],'cancelled')

    def test_iso_cancel_during_ticket_sha_keeps_version_and_verified_cache(self):
        data=b'I'*1024;c=candidate('iso',data);p=Recorder('iso',VERSION,cancel_phase='iso_verify')
        with self.assertRaises(prep.PreparationCancelled):self.execute(c,data,p)
        self.assertEqual(p.snapshot()['outcome'],'cancelled')
        target=self.root/service.STATE/'downloads'/c.name
        self.assertEqual(target.read_bytes(),data)
        self.assertFalse(target.with_suffix('.ticket.json').exists())
        self.assert_user_data()

    def test_finalizing_is_not_cancellable_and_failure_is_unconfirmed(self):
        data=package();c=candidate('manager',data)
        class Commit(prep.Preparation):
            def begin_commit(inner,name):
                super().begin_commit(name)
                self.assertFalse(inner.cancel())
        p=Commit('manager',VERSION)
        with patch.object(portable,'_rename_new',side_effect=OSError('simulated media failure')):
            # _rename_new shared name in module but import alias separates download publish.
            with self.assertRaises(OSError):self.execute(c,data,p)
        self.assertTrue(p.snapshot()['commit'])
        self.assertEqual(p.snapshot()['outcome'],'unconfirmed')
        self.assertIsNone(portable.active_payload(self.root))
        self.assert_user_data()

    def test_invalid_network_responses_no_ticket(self):
        data=b'X'*512;c=candidate('iso',data)
        class BadLength(io.BytesIO):
            headers={'Content-Length':'513'}
        for name,opener,category in (
            ('truncate',lambda _:io.BytesIO(data[:100]),'truncated'),
            ('wrong-hash',lambda _:io.BytesIO(b'Y'*512),'integrity'),
            ('oversize',lambda _:io.BytesIO(data+b'Y'),'size'),
            ('bad-length',lambda _:BadLength(data),'size'),
            ('http',lambda _: (_ for _ in ()).throw(HTTPError('https://host.invalid/?secret=url',503,'SECRET',{},None)),'http'),
            ('timeout',lambda _: (_ for _ in ()).throw(TimeoutError('SECRET')),'timeout'),
            ('disconnect',lambda _: (_ for _ in ()).throw(OSError('SECRET')),'io'),
        ):
            with self.subTest(name=name):
                p=Recorder('iso',VERSION)
                with self.assertRaises(Exception):self.execute(c,data,p,opener=opener)
                snap=p.snapshot()
                self.assertEqual(snap['outcome'],'failed')
                self.assertEqual(snap['error']['category'],category)
                self.assertFalse((self.root/service.STATE/'downloads'/c.name).exists())
                self.assertNotIn('SECRET',p.path.read_text())
                self.assertNotIn('secret=url',p.path.read_text())
                self.assert_user_data()

    def test_space_and_changed_volume_are_refused(self):
        data=b'I'*512;c=candidate('iso',data);p=Recorder('iso',VERSION)
        with patch.object(service.shutil,'disk_usage',return_value=type('Disk',(),{'free':511})()):
            with self.assertRaises(OSError): self.execute(c,data,p,opener=lambda _:self.fail('no network'))
        self.assertEqual(p.snapshot()['error']['category'],'space')
        switched=False
        class Removed(io.BytesIO):
            def read(inner,count):
                nonlocal switched
                switched=True
                return super().read(count)
        p=Recorder('iso',VERSION)
        with self.assertRaises(RuntimeError):
            self.execute(c,data,p,opener=lambda _:Removed(data),guard=lambda _: 'removed' if switched else 'same')
        self.assertEqual(p.snapshot()['error']['category'],'removed')
        self.assertFalse((self.root/service.STATE/'downloads'/c.name).exists())
        self.assert_user_data()

    def test_volume_lock_and_native_handoff_lock_are_exclusive(self):
        data=b'I'*512;c=candidate('iso',data);p=Recorder('iso',VERSION)
        with prep.volume_lock(self.root,self.guard):
            with self.assertRaises(prep.PreparationBusy):self.execute(c,data,p)
        self.assertEqual(p.snapshot()['error']['category'],'busy')
        if os.name!='nt':
            p=Recorder('iso',VERSION)
            with prep.native_host_lock(self.root,self.journal/'native-lock'):
                with self.assertRaises(prep.PreparationBusy):self.execute(c,data,p)
            self.assertEqual(p.snapshot()['error']['category'],'busy')
        p=Recorder('iso',VERSION);self.execute(c,data,p)
        self.assertEqual(p.snapshot()['outcome'],'prepared_iso')

    def test_journal_requires_exact_terminal_marker_and_export_is_private(self):
        p=Recorder('iso',VERSION);data=b'I'*512;c=candidate('iso',data)
        self.execute(c,data,p)
        out=prep.export_preparation(p.path,self.base,self.root)
        self.assertEqual(out.read_bytes(),p.path.read_bytes())
        self.assertNotIn('private fixture',out.read_text())
        self.assertNotIn('secret-fixture-serial',out.read_text())
        self.assertNotIn(str(self.root),out.read_text())
        with self.assertRaises(ValueError):prep.export_preparation(p.path,self.root,self.root)
        (p.folder/'result.json').unlink()
        self.assertEqual(prep.latest_preparation(self.journal)[1]['outcome'],'unconfirmed')

    def test_recovery_after_check_prefers_last_actual_preparation(self):
        p=Recorder('iso',VERSION);data=b'I'*512
        self.execute(candidate('iso',data),data,p)
        check=Recorder('discovery',OLD)
        current,available=prep.execute_discovery(self.root,OLD,check,base=self.journal,fetch=lambda:[])
        self.assertEqual(available,{})
        self.assertEqual(check.snapshot()['outcome'],'checked')
        self.assertEqual(prep.latest_preparation(self.journal)[0],p.path)

    def test_discovery_uses_named_unknown_phase_and_refuses_truncated_index(self):
        class Index(io.BytesIO):
            headers={'Content-Length':'2'};status=200
        p=Recorder('discovery',OLD)
        with patch.object(service,'_open',return_value=Index(b'[]')):
            current,available=prep.execute_discovery(self.root,OLD,p,base=self.journal)
        self.assertEqual(available,{})
        self.assertTrue(all(total is None for name,total in p.phases if name=='discovery'))
        self.assertEqual(p.snapshot()['outcome'],'checked')
        p=Recorder('discovery',OLD)
        class Truncated(Index):headers={'Content-Length':'100'}
        with patch.object(service,'_open',return_value=Truncated(b'[]')):
            with self.assertRaises(ValueError):prep.execute_discovery(self.root,OLD,p,base=self.journal)
        self.assertEqual(p.snapshot()['outcome'],'failed')
        self.assertEqual(p.snapshot()['error']['category'],'truncated')

    def test_slow_journal_io_does_not_lock_ui_snapshot_or_cancel(self):
        p=Recorder('iso',VERSION);p.start(self.root,base=self.journal)
        began=threading.Event();release=threading.Event()
        original=p._record
        def stalled(event,**kwargs):
            began.set()
            if not release.wait(5):raise TimeoutError('fixture')
            return original(event,**kwargs)
        worker=threading.Thread(target=lambda:p.phase('download',512))
        with patch.object(p,'_record',side_effect=stalled):
            worker.start()
            try:
                self.assertTrue(began.wait(2))
                observed=threading.Event()
                def ui():
                    self.assertEqual(p.snapshot()['phase'],'download')
                    self.assertTrue(p.cancel());observed.set()
                observer=threading.Thread(target=ui);observer.start()
                self.assertTrue(observed.wait(1))
            finally:
                release.set();worker.join(5);observer.join(5)
        p.finish('cancelled',prep.PreparationCancelled('fixture'))
        self.assertEqual(p.snapshot()['outcome'],'cancelled')

    def test_eta_measured_rate_stale_unknown_and_no_terminal_before_result(self):
        now=[0.0]
        p=prep.Preparation('iso',VERSION,clock=lambda:now[0])
        p.start(self.root,base=self.journal)
        p.phase('download',1000)
        self.assertIsNone(p.snapshot()['rate'])
        now[0]=1.0;p.advance(100)
        now[0]=3.0;p.advance(300)
        self.assertGreater(p.snapshot()['rate'],0)
        self.assertIsNotNone(p.snapshot()['eta'])
        now[0]=20.0
        self.assertIsNone(p.snapshot()['rate'])
        self.assertIsNone(p.snapshot()['eta'])
        self.assertEqual(p.snapshot()['idle'],17.0)
        self.assertIsNone(p.snapshot()['outcome'])
        p.phase('sync_download')
        self.assertIsNone(p.snapshot()['total'])
        p.finish('failed',RuntimeError('test fixture'))


@unittest.skipUnless(os.name=='nt' or os.environ.get('DISPLAY'), 'Requires graphical Tk host qualification')
class RealTkPreparationRev2(Fixture):
    def setUp(self):
        super().setUp()
        import tkinter as tk
        import update_view
        self.view=update_view
        try:self.win=tk.Tk()
        except tk.TclError as exc:self.skipTest('Graphical host unavailable')
        self.addCleanup(self.win.destroy)
        self.panel=update_view.UpdatePanel(self.win,self.root)
        self.panel.show()

    def wait_ui(self,predicate):
        limit=time.monotonic()+7
        while not predicate() and time.monotonic()<limit:
            self.win.update();time.sleep(.02)
        self.assertTrue(predicate())

    def fixture_worker(self,data,release,read_wait):
        outer=self
        class Slow(io.BytesIO):
            def read(self,n):
                if self.tell()==0:return super().read(max(1,len(data)//3))
                read_wait.set()
                if not release.wait(5):raise TimeoutError('fixture')
                return super().read(n)
        def run(c,root,version,p):
            return prep.execute_preparation(c,root,OLD,p,guard=outer.guard,
                            opener=lambda _:Slow(data),smoke=lambda _:None,base=outer.journal)
        return run

    def test_real_tk_both_downloads_progress_and_keeps_gui_responsive(self):
        for component,data in [('iso',b'I'*2048),('manager',package())]:
            with self.subTest(component=component):
                release=threading.Event();read_wait=threading.Event()
                self.panel.available={component:candidate(component,data)}
                self.panel._draw()
                with patch.object(self.view,'execute_preparation',side_effect=self.fixture_worker(data,release,read_wait)), \
                     patch.object(self.view.messagebox,'askyesno',return_value=True), \
                     patch.object(self.view.messagebox,'showinfo'), \
                     patch.object(self.panel,'start_native_graphical'), \
                     patch.object(self.panel,'native_instructions'):
                    try:
                        self.panel.prepare(component)
                        self.wait_ui(lambda:read_wait.is_set() and str(self.panel.progress_bar['mode'])=='determinate' and float(self.panel.progress_bar['value'])>0 and 'Téléchargement de l’asset' in self.panel.progress_label.cget('text'))
                        text=self.panel.progress_label.cget('text')
                        self.assertIn('octets',text);self.assertIn('Téléchargement',text)
                        self.assertLess(float(self.panel.progress_bar['value']),100)
                        signal=[]
                        self.win.after(20,lambda:signal.append(True))
                        self.wait_ui(lambda:bool(signal))
                        release.set();self.wait_ui(lambda:not self.panel.busy)
                        self.assertEqual(self.panel.preparation.snapshot()['outcome'],'prepared_'+component)
                    finally:release.set()

    def test_real_tk_close_during_download_cancels_then_closes(self):
        data=b'I'*2048
        self.panel.available={'iso':candidate('iso',data)}
        release=threading.Event();read_wait=threading.Event()
        with patch.object(self.view,'execute_preparation',side_effect=self.fixture_worker(data,release,read_wait)), \
             patch.object(self.view.messagebox,'askyesno',return_value=True):
            try:
                self.panel.prepare('iso')
                self.wait_ui(read_wait.is_set)
                dialog=self.panel.dialog
                self.panel._close(dialog)
                self.assertTrue(dialog.winfo_exists())
                self.assertTrue(self.panel.preparation.snapshot()['cancel_requested'])
                release.set();self.wait_ui(lambda:not self.panel.busy)
                self.assertFalse(dialog.winfo_exists())
                self.assertEqual(self.panel.preparation.snapshot()['outcome'],'cancelled')
                self.assert_user_data()
            finally:release.set()

    def test_real_tk_close_and_cancel_refused_during_atomic_commit(self):
        data=package();self.panel.available={'manager':candidate('manager',data)}
        began=threading.Event();release=threading.Event()
        original=prep.Preparation.begin_commit
        def block(progress,name):
            original(progress,name);began.set()
            if not release.wait(5):raise TimeoutError('fixture')
        def run(c,root,version,p):
            return prep.execute_preparation(c,root,OLD,p,guard=self.guard,
                                opener=lambda _:io.BytesIO(data),smoke=lambda _:None,base=self.journal)
        with patch.object(self.view,'execute_preparation',side_effect=run), \
             patch.object(prep.Preparation,'begin_commit',new=block), \
             patch.object(self.view.messagebox,'askyesno',return_value=True), \
             patch.object(self.view.messagebox,'showinfo') as info:
            try:
                self.panel.prepare('manager')
                self.wait_ui(lambda:began.is_set() and str(self.panel.progress_cancel['state'])=='disabled')
                self.panel._close(self.panel.dialog);self.panel._close(self.win)
                self.assertTrue(info.called)
                self.assertTrue(self.panel.dialog.winfo_exists());self.assertTrue(self.win.winfo_exists())
                self.panel.cancel_preparation()
                self.assertFalse(self.panel.preparation.snapshot()['cancel_requested'])
                release.set();self.wait_ui(lambda:not self.panel.busy)
                self.assertEqual(self.panel.preparation.snapshot()['outcome'],'prepared_manager')
                self.assertIsNotNone(portable.active_payload(self.root))
            finally:release.set()


if __name__=='__main__':unittest.main()
