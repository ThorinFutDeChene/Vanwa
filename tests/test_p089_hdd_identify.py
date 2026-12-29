"""Synthetic ATA IDENTIFY only, no device or native command execution."""
import unittest
from unittest.mock import patch, call
from core import Disk
from hdd_identify import inspect_words
from hdd_preflight import read_capacity, verify_hdd_capacity

DISK=Disk('/dev/sdb','ATA','SYNTHETIC SATA HDD','TEST-HDD-001',51200,'HDD','sata','8:16')
G=(DISK.major_minor,DISK.size,512)

def insert(words,start,length,value):
    b=value.encode('ascii').ljust(length*2,b' ')
    words[start:start+length]=[b[i]<<8|b[i+1] for i in range(0,len(b),2)]

def fixture(*,hpa=False,amac=False,dco=False,sanitize=False):
    w=[0]*256; w[0]=0x40; w[49]=0x200; w[59]=0x100|(0x1000 if sanitize else 0)
    w[80]=0x1f00; w[82]=2|(0x400 if hpa else 0); w[83]=0x4400|(0x800 if dco else 0)
    w[86]=0x8000; w[87]=0x4000; w[106]=0x4000; w[119]=0x4000|(0x100 if amac else 0)
    w[128]=9; w[217]=7200; w[100]=DISK.size//512
    insert(w,10,10,DISK.serial); insert(w,27,20,DISK.model); insert(w,23,4,'FAKE0001')
    return w

class HDDModernCapacityTests(unittest.TestCase):
    def run_capacity(self,words,replies=()):
        with patch('hdd_preflight.verify_hdd_target',return_value=G), \
             patch('hdd_preflight.identify_query',return_value=words), \
             patch('hdd_preflight.query',side_effect=list(replies)) as q:
            evidence=read_capacity(99,DISK)
            return evidence,q.call_args_list
    def test_modern_absence_is_positive_and_skips_unsupported_queries(self):
        e,calls=self.run_capacity(fixture())
        self.assertEqual(calls,[])
        self.assertEqual(e['visible_sectors'],100)
        self.assertEqual(e['hpa_basis'],'valid_identify_not_advertised')
        self.assertEqual(e['dco_basis'],'valid_identify_not_advertised')
    def test_hpa_amac_positive_requires_max_query(self):
        for flags in ({'hpa':True},{'amac':True}):
            with self.subTest(flags=flags):
                e,calls=self.run_capacity(fixture(**flags),['max sectors = 100/100'])
                self.assertEqual(calls,[call(99,'-N')]); self.assertEqual(e['native_sectors'],100)
    def test_dco_positive_requires_dco_query(self):
        e,calls=self.run_capacity(fixture(dco=True),['Real max sectors: 100'])
        self.assertEqual(calls,[call(99,'--dco-identify')]); self.assertEqual(e['real_sectors'],100)
    def test_hidden_area_refuses(self):
        for w,reply in [(fixture(hpa=True),['max sectors = 100/101']), (fixture(amac=True),['max sectors = 100/101']), (fixture(dco=True),['Real max sectors: 101'])]:
            with self.assertRaises(PermissionError): self.run_capacity(w,reply)
    def test_advertised_feature_failure_no_fallback(self):
        with self.assertRaises(OSError): self.run_capacity(fixture(dco=True),[OSError('fixture')])
    def test_unknown_raw_requires_both_positive(self):
        for words in (None,fixture()):
            if words is not None: words[119]=0
            e,calls=self.run_capacity(words,['max sectors = 100/100','Real max sectors: 100'])
            self.assertEqual(calls,[call(99,'-N'),call(99,'--dco-identify')]); self.assertEqual(e['identify_basis'],'legacy_two_positive_queries')
    def test_raw_contradictions_refuse(self):
        for word,value in [(217,1),(0,0x80),(100,101),(106,0x5000),(85,0x400),(86,0x8800),(69,0x1000),(128,7)]:
            with self.subTest(word=word):
                w=fixture();w[word]=value
                with self.assertRaises(PermissionError): self.run_capacity(w)
    def test_serial_mismatch_not_legacy(self):
        w=fixture();insert(w,10,10,'OTHER')
        with self.assertRaises(PermissionError): self.run_capacity(w)
    def test_sanitize_positive_must_be_idle(self):
        e,calls=self.run_capacity(fixture(sanitize=True),['State: SD0 Sanitize Idle'])
        self.assertEqual(calls,[call(99,'--sanitize-status')]);self.assertEqual(e['sanitize_basis'],'idle_read')
        for state in ('SD1','SD2','SD3','SD4','unknown'):
            with self.assertRaises(PermissionError):self.run_capacity(fixture(sanitize=True),[f'State: {state}'])
    def test_final_proof_downgrade_refuses(self):
        initial,_=self.run_capacity(fixture())
        with patch('hdd_preflight.verify_hdd_target',return_value=G),patch('hdd_preflight.identify_query',return_value=None),patch('hdd_preflight.query',side_effect=['max sectors = 100/100','Real max sectors: 100']):
            with self.assertRaises(PermissionError): verify_hdd_capacity(99,DISK,initial)

    def test_feature_evidence_changes_during_preflight(self):
        with patch('hdd_preflight.verify_hdd_target',return_value=G),\
             patch('hdd_preflight.identify_query',side_effect=[fixture(),fixture(hpa=True)]),\
             patch('hdd_preflight.query') as q:
            with self.assertRaises(PermissionError): read_capacity(99,DISK)
            q.assert_not_called()

    def test_incomplete_sanitize_announcement_not_legacy_fallback(self):
        w=fixture(sanitize=True); w[119]=0
        with self.assertRaises(PermissionError): self.run_capacity(w)

    def test_native_inquiry_stderr_refused(self):
        from subprocess import CompletedProcess
        from hdd_preflight import query
        with patch('hdd_preflight.subprocess.run',return_value=CompletedProcess([],0,'State: SD0','Warning')):
            with self.assertRaises(PermissionError): query(99,'--sanitize-status')

    def test_raw_success_with_stderr_refuses_instead_of_legacy(self):
        from subprocess import CompletedProcess
        from hdd_preflight import identify_query
        with patch('hdd_preflight.subprocess.run',return_value=CompletedProcess([],0,'raw','Warning')):
            with self.assertRaises(PermissionError): identify_query(99)
