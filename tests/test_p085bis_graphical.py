"""Graphical ISO update orchestration: isolated regular-file/pipe fixtures only."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
import native_graphical_update as graph
from native_update_journal import Journal, JournalUnavailable, Cancelled
from native_update_progress import recover_result

FLAGS=graph.FLAGS


def request(root, journal):
    return {'schema':1,'transaction_id':uuid.UUID(journal.update_id).hex,'root':str(root),
            'ticket_name':'Vanwa-v0.1.0-dev11-amd64.ticket.json','serial':'FIXTURE',
            'capacity':8*1024**2,'major_minor':'8:16','model':'Fixture USB','diskseq':42,
            'old_version':'0.1.0-dev8','old_size':1024,'old_sha256':'a'*64,
            'data_start_sector':4096,'new_version':'0.1.0-dev11','new_size':2048,'new_sha256':'b'*64}


class RecordingInput(io.BytesIO):
    def close(self):
        if not self.closed:self.frames=[json.loads(line) for line in self.getvalue().splitlines()]
        super().close()


class Output(io.BytesIO):
    def __init__(self,events,pause=None):
        super().__init__(b''.join(json.dumps(e).encode()+b'\n' for e in events))
        self.pause=pause
    def readline(self,*args):
        line=super().readline(*args)
        if line and self.pause:
            event=json.loads(line)
            self.pause(event)
        return line


def fake_process(events,rc=0,pause=None):
    p=Mock();p.stdin=RecordingInput();p.stdout=Output(events,pause)
    p.wait.return_value=rc;p.poll.return_value=None
    return p


def frames(req, outcome='success'):
    flags=dict.fromkeys(FLAGS,False)
    rows=[{'schema':1,'event':'authenticated'}]
    def emit(event,phase,**extra):rows.append({'schema':1,'event':event,'phase':phase,**flags,**extra})
    emit('busy_scan',0,scan_id=1,stage='before_backup',state='clear',blockers=[],incomplete=False,waiting=False)
    for phase in range(4,15):
        emit('phase_start',phase,status='running')
        if phase==9:
            emit('busy_scan',9,scan_id=2,stage='before_unmount',state='clear',blockers=[],incomplete=False,waiting=False)
            emit('unmount_attempt',9,partition='/dev/sdb3')
            emit('unmount_result',9,partition='/dev/sdb3',returncode=0)
        metric={4:'Copie ISO',5:'Lecture ancien amorçage',6:'SHA-256 ancien amorçage',9:'Contrôle ancien amorçage exclusif',10:'Écriture ISO',11:'Relecture ISO'}.get(phase)
        if phase in (7,8,13):
            archive_metric='Sauvegarde données (archive)' if phase==7 else 'Lecture archive pour comparaison'
            emit('archive_progress',phase,metric=archive_metric,bytes_done=0,bytes_total=None if phase==7 else 512,finished=False)
            emit('archive_progress',phase,metric=archive_metric,bytes_done=512,bytes_total=512,finished=True)
        if phase==10:
            flags['write_started']=True;emit('context',phase)
        if metric:
            total=req['new_size'] if phase in (4,10,11) else req['old_size']
            emit('progress',phase,metric=metric,bytes_done=total,bytes_total=total)
        if outcome=='failure' and phase==5:
            emit('result',phase,status='failed',code=1,cause='operation_failed',backup_path=graph.backup_path(req))
            return rows,1
        if outcome=='write_failure' and phase==10:
            emit('result',phase,status='failed',code=1,cause='operation_failed',backup_path=graph.backup_path(req))
            return rows,1
        if phase in (8,11,13):
            flags[{8:'backup_verified',11:'readback_verified',13:'data_verified'}[phase]]=True
            emit('context',phase)
        emit('phase_end',phase,status='success')
        if phase==9:
            emit('ready',phase)
            if outcome=='cancel':
                emit('result',phase,status='cancelled',code=2,cause='cancelled',backup_path=graph.backup_path(req))
                return rows,2
    emit('result',14,status='success',code=0,cause='verified',backup_path=graph.backup_path(req))
    return rows,0


class ControllerFixture:
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.host=Path(temp.name);self.usb=self.host/'USB';self.usb.mkdir()
        self.base=self.host/'state'
        self.config={'root':str(self.usb),'ticket':'Vanwa-v0.1.0-dev11-amd64.ticket.json'}
        self.proc=None
        self.process_calls=0
        self.thread=None
        self.space=patch.object(graph.shutil,'disk_usage',return_value=SimpleNamespace(used=4096,free=2**40))
        self.space.start();self.addCleanup(self.space.stop)

    def prepare(self,root,ticket,journal):
        with journal.step(1):pass
        with journal.step(2):pass
        return request(root,journal),Mock()

    def make_controller(self, outcome='success', auth=None, pause=None, mutate=None):
        def process(*args,**kwargs):
            self.process_calls+=1
            self.assertEqual(args[0],[str(graph.PKEXEC),'--disable-internal-agent',str(graph.HELPER)])
            self.assertEqual(kwargs['stdin'],subprocess.PIPE)
            if outcome in ('auth_cancel','auth_fail','auth_timeout'):
                self.proc=fake_process([],126 if outcome=='auth_cancel' else 127)
            else:
                events,rc=frames(self.controller.request,outcome)
                if mutate:mutate(events)
                self.proc=fake_process(events,rc,pause)
            return self.proc
        self.controller=graph.GraphicalController(self.config,prepare=self.prepare,process=process,
                journal_factory=lambda **kw:Journal(self.base,**kw),
                availability=lambda:None, auth_reader=auth or (lambda p,c:graph._read_message(p.stdout)),
                privileged_proof=lambda req:frames(req,'success')[0][-1])
        return self.controller

    def start(self):
        self.thread=threading.Thread(target=self.controller.run,daemon=True)
        self.thread.start()
        self.wait(lambda:self.controller.snapshot()['state']=='confirmation')

    def wait(self,predicate,timeout=5):
        deadline=time.monotonic()+timeout
        while not predicate() and time.monotonic()<deadline:time.sleep(.01)
        self.assertTrue(predicate(),'Fixture timed out')

    def finish(self):
        self.thread.join(8)
        self.assertFalse(self.thread.is_alive())
        j=self.controller.journal
        return recover_result(j.path).model

@unittest.skipUnless(os.name=='posix','Native ISO graphic Linux only')
class ControllerTests(ControllerFixture,unittest.TestCase):
    def test_confirm_then_authenticated_request_then_one_write(self):
        self.make_controller();self.start()
        self.assertEqual(self.process_calls,0)
        self.assertFalse(self.controller.snapshot()['write_authorized'])
        self.assertIn('sans formatage',graph.confirmation_text(self.controller.request))
        self.assertTrue(self.controller.confirm())
        self.assertFalse(self.controller.confirm()) # no repeated consent
        model=self.finish()
        self.assertEqual(model.terminal,'SUCCÈS')
        self.assertEqual(model.completed,15)
        self.assertEqual(self.proc.stdin.frames,[self.controller.request,{'action':'write'}])
        self.assertEqual(self.process_calls,1)
        self.assertIn('helper_authenticated',model.event)
        self.assertTrue(model.event['write_started'])

    def test_cancel_before_confirmation_no_process(self):
        self.make_controller();self.start()
        self.assertTrue(self.controller.cancel())
        model=self.finish()
        self.assertEqual(model.terminal,'ANNULÉ')
        self.assertEqual(self.process_calls,0)

    def test_authentication_cancelled_denied_never_sends_request(self):
        for outcome,expected in (('auth_cancel','ANNULÉ'),('auth_fail','ÉCHEC')):
            with self.subTest(outcome=outcome):
                self.make_controller(outcome);self.start();self.controller.confirm()
                model=self.finish()
                self.assertEqual(model.terminal,expected)
                self.assertEqual(self.proc.stdin.frames,[])
                self.assertFalse(model.event['write_started'])

    def test_expired_authentication_no_request_sent(self):
        def auth(p,c):raise graph.HelperFailure('fixture timeout',124)
        self.make_controller('auth_timeout',auth=auth);self.start();self.controller.confirm()
        model=self.finish()
        self.assertEqual(model.terminal,'ÉCHEC')
        self.assertEqual(model.event['exit_code'],124)
        self.assertEqual(self.proc.stdin.frames,[])

    def test_cancel_during_auth_no_request_sent(self):
        entered=threading.Event()
        def auth(p,c):
            entered.set()
            until=time.monotonic()+4
            while not c() and time.monotonic()<until:time.sleep(.01)
            raise Cancelled('Mise a jour annulee')
        self.make_controller('auth_cancel',auth=auth)
        self.start();self.controller.confirm();self.assertTrue(entered.wait(2))
        self.assertTrue(self.controller.cancel())
        model=self.finish()
        self.assertEqual(model.terminal,'ANNULÉ')
        self.assertEqual(self.proc.stdin.frames,[])

    def test_cancel_during_backup_sends_only_cancel_at_ready(self):
        ready=threading.Event();proceed=threading.Event()
        def pause(event):
            if event.get('event')=='ready':ready.set();proceed.wait(4)
        self.make_controller('cancel',pause=pause)
        self.start();self.controller.confirm();self.assertTrue(ready.wait(2))
        self.assertTrue(self.controller.cancel());proceed.set()
        model=self.finish()
        self.assertEqual(model.terminal,'ANNULÉ')
        self.assertEqual(self.proc.stdin.frames[-1],{'action':'cancel'})
        self.assertFalse(model.event['write_started'])

    def test_cancel_disabled_after_write_authorization_failure_not_success(self):
        writing=threading.Event();finish=threading.Event()
        def pause(event):
            if event.get('event')=='phase_start' and event['phase']==10:
                writing.set();finish.wait(4)
        self.make_controller('write_failure',pause=pause)
        self.start();self.controller.confirm();self.assertTrue(writing.wait(2))
        self.assertFalse(self.controller.cancel())
        finish.set();model=self.finish()
        self.assertEqual(model.terminal,'ÉCHEC')
        self.assertEqual(self.proc.stdin.frames[-1],{'action':'write'})
        self.assertTrue(model.event['write_started'])

    def test_backup_failure_no_write_authorization(self):
        self.make_controller('failure');self.start();self.controller.confirm()
        model=self.finish()
        self.assertEqual(model.terminal,'ÉCHEC')
        self.assertEqual(self.proc.stdin.frames,[self.controller.request])
        self.assertFalse(model.event['write_started'])

    def test_forged_ready_and_wrong_counter_never_send_write(self):
        for mutate in (lambda events:events.insert(1,{'schema':1,'event':'ready','phase':9,**dict.fromkeys(FLAGS,False)}),
                       lambda events:events[2].update(bytes_done=2**40)):
            with self.subTest(mutate=mutate):
                self.make_controller(mutate=mutate);self.start();self.controller.confirm()
                model=self.finish()
                self.assertNotEqual(model.terminal,'SUCCÈS')
                self.assertEqual(self.proc.stdin.frames,[self.controller.request])

    def test_duplicate_terminal_and_missing_flags_never_success(self):
        for mutate in (lambda events:events.append(events[-1]),
                       lambda events:events[-1].update(data_verified=False)):
            with self.subTest(mutate=mutate):
                self.make_controller(mutate=mutate);self.start();self.controller.confirm()
                model=self.finish()
                self.assertNotEqual(model.terminal,'SUCCÈS')

    def test_identity_change_and_insufficient_space_before_auth(self):
        controller=self.make_controller()
        def changed(root,ticket,journal):
            q,_=self.prepare(root,ticket,journal)
            return q,Mock(side_effect=RuntimeError('fixture support replaced'))
        controller.prepare=changed
        self.start();controller.confirm()
        self.assertEqual(self.finish().terminal,'ÉCHEC')
        self.assertEqual(self.process_calls,0)
        controller=self.make_controller()
        with patch.object(graph.shutil,'disk_usage',return_value=SimpleNamespace(used=4096,free=0)):
            controller.run()
        self.assertTrue(controller.done)
        self.assertEqual(controller.result,'failed')
        self.assertEqual(self.process_calls,0)

    def test_same_user_graphical_and_terminal_lock(self):
        first=Journal(self.base,root=self.usb,terminal=False)
        try:
            with self.assertRaises(JournalUnavailable):Journal(self.base,root=self.usb,terminal=False)
        finally:first.finish('failed',1)
        second=Journal(self.base,root=self.usb,terminal=False)
        second.finish('failed',1)


    def test_independent_root_proof_exact_request_events_and_result(self):
        journal=SimpleNamespace(update_id=str(uuid.uuid4()))
        req=request(self.usb,journal)
        rows,_=frames(req)
        records=rows[1:]
        def read(path,limit):
            return {'request.json':json.dumps(req).encode(),
                    'events.jsonl':b''.join(json.dumps(e).encode()+b'\n' for e in records),
                    'result.json':json.dumps(records[-1]).encode()}[path.name]
        self.assertEqual(graph.verify_privileged_result(req,reader=read),records[-1])
        for corrupt in (
                lambda items:items[-1].update(data_verified=False),
                lambda items:items.pop(2),
                lambda items:items.insert(1,dict(items[0])),
                lambda items:items[-1].update(backup_path='/other'),
                lambda items:items[1].update(bytes_done=0)):
            original=[dict(x) for x in records]
            corrupt(records)
            with self.assertRaises((graph.ProtocolError,ValueError)):
                graph.verify_privileged_result(req,reader=read)
            records[:]=original
        with self.assertRaises(graph.ProtocolError):
            graph.verify_privileged_result({**req,'serial':'OTHER'},reader=read)

    def test_recovery_requires_same_confirmed_transaction_and_context(self):
        with tempfile.TemporaryDirectory() as temp:
            journal=SimpleNamespace(update_id=str(uuid.uuid4()))
            req=request(self.usb,journal)
            path=Path(temp)/journal.update_id/'events.jsonl'
            model=SimpleNamespace(event={
                'interaction':'graphical','confirmation':True,'confirmed_request':req,
                'backup_path':graph.backup_path(req),'serial':req['serial'],
                'source_version':req['old_version'],'target_version':req['new_version'],
                'model':req['model'],'capacity':req['capacity']})
            with patch.object(graph,'verify_privileged_result',return_value={'status':'success'}) as verify:
                self.assertTrue(graph.recovered_privileged_success(path,model))
                self.assertFalse(graph.recovered_privileged_success(Path(temp)/str(uuid.uuid4())/'events.jsonl',model))
                model.event['target_version']='0.1.0-dev99'
                self.assertFalse(graph.recovered_privileged_success(path,model))
                verify.assert_called_once_with(req)



    def test_graphical_blocker_retry_then_continue_only_clear(self):
        def mutate(events):
            initial=events[1]
            row={'pid':17,'uid':1000,'user':'fixture','program':'bash','partition':'/dev/sdb3','access':['cwd']}
            busy={**initial,'state':'busy','blockers':[row],'waiting':True}
            decision={k:v for k,v in initial.items() if k not in ('state','blockers','incomplete','waiting')}
            decision['event']='busy_decision'
            events[1:2]=[busy,{**decision,'action':'retry'},
                         {**initial,'scan_id':2,'waiting':True},
                         {**decision,'scan_id':2,'action':'continue'},
                         {**initial,'scan_id':3}]
            for e in events:
                if e.get('event')=='busy_scan' and e.get('phase')==9:e['scan_id']=4
        c=self.make_controller(mutate=mutate);self.start();c.confirm()
        self.wait(lambda:c.snapshot()['state']=='blocked')
        self.assertFalse(c.busy_reply('continue'))
        self.assertTrue(c.busy_reply('retry'))
        self.wait(lambda:c.snapshot()['state']=='blocked' and c.snapshot()['busy_scan']['scan_id']==2)
        self.assertTrue(c.busy_reply('continue'))
        model=self.finish()
        self.assertEqual(model.terminal,'SUCCÈS')
        self.assertEqual(self.proc.stdin.frames,[c.request,{'action':'retry','scan_id':1},{'action':'continue','scan_id':2},{'action':'write'}])
        self.assertIn('busy_record',c.journal.path.read_text())
    def test_graphical_blocker_cancel_never_writes(self):
        def mutate(events):
            initial=events[1]
            blocker={**initial,'state':'unknown','waiting':True,'incomplete':True}
            decision={k:v for k,v in initial.items() if k not in ('state','blockers','incomplete','waiting')}
            decision.update(event='busy_decision',action='cancel')
            final={**events[-1],'phase':0,'status':'cancelled','cause':'cancelled','code':2,**dict.fromkeys(FLAGS,False)}
            events[:]=[events[0],blocker,decision,final]
        c=self.make_controller(mutate=mutate);self.start();c.confirm()
        self.wait(lambda:c.snapshot()['state']=='blocked')
        self.proc.wait.return_value=2
        self.assertTrue(c.cancel())
        model=self.finish();self.assertEqual(model.terminal,'ANNULÉ')
        self.assertEqual(self.proc.stdin.frames,[c.request,{'action':'cancel','scan_id':1}])
        self.assertFalse(c.write_authorized)

@unittest.skipUnless(os.name=='posix','Linux host handoff')
class HandoffTests(unittest.TestCase):
    def test_private_snapshot_and_tamper(self):
        with tempfile.TemporaryDirectory() as temp:
            host=Path(temp);root=host/'USB';root.mkdir();source=root/'Manager';source.mkdir()
            content={name:b'# fixture\n' for name in graph.MODULES}
            folder,cfg=graph.stage_graphical(root,source,'Vanwa-v0.1.0-dev11-amd64.ticket.json',
                host=host,check=lambda p:'same',load=lambda *a:content)
            self.assertEqual(folder.stat().st_mode&0o777,0o700)
            self.assertFalse(folder.is_relative_to(root))
            for name in graph.MODULES:self.assertEqual((folder/name).read_bytes(),content[name])
            with patch.object(graph.Path,'cwd',return_value=folder):
                self.assertEqual(graph.validate_stage(folder),cfg)
                (folder/graph.MODULES[0]).write_bytes(b'tampered')
                with self.assertRaises(ValueError):graph.validate_stage(folder)

    def test_host_transfer_success_exact_go_no_execution(self):
        session=uuid.uuid4().hex
        code=('import json,sys; print(json.dumps({"type":"ready","session":sys.argv[1]}),flush=True); '
              'msg=json.loads(sys.stdin.readline());sys.exit(0 if msg=={"type":"go","session":sys.argv[1]} else 1)')
        p=subprocess.Popen([sys.executable,'-c',code,session],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
        try:
            graph._read_ready(p,session,timeout=4)
            handoff=graph.Handoff(p,session);handoff.release()
            self.assertTrue(handoff.released)
            self.assertEqual(p.wait(timeout=4),0)
        finally:
            if p.poll() is None:p.kill();p.wait()

    def test_wrong_ack_never_go(self):
        p=subprocess.Popen([sys.executable,'-c','print("{}")'],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
        try:
            with self.assertRaises(graph.GraphicalUnavailable):graph._read_ready(p,uuid.uuid4().hex,timeout=4)
            handoff=graph.Handoff(p,'x');handoff.abort()
            self.assertFalse(handoff.released)
        finally:p.wait(timeout=4)

    def test_missing_installed_helper_refuses_without_elevation(self):
        with patch.dict(os.environ,{'DISPLAY':':fixture'}), \
                patch.object(graph,'_trusted_executable',return_value=False), \
                patch.object(graph.subprocess,'Popen') as process:
            with self.assertRaisesRegex(graph.GraphicalUnavailable,'vanwa-native-update-helper'):
                graph.require_graphical()
            process.assert_not_called()

    def test_root_evidence_reader_refuses_user_owned_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'result.json';path.write_text('{}')
            with self.assertRaises((graph.ProtocolError,OSError)):
                graph._root_proof_file(path,100)

    def test_real_auth_pipe_wait_bounded_and_cancelled(self):
        p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(10)'],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
        try:
            start=time.monotonic()
            with self.assertRaises(graph.HelperFailure) as cm:graph.read_authentication(p,lambda:False,timeout=.15)
            self.assertEqual(cm.exception.code,124)
            self.assertLess(time.monotonic()-start,2)
            with self.assertRaises(Cancelled):graph.read_authentication(p,lambda:True,timeout=2)
        finally:
            p.stdin.close();p.stdout.close();p.terminate();p.wait() # own inert fixture only


class ReopeningTests(unittest.TestCase):
    def test_prewrite_cancel_can_reopen_only_exact_old_mounted_key(self):
        import native_iso_apply as native
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            q=request(root,SimpleNamespace(update_id=str(uuid.uuid4())))
            meta={'iso_version':q['old_version'],'iso_bytes':q['old_size'],
                  'iso_sha256':q['old_sha256'],'usb_serial':q['serial'],
                  'capacity_bytes':q['capacity']}
            (root/'.vanwa-recette').touch()
            (root/'Vanwa-Manager.py').touch()
            mock_check=Mock()
            with patch.object(native,'read_json',return_value=meta), \
                 patch.object(native,'identify',return_value=(Path('/dev/fake'),None,mock_check)), \
                 patch.object(native,'lscol',side_effect=lambda d,k:q['major_minor'] if k=='MAJ:MIN' else q['model']), \
                 patch.object(Path,'read_text',return_value=str(q['diskseq'])):
                self.assertTrue(graph.can_reopen(q,previous=True))
                self.assertFalse(graph.can_reopen(q))
                meta['usb_serial']='REPLACED'
                self.assertFalse(graph.can_reopen(q,previous=True))
            mock_check.assert_called_once()


@unittest.skipUnless(os.name=='posix' and os.environ.get('DISPLAY'),'Requires graphical X11 qualification')
class RealGraphicalISO(ControllerFixture,unittest.TestCase):
    def test_real_graphical_iso_confirmation_auth_progress(self):
        import tkinter as tk
        entered=threading.Event();approve=threading.Event()
        def auth(p,c):
            entered.set()
            approve.wait(4)
            return graph._read_message(p.stdout)
        controller=self.make_controller(auth=auth)
        win=tk.Tk()
        try:
            view=graph.GraphicalWindow(win,controller,reopen_check=lambda q:True)
            self.start()
            def wait_ui(predicate):
                deadline=time.monotonic()+5
                while not predicate() and time.monotonic()<deadline:win.update();time.sleep(.02)
                self.assertTrue(predicate())
            wait_ui(lambda:str(view.confirm_button['state'])=='normal')
            self.assertIn('Fixture USB',view.summary.get())
            self.assertIn('Sauvegarde externe',view.summary.get())
            self.assertEqual(self.process_calls,0)
            view.confirm_button.invoke()
            self.assertTrue(entered.wait(2))
            wait_ui(lambda:'AUTHENTIFICATION' in view.heading.get())
            self.assertEqual(float(view.phase_bar['value']),0)
            self.assertEqual(str(view.confirm_button['state']),'disabled')
            approve.set()
            wait_ui(lambda:view.final)
            self.assertIn('RÉUSSI',view.heading.get())
            self.assertEqual(float(view.global_bar['value']),15)
            self.assertEqual(str(view.close_button['state']),'normal')
            self.assertEqual(str(view.reopen_button['state']),'normal')
            self.assertTrue(win.winfo_exists())
        finally:
            approve.set()
            controller.cancel()
            if self.thread:self.thread.join(5)
            win.destroy()


    def test_graphical_blocker_visible_buttons_on_x11(self):
        import tkinter as tk
        def mutate(events):
            initial=events[1]
            row={'pid':17,'uid':1000,'user':'fixture','program':'bash','partition':'/dev/sdb3','access':['cwd']}
            busy={**initial,'state':'busy','blockers':[row],'waiting':True}
            decision={k:v for k,v in initial.items() if k not in ('state','blockers','incomplete','waiting')}
            decision.update(event='busy_decision',action='cancel')
            final={**events[-1],'phase':0,'status':'cancelled','cause':'cancelled','code':2,**dict.fromkeys(FLAGS,False)}
            events[:]=[events[0],busy,decision,final]
        c=self.make_controller(mutate=mutate)
        win=tk.Tk()
        try:
            view=graph.GraphicalWindow(win,c);self.start()
            c.confirm()
            deadline=time.monotonic()+5
            while 'EN PAUSE' not in view.heading.get() and time.monotonic()<deadline:win.update();time.sleep(.02)
            self.assertIn('EN PAUSE',view.heading.get())
            self.assertIn('bash (PID 17',view.busy_text.get('1.0','end'))
            self.assertIn('/dev/sdb3',view.busy_text.get('1.0','end'))
            self.assertEqual(str(view.retry_busy_button['state']),'normal')
            self.assertEqual(str(view.continue_busy_button['state']),'disabled')
            self.proc.wait.return_value=2;view.cancel_button.invoke()
            deadline=time.monotonic()+5
            while not view.final and time.monotonic()<deadline:win.update();time.sleep(.02)
            self.assertTrue(view.final);self.assertIn('ANNULÉ',view.heading.get())
        finally:
            c.cancel();self.thread.join(3);view.stop.set();win.destroy()


@unittest.skipUnless(os.name=='posix' and os.environ.get('DISPLAY'),'Requires graphical X11 qualification')
class RealManagerEntry(unittest.TestCase):
    def test_real_graphical_manager_handoff_success_and_failure(self):
        import tkinter as tk
        import update_view
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            iso=root/'Vanwa-v0.1.0-dev11-amd64.iso'
            win=tk.Tk()
            try:
                panel=update_view.UpdatePanel(win,root)
                candidate=SimpleNamespace(version='0.1.0-dev11',size=2048)
                panel.available={'iso':candidate}
                panel.show()
                def wait_ui(predicate):
                    deadline=time.monotonic()+5
                    while not predicate() and time.monotonic()<deadline:win.update();time.sleep(.02)
                    self.assertTrue(predicate())
                with patch.object(update_view,'execute_preparation',return_value=('iso',iso)), \
                        patch.object(graph,'start_handoff',side_effect=graph.GraphicalUnavailable('Paquet hôte absent')) as launch, \
                        patch.object(update_view.messagebox,'showerror') as error, \
                        patch.object(update_view.messagebox,'askyesno') as extra_consent:
                    frame=panel.dialog.winfo_children()[0]
                    button=next(w for w in frame.winfo_children() if isinstance(w,update_view.ttk.Button)
                                and w.cget('text')=='Mettre à jour Vanwa Eraser')
                    button.invoke()
                    wait_ui(lambda:error.called and not panel.busy)
                    launch.assert_called_once();extra_consent.assert_not_called()
                    self.assertIn('Manager ouvert',panel.state.get())
                    self.assertTrue(win.winfo_exists())
                    frame=panel.dialog.winfo_children()[0]
                    buttons={w.cget('text'):w for w in frame.winfo_children() if isinstance(w,update_view.ttk.Button)}
                    self.assertIn('Parcours terminal de secours',buttons)
                order=[]
                handoff=Mock()
                handoff.release.side_effect=lambda:order.append('go')
                with patch.object(graph,'start_handoff',return_value=handoff), \
                        patch.object(win,'destroy',side_effect=lambda:order.append('manager-close')):
                    buttons['Mettre à jour Vanwa Eraser (graphique)'].invoke()
                    wait_ui(lambda:len(order)==2)
                    self.assertEqual(order,['go','manager-close'])
                    handoff.abort.assert_not_called()
            finally:win.destroy()
