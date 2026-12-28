"""Non-destructive host progress fixtures; no real media or privileged I/O."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
import native_update_progress as progress

try:
    import tkinter as tk
    import update_view
except ImportError:
    tk=None


class JournalFixtures(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.update_id=str(uuid.uuid4())
        self.run_dir=self.base/self.update_id
        self.run_dir.mkdir()
        self.journal=self.run_dir/'events.jsonl'
        self.journal.touch()

    def event(self, event='start',phase=0,completed=0,elapsed=0,**kw):
        return dict(schema=1,update_id=self.update_id,event=event,phase=phase,completed=completed,
                    elapsed=elapsed,label='Fixture',status='running',**kw)

    def append(self,event):
        with self.journal.open('a') as f:f.write(json.dumps(event)+'\n')

    def final(self,status='success',verified=True,exit_code=0,traceability=True,**kw):
        result=self.event(event='terminal',phase=14,completed=14,elapsed=5,
                          verified=verified,exit_code=exit_code,traceability=traceability,**kw)
        if status=='success':result.setdefault('marker','VANWA_NATIVE_ISO_UPDATE_OK=1')
        result['status']=status
        for key in ('write_started','backup_verified','readback_verified','data_verified'):
            result.setdefault(key,True)
        return result

    def persist(self,event):
        (self.run_dir/'result.json').write_text(json.dumps(event))

    def test_terminal_requires_matching_durable_result(self):
        self.append(self.event())
        final=self.final()
        self.append(final)
        reader=progress.JournalReader(self.journal)
        model=reader.poll()
        self.assertIsNone(model.terminal)
        self.assertEqual(model.completed,14)
        self.assertIn(progress.UNKNOWN,progress.result_summary(model))
        self.persist(final)
        model=reader.poll()
        self.assertEqual(model.terminal,'SUCCÈS')
        self.assertEqual(model.completed,15)

    def test_result_disappears_before_helper_end(self):
        final=self.final()
        self.append(final);self.persist(final)
        reader=progress.JournalReader(self.journal)
        self.assertIsNone(reader.poll(accept_result=False).terminal)
        self.assertLess(reader.model.completed,15)
        (self.run_dir/'result.json').unlink()
        self.assertIsNone(reader.poll().terminal)
        self.assertIn(progress.UNKNOWN,progress.result_summary(reader.model))
        self.append(self.event('context',14,14,6,traceability=False))
        self.assertEqual(reader.poll().terminal,progress.UNKNOWN)

    def test_missing_terminal_never_success(self):
        self.append(self.event())
        self.persist(self.final())
        reader=progress.recover_result(self.journal)
        self.assertEqual(reader.model.terminal,progress.UNKNOWN)
        self.assertLess(reader.model.completed,15)

    def test_mismatching_terminal_never_success(self):
        self.append(self.final())
        self.persist(self.final(exit_code=3))
        self.assertEqual(progress.recover_result(self.journal).model.terminal,progress.UNKNOWN)

    def test_code_zero_alone_and_traceability_loss(self):
        for final in [self.final(verified=False),self.final(traceability=False),self.final(readback_verified=False)]:
            self.journal.write_text(json.dumps(final)+'\n')
            self.persist(final)
            model=progress.recover_result(self.journal).model
            self.assertEqual(model.terminal,progress.UNKNOWN)
            self.assertEqual(model.completed,14)

    def test_failed_cancelled_and_interrupted(self):
        for final,wanted in [(self.final(status='failed',verified=False,exit_code=9,write_started=True),'ÉCHEC'),
                             (self.final(status='cancelled',verified=False,exit_code=1,write_started=False),'ANNULÉ'),
                             (self.final(status='interrupted',verified=False,exit_code=130),progress.UNKNOWN)]:
            self.journal.write_text(json.dumps(final)+'\n')
            self.persist(final)
            model=progress.recover_result(self.journal).model
            self.assertEqual(model.terminal,wanted)
            self.assertLess(model.completed,15)

    def test_progress_counter_rate_and_heartbeat(self):
        m=progress.ProgressModel()
        m.apply(self.event(event='phase_start',phase=4,completed=3,elapsed=1,
                           bytes_done=0,bytes_total=100),now=10)
        self.assertIn('indisponibles',m.transfer_text(now=10))
        m.apply(self.event(event='progress',phase=4,completed=3,elapsed=2,
                           bytes_done=30,bytes_total=100),now=11)
        self.assertEqual(m.counter,(30,100))
        self.assertEqual(m.speed,30)
        self.assertIn('mesuré',m.transfer_text(now=11))
        m.apply(self.event(event='heartbeat',phase=4,completed=3,elapsed=10),now=19)
        self.assertIn('indisponibles',m.transfer_text(now=19))
        self.assertEqual(m.counter,(30,100))
        m.apply(self.event(event='phase_start',phase=5,completed=4,elapsed=11),now=20)
        self.assertIsNone(m.counter)
        self.assertIsNone(m.speed)
        self.assertEqual(m.completed,4)

    def test_unknown_invalid_and_reset_counters(self):
        m=progress.ProgressModel()
        for done,total in [(True,100),(20,False),(-1,100),(101,100),(10,None)]:
            m.apply(self.event(event='phase_start',phase=4,completed=3,bytes_done=done,bytes_total=total))
            self.assertIsNone(m.counter)
        m.apply(self.event(event='phase_start',phase=4,completed=3,elapsed=1,bytes_done=10,bytes_total=100))
        m.apply(self.event(event='progress',phase=4,completed=3,elapsed=2,bytes_done=20,bytes_total=100))
        self.assertEqual(m.speed,10)
        m.apply(self.event(event='progress',phase=4,completed=3,elapsed=3,bytes_done=0,bytes_total=100))
        self.assertIsNone(m.speed)

    def test_partial_record_and_atomic_result(self):
        raw=json.dumps(self.event()).encode()
        self.journal.write_bytes(raw[:10])
        reader=progress.JournalReader(self.journal)
        self.assertEqual(reader.poll().event,{})
        with self.journal.open('ab') as out:out.write(raw[10:]+b'\n')
        self.assertEqual(reader.poll().event['event'],'start')
        self.assertFalse(reader.invalid)
        self.append(self.final())
        self.persist(self.final())
        self.assertEqual(reader.poll().terminal,'SUCCÈS')

    def test_current_latest_and_exact_export(self):
        self.append(self.event())
        self.assertEqual(progress.latest_update(self.base),self.journal)
        dest=self.base/'Téléchargements';dest.mkdir()
        first=progress.export_journal(self.journal,dest)
        second=progress.export_journal(self.journal,dest)
        self.assertNotEqual(first,second)
        self.assertEqual(first.read_bytes(),self.journal.read_bytes())
        self.assertEqual(second.read_bytes(),self.journal.read_bytes())
        if os.name!='nt':self.assertEqual(first.stat().st_mode&0o777,0o600)
        self.assertIn(progress.UNKNOWN,progress.result_summary(progress.recover_result(self.journal).model))

    @unittest.skipIf(os.name=='nt','Linux symlink fixture')
    def test_symlink_invalid_and_bad_schema(self):
        target=self.base/'outside';target.write_text('secret')
        self.journal.unlink()
        self.journal.symlink_to(target)
        self.assertIsNone(progress.latest_update(self.base))
        self.assertEqual(progress.JournalReader(self.journal).poll().terminal,progress.UNKNOWN)
        with self.assertRaises(OSError):progress.export_journal(self.journal,self.base)
        self.journal.unlink()
        self.journal.write_text('{"schema":999}\n')
        self.assertEqual(progress.JournalReader(self.journal).poll().terminal,progress.UNKNOWN)

    def test_terminal_only_fallback_without_display(self):
        if os.name=='nt':self.skipTest('Host ISO Linux only')
        if os.geteuid()==0:self.skipTest('No privileged GUI')
        process=subprocess.run([sys.executable,str(ROOT/'app/native_update_progress.py'),str(self.journal)],
                               env={**os.environ,'DISPLAY':'','WAYLAND_DISPLAY':''},text=True,capture_output=True,timeout=10)
        self.assertEqual(process.returncode,0,process.stderr)
        self.assertIn('Suivi graphique indisponible',process.stdout)

    @unittest.skipUnless(tk is not None and os.environ.get('DISPLAY'),'Requires graphical X11 qualification')
    def test_real_progress_window(self):
        self.append(self.event('phase_start',4,3,1,bytes_done=0,bytes_total=100))
        win=tk.Tk()
        try:
            view=progress.ProgressWindow(win,progress.JournalReader(self.journal))
            def wait_for(predicate):
                deadline=time.monotonic()+5
                while time.monotonic()<deadline:
                    win.update()
                    if predicate():return
                    time.sleep(.025)
                self.fail('Graphical state did not update')
            wait_for(lambda:str(view.phase_bar['mode'])=='determinate')
            self.assertEqual(str(view.close_button['state']),'disabled')
            view.close()
            self.assertTrue(win.winfo_exists())
            self.append(self.event('progress',4,3,2,bytes_done=100,bytes_total=100))
            wait_for(lambda:float(view.phase_bar['value'])>90)
            self.assertLess(float(view.phase_bar['value']),100)
            self.assertLess(float(view.global_bar['value']),15)
            self.append(self.event('phase_start',7,6,3))
            wait_for(lambda:str(view.phase_bar['mode'])=='indeterminate')
            final=self.final()
            self.append(final)
            wait_for(lambda:view.phase.get().startswith('Phase 14'))
            self.assertEqual(str(view.close_button['state']),'disabled')
            self.persist(final)
            wait_for(lambda:view.done)
            self.assertEqual(float(view.global_bar['value']),15)
            self.assertIn('SUCCÈS',view.result.get())
            self.assertEqual(str(view.close_button['state']),'normal')
            self.assertTrue(win.winfo_exists())
        finally:
            win.destroy()

    @unittest.skipUnless(tk is not None and os.environ.get('DISPLAY'),'Requires graphical X11 qualification')
    def test_real_progress_failure_and_parent_gone(self):
        for ending in ('failure','missing'):
            self.journal.write_text(json.dumps(self.event('phase_start',10,9,1))+'\n')
            (self.run_dir/'result.json').unlink(missing_ok=True)
            if ending=='failure':
                event=self.final(status='failed',verified=False,exit_code=7,write_started=True)
                self.append(event);self.persist(event)
            win=tk.Tk()
            try:
                view=progress.ProgressWindow(win,progress.JournalReader(self.journal),parent_pid=-1 if ending=='missing' else None)
                deadline=time.monotonic()+5
                while not view.done and time.monotonic()<deadline:
                    win.update();time.sleep(.02)
                self.assertTrue(view.done)
                self.assertIn('ÉCHEC' if ending=='failure' else progress.UNKNOWN,view.result.get())
                self.assertLess(float(view.global_bar['value']),15)
                self.assertEqual(str(view.close_button['state']),'normal')
            finally:
                win.destroy()

    @unittest.skipUnless(tk is not None and os.environ.get('DISPLAY'),'Requires graphical X11 qualification')
    def test_real_progress_manager_history_export(self):
        final=self.final()
        self.append(final);self.persist(final)
        usb=self.base/'VANWA_DATA';usb.mkdir()
        dest=self.base/'Téléchargements';dest.mkdir()
        win=tk.Tk()
        try:
            panel=update_view.UpdatePanel(win,usb)
            with patch.object(update_view,'latest_update',return_value=self.journal), \
                    patch.object(update_view,'downloads_directory',return_value=dest), \
                    patch.object(update_view.filedialog,'askdirectory',return_value=str(dest)), \
                    patch.object(update_view.messagebox,'showinfo') as info:
                panel.show_native_result()
                result_window=next(w for w in win.winfo_children() if isinstance(w,tk.Toplevel))
                frame=result_window.winfo_children()[0]
                label=next(w for w in frame.winfo_children() if isinstance(w,update_view.ttk.Label))
                export=next(w for w in frame.winfo_children() if isinstance(w,update_view.ttk.Button) and
                            w.cget('text')=='Exporter le journal de mise à jour')
                deadline=time.monotonic()+5
                while str(export['state'])!='normal' and time.monotonic()<deadline:
                    win.update();time.sleep(.02)
                self.assertEqual(str(export['state']),'normal')
                self.assertIn('SUCCÈS',win.getvar(label.cget('textvariable')))
                export.invoke()
                deadline=time.monotonic()+5
                while not info.called and time.monotonic()<deadline:
                    win.update();time.sleep(.02)
                self.assertTrue(info.called)
                exported=list(dest.glob('*.jsonl'))
                self.assertEqual(len(exported),1)
                self.assertEqual(exported[0].read_bytes(),self.journal.read_bytes())
                result_window.destroy()
                self.journal.write_text(json.dumps(self.event('phase_start',10,9,1))+'\n')
                (self.run_dir/'result.json').unlink()
                panel.show_native_result()
                result_window=next(w for w in win.winfo_children() if isinstance(w,tk.Toplevel))
                frame=result_window.winfo_children()[0]
                label=next(w for w in frame.winfo_children() if isinstance(w,update_view.ttk.Label))
                deadline=time.monotonic()+5
                while progress.UNKNOWN not in win.getvar(label.cget('textvariable')) and time.monotonic()<deadline:
                    win.update();time.sleep(.02)
                self.assertIn(progress.UNKNOWN,win.getvar(label.cget('textvariable')))
        finally:
            win.destroy()



@unittest.skipIf(tk is None or os.name=='nt','Linux script fixture')
class ScriptTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.work=Path(tmp.name)
        self.usb=self.work/"Clef ' accent é";self.usb.mkdir()
        self.download=self.work/'Téléchargements';self.download.mkdir()
        self.helper=self.usb/'native_iso_apply.py'
        self.iso=self.usb/'Vanwa-v0.1.0-dev8-amd64.iso'
        self.env=dict(os.environ,HOME=str(self.work))
        for name in ('native_update_journal.py','native_update_progress.py'):
            (self.usb/name).write_text('VALUE=42\n')
    def script(self,code):
        self.helper.write_text(code)
        return update_view.save_native_command(update_view.native_command(self.helper,self.usb,self.iso),self.usb,destination=self.download)

    def test_host_companions_after_source_removed_and_noninteractive(self):
        script=self.script('import pathlib,sys,shutil\nshutil.rmtree(sys.argv[1])\nimport native_update_journal, native_update_progress\nassert native_update_journal.VALUE==native_update_progress.VALUE==42\nraise SystemExit(7)\n')
        result=subprocess.run(['sh',str(script)],env=self.env,text=True,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,7)
        self.assertIn('Code de sortie du script : 7',result.stderr)
        self.assertNotIn('Appuyer sur Entrée',result.stderr)
        self.assertFalse(self.usb.exists())

    def test_refuse_missing_companion(self):
        script=self.script('raise SystemExit(77)\n')
        (self.usb/'native_update_progress.py').unlink()
        result=subprocess.run(['sh',str(script)],env=self.env,text=True,capture_output=True,timeout=10)
        self.assertNotIn(result.returncode,(0,77))

    def test_interactive_terminal_pause_and_eof_preserve_status(self):
        import pty,select
        for key in (b'\n',b'\x04'):
            script=self.script('raise SystemExit(17)\n')
            master,slave=pty.openpty()
            process=subprocess.Popen(['sh',str(script)],env=self.env,stdin=slave,stdout=slave,stderr=slave)
            os.close(slave)
            try:
                deadline=time.monotonic()+10
                data=b''
                while time.monotonic()<deadline:
                    if select.select([master],[],[],.1)[0]:
                        data+=os.read(master,65536)
                    if 'Appuyer sur Entrée'.encode() in data:break
                self.assertIn('Appuyer sur Entrée'.encode(),data)
                self.assertIsNone(process.poll())
                os.write(master,key)
                self.assertEqual(process.wait(timeout=5),17)
            finally:
                os.close(master)
                if process.poll() is None:process.kill();process.wait()
