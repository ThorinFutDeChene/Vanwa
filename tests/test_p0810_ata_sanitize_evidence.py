"""Synthetic raw evidence and status; no real media or native start commands."""
import unittest
from dataclasses import replace
from subprocess import CompletedProcess
from unittest.mock import Mock
from ata import ATACapabilities
from core import Disk
from ata_sanitize_evidence import collect, confirm_raw
from ssd_preflight_error import SSDPreflightBlocked

DISK=Disk('/dev/sdb','ATA','SYNTHETIC SATA SSD','TEST-SANITIZE',51200,'SSD','sata','8:16')
G=(DISK.major_minor,DISK.size,512)
CAPS=ATACapabilities(security_supported=True,security_known=True,
  security_count_expired=False,sanitize_supported=True,block_erase=True)

def insert(words,start,length,value):
    b=value.encode('ascii').ljust(length*2,b' ')
    words[start:start+length]=[b[i]<<8|b[i+1] for i in range(0,len(b),2)]

def words(*,frozen=False):
    w=[0]*256; w[0]=0x40;w[49]=0x200;w[59]=0x9100;w[80]=0x1f00
    w[82]=2;w[83]=0x4400;w[87]=0x4000;w[106]=0x4000;w[128]=1|(8 if frozen else 0)
    w[100]=DISK.size//512;w[217]=1
    insert(w,10,10,DISK.serial);insert(w,27,20,DISK.model);insert(w,23,4,'TEST0001')
    return w

def raw(w):
    return '\n'.join(' '.join(f'{v:04x}' for v in w[i:i+8]) for i in range(0,256,8))+'\n'

def result(text,rc=0,stderr=''):
    return CompletedProcess([],rc,text,stderr)

class EvidenceTests(unittest.TestCase):
    def run_collect(self,*,caps=CAPS,initial=None,status='State: SD0 Sanitize Idle',last=None):
        initial=initial or words(frozen=caps.frozen);last=last or initial
        runner=Mock(side_effect=[result(raw(initial)),result(status),result(raw(last))]);check=Mock()
        proof=collect(99,DISK,G,caps,runner=runner,check=check)
        return proof,runner,check
    def test_exact_read_only_gate(self):
        proof,runner,check=self.run_collect()
        self.assertEqual(proof.state,'idle');self.assertEqual(proof.capacity,DISK.size)
        self.assertEqual([x.args[0][1] for x in runner.call_args_list],['--Istdout','--sanitize-status','--Istdout'])
        self.assertTrue(all(x.args[0]==['/usr/sbin/hdparm',x.args[0][1],'/proc/self/fd/99'] and x.kwargs['pass_fds']==(99,) for x in runner.call_args_list))
        self.assertEqual(check.call_count,6)
    def test_security_freeze_can_be_observed_separately_not_authorized(self):
        caps=replace(CAPS,frozen=True)
        proof,_,_=self.run_collect(caps=caps)
        self.assertEqual(proof.state,'idle');self.assertTrue(proof.security_word&8)
        self.assertTrue(caps.blockers)
    def test_non_idle_or_unknown_never_qualifies(self):
        for state in ('SD1','SD2','SD3','SD4','unknown'):
            with self.subTest(state=state), self.assertRaises(SSDPreflightBlocked) as cm:
                self.run_collect(status='State: '+state)
            self.assertEqual(cm.exception.code,'ATA_SANITIZE_NOT_IDLE')
    def test_raw_method_or_geometry_contradictions_refuse(self):
        for index,value in ((59,0x1100),(59,0xD100),(100,101),(217,7200),(128,9)):
            with self.subTest(index=index):
                w=words();w[index]=value
                with self.assertRaises(PermissionError):confirm_raw(w,DISK,G,CAPS)
    def test_changed_evidence_refuses(self):
        last=words();insert(last,23,4,'TEST0002')
        with self.assertRaises(SSDPreflightBlocked) as cm:self.run_collect(last=last)
        self.assertEqual(cm.exception.code,'ATA_SANITIZE_EVIDENCE')
    def test_stderr_or_return_code_not_evidence(self):
        for status in (result('State: SD0',0,'Warning'),result('State: SD0',1)):
            runner=Mock(side_effect=[result(raw(words())),status])
            with self.assertRaises(SSDPreflightBlocked) as cm:collect(99,DISK,G,CAPS,runner=runner,check=Mock())
            self.assertEqual(cm.exception.code,'ATA_SANITIZE_EVIDENCE');self.assertEqual(runner.call_count,2)
