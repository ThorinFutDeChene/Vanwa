"""Synthetic image manifest/boot evidence qualification, never a real block device."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('verifier',ROOT/'scripts/verify-live-image.py')
verifier=importlib.util.module_from_spec(spec);spec.loader.exec_module(verifier)

class ImageQualification(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name);self.app=self.root/'opt/vanwa';self.app.mkdir(parents=True)
        for name in ('identity.py','ui.py','diagnostic_journal.py','assets/thorinux_logo.png'):
            dest=self.app/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/'app'/name,dest)
        # DEV12 is Manager-only: the published ISO remains exactly DEV11.
        # This synthetic fixture intentionally models the old ISO identity,
        # not the independent Manager identity.
        identity=self.app/'identity.py'
        identity.write_text(identity.read_text().replace('0.1.0-dev12','0.1.0-dev11').replace('P08.5bis','P08.7'))
        self.sources={'app/'+p.relative_to(self.app).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in self.app.rglob('*') if p.is_file()}
        self.manifest=self.root/'manifest.json';self.commit='0'*40
        self.data={'schema':1,'repository':'ThorinFutDeChene/Vanwa','commit':self.commit,'working_tree_dirty':False,'source_manifest':self.sources,
                   'source_manifest_sha256':hashlib.sha256(json.dumps(self.sources,sort_keys=True,separators=(',',':')).encode()).hexdigest()}
        self.write_manifest();self.boot=self.root/'boot.txt';self.boot.write_text('El Torito boot img : 1 BIOS y none\nEl Torito boot img : 2 UEFI y none\n')

    def write_manifest(self):
        self.manifest.write_text(json.dumps(self.data));shutil.copy2(self.manifest,self.app/'build-info.json')

    def verify(self): return verifier.verify(self.app,self.manifest,self.boot,self.commit)

    def test_exact_manifest_and_both_entries(self): self.assertEqual(self.verify(),(4,self.commit))
    def test_altered_app(self):
        (self.app/'ui.py').write_text('altered')
        with self.assertRaises(ValueError):self.verify()
    def test_unexpected_bytecode(self):
        (self.app/'ui.pyc').write_bytes(b'extra')
        with self.assertRaises(ValueError):self.verify()
    def test_dirty_source(self):
        self.data['working_tree_dirty']=True;self.write_manifest()
        with self.assertRaises(ValueError):self.verify()
    def test_missing_efi(self):
        self.boot.write_text('El Torito boot img : 1 BIOS y none\n')
        with self.assertRaises(ValueError):self.verify()
    def test_manifest_substituted(self):
        (self.app/'build-info.json').write_text('{}')
        with self.assertRaises(ValueError):self.verify()
    def test_unexpected_commit(self):
        with self.assertRaises(ValueError):verifier.verify(self.app,self.manifest,self.boot,'1'*40)
    def test_boot_reports_are_only_static_evidence(self):
        self.assertIn('VANWA_EL_TORITO_BIOS_UEFI_OK', (ROOT/'scripts/verify-live-image.py').read_text())
        build=(ROOT/'scripts/build-inside.sh').read_text()
        self.assertIn('xorriso -osirrox on',build);self.assertIn('unsquashfs',build)
        outer=(ROOT/'scripts/build-iso.sh').read_text()
        self.assertIn('mktemp -d "$project/dist/Vanwa-v${version}-build.XXXXXXXX"',outer)
        self.assertIn('source de compilation non propre',outer)
