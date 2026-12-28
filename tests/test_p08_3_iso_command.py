"""ISO command UX tests; never execute the real block-writing helper."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
try:
    import tkinter as tk
    import update_view as view
except ImportError:
    tk=None

@unittest.skipIf(tk is None or os.name=='nt','Linux Manager command path')
class NativeCommandTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.work=Path(tmp.name); self.usb=self.work/"USB ' Vanwa";self.usb.mkdir()
        self.download=self.work/'Téléchargements';self.download.mkdir()
        self.helper=self.usb/'native_iso_apply.py'
        self.companions=[self.usb/name for name in ('native_update_journal.py','native_update_progress.py')]
        for item in self.companions:item.write_text('# fixture\n')

        self.iso=self.usb/'Vanwa-v0.1.0-dev7-amd64.iso'
        self.env=dict(os.environ,HOME=str(self.work))

    def test_exact_arguments_and_host_copy(self):
        self.helper.write_text('import sys,pathlib,json\nprint(json.dumps([str(pathlib.Path.cwd()),*sys.argv[1:]],ensure_ascii=False))\n')
        command=view.native_command(self.helper,self.usb,self.iso)
        script=view.save_native_command(command,self.usb,destination=self.download)
        import json
        result=subprocess.run(['sh',str(script)],env=self.env,check=True,text=True,capture_output=True)
        cwd,root,ticket=json.loads(result.stdout)
        self.assertEqual(root,str(self.usb));self.assertEqual(ticket,self.iso.with_suffix('.ticket.json').name)
        self.assertTrue(Path(cwd).is_relative_to(self.work));self.assertFalse(Path(cwd).is_relative_to(self.usb))
        self.assertEqual((Path(cwd)/'native_iso_apply.py').read_bytes(),self.helper.read_bytes())
        for item in self.companions:
            self.assertEqual((Path(cwd)/item.name).read_bytes(),item.read_bytes())

    def test_missing_helper_never_invokes_python(self):
        script=view.save_native_command(view.native_command(self.helper,self.usb,self.iso),self.usb,destination=self.download)
        shadow=self.work/'bin';shadow.mkdir();python=shadow/'python3'
        python.write_text('#!/bin/sh\ntouch "$HOME/invoked"\n');python.chmod(0o700)
        result=subprocess.run(['sh',str(script)],env=dict(self.env,PATH=str(shadow)+':'+self.env['PATH']),capture_output=True)
        self.assertNotEqual(result.returncode,0);self.assertFalse((self.work/'invoked').exists())

    def test_save_uses_default_downloads_unique_and_no_execution(self):
        command='touch '+str(self.work/'unwanted')
        with patch.object(view,'downloads_directory',return_value=self.download):
            a=view.save_native_command(command,self.usb);b=view.save_native_command(command,self.usb)
        self.assertNotEqual(a,b);self.assertEqual(a.parent,self.download)
        self.assertTrue(a.read_text().endswith(command+'\n'));self.assertEqual(a.stat().st_mode&0o777,0o600)
        self.assertFalse((self.work/'unwanted').exists())

    def test_failed_write_does_not_leave_partial_script(self):
        with patch.object(view.os,'fsync',side_effect=OSError('full')):
            with self.assertRaises(OSError):view.save_native_command('true',self.usb,destination=self.download)
        self.assertEqual(list(self.download.iterdir()),[])

    def test_usb_destination_refused(self):
        with self.assertRaises(ValueError):view.save_native_command('true',self.usb,destination=self.usb)
        self.assertEqual(set(self.usb.iterdir()),set(self.companions))

    def test_copy_verifies_roundtrip(self):
        w=Mock();w.clipboard_get.return_value='command';view.copy_native_command(w,'command')
        w.clipboard_append.assert_called_once_with('command');w.update_idletasks.assert_called_once()
        w.clipboard_get.return_value='other'
        with self.assertRaises(RuntimeError):view.copy_native_command(w,'command')

    @unittest.skipUnless(os.environ.get('DISPLAY'),'Requires graphical X11 qualification')
    def test_real_dialog_copy_and_saved_script(self):
        win=tk.Tk();self.addCleanup(win.destroy)
        panel=view.UpdatePanel(win,self.usb);panel.native_instructions(self.iso);win.update()
        dialog=next(w for w in win.winfo_children() if isinstance(w,tk.Toplevel))
        buttons={w.cget('text'):w for w in dialog.winfo_children() if isinstance(w,view.ttk.Button)}
        buttons['Copier la commande'].invoke();win.update()
        expected=view.native_command(ROOT/'app/native_iso_apply.py',self.usb,self.iso)
        self.assertEqual(win.clipboard_get(),expected)
        # Read from a different X11 client, like a terminal receiving a paste.
        import time
        child=subprocess.Popen([sys.executable,'-c',
            'import tkinter as t; r=t.Tk(); r.withdraw(); print(r.clipboard_get(),end=""); r.destroy()'],
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            deadline=time.monotonic()+8
            while child.poll() is None and time.monotonic()<deadline:
                win.update();time.sleep(.02)
            self.assertIsNotNone(child.poll(),'External clipboard read timed out')
            got,err=child.communicate();self.assertEqual(child.returncode,0,err);self.assertEqual(got,expected)
        finally:
            if child.poll() is None:child.kill();child.communicate()
        with patch.object(view,'downloads_directory',return_value=self.download):
            buttons['Enregistrer le script sur le PC'].invoke();win.update()
        scripts=list(self.download.glob('Vanwa-installer-ISO-*.sh'));self.assertEqual(len(scripts),1)
        dialog.destroy();win.update();self.assertIn('native_iso_apply.py',scripts[0].read_text())
        self.assertFalse(self.helper.exists())  # no real helper run or USB modifications
