import ctypes as C
import io
import json
import os
import platform
import runpy
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from core import Disk
from scsi_evidence import (SCSIEvidenceError, parse_inquiry, parse_pages, parse_serial, parse_naa,
                           parse_capacity, parse_luns, parse_support)
from scsi_receive import REQUESTS, SG_IO, _SG, receive, ReceiveError
import sas_probe as p

D = Disk('/dev/sdz', 'SEAGATE', 'SAS-FIXTURE', 'SERIAL-1', 4096, 'HDD', 'sas', '65:144')
GEO = (D.major_minor, 4096, 512)
LU, PORT = '5000000000000011', '5000000000000022'
TOP = p.Topology('/test/scsi/0:0:1:0','0:0:1:0','/test/end_device-0:1',PORT,LU)

def vpd(code, body):
    return bytes([0, code]) + len(body).to_bytes(2,'big') + body

def descriptor(a, b, raw):
    return bytes([a, b, 0, len(raw)]) + raw

def response(opcode, action=None, state=3):
    n = 10 if action is not None else 6
    cdb = bytes([opcode, action or 0]) + bytes(n-2)
    return bytes([0,state,0,n]) + cdb

INQ = bytes([0,0,6,2,31,0,0,0])+b'SEAGATE '+b'SAS-FIXTURE'.ljust(16)+b'F001'
VPD83 = vpd(0x83, descriptor(1,3,bytes.fromhex(LU))+descriptor(0x61,0x93,bytes.fromhex(PORT)))
RC = (7).to_bytes(8,'big') + (512).to_bytes(4,'big') + bytes(20)
LUNS = (8).to_bytes(4,'big') + bytes(12)
FIXTURE = {'inquiry':INQ,'vpd-pages':vpd(0,bytes([0,0x80,0x83])), 'vpd-serial':vpd(0x80,b'SERIAL-1'),
           'vpd-identity':VPD83,'capacity16':RC,'report-luns':LUNS,
           'report-overwrite':response(0x48,1), 'report-block':response(0x48,2,1),
           'report-crypto':response(0x48,3,5), 'report-format':response(4)}

class DecodeTests(unittest.TestCase):
    def test_exact_lun_claims(self):
        result = p._observe(FIXTURE.__getitem__,D,GEO,TOP)
        self.assertEqual(result.authorization,'none')
        self.assertEqual(result.capacity.capacity, 4096)
        self.assertEqual(dict(result.support),{'overwrite':'standard-claim','block':'not-supported','crypto':'vendor-specific-claim','format':'standard-claim'})

    def test_inquiry_and_vpd_boundaries(self):
        self.assertEqual(parse_inquiry(INQ), ('SEAGATE','SAS-FIXTURE','F001'))
        self.assertEqual(parse_pages(FIXTURE['vpd-pages']), (0,0x80,0x83))
        self.assertEqual(parse_serial(FIXTURE['vpd-serial']), D.serial)
        for parser, bad in ((parse_inquiry, INQ[:-1]), (parse_inquiry, bytes([0x20])+INQ[1:]),
                            (parse_serial, vpd(0x80,b'bad\x00')), (parse_serial, vpd(0x81,b'SERIAL-1')),
                            (parse_pages, vpd(0,bytes([0,0x80]))), (parse_pages, vpd(0,bytes([0,0x80,0x83,0x83])))):
            with self.subTest(parser=parser.__name__), self.assertRaises(SCSIEvidenceError): parser(bad)

    def test_naa_not_confusing_lun_and_port(self):
        self.assertEqual(parse_naa(VPD83),(LU,PORT))
        for data in (VPD83[:-1], vpd(0x83,descriptor(1,3,bytes.fromhex(LU))),
                vpd(0x83,descriptor(1,3,bytes.fromhex(LU))+descriptor(1,0x13,bytes.fromhex(PORT))),
                vpd(0x83,descriptor(1,3,bytes.fromhex(LU))*2+descriptor(0x61,0x93,bytes.fromhex(PORT)))):
            with self.assertRaises(SCSIEvidenceError): parse_naa(data)
        with self.assertRaises(SCSIEvidenceError): p._observe(FIXTURE.__getitem__, D, GEO, replace(TOP,lun_naa=PORT))

    def test_capacity_and_lun_scope(self):
        self.assertEqual(parse_capacity(RC,GEO).capacity,4096)
        self.assertEqual(parse_luns(LUNS),(0,))
        for invalid in (RC[:-1], bytes(8)+RC[8:],bytes([255])*8+RC[8:]):
            with self.assertRaises(SCSIEvidenceError): parse_capacity(invalid,GEO)
        for invalid in (LUNS[:-1],(16).to_bytes(4,'big')+bytes(20),LUNS[:-1]+bytes([1])):
            with self.assertRaises(SCSIEvidenceError): parse_luns(invalid)

    def test_report_support_distinguishes_claims(self):
        self.assertEqual(parse_support(bytes([0,0]),0x48,1),'unavailable')
        self.assertEqual(parse_support(bytes([0,1]),0x48,1),'not-supported')
        for bad in (response(0x48,2),response(0x48,1)[:-1],response(0x48,1,7),response(4)):
            with self.assertRaises(SCSIEvidenceError): parse_support(bad,0x48,1)

