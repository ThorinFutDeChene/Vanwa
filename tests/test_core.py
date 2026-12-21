import io, json, tempfile, unittest, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from core import *
from certificates import generate, summary, validate_destination
from ui import radial_image
from PIL import Image
from pypdf import PdfReader

class Tests(unittest.TestCase):
    def test_write_and_read(self):
        s=io.BytesIO(b"x"*101); numbers=[]
        overwrite_verify(s,101,lambda p,_: numbers.append(p),16)
        self.assertEqual(s.getvalue(),b"\0"*101)
        self.assertEqual(numbers[-1],100)
        self.assertEqual(numbers,sorted(numbers))
    def test_short_write(self):
        class Bad(io.BytesIO):
            def write(self,x): return 0
        with self.assertRaises(IOError): overwrite_verify(Bad(b"x"*5),5,lambda *_:None)
    def test_bad_read(self):
        class Bad(io.BytesIO):
            def read(self,n): return b"x"*n
        with self.assertRaises(IOError): overwrite_verify(Bad(b"x"*5),5,lambda *_:None)
    def test_usb(self):
        d=fixtures()[-1]
        with self.assertRaises(RuntimeError): simulated(d,lambda *_:None)
    def test_discovery_blocks(self):
        n={"type":"disk","path":"/dev/test","kname":"test","tran":"usb","size":1000,"serial":"x","ro":False,"rm":True,"rota":False,"maj:min":"0:4","children":[{"type":"part","mountpoints":["/"]}]}
        d=inspect_tree({"blockdevices":[n]})[0]
        self.assertIn("USB protégé",d.blocked); self.assertIn("Monté",d.blocked)
    def test_empty_serial(self):
        d=inspect_tree({"blockdevices":[{"type":"disk","path":"/dev/test","size":1000,"tran":"sata","rota":True,"maj:min":"0:4"}]})[0]
        self.assertIn("Identité incomplète",d.blocked)
    def test_radial(self):
        logo=Image.open(Path(__file__).resolve().parents[1]/"app/assets/thorinux_logo.png")
        a=radial_image(logo,0,200); b=radial_image(logo,100,200); c=radial_image(logo,50,200)
        self.assertNotEqual(a.tobytes(),b.tobytes()); self.assertNotEqual(c.tobytes(),b.tobytes())
        self.assertEqual(a.getchannel("A").tobytes(),b.getchannel("A").tobytes())
    def test_pdf(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"certificat"; start=now()
            a=generate(root,fixtures()[0],True,{"Marque":"PC-TEST","Modèle":"PC-EXEMPLE","N° de série":"PC-SERIAL"},start,now(),"SIMULATION","Aucun octet écrit")
            b=generate(root,fixtures()[1],False,{"Marque":"PC-TEST"},start,now(),"SIMULATION","Aucun octet écrit")
            def contents(p): return "\n".join(page.extract_text() for page in PdfReader(p).pages)
            self.assertIn("PC-SERIAL",contents(a)); self.assertNotIn("PC-TEST",contents(b)); self.assertIn("NON VALABLE",contents(a)); self.assertIn("DEMO-NVME-01",contents(a))
            self.assertNotEqual(a,b); self.assertEqual(len(PdfReader(a).pages),1)
            c=summary(root,[(fixtures()[0],"SIMULATION",a),(fixtures()[1],"SIMULATION",b)])
            self.assertIn("DEMO-HDD-02",contents(c))
            self.assertTrue(all(x.suffix==".pdf" for x in root.glob("*/*")))
    def test_unique(self): self.assertEqual(len({new_id() for _ in range(1000)}),1000)
if __name__=="__main__": unittest.main()
