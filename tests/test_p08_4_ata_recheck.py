"""P08.4 regression: fixtures/mock only. No disk, power or native erase commands."""
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
from core import Disk
from ata_physical import ATAPlan
from ssd_preflight_error import SSDPreflightBlocked, classify
from ata import parse_identify
import ata_recheck as flow
import live_ssd as worker
import live_ssd_client as client
from diagnostic_view import summary

TARGET=Disk('/dev/sdb','TEST','SSD TEST','SERIAL-FIXTURE',512000,'SSD','sata','8:16')
PLAN=ATAPlan(TARGET.path,TARGET.major_minor,TARGET.serial,TARGET.size,'ATA Enhanced Secure Erase')
FROZEN=SSDPreflightBlocked('ATA_FROZEN')

class ProbeProtocol(unittest.TestCase):
    def run_probe(self, disk=TARGET, method=None, planner=None, guard=None):
        emit=Mock();executor=Mock();guard=guard or Mock();planner=planner or Mock(return_value=PLAN)
        req={'action':'probe','disk':asdict(disk),'method':method}
        # An injected execute frame must never be consumed on the probe action.
        source=io.StringIO(json.dumps(req)+'\n'+json.dumps({'action':'execute','confirmation_token':'a'*64,'plan':asdict(PLAN)})+'\n')
        with patch('diagnostic_journal.smart_snapshot') as smart,patch.object(worker.secrets,'token_hex') as token:
            rc=worker.run_session(source,emit,guard=guard,planner=planner,executor=executor)
            token.assert_not_called();smart.assert_not_called()
        executor.assert_not_called()
        return rc,emit.call_args.args[0]
    def test_ready_no_token_or_execution(self):
        rc,event=self.run_probe();self.assertEqual(rc,0);self.assertEqual(event,{'type':'checked','plan':asdict(PLAN)})
    def test_frozen_canonical_refusal(self):
        rc,event=self.run_probe(planner=Mock(side_effect=FROZEN));self.assertEqual(rc,1);self.assertEqual(event['blocked'],FROZEN.public())
    def test_probe_rejects_nvme_or_method(self):
        for disk,method in ((replace(TARGET,kind='NVMe'),None),(TARGET,PLAN.method)):
            with self.subTest(disk=disk,method=method),self.assertRaises(PermissionError):self.run_probe(disk,method)
    def test_storage_changed_before_reply(self):
        guard=Mock();guard.check.side_effect=[None,None,OSError('storage removed')]
        with self.assertRaises(OSError):self.run_probe(guard=guard)
    def run_client(self, events, rc=0):
        fake=SimpleNamespace(stdout=''.join(json.dumps(x)+'\n' for x in events),returncode=rc)
        with patch.object(client,'live_environment',return_value=True),patch.object(client.subprocess,'run',return_value=fake) as run:
            try:return client.probe_ata(TARGET)
            finally:
                request=json.loads(run.call_args.kwargs['input']);self.assertEqual(request['action'],'probe');self.assertIsNone(request['method']);self.assertEqual(run.call_args.kwargs['timeout'],90)
    def test_client_bound_to_exact_plan(self):
        self.assertEqual(self.run_client([{'type':'checked','plan':asdict(PLAN)}]),asdict(PLAN))
        self.assertRaises(PermissionError,self.run_client,[{'type':'checked','plan':dict(asdict(PLAN),serial='OTHER')}])
    def test_client_refuses_token_or_extra_terminal_or_wrong_exit(self):
        checked={'type':'checked','plan':asdict(PLAN)}
        for events,rc in (([dict(checked,confirmation_token='a'*64)],0),([checked,checked],0),([checked],1),([{'type':'prepared','plan':asdict(PLAN)}],0)):
            with self.subTest(events=events,rc=rc),self.assertRaises(RuntimeError):self.run_client(events,rc)
    def test_client_canonical_error_only(self):
        with self.assertRaises(SSDPreflightBlocked):self.run_client([{'type':'error','error':'SSDPreflightBlocked','blocked':FROZEN.public()}],1)
        with self.assertRaises(ValueError):self.run_client([{'type':'error','error':'SSDPreflightBlocked','blocked':dict(FROZEN.public(),reason='forged')}],1)
    def test_client_timeout_propagates(self):
        with patch.object(client,'live_environment',return_value=True),patch.object(client.subprocess,'run',side_effect=subprocess.TimeoutExpired('fixture',90)):
            with self.assertRaises(subprocess.TimeoutExpired):client.probe_ata(TARGET)

