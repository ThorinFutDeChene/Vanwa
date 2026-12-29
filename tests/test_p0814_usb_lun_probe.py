import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import usb_lun_probe as p
import removable_evidence as e
from test_p0814_removable_evidence import USB,usb_fixture
from test_p0813_sas_probe import vpd,descriptor,LUNS
from scsi_evidence import SCSIEvidenceError

NAA='5000000000000033'
D=replace(USB,brand='GENERIC',model='Bridge',serial='BRIDGE-ID',size=16*1024*1024)
GEO=(D.major_minor,D.size,512)
INQ=bytes([0,128,6,2,31,0,0,0])+b'GENERIC '+b'Bridge'.ljust(16)+b'1.00'
RC=(D.size//512-1).to_bytes(8,'big')+(512).to_bytes(4,'big')+bytes(20)
PACKETS={'inquiry':INQ,'vpd-pages':vpd(0,bytes([0,128,131])),'vpd-serial':vpd(128,b'BRIDGE-ID'),
         'vpd-identity':vpd(131,descriptor(1,3,bytes.fromhex(NAA))), 'capacity16':RC,'report-luns':LUNS}

class USBProbeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);root=Path(tmp.name)
        b,dev,parent,iface=usb_fixture(root,D);(dev/'wwid').write_text('naa.'+NAA)
        self.observation=e.inspect(D,[D],sysroot=root)
        self.addCleanup(patch.stopall)
        self.live=patch.object(p,'live_environment',return_value=True).start()
        self.root=patch('usb_lun_probe.os.geteuid',return_value=0).start()
        self.inv=patch.object(p,'discover',return_value=[D]).start()
        self.inspect=patch.object(p,'inspect',return_value=self.observation).start()
        self.open=patch('usb_lun_probe.os.open',return_value=44).start()
        self.close=patch('usb_lun_probe.os.close').start()
        self.geometry=patch.object(p,'inspect_descriptor',return_value=GEO).start()
        self.path=patch.object(p,'verify_path').start()
        self.read=patch.object(p,'receive',side_effect=lambda fd,name:PACKETS[name]).start()
    def test_exact_whitelisted_exposed_scope_only(self):
        r=p.collect(D)
        self.assertEqual(r.authorization,'none')
        self.assertIsNone(r.downstream_physical_capacity)
        self.assertEqual(r.downstream_native_erase_capabilities,'unverified')
        self.assertEqual(r.capacity.capacity,D.size)
        self.assertEqual([x.args[1] for x in self.read.call_args_list],list(PACKETS)*2)
        self.close.assert_called_once_with(44)
    def test_busy_or_peer_or_unknown_wwid_no_open(self):
        with self.assertRaises(PermissionError):p.collect(replace(D,blocked='Monté / utilisé'))
        for obs in (replace(self.observation,usb=replace(self.observation.usb,visible_whole_devices=(('sdy','65:128'),('sdz','65:144')))),
                    replace(self.observation,block=replace(self.observation.block,wwid=None)),
                    replace(self.observation,usb=replace(self.observation.usb,transport_protocol='unverified'))):
            self.inspect.return_value=obs
            with self.assertRaises(PermissionError):p.collect(D)
        self.open.assert_not_called();self.read.assert_not_called()
    def test_positive_lu_identifier_and_capacity_require_exact(self):
        for key,data in [('vpd-identity',vpd(131,descriptor(1,3,bytes.fromhex('5000000000000044')))),('capacity16',RC[:-1])]:
            self.read.side_effect=lambda fd,name: data if name==key else PACKETS[name]
            with self.assertRaises(SCSIEvidenceError):p.collect(D)
    def test_change_mid_read_refuses(self):
        self.inspect.side_effect=[self.observation,self.observation,replace(self.observation,usb=replace(self.observation.usb,devnum=6))]
        with self.assertRaises(PermissionError):p.collect(D)
        self.assertEqual(self.read.call_count,1)
        self.close.assert_called_once_with(44)
