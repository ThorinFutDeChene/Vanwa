import sys, unittest, io
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from core import fixtures, hdd_recipe, overwrite_verify
class HDDRecipe(unittest.TestCase):
    def test_recipe(self):
        events=[]
        result=hdd_recipe(fixtures()[1],lambda p,s:events.append(p))
        self.assertIn('32 Mio',result)
        self.assertEqual(events[0],0)
        self.assertEqual(events[-1],100)
        self.assertEqual(events,sorted(events))
    def test_cancel(self):
        with self.assertRaises(InterruptedError): hdd_recipe(fixtures()[1],lambda *_:None,lambda:True)
    def test_reject_usb(self):
        with self.assertRaises(RuntimeError): hdd_recipe(fixtures()[-1],lambda *_:None)
    def test_reject_ssd(self):
        with self.assertRaises(RuntimeError): hdd_recipe(fixtures()[2],lambda *_:None)
    def test_invalid_size(self):
        with self.assertRaises(ValueError): overwrite_verify(io.BytesIO(),0,lambda *_:None)
    def test_invalid_chunk(self):
        with self.assertRaises(ValueError): overwrite_verify(io.BytesIO(),1,lambda *_:None,0)
