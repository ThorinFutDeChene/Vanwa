"""Non-destructive Linux fixtures for DEV12 busy preflight."""
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
import native_update_helper as h
import native_graphical_update as g

class ProcessInspection(unittest.TestCase):
    def make_pid(self,root,pid,comm):
        p=root/str(pid);p.mkdir();(p/'fd').mkdir();(p/'fd'/'4').touch()
        # Index 6 of the stat suffix is process flags, 19 is starttime.
        (p/'stat').write_text(f'{pid} ({comm}) S '+ ' '.join(['0']*19)+' 1\n')
        (p/'status').write_text('Uid:\t1000\t1000\t1000\t1000\n')
        for n in ('cwd','root','exe'):(p/n).touch()
        (p/'maps').write_text('1-2 r--p 000000 08:02 22 /personal/secret\n')
        (p/'ns').mkdir();(p/'ns'/'mnt').hardlink_to(root/'self'/'ns'/'mnt')
        return p
    def test_cwd_files_and_mmaps_all_partitions_and_no_paths(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'self'/'ns').mkdir(parents=True);(root/'self'/'ns'/'mnt').touch()
            bash=self.make_pid(root,42,'bash');caja=self.make_pid(root,43,'caja')
            dev=Mock();dev.q={'major_minor':'8:0'};dev.dev=Path('/dev/sda')
            dev.parts={'8:1':Path('/dev/sda1'),'8:2':Path('/dev/sda2'),'8:3':Path('/dev/sda3')}
            def target(p,targets):
                return {bash/'cwd':'8:3',caja/'fd'/'4':'8:1'}.get(p)
            with patch.object(h,'target_access',side_effect=target):
                state,rows,incomplete=h.inspect_busy(dev,proc=root)
            self.assertEqual(state,'busy');self.assertFalse(incomplete)
            by_key={(r['pid'],r['partition']):r for r in rows}
            self.assertEqual(by_key[(42,'/dev/sda3')]['access'],['cwd'])
            self.assertEqual(by_key[(43,'/dev/sda1')]['access'],['fd'])
            self.assertEqual(by_key[(42,'/dev/sda2')]['access'],['mmap'])
            self.assertNotIn('secret',json.dumps(rows));self.assertNotIn(str(root),json.dumps(rows))
            dev.check.assert_called()
    def test_clear_and_incomplete_visibility(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'self'/'ns').mkdir(parents=True);(root/'self'/'ns'/'mnt').touch()
            p=self.make_pid(root,45,'tester');(p/'maps').write_text('')
            dev=Mock();dev.q={'major_minor':'8:0'};dev.dev=Path('/dev/sda');dev.parts={}
            with patch.object(h,'target_access',return_value=None):
                self.assertEqual(h.inspect_busy(dev,proc=root),('clear',[],False))
            with patch.object(h,'target_access',side_effect=PermissionError()):
                self.assertEqual(h.inspect_busy(dev,proc=root),('unknown',[],True))
    def test_same_live_bash_releases_cwd_without_kill(self):
        bash=Path('/bin/bash')
        if not bash.is_file():self.skipTest('Bash fixture required')
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);usb=root/'VANWA_DATA.fixture';usb.mkdir();host=root/'host';host.mkdir()
            proc=root/'proc.fixture';(proc/'self'/'ns').mkdir(parents=True)
            (proc/'self'/'ns'/'mnt').symlink_to('/proc/self/ns/mnt')
            child=subprocess.Popen([str(bash),'-c','printf "ready\n"; read -r signal; cd -- "$1"; printf "moved\n"; read -r signal','bash',str(host)],
                                   cwd=usb,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
            try:
                self.assertEqual(child.stdout.readline(),'ready\n')
                (proc/str(child.pid)).symlink_to(f'/proc/{child.pid}',target_is_directory=True)
                dev=Mock();dev.q={'major_minor':'8:0'};dev.dev=Path('/dev/sda');dev.parts={'8:3':Path('/dev/sda3')}
                # One real Bash process and actual /proc cwd. The test target
                # is a temporary directory, not a real block filesystem.
                def fixture_access(path,targets):
                    return '8:3' if path.resolve(strict=True)==usb else None
                with patch.object(h,'target_access',side_effect=fixture_access):
                    status,rows,incomplete=h.inspect_busy(dev,proc=proc)
                    if status=='unknown':self.skipTest('Visibility /proc restricted by runner')
                    self.assertEqual(status,'busy')
                    self.assertTrue(any(r['pid']==child.pid and 'cwd' in r['access'] for r in rows))
                    child.stdin.write('move\n');child.stdin.flush()
                    self.assertEqual(child.stdout.readline(),'moved\n')
                    self.assertIsNone(child.poll())
                    self.assertEqual(h.inspect_busy(dev,proc=proc),('clear',[],False))
                    self.assertIsNone(child.poll())
            finally:
                # The exact fixture exits normally, no blocker extermination.
                child.stdin.close();child.wait(timeout=5);child.stdout.close()

    def test_unknown_cannot_continue_stale_or_extra_command(self):
        helper=Mock();dev=Mock()
        for raw in (b'{"action":"continue","scan_id":1}\n',b'{"action":"retry","scan_id":2}\n',
                    b'{"action":"retry","scan_id":1,"cmd":"kill"}\n'):
            with patch.object(h,'inspect_busy',return_value=('unknown',[],True)),patch.object(h,'read_line',return_value=raw):
                with self.assertRaises(h.Refused):h.BusyGate(dev,helper,0).wait('before_backup')
    def test_protocol_rejects_argument_and_unresolved_success(self):
        flags=dict.fromkeys(g.FLAGS,False)
        wire={'schema':1,'event':'busy_scan','phase':0,**flags,'scan_id':1,'stage':'before_backup',
              'state':'busy','blockers':[{'pid':42,'uid':1000,'user':'fixture','program':'bash',
              'partition':'/dev/sda3','access':['cwd']}],'waiting':True,'incomplete':False}
        g._remote_event(wire)
        trace=g.BusyTrace();trace.add(wire)
        with self.assertRaises(g.ProtocolError):trace.add({'event':'phase_start','phase':4})
        with self.assertRaises(g.ProtocolError):g._remote_event({**wire,'blockers':[dict(wire['blockers'][0],command='secret')]})
        with self.assertRaises(g.ProtocolError):trace.add({'event':'busy_decision','stage':'before_backup','scan_id':1,'action':'continue'})
    def test_real_tar_measurement_without_root(self):
        if not Path('/usr/bin/tar').is_file():self.skipTest('GNU tar needed')
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'data';root.mkdir();(root/'report.pdf').write_bytes(b'abc'*65536)
            archive=Path(d)/'backup.tar';fd=os.open(root,os.O_DIRECTORY|os.O_RDONLY)
            user=pwd.getpwuid(os.getuid());ev=Mock();real_popen=subprocess.Popen
            # Run actual tar as the current ordinary test user; never change UID
            # or interact with media. Verify the stream/measurement logic.
            def test_popen(*a,**kw):
                for key in ('user','group','extra_groups'):kw.pop(key)
                return real_popen(*a,**kw)
            try:
                with patch.object(h.subprocess,'Popen',side_effect=test_popen):
                    h.tar_data(fd,archive,user,evidence=ev)
                    h.tar_data(fd,archive,user,compare=True,evidence=ev)
                    (root/'report.pdf').write_bytes(b'x')
                    with self.assertRaises(h.Refused):h.tar_data(fd,archive,user,compare=True,evidence=ev)
                finished=[c.kwargs for c in ev.emit.call_args_list if c.kwargs['finished']]
                self.assertEqual(len(finished),2)
                self.assertEqual(finished[0]['bytes_done'],archive.stat().st_size)
                self.assertLessEqual(finished[1]['bytes_done'],archive.stat().st_size)
            finally:os.close(fd)

    def test_terminal_validate_still_checks_digest_graphical_defers(self):
        import native_iso_apply as n
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);download=root/'.vanwa-updates'/'downloads'
            download.mkdir(parents=True);(root/'certificat').mkdir();(root/'.vanwa-recette').touch()
            meta={'schema':1,'layout':'native-mbr','iso_version':'0.1.0-dev10','usb_serial':'fixture',
                  'data_start_sector':4096,'capacity_bytes':4194304,'iso_bytes':512,'iso_sha256':'a'*64}
            ticket={'schema':1,'current':'0.1.0-dev10','version':'0.1.0-dev11','size':512,
                    'sha256':'b'*64,'name':'Vanwa-v0.1.0-dev11-amd64.iso'}
            (root/'.vanwa-native.json').write_text(json.dumps(meta))
            name='Vanwa-v0.1.0-dev11-amd64.ticket.json'
            (download/name).write_text(json.dumps(ticket));(download/ticket['name']).write_bytes(b'x'*512)
            with patch.object(n,'digest',return_value='c'*64) as digest:
                self.assertEqual(n.validate(root,name,verify_digest=False)[1],ticket);digest.assert_not_called()
                with self.assertRaises(ValueError):n.validate(root,name)
                digest.assert_called_once()
            # Privileged phase 4 still refuses wrong bytes.
            fd=os.open(root,os.O_DIRECTORY|os.O_RDONLY)
            try:
                with self.assertRaises(h.Refused):h.copy_verified_iso(fd,ticket,root/'host-copy.fixture',Mock())
            finally:os.close(fd)
    def test_bounded_event_even_with_maximum_sanitized_rows(self):
        row={'pid':2**31,'uid':2**32-1,'user':'a'*64,'program':'z'*64,
             'partition':'/dev/sdzzzzzzzz3','access':list(h.ACCESS_TYPES)}
        e={'schema':1,'event':'busy_scan','phase':0,**dict.fromkeys(h.FLAGS,False),
           'scan_id':20,'stage':'before_backup','state':'busy','blockers':[row]*h.BUSY_MAX_ROWS,
           'waiting':True,'incomplete':True}
        g._remote_event(e)
        self.assertLessEqual(len(json.dumps(e,ensure_ascii=True,separators=(',',':')).encode('ascii')+b'\n'),4096)

if __name__=='__main__':unittest.main()
