import io
import json
import runpy
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from core import Disk
import removable_evidence as e

USB=Disk('/dev/sdz','Generic','Bridge','BRIDGE-ID',16*1024*1024,'SSD','usb','65:144','USB protégé (recette); Amovible')
SD=Disk('/dev/mmcblk0','Non disponible','CARD5','0x12345678',16*1024*1024,'SSD','mmc','179:0','Amovible; Transport non qualifié')


def attrs(path, values):
    path.mkdir(parents=True,exist_ok=True)
    for key,value in values.items():
        f=path/key;f.parent.mkdir(parents=True,exist_ok=True);f.write_text(str(value)+'\n')


def block(root,disk,device):
    b = device/'block'/Path(disk.path).name
    attrs(b,{'dev':disk.major_minor,'size':disk.size//512,'removable':1,'ro':0,'queue/logical_block_size':512,
             'queue/physical_block_size':4096,'queue/zoned':'none','queue/discard_max_bytes':0})
    (b/'device').symlink_to(device)
    cl=root/'class/block';cl.mkdir(parents=True,exist_ok=True);(cl/b.name).symlink_to(b)
    return b


def usb_fixture(root,disk=USB,proto='62',driver='uas'):
    hub=root/'devices/pci/usb1/1-2';attrs(hub,{'idVendor':'1111','idProduct':'2222','serial':'HUB-NOT-DISK'})
    parent=hub/'1-2.3';attrs(parent,{'idVendor':'048d','idProduct':'1234','bcdDevice':'0100','serial':'USB-BRIDGE',
                                    'product':'Reader Device','busnum':1,'devnum':5,'devpath':'2.3','speed':'5000'})
    iface=parent/'1-2.3:1.0';attrs(iface,{'bInterfaceClass':'08','bInterfaceSubClass':'06','bInterfaceProtocol':proto})
    d=root/'bus/usb/drivers'/driver;d.mkdir(parents=True);(iface/'driver').symlink_to(d)
    cls=root/'bus/usb/devices';cls.mkdir(parents=True);(cls/iface.name).symlink_to(iface);(cls/parent.name).symlink_to(parent)
    device=iface/'host4/target4:0:0/4:0:0:0';attrs(device,{'wwid':'naa.fixture'});b=block(root,disk,device)
    return b,device,parent,iface


def sd_fixture(root,disk=SD):
    card=root/'devices/pci/mmc_host/mmc0/mmc0:0001'
    cid='03'+'5344'+b'CARD5'.hex()+'10'+'12345678'+'000001'
    size=disk.size//(512*1024)-1
    csd=f'{(1<<126)|(size<<48):032x}'
    attrs(card,{'type':'SD','cid':cid,'csd':csd,'manfid':'0x000003','oemid':'0x5344','serial':'0x12345678','name':'CARD5'})
    cls=root/'bus/mmc/devices';cls.mkdir(parents=True);(cls/card.name).symlink_to(card)
    return block(root,disk,card),card


