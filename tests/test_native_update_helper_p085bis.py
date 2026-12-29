"""No block devices, no root execution, no real authentication or mounts."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import native_update_helper as h


def request():
    return dict(schema=1,transaction_id='1'*32,root='/run/media/user/VANWA_DATA',
                ticket_name='Vanwa-v0.1.0-dev11-amd64.ticket.json',serial='FIXTURE_001',
                capacity=8*1024**2,major_minor='8:0',diskseq=42,model='Synthetic USB',
                old_version='0.1.0-dev10',old_size=4096,old_sha256='a'*64,
                data_start_sector=8192,new_version='0.1.0-dev11',new_size=8192,new_sha256='b'*64)

def encode(q):return (json.dumps(q)+'\n').encode()

class ProtocolTests(unittest.TestCase):
    def test_exact_request(self):
        q=request();self.assertEqual(h.decode_request(encode(q)),q)
    def test_reject_ambiguous_request(self):
        for change in ({'schema':True},{'root':'/etc'},{'root':'/run/media/user/../x'},
                       {'root':'/media//user/x'},{'serial':'x;sh'},{'model':'bad\n'},
                       {'new_size':True},{'new_size':123},{'new_size':8*1024**2},
                       {'new_version':'0.1.0-dev9'},{'new_sha256':'G'*64},
                       {'ticket_name':'../../test'},{'transaction_id':'x'*32},
                       {'major_minor':'/dev/sda'},{'diskseq':False},{'diskseq':0},{'command':'dd'}):
            with self.subTest(change=change),self.assertRaises(h.Refused):h.decode_request(encode(request()|change))
        duplicate=encode(request()).replace(b'"schema": 1',b'"schema": 1,"schema": 1')
        with self.assertRaises(h.Refused):h.decode_request(duplicate)
        with self.assertRaises(h.Refused):h.decode_request(b'X'*8193+b'\n')
    def test_confirmation_pipe_is_exact(self):
        for value,exc in ((b'{"action":"write"}\n',None),(b'{"action":"cancel"}\n',h.Cancelled),
                          (b'',h.Cancelled),(b'{"action":"write","command":"dd"}\n',h.Refused),
                          (b'{"action":"write","action":"write"}\n',h.Refused)):
            r,w=os.pipe()
            try:
                os.write(w,value);os.close(w);w=None
                if exc:
                    with self.assertRaises(exc):h.authorize_write(r)
                else:h.authorize_write(r)
            finally:os.close(r);w is not None and os.close(w)
    def test_sources_no_symlinks_or_fifo(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'ok').write_bytes(b'ok');(root/'sym').symlink_to(root/'ok');os.mkfifo(root/'fifo')
            fd=h.open_tree(root)
            try:
                f=h.open_source(fd,('ok',));os.close(f)
                for name in ('sym','fifo','..'):
                    with self.subTest(name=name),self.assertRaises((h.Refused,OSError)):h.open_source(fd,(name,))
            finally:os.close(fd)
    def test_root_owned_journal_loss_blocks_intent(self):
        with tempfile.TemporaryDirectory() as d,patch.object(h,'command'):
            out=Mock();out.write.side_effect=BrokenPipeError()
            e=h.Evidence(Path(d),out,1000)
            try:
                with self.assertRaises(h.Cancelled):e.emit('ready')
                with self.assertRaises(h.Refused):e.context(write_started=True)
                self.assertFalse(e.flags['write_started'])
                self.assertTrue((Path(d)/'events.jsonl').exists())
            finally:e.close()
    def test_root_journal_continues_after_write_pipe_loss(self):
        with tempfile.TemporaryDirectory() as d,patch.object(h,'command'):
            out=Mock();e=h.Evidence(Path(d),out,1000)
            try:
                e.context(write_started=True);out.write.side_effect=BrokenPipeError();e.context(readback_verified=True)
                self.assertTrue(e.loss);self.assertTrue(e.flags['readback_verified'])
                self.assertIn('readback_verified', (Path(d)/'events.jsonl').read_text())
            finally:e.close()
    def test_bounded_io_and_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'disk.img';p.write_bytes(b'A'*16384);fd=os.open(p,os.O_RDWR);e=Mock()
            try:
                h.full_write(fd,b'B'*4096,0)
                self.assertEqual(p.read_bytes(),b'B'*4096+b'A'*12288)
                saved=Path(d)/'boot';h.save_prefix(fd,saved,4096,e);h.compare_prefix(fd,saved,4096,e,'fixture')
                saved.write_bytes(b'C'*4096)
                with self.assertRaises(h.Refused):h.compare_prefix(fd,saved,4096,e,'fixture')
            finally:os.close(fd)
    def test_exact_inventory_detects_extra_and_missing_paths(self):
        import tarfile
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'data';root.mkdir();(root/'nested').mkdir();(root/'nested'/'a b').write_text('fixture')
            archive=Path(d)/'archive.tar'
            with tarfile.open(archive,'w',format=tarfile.GNU_FORMAT) as t:t.add(root,arcname='.')
            fd=os.open(root,os.O_DIRECTORY|os.O_RDONLY);a=os.open(archive,os.O_RDONLY)
            try:
                before=h.tree_inventory(fd);self.assertEqual(before,h.archive_inventory(a))
                (root/'added').write_text('extra');self.assertNotEqual(before,h.tree_inventory(fd))
                (root/'added').unlink();(root/'nested'/'a b').unlink();self.assertNotEqual(before,h.tree_inventory(fd))
                (root/'link').symlink_to('/etc/passwd')
                with self.assertRaises(h.Refused):h.tree_inventory(fd)
            finally:os.close(fd);os.close(a)
    def test_bad_archive_paths_refused(self):
        import tarfile
        with tempfile.TemporaryDirectory() as d:
            archive=Path(d)/'archive.tar'
            with tarfile.open(archive,'w') as t:t.addfile(tarfile.TarInfo('../evil'))
            fd=os.open(archive,os.O_RDONLY)
            try:
                with self.assertRaises(h.Refused):h.archive_inventory(fd)
            finally:os.close(fd)
    def test_root_evidence_loss_distinct_from_pipe_loss(self):
        with tempfile.TemporaryDirectory() as d,patch.object(h,'command'):
            out=Mock();e=h.Evidence(Path(d),out,1000)
            try:
                e.context(write_started=True);out.write.side_effect=BrokenPipeError();e.context(readback_verified=True)
                self.assertTrue(e.pipe_loss);self.assertFalse(e.journal_loss)
                e.file.close();e.file=Mock();e.file.write.side_effect=OSError('fixture');e.emit('result',status='failed')
                self.assertTrue(e.journal_loss)
            finally:e.close()
    def test_full_gui_pipe_does_not_stall_started_write(self):
        with tempfile.TemporaryDirectory() as d,patch.object(h,'command'):
            r,w=os.pipe()
            with os.fdopen(w,'w',encoding='utf8') as out:
                e=h.Evidence(Path(d),out,1000)
                try:
                    e.context(write_started=True)
                    while True:
                        try:os.write(w,b'X'*4096)
                        except BlockingIOError:break
                    e.emit('progress',metric='fixture',bytes_done=1,bytes_total=2)
                    self.assertTrue(e.pipe_loss);self.assertFalse(e.journal_loss)
                    e.emit('result',status='success',code=0)
                finally:e.close();os.close(r)
    def test_atomic_result_proof_failure_never_mirrors_success(self):
        with tempfile.TemporaryDirectory() as d,patch.object(h,'command'):
            out=io.StringIO();e=h.Evidence(Path(d),out,1000);e.phase=14;e.flags.update(dict.fromkeys(h.FLAGS,True))
            try:
                with patch.object(h,'atomic_proof',side_effect=OSError('fixture')):
                    with self.assertRaises(OSError):e.finalize('success',0,'verified')
                self.assertEqual(out.getvalue(),'');self.assertFalse((Path(d)/'result.json').exists())
            finally:e.close()
    def test_command_fixed_programs_only(self):
        with patch.object(h.subprocess,'run') as run:
            with self.assertRaises(h.Refused):h.command(['/bin/sh','-c','true'])
            run.assert_not_called()
            h.command(['/usr/bin/lsblk','--json'])
            self.assertEqual(run.call_args.kwargs['env'],h.ENV)
            self.assertEqual(run.call_args.kwargs['cwd'],'/')

class EntryAndTopologyTests(unittest.TestCase):
    def test_entry_success_and_refusal(self):
        q=request()
        for complete in (True,False):
            with self.subTest(complete=complete),tempfile.TemporaryDirectory() as d:
                work=Path(d);out=io.StringIO()
                def transaction(q,user,work,locks,e,fd):
                    if not complete:raise h.Refused('device_changed')
                    e.flags.update(dict.fromkeys(h.FLAGS,True));e.phase=14
                with patch.dict(os.environ,{'PKEXEC_UID':'1000'},clear=True),patch.object(h.os,'geteuid',return_value=0),patch.object(h.os,'umask'),patch.object(h.os,'chdir'),patch.object(h.sys,'argv',['helper']),patch.object(h.sys,'stdout',out),patch.object(h.pwd,'getpwuid',return_value=Mock(pw_uid=1000)),patch.object(h,'read_line',return_value=encode(q)),patch.object(h,'new_transaction',return_value=(work,work)),patch.object(h,'command'),patch.object(h,'transaction',side_effect=transaction):
                    rc=h.main()
                self.assertEqual(json.loads(out.getvalue().splitlines()[0]),{'schema':1,'event':'authenticated'})
                r=json.loads(out.getvalue().splitlines()[-1]);self.assertEqual(r['code'],rc)
                self.assertEqual(r['status'],'success' if complete else 'failed')
                self.assertEqual(r['write_started'],complete)
                self.assertEqual(json.loads((work/'request.json').read_text()),q)
                self.assertEqual(json.loads((work/'result.json').read_text()),r)
                self.assertEqual(json.loads((work/'events.jsonl').read_text().splitlines()[-1]),r)
    def test_nonroot_never_calls_transaction(self):
        with patch.dict(os.environ,{},clear=True),patch.object(h.os,'geteuid',return_value=1000),patch.object(h.os,'umask'),patch.object(h.os,'chdir'),patch.object(h,'transaction') as tx:
            self.assertEqual(h.main(),1);tx.assert_not_called()
    def test_topology_diskseq_mounts_holders_and_geometry(self):
        import stat
        from types import SimpleNamespace
        q=request();sysdisk=Path('/sys/devices/fixture/block/sda')
        d=object.__new__(h.Device);d.q=q;d.root=Path(q['root']);d.dev=Path('/dev/sda');d.part=Path('/dev/sda3');d.sys=sysdisk;d.seq=q['diskseq']
        children=[{'name':f'/dev/sda{i}','type':'part','pkname':'/dev/sda','maj:min':f'8:{i}','label':'VANWA_DATA' if i==3 else ''} for i in (1,2,3)]
        disk={'name':'/dev/sda','type':'disk','maj:min':'8:0','serial':q['serial'],'model':q['model'],'tran':'usb','rm':True,'ro':False,'log-sec':512,'size':q['capacity'],'children':children}
        rows=[('8:3','/',q['root'],['rw'],'vfat','/dev/sda3')]
        state={'seq':q['diskseq'],'holders':[],'start':q['data_start_sector'],'rows':rows}
        def lstat(path):return SimpleNamespace(st_mode=stat.S_IFBLK,st_rdev=os.makedev(8,int(path.name[-1]) if path.name[-1].isdigit() else 0))
        def read_text(path):
            return str({'diskseq':state['seq'],'start':state['start'],'size':q['capacity']//512-q['data_start_sector']}[path.name])
        with patch.object(Path,'resolve',return_value=sysdisk),patch.object(Path,'lstat',autospec=True,side_effect=lstat),patch.object(Path,'read_text',autospec=True,side_effect=read_text),patch.object(Path,'iterdir',autospec=True,side_effect=lambda path:iter(state['holders'])),patch.object(h,'command',side_effect=lambda *_:Mock(stdout=json.dumps({'blockdevices':[disk]}).encode())),patch.object(h,'mount_rows',side_effect=lambda:state['rows']):
            d.check(mounted=True)
            for field,value in (('seq',999),('holders',[Path('dm-0')]),('start',1),('rows',rows+[('9:0','/',q['root']+'/bind',['rw'],'ext4','/dev/md0')])):
                old=state[field];state[field]=value
                with self.subTest(field=field),self.assertRaises(h.Refused):d.check(mounted=True)
                state[field]=old
            state['rows']=[];d.check(mounted=False)


class TransactionTests(unittest.TestCase):
    def simulate(self,*,cancel=False,changed=False,flush_failure=False,tar_failure=False,remount_failure=False,scans=None,replies=None,late_unmount=False,source_changed=False,busy_cancel=False):
        q=request();user=Mock(pw_uid=1000);steps=[];calls=[]
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);root=p/'fake-data';root.mkdir();(root/'certificate.pdf').write_bytes(b'certificate');(root/'journal.jsonl').write_bytes(b'journal');locks=p/'locks';locks.mkdir();work=p/'backup';work.mkdir()
            disk=p/'disk-fixture';disk.write_bytes(b'A'*q['capacity'])
            device=Mock();device.root=root;device.parts={};device.open_root.side_effect=lambda:os.open(root,os.O_DIRECTORY|os.O_RDONLY)
            device.open_disk.side_effect=lambda writable=False:os.open(disk,os.O_RDWR if writable else os.O_RDONLY)
            if remount_failure:device.mount.side_effect=OSError('fixture')
            if late_unmount:device.unmount.side_effect=[h.subprocess.CalledProcessError(1,['fixture']),None]
            def check(**kwargs):
                if changed and kwargs.get('fd') is not None and kwargs.get('mounted') is False:raise h.Refused('device_changed')
            device.check.side_effect=check
            t={'name':'new.iso','size':q['new_size'],'sha256':q['new_sha256']};meta={}
            def copy_iso(_,ticket,new,e):new.write_bytes(b'B'*ticket['size'])
            def tar(_,backup,user,compare=False,evidence=None):
                if tar_failure:raise OSError('fixture')
                if not compare:
                    calls.append('backup')
                    backup.write_bytes(b'fixture tar')
                else:
                    calls.append('verify')
                    if source_changed and calls.count('verify')>1:raise h.Refused('archive_compare')
            def ioctl(fd,code,*args):
                if flush_failure and code==h.BLKFLSBUF:raise OSError('fixture')
                calls.append(code);return 0
            oldfstat=h.os.fstat
            # Test host file lock ownership independently of actual runner uid.
            from types import SimpleNamespace
            def test_fstat(fd):
                st=oldfstat(fd)
                if stat_is_regular(st.st_mode):return SimpleNamespace(st_mode=st.st_mode,st_uid=0)
                return st
            import stat
            stat_is_regular=stat.S_ISREG
            out=io.StringIO()
            with context_patches(h,device,t,meta,copy_iso,tar,ioctl, q, test_fstat, cancel),                  patch.object(h,'inspect_busy',side_effect=scans,return_value=('clear',[],False)),                  patch.object(h,'read_line',side_effect=replies):
                e=h.Evidence(work,out,user.pw_uid)
                try:
                    if any((cancel,changed,flush_failure,tar_failure,remount_failure,source_changed,busy_cancel)):
                        with self.assertRaises((h.Refused,OSError)):h.transaction(q,user,work,locks,e,0)
                    else:h.transaction(q,user,work,locks,e,0)
                    flags=dict(e.flags)
                finally:e.close()
            self.assertEqual((root/'certificate.pdf').read_bytes(),b'certificate')
            self.assertEqual((root/'journal.jsonl').read_bytes(),b'journal')
            calls=[x for x in calls if x in (h.BLKFLSBUF,h.BLKRRPART)] if not (scans or late_unmount) else calls
            actual=disk.read_bytes();written=actual[:q['new_size']]==b'B'*q['new_size'];bounded=actual[q['new_size']:]==b'A'*(q['capacity']-q['new_size'])
            self.assertTrue(bounded)
            rows=[json.loads(line) for line in out.getvalue().splitlines()]
            return flags,written,rows,calls,device
    def test_complete_order_and_bounds(self):
        flags,written,rows,calls,d=self.simulate();self.assertTrue(written);self.assertTrue(all(flags.values()))
        self.assertEqual([r['phase'] for r in rows if r['event']=='phase_end'],list(range(4,15)))
        ready=next(i for i,r in enumerate(rows) if r['event']=='ready')
        write=next(i for i,r in enumerate(rows) if r['write_started']);self.assertLess(ready,write)
        self.assertEqual(calls,[h.BLKFLSBUF,h.BLKRRPART]);d.mount.assert_called_once()
    def test_cancel_before_write(self):
        flags,written,rows,calls,d=self.simulate(cancel=True);self.assertFalse(written);self.assertFalse(flags['write_started']);d.mount.assert_called_once()
    def test_change_before_write(self):
        flags,written,rows,calls,d=self.simulate(changed=True);self.assertFalse(written);self.assertFalse(flags['write_started'])
    def test_failed_backup_refuses_write(self):
        flags,written,rows,calls,d=self.simulate(tar_failure=True);self.assertFalse(written);self.assertFalse(flags['backup_verified'])
    def test_flush_fail_preserves_partial_state(self):
        flags,written,rows,calls,d=self.simulate(flush_failure=True);self.assertTrue(written);self.assertTrue(flags['write_started']);self.assertFalse(flags['readback_verified']);d.mount.assert_not_called()
    def test_remount_fail_not_success(self):
        flags,written,rows,calls,d=self.simulate(remount_failure=True);self.assertTrue(written);self.assertTrue(flags['readback_verified']);self.assertFalse(flags['data_verified'])

    def test_initial_busy_cancel_never_saves_or_writes(self):
        rows=[{'pid':17,'program':'bash','uid':1000,'user':'fixture','partition':'/dev/sda3','access':['cwd']}]
        flags,written,events,calls,d=self.simulate(scans=[('busy',rows,False)],replies=[b'{"action":"cancel","scan_id":1}\n'],busy_cancel=True)
        self.assertFalse(written);self.assertFalse(any(flags.values()));self.assertNotIn('backup',calls)
        d.unmount.assert_not_called()
        self.assertEqual([e['event'] for e in events],['busy_scan','busy_decision'])
    def test_late_blocker_resolved_rechecks_before_write(self):
        clear=('clear',[],False)
        busy=('busy',[{'pid':23,'program':'caja','uid':1000,'user':'fixture','partition':'/dev/sda3','access':['fd']}],False)
        scans=[clear,busy,clear,clear]
        replies=[b'{"action":"retry","scan_id":2}\n',b'{"action":"continue","scan_id":3}\n']
        flags,written,events,calls,d=self.simulate(scans=scans,replies=replies)
        self.assertTrue(written);self.assertTrue(all(flags.values()));self.assertEqual(calls.count('backup'),1)
        self.assertEqual(calls.count('verify'),3)
        decisions=[e['action'] for e in events if e['event']=='busy_decision'];self.assertEqual(decisions,['retry','continue'])
    def test_late_blocker_changed_source_refuses_without_write(self):
        clear=('clear',[],False);busy=('unknown',[],True)
        flags,written,events,calls,d=self.simulate(scans=[clear,busy,clear],replies=[b'{"action":"retry","scan_id":2}\n',b'{"action":"continue","scan_id":3}\n'],source_changed=True)
        self.assertFalse(written);self.assertFalse(flags['write_started']);self.assertEqual(calls.count('backup'),1);d.unmount.assert_not_called()
    def test_busy_race_at_unmount_retries_only_with_revalidation(self):
        clear=('clear',[],False)
        flags,written,events,calls,d=self.simulate(scans=[clear,clear,clear,clear],replies=[b'{"action":"continue","scan_id":3}\n'],late_unmount=True)
        self.assertTrue(written);self.assertEqual(calls.count('backup'),1);self.assertEqual(calls.count('verify'),3)
        self.assertEqual(d.unmount.call_count,2);self.assertEqual(d.mount.call_count,2)

from contextlib import contextmanager, ExitStack
@contextmanager
def context_patches(h,device,t,meta,copy_iso,tar,ioctl,q,test_fstat,cancel):
    with ExitStack() as stack:
        for name,value in [('Device',Mock(return_value=device)),('inspect_busy',Mock(return_value=('clear',[],False))),('metadata',Mock(return_value=(meta,t))),
                           ('verify_public_asset',Mock()),('copy_verified_iso',copy_iso),('tar_data',tar),
                           ('normalized_digest',Mock(return_value=q['old_sha256'])),('mbr_entry',Mock(return_value=b'fixture')),
                           ('patch_image',Mock()),('sync_volume',Mock()),('command',Mock()),('compare_inventory',Mock()),
                           ('set_metadata',Mock()),('read_json_fd',Mock(return_value={'iso_version':q['new_version'],'iso_bytes':q['new_size'],'iso_sha256':q['new_sha256']})),
                           ('authorize_write',Mock(side_effect=h.Cancelled('cancelled') if cancel else None))]:
            stack.enter_context(patch.object(h,name,value))
        stack.enter_context(patch.object(h.fcntl,'ioctl',ioctl))
        stack.enter_context(patch.object(h.os,'fstat',test_fstat))
        yield

if __name__=='__main__':unittest.main()
