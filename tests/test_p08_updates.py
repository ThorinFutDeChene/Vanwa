"""Non-destructive update and rollback fixtures; no network or block devices."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
import sys
import struct
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import update_service as u
import portable_update as m
import native_update_ticket as ticket
import native_iso_apply as native

def asset(version, component, data=b'fixture'):
    name=u.asset_name(version,component)
    return dict(name=name,state='uploaded',size=len(data),digest='sha256:'+hashlib.sha256(data).hexdigest(),
                browser_download_url=f'https://github.com/{u.REPO}/releases/download/v{version}/{name}')
def release(version,*assets,draft=False,pre=True):
    return {'tag_name':'v'+version,'draft':draft,'prerelease':pre,'assets':list(assets)}
def candidate(version,component,data=b'fixture'):
    return u.candidate_from_asset(asset(version,component,data),component,version,'v'+version)
def write_native(root,ver='0.1.0-dev4',sha='a'*64,size=512):
    (root/u.NATIVE).write_text(json.dumps({'schema':1,'layout':'native-mbr','iso_version':ver,
        'iso_sha256':sha,'iso_bytes':size,'data_start_sector':8388608,'capacity_bytes':16000000000,
        'usb_serial':'fixture-serial'}))
class DiscoveryTests(unittest.TestCase):
    def test_numeric(self):
        self.assertGreater(u.version_key('0.1.0-dev10'),u.version_key('0.1.0-dev9'))
        self.assertGreater(u.version_key('0.1.0-dev11'),u.version_key('0.1.0-dev10'))
        self.assertGreater(u.version_key('0.1.0-dev12'),u.version_key('0.1.0-dev11'))
        self.assertGreater(u.version_key('0.1.0'),u.version_key('0.1.0-dev99'))
        for malformed in ('latest','0.1.0-dev0','../../dev4','0.01.0','0.1.0-dev-2'):
            with self.assertRaises(ValueError):u.version_key(malformed)
    def test_independent(self):
        releases=[release('0.1.0-dev7',asset('0.1.0-dev7','iso')),
                  release('0.1.0-dev6',asset('0.1.0-dev6','manager'))]
        a=u.select(releases,{'manager':'0.1.0-dev4','iso':'0.1.0-dev5'},'development')
        self.assertEqual((a['manager'].version,a['iso'].version),('0.1.0-dev6','0.1.0-dev7'))
    def test_stable_rejects_dev(self):
        releases=[release('0.1.1-dev2',asset('0.1.1-dev2','manager')),
                  release('0.1.1',asset('0.1.1','manager'),pre=False)]
        a=u.select(releases,{'manager':'0.1.0'},'stable')
        self.assertEqual(a['manager'].version,'0.1.1')
    def test_draft_wrong_channel_old_and_unknown(self):
        releases=[release('0.1.0-dev5',asset('0.1.0-dev5','manager'),draft=True),
                  release('0.1.0-dev6',asset('0.1.0-dev6','manager'),pre=False),
                  release('0.1.0-dev3',asset('0.1.0-dev3','manager')),
                  release('0.1.0-dev7',asset('0.1.0-dev7','iso'))]
        self.assertEqual(u.select(releases,{'manager':'0.1.0-dev4','iso':None},'development'),{})
    def test_bad_digest_url_and_duplicate(self):
        for key,value in [('digest',None),('browser_download_url','https://other.invalid/file'),('size',True),('state','new')]:
            a=asset('0.1.0-dev5','iso');a[key]=value
            self.assertEqual(u.select([release('0.1.0-dev5',a)],{'iso':'0.1.0-dev4'},'development'),{})
        a=asset('0.1.0-dev5','iso')
        self.assertEqual(u.select([release('0.1.0-dev5',a,a)],{'iso':'0.1.0-dev4'},'development'),{})
    def test_offline_error_not_hidden_as_up_to_date(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            def offline():raise OSError('offline')
            with self.assertRaises(OSError):u.check_updates(root,'0.1.0-dev4',fetch=offline)
            self.assertEqual(list(root.iterdir()),[])
    def test_native_version_separate(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);write_native(root)
            a,b=u.check_updates(root,'0.1.0-dev6',fetch=lambda:[release('0.1.0-dev5',asset('0.1.0-dev5','iso'),asset('0.1.0-dev5','manager'))])
            self.assertEqual(a,{'manager':'0.1.0-dev6','iso':'0.1.0-dev4'})
            self.assertEqual(set(b),{'iso'})
class StagingTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        (self.root/'certificat').mkdir();(self.root/'certificat'/'journal.json').write_bytes(b'prive')
        (self.root/'configuration').mkdir();(self.root/'configuration'/'entreprise.json').write_bytes(b'prive2')
        (self.root/u.MARKER).touch();write_native(self.root)
    def guard(self,root):self.assertEqual(root,self.root);return 'same'
    def download(self,c,data):
        return u.download_asset(c,self.root,guard=self.guard,opener=lambda url:io.BytesIO(data))
    def assert_data(self):
        self.assertEqual((self.root/'certificat'/'journal.json').read_bytes(),b'prive')
        self.assertEqual((self.root/'configuration'/'entreprise.json').read_bytes(),b'prive2')
    def test_exact_iso_and_ticket_idempotent(self):
        c=candidate('0.1.0-dev5','iso',b'X'*512)
        path=self.download(c,b'X'*512)
        self.assertEqual(path,self.download(c,b'X'*512))
        t=ticket.save_ticket(c,path,self.root,guard=self.guard)
        self.assertEqual(native.validate(self.root,t.name)[1]['version'],'0.1.0-dev5')
        self.assertEqual(u.iso_state(self.root),'0.1.0-dev4')
        self.assert_data()
    def test_tampered_download(self):
        c=candidate('0.1.0-dev5','iso',b'X'*512)
        with self.assertRaises(ValueError):self.download(c,b'Y'*512)
        self.assertFalse((self.root/u.STATE/'downloads'/c.name).exists());self.assert_data()
    def test_geometry_rejected_before_staging_or_network(self):
        meta=json.loads((self.root/u.NATIVE).read_text());meta['data_start_sector']=2048
        (self.root/u.NATIVE).write_text(json.dumps(meta))
        from dataclasses import replace
        c=replace(candidate('0.1.0-dev5','iso',b'X'*512),size=2049*512)
        with patch.object(u,'_mkdir') as mkdir, patch.object(u,'_open') as fetch:
            with self.assertRaisesRegex(ValueError,'zone reservee'):
                u.download_asset(c,self.root,guard=self.guard)
            mkdir.assert_not_called();fetch.assert_not_called()
        self.assertFalse((self.root/u.STATE).exists());self.assert_data()
    def test_free_space_rejected_before_staging_or_network(self):
        c=candidate('0.1.0-dev5','iso',b'X'*512)
        with patch.object(u.shutil,'disk_usage',return_value=type('Disk',(),{'free':511})()),patch.object(u,'_mkdir') as mkdir,patch.object(u,'_open') as fetch:
            with self.assertRaisesRegex(OSError,'Espace libre'):
                u.download_asset(c,self.root,guard=self.guard)
            mkdir.assert_not_called();fetch.assert_not_called()
        self.assertFalse((self.root/u.STATE).exists());self.assert_data()
    def test_interrupted_download_preserves_data_and_no_ready_file(self):
        c=candidate('0.1.0-dev5','iso',b'X'*512)
        (self.root/'boot-prefix.fixture').write_bytes(b'existing boot')
        (self.root/'Manager').mkdir()
        (self.root/'Manager'/'manager.py').write_bytes(b'existing manager')
        self.assertIsNone(m.active_payload(self.root))
        class Interrupted(io.BytesIO):
            def read(self,n):
                if self.tell():raise OSError('fixture disconnect')
                return super().read(128)
        with self.assertRaisesRegex(OSError,'fixture disconnect'):
            u.download_asset(c,self.root,guard=self.guard,opener=lambda _:Interrupted(b'X'*512))
        self.assertFalse((self.root/u.STATE/'downloads'/c.name).exists())
        self.assertEqual(list((self.root/u.STATE/'downloads').iterdir()),[])
        self.assertEqual(u.iso_state(self.root),'0.1.0-dev4');self.assert_data()
        self.assertEqual((self.root/'boot-prefix.fixture').read_bytes(),b'existing boot')
        self.assertEqual((self.root/'Manager'/'manager.py').read_bytes(),b'existing manager')
    def test_fat32_limit_cannot_be_downloaded(self):
        a=asset('0.1.0-dev5','iso',b'X'*512);a['size']=4*1024**3
        self.assertIsNone(u.candidate_from_asset(a,'iso','0.1.0-dev5','v0.1.0-dev5'))
        self.assertFalse((self.root/u.STATE).exists());self.assert_data()
    def test_existing_diff_is_not_replaced(self):
        c=candidate('0.1.0-dev5','iso',b'X'*512)
        path=self.download(c,b'X'*512);path.write_bytes(b'Y'*512)
        with self.assertRaises(FileExistsError):self.download(c,b'X'*512)
        self.assertEqual(path.read_bytes(),b'Y'*512);self.assert_data()
    def test_symlink_stage_refused(self):
        with tempfile.TemporaryDirectory() as other:
            (self.root/u.STATE).symlink_to(other,target_is_directory=True)
            with self.assertRaises(ValueError):self.download(candidate('0.1.0-dev5','iso',b'X'*512),b'X'*512)
            self.assertEqual(list(Path(other).iterdir()),[])
    def test_mount_change_preserves_reports(self):
        calls=[0]
        def changed(root):
            calls[0]+=1
            return 'same' if calls[0]<=2 else 'different'
        with self.assertRaises(RuntimeError):
            u.download_asset(candidate('0.1.0-dev5','iso',b'X'*512),self.root,guard=changed,opener=lambda _:io.BytesIO(b'X'*512))
        self.assert_data()
    def manager_zip(self, extras=None):
        out=io.BytesIO()
        with zipfile.ZipFile(out,'w') as z:
            for n in m.REQUIRED:
                data=b'fixture'
                if n=='Manager/identity.py':data=b'VERSION="0.1.0-dev5"\n'
                if n=='Runtime/Windows/python.exe':data=b'MZfixture'
                z.writestr(n,data)
            z.writestr('Runtime/Linux/wheels/fixture.whl',b'wheel')
            for n,d in (extras or []):z.writestr(n,d)
        return out.getvalue()
    def test_new_manager_and_old_preserved(self):
        old=self.root/'Manager';old.mkdir();(old/'manager.py').write_bytes(b'ancien')
        data=self.manager_zip();c=candidate('0.1.0-dev5','manager',data)
        path=self.download(c,data);new=m.activate(c,path,self.root,'0.1.0-dev4',guard=self.guard,smoke=lambda _:None)
        self.assertEqual(m.active_payload(self.root),new)
        self.assertEqual((old/'manager.py').read_bytes(),b'ancien')
        (new/'Manager/manager.py').write_bytes(b'corrupted')
        self.assertIsNone(m.active_payload(self.root));self.assert_data()
    def test_failed_smoke_does_not_activate(self):
        data=self.manager_zip();c=candidate('0.1.0-dev5','manager',data)
        path=self.download(c,data)
        def fail(_):raise RuntimeError('fixture failure')
        with self.assertRaises(RuntimeError):m.activate(c,path,self.root,'0.1.0-dev4',guard=self.guard,smoke=fail)
        self.assertIsNone(m.active_payload(self.root));self.assert_data()
    def test_no_traversal_or_user_data(self):
        for n in ('../certificat/steal','configuration/entreprise.json','certificat/private.json','Manager\\evil.py','Manager/CON'):
            data=self.manager_zip([(n,b'bad')]);c=candidate('0.1.0-dev5','manager',data)
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                with self.assertRaises(ValueError):m._zip_entries(z)
        self.assert_data()
    def test_bad_version_pointer(self):
        (self.root/u.STATE).mkdir()
        (self.root/u.STATE/'active-manager.json').write_text('{"schema":1,"version":"../../certificat"}')
        self.assertIsNone(m.active_payload(self.root))
class NativeFixtureTests(unittest.TestCase):
    def test_bounded_patch_and_normalization(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'fixture.img';data=bytearray(1024*1024);data[510:512]=b'\x55\xaa'
            native.ENTRY.pack_into(data,446,0x80,b'\0'*3,0,b'\0'*3,64,1900)
            native.ENTRY.pack_into(data,462,0,b'\0'*3,0xef,b'\0'*3,540,200)
            p.write_bytes(data);entry=native.ENTRY.pack(0,b'\xfe\xff\xff',0x0c,b'\xfe\xff\xff',8388608,30000000-8388608)
            orig=native.digest(p)
            native.patch_image(p,entry,8388608,30000000)
            self.assertEqual(native.normalized_digest(p),orig)
            with self.assertRaises(ValueError):native.patch_image(p,entry,8388608,30000000)
    def test_refuse_wrong_start(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'fixture.img';p.write_bytes(bytes(1024))
            entry=native.ENTRY.pack(0,b'\0'*3,0x0c,b'\0'*3,123,456)
            with self.assertRaises(ValueError):native.patch_image(p,entry,8388608,30000000)
            self.assertEqual(p.read_bytes(),bytes(1024))
if __name__=='__main__':unittest.main()
