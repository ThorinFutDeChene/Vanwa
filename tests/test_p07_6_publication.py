"""Qualification of the certificate path using only inert regular files."""
import sys
import tempfile
import unittest
import errno
import queue
from pathlib import Path
from datetime import date, datetime, timezone
from unittest.mock import patch, Mock
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from storage_guard import StorageGuard
from report_schema import create_report, serialize_report
from operation_report import OperationReport, record_operation, retry_operation_export
from recap_bridge import build_support
from recap_schema import create_recap
from recap_detail import build_recap_sections
from core import Disk, fixtures
from ui import App
from batch_control import BatchControl
from report_storage import load_report

class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'certificat'
        self.guard = StorageGuard.capture(self.root)
        self.today = date(2026, 12, 27)
        self.day = self.root / str(self.today)

    def test_exact_atomic_path_and_existing_documents_preserved(self):
        self.day.mkdir(); old=self.day/'old.json'; old.write_bytes(b'old')
        self.assertTrue(self.guard.qualify_publication(self.today))
        self.assertEqual(list(self.day.iterdir()), [old])
        self.assertEqual(old.read_bytes(), b'old')

    def test_atomic_publish_unsupported_fails_closed(self):
        with patch('document_storage.publish_noreplace', side_effect=OSError(errno.EOPNOTSUPP, 'unsupported')):
            with self.assertRaises(OSError): self.guard.qualify_publication(self.today)
        self.assertEqual(list(self.day.iterdir()), [])

    def test_readback_failure_fails_closed(self):
        with patch('document_storage.read_regular_at', return_value=b'wrong'):
            with self.assertRaises(OSError): self.guard.qualify_publication(self.today)
        self.assertEqual(list(self.day.iterdir()), [])

    def test_date_symlink_refused(self):
        outside=Path(self.temp.name)/'outside'; outside.mkdir(); self.day.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(OSError): self.guard.qualify_publication(self.today)
        self.assertEqual(list(outside.iterdir()), [])

    def test_cleanup_failure_blocks_qualification(self):
        with patch('storage_guard.unlink_owned_at', return_value=False):
            with self.assertRaises(OSError): self.guard.qualify_publication(self.today)
        files=list(self.day.iterdir()); self.assertEqual(len(files),1)
        self.assertTrue(files[0].name.startswith('.vanwa-qualification-'))
        self.assertIn(b'vanwa.storage_probe', files[0].read_bytes())

    def test_physical_recap_labels_match_measured_result(self):
        now=datetime.now(timezone.utc); host={'Marque':'Test','Modèle':'Test','N° de série':'TEST-HOST'}; supports=[]
        for i in range(2):
            disk=Disk(f'/dev/fake{i}', 'Test','Fictif',f'TEST-{i}',8192,'HDD','sata',f'8:{i}')
            data={'capacity':8192,'written':8192,'verified':8192,'write_errors':0,'sync_errors':0,'verification_errors':0,'elapsed':2.,'state':'completed','detail':'Mesures fictives'}
            report=create_report(disk,None,host,now,now,'Ecrasement integral + lecture de controle','SUCCÈS',data['detail'],physical_metrics=data)
            output=OperationReport('SUCCÈS',data['detail'],report['operation']['method'],Path(report['report_id']+'.json'),payload=serialize_report(report).encode())
            supports.append(build_support(disk,output,None))
        recap=create_recap(supports,now,now,computer=host)
        rows=dict(dict(build_recap_sections(recap))['Bilan technique et documentaire'])
        self.assertEqual(rows['Simulation'],'Non'); self.assertEqual(rows['Effacement physique vérifié'],'Oui')
        self.assertEqual(rows['Traitements réussis'],'2')
        self.assertIn('Méthode physique',dict(build_recap_sections(recap)[-1][1]))

    def test_worker_stops_before_physical_engine_on_failed_preflight(self):
        d=Disk('/dev/fake-test','Test','Fictif','FAKE-HDD',8192,'HDD','sata','8:99')
        a=SimpleNamespace(output=self.root, inventory=True, physical_mode=True, live_shutdown=True,
                          events=queue.Queue(), batch_control=BatchControl())
        guard=Mock(); guard.qualify_publication.side_effect=OSError(errno.EOPNOTSUPP,'unsupported')
        journal=Mock(); journal.finish.return_value=True
        with patch('ui.diag.environment',return_value={}), patch('ui.diag.Journal',return_value=journal), patch('storage_guard.StorageGuard.capture',return_value=guard), patch('live_client.execute') as hdd, patch('live_ssd_client.execute') as ssd:
            App.worker(a,[d],{d.path:None},'','')
        hdd.assert_not_called(); ssd.assert_not_called()
        guard.qualify_publication.assert_called_once()
        self.assertFalse(journal.finish.call_args.args[0])
        self.assertTrue(any(kind=='done' and value.internal_error for kind,value in list(a.events.queue)))

    def test_report_export_retry_preserves_v3_host_and_result(self):
        disk=fixtures()[0]; now=datetime.now(timezone.utc)
        host={'Marque':'Test','Modèle':'Test','N° de série':'HOST-RETRY'}
        with patch('operation_report.save_report',side_effect=OSError('inert storage failure')):
            result=record_operation(self.root,disk,None,host,now,now,'SIMULATION','Fictif')
        self.assertTrue(result.recoverable); self.assertFalse(result.exported)
        self.assertEqual(result.technical_result,'SIMULATION')
        recovered=retry_operation_export(self.root,result)
        self.assertTrue(recovered.exported)
        self.assertEqual(recovered.payload,result.payload)
        self.assertEqual(load_report(recovered.path)['computer'],host)