class TransportTests(unittest.TestCase):
    def test_usb_uses_nearest_bridge_and_keeps_scope_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);b,dev,parent,iface=usb_fixture(root)
            result=e.inspect(USB,[USB],sysroot=root)
            self.assertEqual((result.usb.vid,result.usb.pid,result.usb.usb_serial),('048d','1234','USB-BRIDGE'))
            self.assertEqual(result.usb.transport_protocol,'uas')
            self.assertEqual(result.block.capacity,USB.size)
            self.assertEqual(result.block.reported_physical_sector,4096)
            self.assertEqual(result.authorization,'none')
            self.assertIsNone(result.physical_media_capacity)
            self.assertEqual(result.native_erase_capabilities,'unverified')
            self.assertIn('USB protégé',result.blockers)

    def test_bot_and_unverified_compatibility(self):
        for proto,driver,expected in [('50','usb-storage','bulk-only'),('50','uas','unverified'),('62','usb-storage','unverified')]:
            with tempfile.TemporaryDirectory() as d:
                root=Path(d);usb_fixture(root,proto=proto,driver=driver)
                self.assertEqual(e.inspect(USB,[USB],sysroot=root).usb.transport_protocol,expected)

    def test_usb_bridge_serial_missing_never_fabricated(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);b,dev,parent,iface=usb_fixture(root);(parent/'serial').unlink()
            self.assertIsNone(e.inspect(USB,[USB],sysroot=root).usb.usb_serial)

    def test_protected_shared_enclosure_refused_even_when_selected_elsewhere(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);b,dev,parent,iface=usb_fixture(root)
            other=replace(USB,path='/dev/sdy',major_minor='65:128',serial='OTHER')
            device=iface/'host4/target4:0:0/4:0:0:1';attrs(device,{})
            block(root,other,device)
            with self.assertRaises(PermissionError):e.inspect(USB,[USB],sysroot=root)
            result=e.inspect(USB,[USB,other],sysroot=root)
            self.assertEqual(result.usb.visible_whole_devices,(('sdy','65:128'),('sdz','65:144')))
            self.assertEqual(result.authorization,'none')

    def test_no_protected_target_or_changed_geometry(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);b,dev,parent,iface=usb_fixture(root)
            with self.assertRaises(PermissionError):e.inspect(USB,[],sysroot=root)
            (b/'size').write_text('2')
            with self.assertRaises(e.TransportEvidenceError):e.inspect(USB,[USB],sysroot=root)

    def test_wrong_interface_or_bridge_class_link(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);b,dev,parent,iface=usb_fixture(root)
            (iface/'bInterfaceClass').write_text('ff')
            with self.assertRaises(e.TransportEvidenceError):e.inspect(USB,[USB],sysroot=root)
            (iface/'bInterfaceClass').write_text('08')
            link=root/'bus/usb/devices'/parent.name;link.unlink();link.symlink_to(parent.parent)
            with self.assertRaises(e.TransportEvidenceError):e.inspect(USB,[USB],sysroot=root)

    def test_usb_transport_detection_does_not_trust_lsblk_label(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);disk=replace(USB,transport='sata');usb_fixture(root,disk)
            self.assertEqual(e.inspect(disk,[disk],sysroot=root).transport,'usb-exposed-lun')

    def test_sd_cid_and_csd_are_correlated_to_user_capacity(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);b,card=sd_fixture(root)
            r=e.inspect(SD,[SD],sysroot=root)
            self.assertEqual(r.transport,'native-sd')
            self.assertEqual(r.sd.card_serial,'12345678')
            self.assertEqual(r.sd.advertised_user_capacity,SD.size)
            self.assertEqual(r.sd.csd_structure,1)
            self.assertIsNone(r.physical_media_capacity)
            self.assertEqual(r.authorization,'none')
            (card/'serial').write_text('0x22222222')
            with self.assertRaises(e.TransportEvidenceError):e.inspect(SD,[SD],sysroot=root)

    def test_sd_csd_unknown_or_capacity_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);b,card=sd_fixture(root)
            (card/'csd').write_text(f'{(1<<126):032x}')
            with self.assertRaises(e.TransportEvidenceError):e.inspect(SD,[SD],sysroot=root)
            (card/'csd').write_text(f'{(2<<126):032x}')
            with self.assertRaises(e.TransportEvidenceError):e.inspect(SD,[SD],sysroot=root)
        v0=(9<<80)|(31<<62)|(3<<47)
        self.assertEqual(e.sd_csd_capacity(f'{v0:032x}'),(0,32*(1<<(3+2+9))))

    def test_mmc_not_sd(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);b,card=sd_fixture(root);(card/'type').write_text('MMC')
            with self.assertRaises(e.TransportEvidenceError):e.inspect(SD,[SD],sysroot=root)

    def test_live_observation_changed_and_nonlive(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);usb_fixture(root);r=e.inspect(USB,[USB],sysroot=root)
            with patch('core.live_environment',return_value=True),patch('core.discover',return_value=[USB]),patch.object(e,'inspect',side_effect=[r,replace(r,block=replace(r.block,capacity=1024))]):
                with self.assertRaises(e.TransportEvidenceError):e.collect(USB)
            with patch('core.live_environment',return_value=False),patch('core.discover') as inv:
                with self.assertRaises(PermissionError):e.collect(USB)
                inv.assert_not_called()

    def test_exact_cli_selection_no_block_open(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);usb_fixture(root);r=e.inspect(USB,[USB],sysroot=root)
            argv=['probe-removable.py','--path',USB.path,'--major-minor',USB.major_minor,'--serial',USB.serial]
            with patch('core.discover',return_value=[USB]) as inv,patch('core.live_environment',return_value=True),patch.object(e,'collect',return_value=r) as collect:
                main=runpy.run_path(str(Path(__file__).resolve().parents[1]/'scripts/probe-removable.py'))['main']
                with patch('sys.argv',argv),redirect_stdout(io.StringIO()) as out:self.assertEqual(main(),0)
                self.assertEqual(json.loads(out.getvalue())['authorization'],'none')
                collect.reset_mock();inv.return_value=[]
                with patch('sys.argv',argv),redirect_stderr(io.StringIO()) as out:self.assertEqual(main(),2)
                collect.assert_not_called()
