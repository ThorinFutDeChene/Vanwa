import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
from model_profiles import lookup,journal_advisory

spec=importlib.util.spec_from_file_location('live_toolchain',ROOT/'scripts/live-toolchain.py')
toolchain=importlib.util.module_from_spec(spec);spec.loader.exec_module(toolchain)


class ProfileTests(unittest.TestCase):
    def test_exact_firmware_and_transport(self):
        r=lookup('Samsung SSD 860 PRO 512GB','RVM01B6Q','sata')
        self.assertEqual(r.qualification,'research-only')
        self.assertEqual(r.authorization,'none')
        self.assertEqual(lookup(' Samsung  SSD 860 PRO 512GB ','RVM01B6Q ','ata'),r)
        for model,fw,tran in (
            ('Samsung SSD 860 EVO 512GB','RVM01B6Q','sata'),
            ('Samsung SSD 860 PRO 512GB','RVM02B6Q','sata'),
            ('Samsung SSD 860 PRO 512GB','RVM01B6Q','usb'),
            ('Samsung SSD 860 PRO 256GB','RVM01B6Q','sata'),
            ('Samsung SSD 860 PRO 512GB','','sata'),
            ('Samsung SSD 860 PRO 512GB','RVM01B6Q\n','sata'),
            ('Samsung SSD 860 PRO 512GB','RVM01B6Q','sas'),
        ):
            self.assertIsNone(lookup(model,fw,tran))

    def test_no_unknown_profiles_and_no_command(self):
        with patch('diagnostic_journal.wire') as log:
            self.assertIsNone(journal_advisory('Unknown','X','ata'))
            log.assert_not_called()
            profile=journal_advisory('Samsung SSD 860 PRO 512GB','RVM01B6Q','ata')
            log.assert_called_once()
            self.assertEqual(log.call_args.kwargs['authorization'],'none')
            self.assertEqual(log.call_args.kwargs['profile_id'],profile.profile_id)
            self.assertNotIn('method',log.call_args.kwargs)


class ToolEvidenceTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name)/'root';self.root.mkdir()
        self.status=self.root/'var/lib/dpkg/status'
        self.status.parent.mkdir(parents=True)
        self.status.write_text(''.join(f'Package: {name}\nStatus: install ok installed\nArchitecture: amd64\nVersion: 1:2.3-4\nDescription: fixture\n Package: irrelevant\n\n' for name in toolchain.TOOLS))
        for name,paths in toolchain.TOOLS.items():
            for path in paths:
                p=self.root/path;p.parent.mkdir(parents=True,exist_ok=True)
                p.write_bytes(b'not a real executable');p.chmod(0o755)
            cp=self.root/f'usr/share/doc/{name}/copyright'
            cp.parent.mkdir(parents=True,exist_ok=True);cp.write_text('fixture notice')
        self.manifest=Path(t.name)/'toolchain.json'

    def test_record_and_verify_exact(self):
        with patch('subprocess.run',side_effect=AssertionError('no execution')):
            r=toolchain.write(self.root,self.manifest)
            self.assertEqual(set(r['packages']),set(toolchain.TOOLS))
            self.assertEqual(r['packages']['hdparm']['version'],'1:2.3-4')
            self.assertEqual(len(toolchain.verify(self.root,self.manifest)),64)
            with self.assertRaises(FileExistsError):toolchain.write(self.root,self.manifest)

    def test_tampering_with_binary_notice_or_status_refused(self):
        toolchain.write(self.root,self.manifest)
        for path in [self.root/'usr/sbin/hdparm',self.root/'usr/share/doc/nwipe/copyright',self.status]:
            old=path.read_bytes()
            if path==self.status:path.write_bytes(old.replace(b'1:2.3-4',b'1:2.3-5'))
            else:path.write_bytes(old+b'changed')
            with self.assertRaises(ValueError):toolchain.verify(self.root,self.manifest)
            path.write_bytes(old)

    def test_missing_package_architecture_or_duplicate_refused(self):
        before=self.status.read_text()
        for content in [before.replace('Package: hdparm','Package: unlisted'),
                        before.replace('Architecture: amd64','Architecture: i386',1),
                        before+before,before.replace('install ok installed','deinstall ok config-files',1)]:
            self.status.write_text(content)
            with self.assertRaises(ValueError):toolchain.collect(self.root)

    def test_symlink_outside_and_missing_notice_refused(self):
        p=self.root/'usr/sbin/nvme';p.unlink()
        p.symlink_to(self.manifest)
        self.manifest.write_bytes(b'not inside image')
        with self.assertRaises(ValueError):toolchain.collect(self.root)
        p.unlink();p.write_bytes(b'fixture');p.chmod(0o755)
        (self.root/'usr/share/doc/nvme-cli/copyright').unlink()
        with self.assertRaises(FileNotFoundError):toolchain.collect(self.root)

    def test_missing_executable_permission_refused(self):
        (self.root/'usr/sbin/nvme').chmod(0o644)
        with self.assertRaises(ValueError):toolchain.collect(self.root)

    def test_forged_manifest_does_not_drive_path(self):
        toolchain.write(self.root,self.manifest)
        data=json.loads(self.manifest.read_text())
        data['packages']['hdparm']['notice']['path']='/not-an-image-path'
        self.manifest.write_text(json.dumps(data))
        with self.assertRaises(ValueError):toolchain.verify(self.root,self.manifest)


class LabAssemblyTests(unittest.TestCase):
    def test_layout_uses_actual_lab_entry_points(self):
        scripts=('inspect-tcg-discovery.py','probe-tcg-ata.py','probe-sas.py','probe-removable.py','probe-embedded.py','inspect-emmc-ext-csd.py')
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);lab=root/'vanwa-lab';(lab/'scripts').mkdir(parents=True)
            (root/'vanwa').symlink_to(ROOT/'app')
            (lab/'app').symlink_to('../vanwa')
            for name in scripts:
                p=lab/'scripts'/name;p.write_bytes((ROOT/'scripts'/name).read_bytes())
                r=subprocess.run([sys.executable,'-I',str(p),'--help'],capture_output=True,text=True,timeout=5)
                self.assertEqual(r.returncode,0,r.stderr)

    def test_build_hook_syntax_and_exact_extraction(self):
        script=ROOT/'scripts/build-inside.sh'
        subprocess.run(['bash','-n',str(script)],check=True)
        s=script.read_text()
        self.assertIn('VANWA_LIVE_LAB_SCRIPTS_EXACT=1',s)
        self.assertIn('toolchain.json" --verify',s)
        self.assertIn('var/lib/dpkg/status',s)
        self.assertNotIn('NOPASSWD: /opt/vanwa-lab',s)

if __name__=='__main__':
    unittest.main()