class GuardedRecheck(unittest.TestCase):
    def setUp(self):
        self.guard=Mock();self.journal=Mock();self.journal.name='VANWA-DIAG-fixture.jsonl';self.journal.emit.return_value=True;self.journal.finish.return_value=True
        self.probe=Mock(return_value=asdict(PLAN));self.inventory=Mock(return_value=[TARGET]);self.topology=Mock(return_value=('/sys/fixture',('wwid',None)));self.cancel=Mock(return_value=False)
        self.factory=Mock(return_value=self.journal)
    def run_flow(self):
        return flow.recheck(TARGET,Path('/fixture'),self.cancel,previous_journal='old.jsonl',previous_report='old-report.json',
            inventory=self.inventory,transport=self.topology,probe=self.probe,guard_factory=Mock(return_value=self.guard),
            journal_factory=self.factory,live=lambda:True,environment=lambda **kw:{})
    def assert_retained(self,status):
        self.journal.finish.assert_called_once_with(False,status='ATA_RECHECK_'+status,physical_started=False)
    def test_favorable_requires_two_identity_checks_and_retention(self):
        result=self.run_flow();self.assertEqual(result.status,'READY');self.probe.assert_called_once_with(TARGET);self.assertEqual(self.inventory.call_count,2);self.assertEqual(self.topology.call_count,2);self.assert_retained('READY');self.assertIn('Aucun effacement lancé',result.message)
        self.assertEqual(self.factory.call_args.args[3]['journal_kind'],'ata_recheck');self.assertIn('old.jsonl',str(self.journal.emit.call_args_list))
    def test_persistent_frozen_is_blocked(self):
        self.probe.side_effect=FROZEN;self.assertEqual(self.run_flow().status,'BLOCKED');self.assert_retained('BLOCKED')
    def test_other_security_state_is_blocked(self):
        for code in ('ATA_LOCKED','ATA_SECURITY_ENABLED','ATA_COUNT_EXPIRED','ATA_SECURITY_UNKNOWN'):
            with self.subTest(code=code):
                self.probe.side_effect=SSDPreflightBlocked(code);self.assertEqual(self.run_flow().status,'BLOCKED')
    def test_initial_changed_path_capacity_serial_and_holder_refuse(self):
        for changed in (replace(TARGET,path='/dev/sdc',major_minor='8:32'),replace(TARGET,size=1024),replace(TARGET,serial='OTHER'),replace(TARGET,blocked='Support utilisé'),replace(TARGET,transport='usb')):
            with self.subTest(changed=changed):
                self.inventory.return_value=[changed];self.assertEqual(self.run_flow().status,'REFUSED')
        self.probe.assert_not_called()
    def test_duplicate_serial_refused(self):
        self.inventory.return_value=[TARGET,replace(TARGET,path='/dev/sdc',major_minor='8:32')];self.assertEqual(self.run_flow().status,'REFUSED');self.probe.assert_not_called()
    def test_disappearance_after_probe_refused(self):
        self.inventory.side_effect=[[TARGET],[]];self.assertEqual(self.run_flow().status,'REFUSED');self.assert_retained('REFUSED')
    def test_post_probe_topology_change_refused(self):
        self.topology.side_effect=[('/sys/one',('wwid',None)),('/sys/two',('wwid',None))];self.assertEqual(self.run_flow().status,'REFUSED')
    def test_post_probe_busy_or_mount_refused(self):
        self.inventory.side_effect=[[TARGET],[replace(TARGET,blocked='Monté / utilisé')]];self.assertEqual(self.run_flow().status,'REFUSED')
    def test_cancel_before_probe_creates_no_journal(self):
        self.cancel.return_value=True;self.assertEqual(self.run_flow().status,'CANCELLED');self.factory.assert_not_called();self.probe.assert_not_called()
    def test_cancel_after_probe_never_ready(self):
        self.cancel.side_effect=[False,False,True];self.assertEqual(self.run_flow().status,'CANCELLED');self.assert_retained('CANCELLED')
    def test_unavailable_journal_blocks_probe(self):
        self.journal.emit.return_value=False;self.assertEqual(self.run_flow().status,'REFUSED');self.probe.assert_not_called()
    def test_journal_finish_failure_refuses_ready(self):
        self.journal.finish.return_value=False;self.assertEqual(self.run_flow().status,'REFUSED')
    def test_lost_storage_refused_before_probe(self):
        self.guard.check.side_effect=OSError('removed');self.assertEqual(self.run_flow().status,'REFUSED');self.probe.assert_not_called()
    def test_timeout_non_ready_and_retained(self):
        self.probe.side_effect=subprocess.TimeoutExpired('fixture',90);self.assertEqual(self.run_flow().status,'REFUSED');self.assert_retained('REFUSED')

