import copy
from datetime import datetime,timezone,timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

from core import Disk
from report_schema import create_report,serialize_report,deserialize_report
from report_detail import build_sections,document_disclaimer
from recap_detail import build_recap_sections
from recap_schema import create_recap
from recap_bridge import build_support
from operation_report import record_operation,confirm_physical_report_before_cleanup
from physical_result import PhysicalResult
from native_report import physical_proof_rows
from storage_guard import StorageGuard
from manager import export_pdf
from pypdf import PdfReader

HDD=Disk('/dev/sdb','Fixture','HDD','TEST-HDD',8192,'HDD','sata','8:16')
NVME=Disk('/dev/nvme0n1','Fixture','NVME','TEST-NVME',8192,'NVMe','nvme','259:0')
NATIVE=PhysicalResult('NVMe','NVMe Sanitize Crypto Erase',8192,'completed',2,0,True,
                      'Native sanitize status confirmed',None,None,'fixture')
METRICS=dict(capacity=8192,written=8192,verified=8192,
             write_errors=0,sync_errors=0,verification_errors=0,elapsed=2,state='completed',detail='fixture')


class ProofTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name)/'certificat'
        self.start=datetime.now(timezone.utc);self.end=self.start+timedelta(seconds=2)

    def test_hdd_clear_measured_not_purge_and_historical_roundtrip(self):
        doc=create_report(HDD,False,{},self.start,self.end,'Ecrasement intégral','SUCCÈS','fixture',physical_metrics=METRICS)
        before=serialize_report(doc)
        row=dict(dict(build_sections(doc))['Assainissement logique CLEAR — preuves et limites'])
        self.assertEqual(row['Niveau attesté'],'CLEAR')
        self.assertEqual(row['Octets relus et vérifiés'],'8192')
        self.assertIn('Aucune garantie PURGE',row['Limites'])
        self.assertIn('CLEAR',document_disclaimer(doc))
        self.assertEqual(serialize_report(doc),before)
        self.assertEqual(deserialize_report(before),doc)

    def test_native_completion_is_not_normalized_purge_and_bytes_not_invented(self):
        doc=create_report(NVME,False,{},self.start,self.end,NATIVE.method,'SUCCÈS','fixture',native_metrics=NATIVE.to_dict())
        before=serialize_report(doc)
        row=dict(dict(build_sections(doc))['Achèvement natif — preuves et limites'])
        self.assertIn('non classé',row['Niveau attesté'])
        self.assertIn('Aucune attestation PURGE',row['Limites'])
        self.assertEqual(row['Octets écrits'],'Non mesuré par le moteur natif')
        self.assertIn('aucune attestation PURGE',document_disclaimer(doc))
        self.assertEqual(serialize_report(doc),before)

    def test_partial_hdd_never_attests_clear(self):
        data=METRICS|{'state':'failed','written':4096,'verified':0,'write_errors':1}
        row=dict(physical_proof_rows(hdd_data=data,capacity=8192))
        self.assertIn('Non attesté',row['Niveau attesté'])
        self.assertEqual(row['Octets écrits'],4096)
        self.assertEqual(row['Octets relus et vérifiés'],0)

    def test_report_and_recap_pdf_preserve_source(self):
        a=record_operation(self.root,HDD,False,{},self.start,self.end,'SUCCÈS','fixture',physical_metrics=METRICS)
        b=record_operation(self.root,NVME,False,{},self.start,self.end,'SUCCÈS','fixture',native_metrics=NATIVE.to_dict())
        self.assertTrue(a.exported,a.export_error);self.assertTrue(b.exported,b.export_error)
        recap=create_recap([build_support(HDD,a,False),build_support(NVME,b,False)],self.start,self.end)
        sections=str(build_recap_sections(recap))
        self.assertIn('CLEAR',sections);self.assertIn('niveau normalisé non classé',sections)
        self.assertIn('aucune attestation PURGE globale',document_disclaimer(recap))
        for outcome,expected in [(a,'CLEAR'),(b,'niveau normalisé non classé')]:
            before=outcome.path.read_bytes()
            pdf=self.root.parent/(outcome.path.stem+'.pdf')
            export_pdf(outcome.path,pdf,{'nom':'Fixture'},self.root)
            text=' '.join(page.extract_text() for page in PdfReader(pdf).pages)
            self.assertIn(expected,text)
            self.assertEqual(outcome.path.read_bytes(),before)

    def test_pdf_digest_uses_same_snapshot_as_rendered_content(self):
        import hashlib
        out=record_operation(self.root,HDD,False,{},self.start,self.end,'SUCCÈS','fixture',physical_metrics=METRICS)
        old=out.path.read_bytes()
        from manager import build_sections as real_sections
        def sections(doc):
            # Simulate the removable file changing after validated snapshot.
            out.path.write_bytes(old+b' ')
            return real_sections(doc)
        pdf=self.root.parent/'snapshot.pdf'
        with patch('manager.build_sections',side_effect=sections):
            export_pdf(out.path,pdf,{'nom':'Fixture'},self.root)
        text=' '.join(page.extract_text() for page in PdfReader(pdf).pages)
        self.assertIn(hashlib.sha256(old).hexdigest(),text.replace('\n',''))
        self.assertNotIn(hashlib.sha256(old+b' ').hexdigest(),text.replace('\n',''))
        self.assertEqual(out.path.read_bytes(),old+b' ')

    def test_durable_cleanup_check_requires_same_exact_report(self):
        guard=StorageGuard.capture(self.root)
        out=record_operation(self.root,HDD,False,{},self.start,self.end,'SUCCÈS','fixture',
                             storage_guard=guard,physical_metrics=METRICS)
        self.assertTrue(out.exported,out.export_error)
        report_id=confirm_physical_report_before_cleanup(out,guard)
        self.assertEqual(report_id,out.report_id)
        original=out.path.read_bytes()
        out.path.write_bytes(original+b' ')
        with self.assertRaises((ValueError,OSError)):confirm_physical_report_before_cleanup(out,guard)
        self.assertEqual(out.path.read_bytes(),original+b' ')
        out.path.write_bytes(original)
        # Re-read failure never authorizes cleanup.
        with patch('operation_report.confirm_existing_report',side_effect=OSError('fixture')):
            with self.assertRaises(OSError):confirm_physical_report_before_cleanup(out,guard)
        out.path.unlink()
        with self.assertRaises(OSError):confirm_physical_report_before_cleanup(out,guard)

    def test_actual_ui_worker_retains_journal_if_final_report_readback_fails(self):
        import queue
        from types import SimpleNamespace
        from ui import App
        from batch_control import BatchControl
        from diagnostic_view import entries
        from test_p08_7_adaptive_ui import DISK,HOST,RESULT,PLAN,FROZEN
        app=SimpleNamespace(output=self.root,inventory=True,physical_mode=True,
                            events=queue.Queue(),batch_control=BatchControl(),
                            root=SimpleNamespace(after=lambda ms,fn:fn()))
        def engine(disk,confirm,progress,cancelled,requested_method=None):
            if requested_method is None:raise FROZEN
            if not confirm(PLAN):return None
            return RESULT
        with patch("ui.capture_identity",return_value=HOST), \
                patch("live_ssd_client.execute",side_effect=engine), \
                patch("ui.ask_clear_offer",return_value=True), \
                patch("ui.ask_clear_plan",return_value=True), \
                patch("ui.diag.environment",return_value={}), \
                patch("ui.diag.runtime_snapshot",return_value={}), \
                patch("ui.diag.power_snapshot",return_value={}), \
                patch("operation_report.confirm_physical_report_before_cleanup",side_effect=OSError("fixture final storage failure")):
            App.worker(app,[DISK],{DISK.path:None},"","")
        final=[v for k,v in app.events.queue if k=="done"][0]
        self.assertIn("Rapport physique final non confirmé",final.internal_error)
        files=entries(self.root.parent)
        self.assertEqual(len(files),1)
        self.assertIn('"retained":true',files[0].read_text())
        self.assertIn('certificate.final_readback',files[0].read_text())

    def test_erasure_not_verified_or_simulation_never_cleanup_as_physical(self):
        guard=StorageGuard.capture(self.root)
        outcome=record_operation(self.root,HDD,False,{},self.start,self.end,'SIMULATION','fixture',
                                storage_guard=guard)
        self.assertTrue(outcome.exported)
        with self.assertRaises(ValueError):confirm_physical_report_before_cleanup(outcome,guard)

if __name__=='__main__':unittest.main()
