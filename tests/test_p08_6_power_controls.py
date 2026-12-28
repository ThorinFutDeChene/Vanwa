"""Explicit power controls: mocks only, never power off or reboot the runner."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
import shutdown_control as control
from ui import App
from diagnostic_view import summary

class Backend(unittest.TestCase):
    def options(self,action):
        return dict(running=False, records=(), requested=True, application='fixture',
                    output='fixture', runner=Mock(), idle=True, action=action, audit=Mock())
    def test_idle_actions_sync_then_nonforced_exact_command(self):
        for action in ('poweroff','reboot'):
            with self.subTest(action=action),patch.object(control,'live_authorized',return_value=True):
                opts=self.options(action);self.assertEqual(control.request_poweroff(**opts),'REQUESTED')
                self.assertEqual([x.args[0] for x in opts['runner'].call_args_list],
                                 [['/usr/bin/sync','-f','/run/vanwa-data'],['/usr/bin/systemctl',action]])
                opts['audit'].emit.assert_called_once_with('shutdown.request',confirmed=True,action=action)
    def test_idle_simulation_never_executes(self):
        for action in ('poweroff','reboot'):
            opts=self.options(action);opts['requested']=False
            self.assertEqual(control.request_poweroff(**opts),'SIMULATED');opts['runner'].assert_not_called()
    def test_invalid_action_and_running_refused(self):
        opts=self.options('halt --force')
        with self.assertRaises(ValueError):control.request_poweroff(**opts)
        opts.update(action='reboot',running=True)
        with self.assertRaises(RuntimeError):control.request_poweroff(**opts)
        opts['runner'].assert_not_called()
    def test_sync_and_reauthorization_fail_closed(self):
        for action in ('reboot','poweroff'):
            opts=self.options(action)
            with patch.object(control,'live_authorized',side_effect=[True,False]):
                with self.assertRaises(PermissionError):control.request_poweroff(**opts)
            self.assertEqual(opts['runner'].call_count,1)
            opts=self.options(action);opts['runner'].side_effect=OSError('fixture')
            with patch.object(control,'live_authorized',return_value=True):
                with self.assertRaises(OSError):control.request_poweroff(**opts)
            self.assertEqual(opts['runner'].call_count,1)
    def test_reboot_audit_summary_never_claims_completed(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'journal.jsonl'
            first={'event':'intervention.start','utc':'2026-01-01','severity':'INFO','data':{
                'environment':{'journal_kind':'manual_shutdown','power_action':'reboot'},'disk':{'model':'Redémarrage manuel'}}}
            last={'event':'intervention.end','severity':'INFO','data':{'retained':True,'status':'SHUTDOWN_REQUEST_ACCEPTED'}}
            p.write_text(json.dumps(first)+'\n'+json.dumps(last)+'\n')
            self.assertIn('Redémarrage demandé',summary(p)[3]);self.assertIn('non confirmé',summary(p)[3])

class GuiGuards(unittest.TestCase):
    def mock_app(self):
        return SimpleNamespace(running=False,shutdown_pending=False,ata_recheck_active=False,
            last_intervention_result=None,last_operation_records=(),summary_failed=False,live_shutdown=False,
            shutdown_button=Mock(),restart_button=Mock(),output=Path('/fixture'))
    def test_cancel_restores_both_buttons(self):
        app=self.mock_app()
        with patch('ui.messagebox.askyesno',return_value=False),patch('ui.request_poweroff') as request:
            App.shutdown(app,idle=True,action='reboot')
        request.assert_not_called();self.assertFalse(app.shutdown_pending)
        for b in (app.shutdown_button,app.restart_button):b.configure.assert_called_with(state='normal')
    def test_active_duplicate_and_read_only_probe_block_before_confirmation(self):
        for flag in ('running','shutdown_pending','ata_recheck_active'):
            app=self.mock_app();setattr(app,flag,True)
            with patch('ui.messagebox.askyesno') as ask,patch('ui.request_poweroff') as request:
                App.shutdown(app,idle=True,action='reboot')
            request.assert_not_called();ask.assert_not_called()
    def test_nested_loop_guard(self):
        app=self.mock_app()
        def confirm(*args,**kwargs):app.running=True;return True
        with patch('ui.messagebox.askyesno',side_effect=confirm),patch('ui.request_poweroff') as request,patch('ui.messagebox.showerror'):
            App.shutdown(app,idle=True,action='reboot')
        request.assert_not_called()
    def test_idle_action_and_no_status_widget(self):
        app=self.mock_app()
        with patch('ui.messagebox.askyesno',return_value=True) as ask,patch('ui.request_poweroff',return_value='REQUESTED') as request:
            App.shutdown(app,idle=True,action='reboot')
        self.assertIn('Redémarrer',ask.call_args.args[1]);self.assertEqual(request.call_args.kwargs['action'],'reboot')
        self.assertTrue(request.call_args.kwargs['idle']);self.assertTrue(app.shutdown_pending)
    def test_uncertain_prior_operation_warning_survives_inventory(self):
        app=self.mock_app();app.previous_firmware_uncertain=True
        with patch('ui.messagebox.askyesno',return_value=False) as ask:
            App.shutdown(app,idle=True,action='reboot')
        self.assertIn('firmware',ask.call_args.args[1])

@unittest.skipUnless(os.environ.get('DISPLAY') and os.name=='posix','X11 requis')
class RealControls(unittest.TestCase):
    def test_real_power_inventory_and_ata_dialog(self):
        import tkinter as tk
        from ata_recheck_view import ATARecheckView
        from ata_recheck import Reading
        root=tk.Tk();self.addCleanup(root.destroy)
        with patch('ui.live_environment',return_value=True),patch('ui.disable_screen_sleep',return_value=[]),patch('ui.check_sleep_policy',return_value=[]),patch('ui.discover',return_value=[]):
            app=App(root,True,'/fixture',live_shutdown=True)
        root.update();self.assertEqual(app.shutdown_button['text'],'Éteindre le PC');self.assertEqual(app.restart_button['text'],'Redémarrer le PC')
        with patch('ui.ShutdownAudit',return_value=Mock(error='')),patch('ui.messagebox.askyesno',return_value=False),patch('ui.request_poweroff') as request:
            app.restart_button.invoke();request.assert_not_called()
        self.assertEqual(str(app.restart_button['state']),'normal')
        entered=threading.Event();release=threading.Event()
        def check(*args,**kwargs):entered.set();release.wait(3);return Reading('BLOCKED','Toujours gelé','fixture.jsonl')
        disk=SimpleNamespace(model='Fixture SSD',serial='fixture',capacity='512 Go')
        view=ATARecheckView(app,disk,check=check)
        self.assertEqual([b['text'] for b in view.power_buttons],['Éteindre le PC','Redémarrer le PC'])
        view.start();self.assertTrue(entered.wait(1));self.assertTrue(all(str(b['state'])=='disabled' for b in view.power_buttons))
        with patch('ui.request_poweroff') as request:view.power('reboot');request.assert_not_called()
        release.set();deadline=time.monotonic()+3
        while view.active and time.monotonic()<deadline:root.update();time.sleep(.02)
        self.assertFalse(view.active);self.assertTrue(all(str(b['state'])=='normal' for b in view.power_buttons))
        with patch('ui.ShutdownAudit',return_value=Mock(error='')),patch('ui.messagebox.askyesno',return_value=True),patch('ui.request_poweroff',return_value='REQUESTED') as request:
            view.power_buttons[1].invoke();self.assertEqual(request.call_args.kwargs['action'],'reboot')
        self.assertTrue(app.shutdown_pending);self.assertTrue(all(str(b['state'])=='disabled' for b in view.power_buttons))
        view.close();self.assertTrue(view.window.winfo_exists())

if __name__=='__main__':unittest.main()