class SecurityAndManager(unittest.TestCase):
    def test_frozen_with_enabled_or_expired_not_guided_as_pure_frozen(self):
        from test_p08_2_ata_preflight import HP_IDENTIFY
        enabled=parse_identify(HP_IDENTIFY.replace('not\tenabled','enabled'))
        expired=parse_identify(HP_IDENTIFY.replace('not\texpired','expired'))
        self.assertEqual(classify(enabled,'SSD').code,'ATA_SECURITY_ENABLED');self.assertEqual(classify(expired,'SSD').code,'ATA_COUNT_EXPIRED')
    def test_terminal_link_only_for_valid_frozen_report(self):
        from test_p08_2_intervention import HOST, JOURNAL, ATTEMPT
        from operation_report import record_operation
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as work:
            instant=datetime.now(timezone.utc)
            result=record_operation(Path(work)/'certificat',TARGET,None,HOST,instant,instant,'BLOQUÉ',FROZEN.reason,
                physical_attempt=ATTEMPT,attempted_method='Méthode native')
            self.assertTrue(result.exported)
            self.assertEqual(flow.frozen_targets([(TARGET,result)]),((TARGET,JOURNAL,result.path.name),))
            self.assertEqual(flow.frozen_targets([(TARGET,replace(result,payload=b''))]),())
    def test_dev7_discovery_of_new_iso_independent_of_manager(self):
        from test_p08_updates import release,asset
        from update_service import select
        candidates=select([release('0.1.0-dev8',asset('0.1.0-dev8','manager'),asset('0.1.0-dev8','iso'))],
                           {'manager':'0.1.0-dev7','iso':'0.1.0-dev6'},'development')
        self.assertEqual({k:v.version for k,v in candidates.items()},{'manager':'0.1.0-dev8','iso':'0.1.0-dev8'})
        candidates=select([release('0.1.0-dev8',asset('0.1.0-dev8','iso'))],
                           {'manager':'0.1.0-dev7','iso':'0.1.0-dev6'},'development')
        self.assertEqual(set(candidates),{'iso'})

    def test_summary_recheck_is_not_certificate_or_erase(self):
        with tempfile.TemporaryDirectory() as work:
            p=Path(work)/'fixture.jsonl';first={'event':'intervention.start','utc':'2026-01-01','severity':'INFO','data':{'environment':{'journal_kind':'ata_recheck'},'disk':{'model':'SSD TEST','serial':'FIXTURE'}}}
            p.write_text(json.dumps(first)+'\n');self.assertIn('incomplet',summary(p)[3])
            for status,expected in [('ATA_RECHECK_READY','aucun effacement'),('ATA_RECHECK_BLOCKED','bloqué'),('ATA_RECHECK_CANCELLED','annulé'),('ATA_RECHECK_REFUSED','non confirmé')]:
                end={'event':'intervention.end','severity':'INFO','data':{'status':status,'retained':True,'success':False}}
                p.write_text(json.dumps(first)+'\n'+json.dumps(end)+'\n');self.assertIn(expected,summary(p)[3])
    def test_ui_does_not_enter_erase_while_probe_active(self):
        from ui import App
        app=SimpleNamespace(ata_recheck_active=True, tree=Mock())
        App.confirm(app);app.tree.selection.assert_not_called()

    def test_no_hardware_actuation_or_auto_retry_in_guidance_module(self):
        source=(ROOT/'app/ata_recheck.py').read_text();self.assertNotIn('systemctl',source);self.assertNotIn('security-unlock',source);self.assertNotIn('execute(',source)

@unittest.skipUnless(os.environ.get('DISPLAY'),'Requires graphical X11 qualification')
class RealDialog(unittest.TestCase):
    def test_real_dialog_limits_and_does_not_execute(self):
        import tkinter as tk
        from ata_recheck_view import ATARecheckView
        root=tk.Tk();self.addCleanup(root.destroy)
        app=SimpleNamespace(root=root,running=False,shutdown_pending=False,ata_recheck_active=False,output=Path('/fixture'),home=Mock())
        check=Mock(return_value=flow.Reading('BLOCKED','Toujours gelé','fixture.jsonl'))
        view=ATARecheckView(app,TARGET,check=check)
        for n in range(flow.MAX_ATTEMPTS):
            view.start_button.invoke();deadline=time.monotonic()+3
            while view.active and time.monotonic()<deadline:root.update();time.sleep(.02)
            self.assertFalse(view.active);self.assertFalse(app.running);self.assertIn('Toujours gelé',view.status.get())
        self.assertEqual(check.call_count,flow.MAX_ATTEMPTS);self.assertEqual(str(view.start_button['state']),'disabled')
        view.home_button.invoke();app.home.assert_called_once()

    def test_real_dialog_cancel_waits_for_probe(self):
        import tkinter as tk
        from ata_recheck_view import ATARecheckView
        root=tk.Tk();self.addCleanup(root.destroy)
        app=SimpleNamespace(root=root,running=False,shutdown_pending=False,ata_recheck_active=False,output=Path('/fixture'),home=Mock())
        entered=threading.Event()
        def check(disk,output,cancelled,**kwargs):
            entered.set()
            deadline=time.monotonic()+3
            while not cancelled() and time.monotonic()<deadline:time.sleep(.01)
            return flow.Reading('CANCELLED','Annulé','fixture.jsonl')
        view=ATARecheckView(app,TARGET,check=check);view.start();self.assertTrue(entered.wait(1));view.close()
        self.assertTrue(app.running)
        deadline=time.monotonic()+3
        while view.active and time.monotonic()<deadline:root.update();time.sleep(.02)
        self.assertFalse(app.running);self.assertIn('annulée',view.status.get());view.close()