@unittest.skipUnless(platform.system()=='Linux' and platform.machine()=='x86_64','Linux AMD64 SG ABI')
class ReceiveTests(unittest.TestCase):
    def test_whitelisted_request_only(self):
        def fake(fd, opcode, wire, mutate):
            hdr = _SG.from_buffer(wire)
            self.assertEqual((fd,opcode,mutate,hdr.dxfer_direction,hdr.flags),(42,SG_IO,True,-3,0))
            cdb = C.string_at(hdr.cmdp,hdr.cmd_len)
            self.assertIn(cdb[0],(0x12,0x9e,0xa0,0xa3,0xa2))
            expected = {
                "inquiry": ("120000020000", 512), "vpd-pages": ("120100100000", 4096),
                "vpd-serial": ("120180100000", 4096), "vpd-identity": ("120183100000", 4096),
                "capacity16": ("9e100000000000000000000000200000", 32),
                "report-luns": ("a00000000000000010000000", 4096),
                "report-overwrite": ("a30c02480001000000400000", 64),
                "report-block": ("a30c02480002000000400000", 64),
                "report-crypto": ("a30c02480003000000400000", 64),
                "report-format": ("a30c01040000000000400000", 64),
            }[self.name]
            self.assertEqual((cdb.hex(),hdr.dxfer_len), expected)
            payload = FIXTURE[self.name]
            C.memmove(hdr.dxferp,payload,len(payload));hdr.resid=hdr.dxfer_len-len(payload)
            return 0
        with patch('scsi_receive.fcntl.ioctl',side_effect=fake) as ioctl:
            for self.name in FIXTURE:
                self.assertEqual(receive(42,self.name), FIXTURE[self.name])
            ioctl.reset_mock()
            with self.assertRaises(ReceiveError):receive(42,'sanitize')
            ioctl.assert_not_called()

class GuardTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        self.root=patch('sas_probe.os.geteuid',return_value=0).start()
        self.live=patch('sas_probe.live_environment',return_value=True).start()
        self.inventory=patch('sas_probe.discover',return_value=[D]).start()
        self.top=patch('sas_probe.inspect_topology',return_value=TOP).start()
        self.fd=patch('sas_probe.inspect_descriptor',return_value=GEO).start()
        self.path=patch('sas_probe.verify_path').start()
        self.open=patch('sas_probe.os.open',return_value=42).start()
        self.close=patch('sas_probe.os.close').start()
        self.read=patch('sas_probe.receive',side_effect=lambda fd,name:FIXTURE[name]).start()

    def test_two_consistent_observations(self):
        result=p.collect(D)
        self.assertEqual(result.serial,D.serial)
        self.assertEqual(result.authorization,'none')
        self.assertEqual(self.read.call_count,20)
        self.assertEqual(self.open.call_args.args[1] & os.O_ACCMODE,os.O_RDONLY)
        self.assertTrue(self.open.call_args.args[1] & os.O_EXCL)
        self.close.assert_called_once_with(42)

    def test_protected_usb_duplicate_and_nonlive_never_open(self):
        for other in (replace(D,transport='usb'),replace(D,blocked='Monté / utilisé')):
            with self.assertRaises(PermissionError):p.collect(other)
        self.inventory.return_value=[D,replace(D,path='/dev/sdy',major_minor='65:128')]
        with self.assertRaises(PermissionError):p.collect(D)
        self.live.return_value=False
        with self.assertRaises(PermissionError):p.collect(D)
        self.open.assert_not_called();self.read.assert_not_called()

    def test_changed_topology_refused_mid_probe(self):
        self.top.side_effect=[TOP,TOP,replace(TOP,port_naa=LU)]
        with self.assertRaises(PermissionError): p.collect(D)
        self.assertEqual(self.read.call_count,1)
        self.close.assert_called_once_with(42)

    def test_changed_capability_between_observations(self):
        count=0
        def changed(fd,name):
            nonlocal count
            count+=1
            return response(0x48,1,1) if count>10 and name=='report-overwrite' else FIXTURE[name]
        self.read.side_effect=changed
        with self.assertRaises(SCSIEvidenceError):p.collect(D)

    def test_cli_selected_identity(self):
        args=['probe-sas.py','--path',D.path,'--serial',D.serial,'--major-minor',D.major_minor]
        with patch('core.discover',return_value=[D]) as inv, patch('core.live_environment',return_value=True):
            main=runpy.run_path(str(Path(__file__).resolve().parents[1]/'scripts/probe-sas.py'))['main']
            with patch('sys.argv',args),redirect_stdout(io.StringIO()) as out:self.assertEqual(main(),0)
            self.assertEqual(json.loads(out.getvalue())['authorization'],'none')
            self.read.reset_mock();inv.return_value=[replace(D,serial='OTHER')]
            with patch('sys.argv',args),redirect_stderr(io.StringIO()) as err:self.assertEqual(main(),2)
            self.assertEqual(err.getvalue().strip(),'SAS_DISCOVERY_UNVERIFIED=1');self.read.assert_not_called()

class SysfsTests(unittest.TestCase):
    def test_direct_single_lun_topology_and_alias_rejection(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); endpoint=root/'devices/pci/end_device-0:1'; endpoint.mkdir(parents=True)
            device=endpoint/'target0:0:1/0:0:1:0';device.mkdir(parents=True)
            (device/'wwid').write_text('naa.'+LU)
            cls=endpoint/'sas_device'/endpoint.name;cls.mkdir(parents=True)
            (cls/'sas_address').write_text('0x'+PORT);(cls/'target_port_protocols').write_text('ssp')
            block=root/'class/block'/Path(D.path).name;block.mkdir(parents=True)
            (block/'device').symlink_to(device);(block/'dev').write_text(D.major_minor)
            (block/'queue').mkdir();(block/'queue/zoned').write_text('none')
            scsi=root/'class/scsi_device';scsi.mkdir(parents=True);(scsi/device.name).symlink_to(device)
            sas=root/'class/sas_device';sas.mkdir(parents=True);(sas/endpoint.name).symlink_to(cls)
            self.assertEqual(p.inspect_topology(D,sysroot=root).port_naa,PORT)
            alias=block.parent/'sdy';alias.mkdir();(alias/'device').symlink_to(device)
            with self.assertRaises(PermissionError):p.inspect_topology(D,sysroot=root)
            (alias/'device').unlink();alias.rmdir()
            (scsi/'0:0:1:1').mkdir()
            with self.assertRaises(PermissionError):p.inspect_topology(D,sysroot=root)
