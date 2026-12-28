"""CLEAR preflight qualification, only synthetic identify/lsblk/sysfs fixtures."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
from dataclasses import replace

from ata import parse_identify
from core import Disk
import ata_clear_preflight as clear
from native_methods import ATA_CLEAR_METHOD


DISK=Disk("/dev/sdb","ATA","SYNTHETIC SATA SSD","TEST-ATA-SSD",8192,"SSD","sata","8:16",
          "Commande native non qualifiée")
SECURITY="""Security:
        supported
        not enabled
        not locked
        frozen
        not expired: security count
        supported: enhanced erase
"""
WORDS_CAPACITY=DISK.size//512
GEOMETRY=(DISK.major_minor,DISK.size,512)
FD=8


def insert_ascii(words,start,length,value):
    raw=value.encode("ascii").ljust(length*2,b" ")
    words[start:start+length]=[raw[i]<<8|raw[i+1] for i in range(0,len(raw),2)]


def words_fixture(*, hpa=True,dco=False,amac=False,frozen=True,sector=512,capacity=DISK.size):
    words=[0]*256
    words[0]=0x0040
    words[2]=0xc837
    words[49]=0x0200
    words[59]=0x0108
    words[80]=0x07f0
    words[82]=2|(0x400 if hpa else 0)
    words[83]=0x4400|(0x800 if dco else 0)
    words[86]=0x8000
    words[87]=0x4000
    words[106]=0x4000|(0x1000 if sector!=512 else 0)
    if sector!=512:
        words[117]=sector//2
    words[119]=0x4000|(0x100 if amac else 0)
    words[128]=0x21|(8 if frozen else 0)
    words[217]=1
    count=capacity//sector
    for i in range(4):
        words[100+i]=(count>>(i*16))&0xffff
    insert_ascii(words,10,10,DISK.serial)
    insert_ascii(words,27,20,DISK.model)
    insert_ascii(words,23,4,"FAKE0001")
    return words


def raw(words):
    return "\n/proc/self/fd/8:\n\n"+"\n".join(
        " ".join(f"{word:04x}" for word in words[i:i+8]) for i in range(0,256,8))+"\n"


class IdentifyTests(unittest.TestCase):
    def checked(self,words=None,text=SECURITY,sector=512,capacity=DISK.size):
        return clear.validate_words(words or words_fixture(),parse_identify(text),DISK,capacity,sector)

    def test_exact_raw_parse_with_optional_heading(self):
        words=words_fixture()
        self.assertEqual(clear.read_words(raw(words),"/proc/self/fd/8"),tuple(words))
        self.assertEqual(clear.read_words(raw(words).split(":",1)[1],"/proc/self/fd/8"),tuple(words))
        for bad in (raw(words)[:-8],raw(words).replace("/proc/self/fd/8","/dev/other"),
                    raw(words)+"0000\n",raw(words).replace("0040","xxxx",1)):
            with self.assertRaises(PermissionError):
                clear.read_words(bad,"/proc/self/fd/8")
        words[255]=0xa5
        with self.assertRaises(PermissionError):
            clear.read_words(raw(words),"/proc/self/fd/8")

    def test_frozen_valid_identity_and_no_sanitize(self):
        result=self.checked()
        self.assertTrue(result.hpa)
        self.assertFalse(result.dco)
        self.assertFalse(result.amac)
        self.assertEqual(result.capacity,DISK.size)
        self.assertEqual(result.sector,512)

    def test_native_still_available_or_unsafe_security_refused(self):
        for text in (SECURITY.replace("        frozen","        not frozen"),
                     SECURITY.replace("not locked","locked"),
                     SECURITY.replace("not enabled","enabled"),
                     SECURITY.replace("not expired","expired"),
                     SECURITY.replace("not expired: security count",""),
                     SECURITY.replace("not frozen","frozen")+"        not frozen\n",
                     SECURITY+"        SANITIZE feature set\n"):
            with self.subTest(text=text):
                with self.assertRaises(PermissionError):
                    self.checked(text=text)
        words=words_fixture()
        words[59]|=0x1000
        with self.assertRaises(PermissionError):
            self.checked(words=words)
        words[59]=0x8000
        with self.assertRaises(PermissionError):
            self.checked(words=words)

    def test_no_native_methods_explicit_security_not_supported_can_clear(self):
        words=words_fixture(frozen=False)
        words[82]&=~2
        words[128]=0
        text=SECURITY.replace("        supported\n","        not supported\n").replace(
            "        frozen","        not frozen").replace("supported: enhanced erase","not supported: enhanced erase")
        result=self.checked(words,text)
        self.assertEqual(result.security_word,0)

    def test_identity_geometry_or_feature_words_invalid(self):
        for index,value in ((83,0xffff),(87,0),(86,0),(119,0),(217,7200),
                            (100,15),(106,0),(0,0x8000),(128,0),(2,0x37c8)):
            words=words_fixture()
            words[index]=value
            with self.subTest(index=index):
                with self.assertRaises(PermissionError):
                    self.checked(words)
        words=words_fixture()
        insert_ascii(words,10,10,"OTHER")
        with self.assertRaises(PermissionError):
            self.checked(words)
        words=words_fixture()
        insert_ascii(words,27,20,"OTHER MODEL")
        with self.assertRaises(PermissionError):
            self.checked(words)
        words=words_fixture(sector=4096)
        self.assertEqual(self.checked(words,sector=4096).sector,4096)
        with self.assertRaises(PermissionError):
            self.checked(words,sector=512)

    def evidence(self,words,**queries):
        fake={"-I":SECURITY,"--Istdout":raw(words),**queries}
        with patch.object(clear,"read_query",side_effect=lambda fd,disk,option:fake[option]) as query:
            result=clear.inspect_capacity(FD,DISK,GEOMETRY)
        return result[1],[c.args[2] for c in query.call_args_list]

    def test_hpa_dco_absence_evidence_without_unsupported_command(self):
        result, calls=self.evidence(words_fixture(hpa=False))
        self.assertEqual(calls,["-I","--Istdout"])
        self.assertEqual(result["dco_basis"],"valid_identify_not_advertised")
        self.assertEqual(result["hpa_basis"],"valid_identify_not_advertised")
        self.assertEqual(result["real_sectors"],WORDS_CAPACITY)

    def test_hpa_amac_dco_when_advertised_require_actual_read(self):
        for hpa,amac in ((True,False),(False,True)):
            words=words_fixture(hpa=hpa,amac=amac,dco=True)
            result,calls=self.evidence(words,**{"-N":"max sectors = 16/16, HPA is disabled",
                                                "--dco-identify":"Real max sectors: 16"})
            self.assertEqual(calls,["-I","--Istdout","-N","--dco-identify"])
            self.assertEqual(result["real_sectors"],16)
        with self.assertRaises(PermissionError):
            self.evidence(words_fixture(dco=True),**{"-N":"max sectors = 16/16","--dco-identify":"unsupported"})
        with self.assertRaises(PermissionError):
            self.evidence(words_fixture(),**{"-N":"max sectors = 16/17"})
        with self.assertRaises(PermissionError):
            self.evidence(words_fixture(dco=True),**{"-N":"max sectors = 16/16","--dco-identify":"Real max sectors: 17"})
        with self.assertRaises(PermissionError):
            self.evidence(words_fixture(dco=True),**{"-N":"max sectors = 16/16","--dco-identify":"Real max sectors: 16\nDCO checksum FAILED"})
        with self.assertRaises(PermissionError):
            self.evidence(words_fixture(),**{"-N":"max sectors = 16/16\nmax sectors = 16/16"})

    def test_query_absolute_whitelist_never_sends_native_or_power_command(self):
        with patch.object(clear.subprocess,"run") as runner, patch.object(clear,"verify_path"),patch.object(clear,"inspect_descriptor"):
            with self.assertRaises(PermissionError):
                clear.read_query(FD,DISK,"--security-set-pass")
            runner.assert_not_called()
            runner.return_value=Mock(returncode=0,stdout="read",stderr="")
            self.assertEqual(clear.read_query(FD,DISK,"-I"),"read")
            self.assertEqual(runner.call_args.args[0],["/usr/sbin/hdparm","-I","/proc/self/fd/8"])
            runner.return_value=Mock(returncode=0,stdout="read",stderr="uncertain")
            with self.assertRaises(PermissionError):
                clear.read_query(FD,DISK,"-I")


class TopologyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.sys=self.root/"devblock"
        self.sys.mkdir()
        self.node=self.root/"ata1"/"block"/"sdb"
        self.node.mkdir(parents=True)
        for parent,major in ((self.node,"8:16"),(self.node/"sdb1","8:17")):
            parent.mkdir(exist_ok=True)
            (parent/"dev").write_text(major)
            (parent/"holders").mkdir()
            (self.sys/major).symlink_to(parent)
        (self.node/"ro").write_text("0")
        (self.node/"wwid").write_text("naa.fixture")
        self.child={"type":"part","maj:min":"8:17","mountpoints":[]}
        self.raw={"blockdevices":[{"type":"disk","serial":DISK.serial,"maj:min":"8:16",
                                      "children":[self.child],"mountpoints":[]}]}
        patches=(patch.object(clear,"SYS_BLOCK",self.sys),
                 patch.object(clear,"run",side_effect=lambda *_:json.dumps(self.raw)),
                 patch.object(clear,"inspect_tree",return_value=[DISK]))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_stable_topology_and_holder_mount_changes_refused(self):
        node,ids=clear.current_topology(DISK)
        self.assertEqual(node,str(self.node))
        self.assertEqual(ids,("naa.fixture",""))
        (self.node/"sdb1"/"holders"/"dm-fixture").touch()
        with self.assertRaises(PermissionError):
            clear.current_topology(DISK)
        (self.node/"sdb1"/"holders"/"dm-fixture").unlink()
        self.child["mountpoints"]=["/some-mount"]
        with self.assertRaises(PermissionError):
            clear.current_topology(DISK)

    def test_duplicate_serial_even_hidden_and_duplicate_wwid(self):
        other=self.root/"ata2"/"block"/"sdc"
        other.mkdir(parents=True)
        (self.sys/"8:32").symlink_to(other)
        self.raw["blockdevices"].append({"type":"disk","serial":DISK.serial,"maj:min":"8:32"})
        with self.assertRaises(PermissionError):
            clear.current_topology(DISK)
        self.raw["blockdevices"][-1]["serial"]="OTHER"
        (other/"wwid").write_text("naa.fixture")
        with self.assertRaises(PermissionError):
            clear.current_topology(DISK)

    def test_readonly_and_protected_inventory(self):
        (self.node/"ro").write_text("1")
        with self.assertRaises(PermissionError):
            clear.current_topology(DISK)
        (self.node/"ro").write_text("0")
        with patch.object(clear,"inspect_tree",return_value=[replace(DISK,blocked="USB protégé")]):
            with self.assertRaises(PermissionError):
                clear.current_topology(DISK)
        with patch.object(clear,"inspect_tree",return_value=[]):
            with self.assertRaises(PermissionError):
                clear.current_topology(DISK)

    def test_plan_hash_changes_with_topology_or_geometry(self):
        ident=IdentifyTests().checked()
        with patch.object(clear,"check_target"),patch.object(clear,"inspect_capacity",return_value=(ident,{"capacity":DISK.size})):
            plan,_=clear.collect_plan(FD,DISK,GEOMETRY,("/first",("wwid",)))
            same,_=clear.collect_plan(FD,DISK,GEOMETRY,("/first",("wwid",)))
            changed,_=clear.collect_plan(FD,DISK,GEOMETRY,("/other",("wwid",)))
        self.assertEqual(plan,same)
        self.assertEqual(plan.method,ATA_CLEAR_METHOD)
        self.assertRegex(plan.identity_evidence,r"^[0-9a-f]{64}$")
        self.assertNotEqual(plan,changed)

    def test_prepare_opens_readonly_exclusive_never_write(self):
        plan=clear.ATAClearPlan(DISK.path,DISK.major_minor,DISK.serial,DISK.size,ATA_CLEAR_METHOD,512,"a"*64)
        with patch.object(clear.os,"geteuid",return_value=0),patch.object(clear,"live_environment",return_value=True),              patch.object(clear,"authorize_probe"),patch.object(clear,"inspect_descriptor",return_value=GEOMETRY),              patch.object(clear,"collect_plan",return_value=(plan,{})),              patch.object(clear.os,"open",return_value=FD) as opened,patch.object(clear.os,"close") as closed:
            self.assertEqual(clear.prepare_clear(DISK),plan)
            flags=opened.call_args.args[1]
            self.assertEqual(flags & os.O_ACCMODE,os.O_RDONLY)
            self.assertTrue(flags & os.O_EXCL)
            self.assertTrue(flags & os.O_NOFOLLOW)
            closed.assert_called_once_with(FD)


if __name__=="__main__":
    unittest.main()
