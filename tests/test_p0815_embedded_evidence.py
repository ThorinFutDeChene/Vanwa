import sys
import subprocess
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from core import Disk
import embedded_evidence as e
from test_p0814_removable_evidence import attrs,block,sd_fixture,usb_fixture,USB,SD

MMC=Disk('/dev/mmcblk1','Generic','EMMC','0x12345678',8*2**30,'SSD','mmc','179:8','Transport non qualifié')
UFS=Disk('/dev/sdz','Generic','UFS','LU123',8*2**30,'SSD','Non disponible','65:144','Transport non qualifié')


def capture():
    a=bytearray(512)
    a[192]=8;a[194]=2;a[61]=1;a[212:216]=(MMC.size//512).to_bytes(4,'little')
    a[226]=32;a[168]=16;a[155]=1;a[160]=3;a[156]=1
    a[221]=4;a[224]=2
    a[143:146]=(8).to_bytes(3,'little')
    a[136:140]=(8192).to_bytes(4,'little')
    a[140:143]=(2).to_bytes(3,'little')
    a[231]=0x51
    return a


def mmc_fixture(root,disk=MMC):
    card=root/'devices/platform/mmc_host/mmc1/mmc1:0001'
    attrs(card,{'type':'MMC','cid':'0123456789abcdef0123456789abcdef','csd':'11111111111111111111111111111111',
                'name':'EMMC','serial':'0x12345678','manfid':'0x000015','rev':'0x8',
                'raw_rpmb_size_mult':'0x10','enhanced_area_offset':4*2**20,'enhanced_area_size':8192})
    cls=root/'bus/mmc/devices';cls.mkdir(parents=True);(cls/card.name).symlink_to(card)
    b=block(root,disk,card)
    (b/'removable').write_text('0')
    return b,card


def ufs_fixture(root,disk=UFS):
    controller=root/'devices/platform/123.ufs'
    host=controller/'host7'
    device=host/'target7:0:0/7:0:0:0'
    attrs(device,{'wwid':'naa.fixture','unit_descriptor/boot_lun_id':'0x00',
                  'unit_descriptor/lun_write_protect':'0x00','unit_descriptor/lun_memory_type':'0x00',
                  'unit_descriptor/logical_block_count':hex(disk.size//4096),
                  'unit_descriptor/logical_block_size':'0x0c'})
    attrs(controller/'device_descriptor',{'number_of_luns':'0x2','number_of_wluns':'0x4',
                                          'specification_version':'0x0310','secure_removal_type':'0x01'})
    cls=root/'class/scsi_host/host7';attrs(cls,{'proc_name':'ufshcd'});(cls/'device').symlink_to(host)
    lu=root/'class/scsi_device'/device.name;lu.mkdir(parents=True);(lu/'device').symlink_to(device)
    b=block(root,disk,device)
    (b/'queue/logical_block_size').write_text('4096')
    (b/'removable').write_text('0')
    return b,device,host


class ExtCSDTests(unittest.TestCase):
    def test_partition_scope_and_features(self):
        r=e.parse_ext_csd(bytes(capture()))
        self.assertEqual(r.declared_user_bytes,MMC.size)
        self.assertEqual(r.logical_sector,4096)
        self.assertEqual(r.boot_area_bytes_each,4*2**20)
        self.assertEqual(r.rpmb_bytes,2*2**20)
        self.assertEqual(r.gp_bytes,(32*2**20,0,0,0))
        self.assertEqual(r.enhanced_user_region,(4*2**20,8*2**20))
        self.assertTrue(r.secure_erase_advertised and r.sanitize_advertised and r.secure_trim_group_clear_advertised)
        self.assertEqual(r.authorization,'none')
        self.assertEqual(r.provenance,'offline-capture-not-bound-to-device')

    def test_unknown_or_short_capture(self):
        for data in (b'',bytes(512),bytes(capture())+b'0'):
            with self.assertRaises(e.TransportEvidenceError):e.parse_ext_csd(data)
        for offset,value in ((192,99),(194,3),(61,2),(155,0),(221,0),(160,0)):
            c=capture();c[offset]=value
            with self.assertRaises(e.TransportEvidenceError):e.parse_ext_csd(bytes(c))

    def test_not_partition_zero_or_treated_as_erase(self):
        c=capture();c[179]=0x43;c[231]=0
        r=e.parse_ext_csd(bytes(c))
        self.assertEqual(r.selected_partition,3)
        self.assertFalse(r.sanitize_advertised)
        self.assertEqual(r.authorization,'none')

    def test_enhanced_region_outside_user_capacity(self):
        c=capture();c[136:140]=(MMC.size//512).to_bytes(4,'little')
        with self.assertRaises(e.TransportEvidenceError):e.parse_ext_csd(bytes(c))

    def test_capture_cli_accepts_regular_only(self):
        script=Path(__file__).resolve().parents[1]/'scripts/inspect-emmc-ext-csd.py'
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'capture';p.write_bytes(bytes(capture()))
            r=subprocess.run([sys.executable,str(script),str(p)],capture_output=True,text=True,timeout=5)
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(json.loads(r.stdout)['authorization'],'none')
            link=Path(t)/'link';link.symlink_to(p)
            r=subprocess.run([sys.executable,str(script),str(link)],capture_output=True,text=True,timeout=5)
            self.assertEqual(r.returncode,2)
            p.write_bytes(b'0')
            r=subprocess.run([sys.executable,str(script),str(p)],capture_output=True,text=True,timeout=5)
            self.assertEqual(r.returncode,2)

    def test_incomplete_gp_with_zero_group_rejected(self):
        c=capture();c[156]=0;c[224]=0
        with self.assertRaises(e.TransportEvidenceError):e.parse_ext_csd(bytes(c))


class MMCTests(unittest.TestCase):
    def test_metadata_includes_separate_boot_and_rpmb(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);b,card=mmc_fixture(root)
            boot=replace(MMC,path='/dev/mmcblk1boot0',major_minor='179:16',size=4*2**20)
            block(root,boot,card)
            r=e.inspect(MMC,[MMC],sysroot=root)
            self.assertEqual(r.transport,'native-mmc')
            self.assertEqual(r.mmc.reported_rpmb_bytes,2*2**20)
            self.assertEqual(r.mmc.enhanced_user_region,(4*2**20,8*2**20))
            self.assertIn(('mmcblk1boot0','179:16'),r.mmc.visible_areas)
            self.assertIn('RPMB',r.mmc.excluded_areas)
            self.assertEqual(r.native_erase_capabilities,'unverified')
            self.assertEqual(r.authorization,'none')
            with self.assertRaises(PermissionError):e.inspect(boot,[boot],sysroot=root)

    def test_missing_rpmb_is_unknown_not_zero_and_enhanced_sentinel(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);b,card=mmc_fixture(root)
            (card/'raw_rpmb_size_mult').unlink()
            (card/'enhanced_area_offset').write_text(str((1<<64)-22))
            (card/'enhanced_area_size').write_text(str((1<<32)-22))
            r=e.inspect(MMC,[MMC],sysroot=root)
            self.assertIsNone(r.mmc.reported_rpmb_bytes)
            self.assertEqual(r.mmc.enhanced_region_status,'not-exported')
            self.assertIsNone(r.mmc.enhanced_user_region)

    def test_contradictions_and_missing_protected_target(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);b,card=mmc_fixture(root)
            with self.assertRaises(PermissionError):e.inspect(MMC,[],sysroot=root)
            (card/'serial').write_text('0x22222222')
            with self.assertRaises(e.TransportEvidenceError):e.inspect(MMC,[MMC],sysroot=root)
            (card/'serial').write_text('0x12345678')
            (card/'enhanced_area_size').write_text(str(MMC.size))
            with self.assertRaises(e.TransportEvidenceError):e.inspect(MMC,[MMC],sysroot=root)

    def test_sd_and_usb_cannot_be_mmc_or_ufs(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);sd_fixture(root)
            with self.assertRaises(e.TransportEvidenceError):e.inspect(SD,[SD],sysroot=root)
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);usb_fixture(root)
            with self.assertRaises(e.TransportEvidenceError):e.inspect(USB,[USB],sysroot=root)


class UFSTests(unittest.TestCase):
    def test_lun_scope_not_complete_device(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);b,dev,host=ufs_fixture(root)
            r=e.inspect(UFS,[UFS],sysroot=root)
            self.assertEqual(r.transport,'native-ufs')
            self.assertEqual(r.ufs.logical_block_bytes,4096)
            self.assertEqual(r.ufs.logical_block_count,UFS.size//4096)
            self.assertEqual(r.ufs.declared_luns,2)
            self.assertEqual(r.ufs.declared_well_known_luns,4)
            self.assertEqual(r.ufs.visible_ordinary_blocks,(('sdz','65:144'),))
            self.assertIn('well-known LUNs including RPMB',r.ufs.excluded_areas)
            self.assertIsNone(r.physical_media_capacity)
            self.assertEqual(r.authorization,'none')

    def test_host_mismatch_geometry_and_descriptor_missing(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);b,dev,host=ufs_fixture(root)
            tag=root/'class/scsi_host/host7/proc_name'
            tag.write_text('ahci')
            with self.assertRaises(e.TransportEvidenceError):e.inspect(UFS,[UFS],sysroot=root)
            tag.write_text('ufshcd')
            p=dev/'unit_descriptor/logical_block_count'
            p.write_text('0x02')
            with self.assertRaises(e.TransportEvidenceError):e.inspect(UFS,[UFS],sysroot=root)
            p.write_text(hex(UFS.size//4096))
            (dev/'unit_descriptor/boot_lun_id').unlink()
            with self.assertRaises(e.TransportEvidenceError):e.inspect(UFS,[UFS],sysroot=root)

    def test_protected_peer_stops_host_diagnostic(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);b,dev,host=ufs_fixture(root)
            other=replace(UFS,path='/dev/sdy',serial='OTHER',major_minor='65:128')
            other_device=dev.parent/'7:0:0:1'
            block(root,other,other_device)
            with self.assertRaises(PermissionError):e.inspect(UFS,[UFS],sysroot=root)
            result=e.inspect(UFS,[UFS,other],sysroot=root)
            self.assertEqual(result.ufs.visible_ordinary_blocks,(('sdy','65:128'),('sdz','65:144')))

    def test_boot_lun_write_protection_not_admitted(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);b,dev,host=ufs_fixture(root)
            (dev/'unit_descriptor/boot_lun_id').write_text('0x01')
            (dev/'unit_descriptor/lun_write_protect').write_text('0x02')
            r=e.inspect(UFS,[UFS],sysroot=root)
            self.assertEqual(r.ufs.boot_lun_id,1)
            self.assertEqual(r.ufs.lun_write_protect,2)
            self.assertEqual(r.authorization,'none')

    def test_capture_changes_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);ufs_fixture(root);r=e.inspect(UFS,[UFS],sysroot=root)
            with patch('core.live_environment',return_value=True),patch('core.discover',return_value=[UFS]),patch.object(e,'inspect',side_effect=[r,replace(r,ufs=replace(r.ufs,lun_write_protect=2))]):
                with self.assertRaises(e.TransportEvidenceError):e.collect(UFS)
            with patch('core.live_environment',return_value=False),patch('core.discover') as d:
                with self.assertRaises(PermissionError):e.collect(UFS)
                d.assert_not_called()


if __name__=='__main__':
    unittest.main()
