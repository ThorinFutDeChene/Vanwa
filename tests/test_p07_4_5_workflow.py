"""Synthetic GUI approval, new host traceability and backward compatibility."""
import sys
import queue
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from core import fixtures, Disk
from ui import App
from batch_control import BatchControl
from computer_identity import DEMO_IDENTITY, capture_identity, identity_for_support
from report_schema import create_report, validate_report, serialize_report, deserialize_report
from report_storage import load_report
from recap_storage import list_recaps, load_recap
from recap_schema import validate_recap
from report_detail import build_sections
from recap_detail import build_recap_sections
from report_index import build_index
from manager import export_pdf
from pypdf import PdfReader

HOST = {'Marque': 'Marque Test', 'Modèle': 'PC Test', 'N° de série': 'HOST-TEST',
        'UUID système': '12345678-1234-1234-1234-123456789abc'}

class ApprovalTests(unittest.TestCase):
    def app(self, disks, physical=False, selection=('0',)):
        a = Mock()
        a.disks = disks
        a.physical_mode = physical
        a.running = a.shutdown_pending = a.ata_recheck_active = False
        a.last_intervention_result = None
        a.tree.selection.return_value = selection
        a.client.get.return_value = 'Client fictif'
        return a

    def test_simulation_decline_single_prompt(self):
        a = self.app(fixtures(), selection=('0', '1'))
        with patch('ui.validate_destination'), patch('ui.messagebox.askyesno', return_value=False) as ask, patch('ui.threading.Thread') as thread:
            App.confirm(a)
        ask.assert_called_once()
        self.assertIn('aucun effacement physique', ask.call_args.args[1])
        self.assertEqual(ask.call_args.kwargs['default'], 'no')
        thread.assert_not_called()

    def test_physical_decline_single_target_prompt(self):
        d = Disk('/dev/fake-test', 'Fiction', 'TEST', 'FAKE-SERIAL', 8192, 'HDD', 'sata', '8:99')
        a = self.app([d], physical=True)
        with patch('ui.check_sleep_policy', return_value=[]), patch('ui.disable_screen_sleep', return_value=[]), patch('ui.validate_destination'), patch('ui.messagebox.askyesno', return_value=False) as ask, patch('ui.threading.Thread') as thread:
            App.confirm(a)
        ask.assert_called_once()
        self.assertIn('IRRÉVERSIBLE', ask.call_args.args[1])
        self.assertIn(d.serial, ask.call_args.args[1])
        self.assertIn(d.path, ask.call_args.args[1])
        self.assertIn(d.capacity, ask.call_args.args[1])
        thread.assert_not_called()

    def test_unconfirmed_sleep_protection_refuses_physical_start(self):
        d = Disk('/dev/fake-test', 'Fiction', 'TEST', 'FAKE-SERIAL', 8192, 'HDD', 'sata', '8:99')
        a = self.app([d], physical=True)
        with patch('ui.check_sleep_policy', return_value=[{'operation':'sleep.target','error':'not masked'}]), patch('ui.disable_screen_sleep', return_value=[]), patch('ui.messagebox.showerror') as err, patch('ui.messagebox.askyesno') as ask, patch('ui.threading.Thread') as thread:
            App.confirm(a)
        err.assert_called_once(); ask.assert_not_called(); thread.assert_not_called()

    def test_blocked_support_refuses_before_prompt(self):
        a = self.app(fixtures(), physical=True)
        with patch('ui.messagebox.showerror') as err, patch('ui.messagebox.askyesno') as ask, patch('ui.threading.Thread') as thread:
            App.confirm(a)
        err.assert_called_once(); ask.assert_not_called(); thread.assert_not_called()

    def test_accept_launch_passes_unclassified_roles(self):
        disks = fixtures()[:2]
        a = self.app(disks, selection=('0', '1'))
        with patch('ui.validate_destination'), patch('ui.messagebox.askyesno', return_value=True) as ask, patch('ui.threading.Thread') as thread, patch('ui.tk.Label'), patch('ui.ttk.Button'):
            App.confirm(a)
        ask.assert_called_once()
        thread.assert_called_once()
        self.assertEqual(thread.call_args.kwargs['args'][1], {d.path: None for d in disks})
        thread.return_value.start.assert_called_once()

    def test_storage_error_never_starts(self):
        a = self.app(fixtures())
        with patch('ui.validate_destination', side_effect=OSError('inaccessible')), patch('ui.messagebox.showerror') as err, patch('ui.messagebox.askyesno') as ask, patch('ui.threading.Thread') as thread:
            App.confirm(a)
        err.assert_called_once(); ask.assert_not_called(); thread.assert_not_called()

class TraceabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'certificat'
        self.now = datetime.now(timezone.utc)

    def new_report(self, role=None):
        return create_report(fixtures()[0], role, HOST, self.now, self.now, 'Simulation', 'SIMULATION', 'Fictif')

    def test_capture_all_roles_unclassified_once(self):
        probe = Mock(return_value=HOST)
        snapshot = capture_identity(True, {'one': None, 'two': None}, reader=probe)
        probe.assert_called_once_with(); self.assertEqual(snapshot, HOST)
        self.assertEqual(identity_for_support(snapshot, None), HOST)

    def test_schema_roundtrip_and_uuid_not_disk_uuid(self):
        r = self.new_report()
        self.assertEqual(r['schema_version'], 3)
        self.assertIsNone(r['support']['system_disk'])
        self.assertEqual(r['computer'], HOST)
        self.assertEqual(r['technical_metrics']['system_uuid'], {'status': 'unavailable','value': None})
        self.assertEqual(deserialize_report(serialize_report(r)), r)
        sections = {k:dict(v) for k,v in build_sections(r)}
        self.assertEqual(sections['Ordinateur de traitement']['Numéro de série'], 'HOST-TEST')
        self.assertEqual(sections['Identification du support']['Disque système'], 'Non déterminé')

    def test_new_schema_rejects_false_role_or_disk_uuid_or_missing_host(self):
        for mutate in (lambda r: r['support'].update(system_disk=False),
                       lambda r: r.update(computer=None),
                       lambda r: r['technical_metrics'].update(system_uuid={'status':'measured','value':HOST['UUID système']}),
                       lambda r: r.update(schema_version=2)):
            with self.subTest(mutate=mutate):
                r = self.new_report(); mutate(r)
                with self.assertRaises(ValueError): validate_report(r)

    def test_legacy_roles_still_serialized_without_migration(self):
        for primary in (True, False):
            r = self.new_report(primary)
            self.assertEqual(r['schema_version'], 2)
            self.assertIs(r['support']['system_disk'], primary)
            self.assertEqual(deserialize_report(serialize_report(r)), r)

    def worker(self):
        disks = fixtures()[:3]
        a = SimpleNamespace(output=self.root, inventory=False, events=queue.Queue(), batch_control=BatchControl())
        with patch('ui.execute_recipe', return_value='Vérification fictive'):
            App.worker(a, disks, {d.path:None for d in disks}, 'Client fictif', 'Technicien fictif')
        result = [value for kind,value in list(a.events.queue) if kind=='done'][0]
        self.assertEqual(len(result.records), 3)
        self.assertTrue(all(outcome.successful for _,outcome in result.records))
        return result

    def test_worker_every_report_and_recap_have_same_host_and_pdf(self):
        result = self.worker()
        for _,outcome in result.records:
            r = load_report(outcome.path)
            self.assertIsNone(r['support']['system_disk'])
            self.assertEqual(r['computer'], DEMO_IDENTITY)
        recap = load_recap(list_recaps(self.root)[0])
        self.assertEqual(recap['schema_version'], 2)
        self.assertEqual(recap['computer'], DEMO_IDENTITY)
        self.assertTrue(all(x['system_disk'] is None for x in recap['supports']))
        self.assertFalse(build_index(self.root).issues)
        section = dict(dict(build_recap_sections(recap))['Ordinateur de traitement'])
        self.assertEqual(section['Numéro de série'], 'DEMO-PC')
        out = Path(self.temp.name)/'report.pdf'
        export_pdf(result.records[0][1].path, out, {'nom':'Test'}, self.root)
        text = ' '.join(x.extract_text() for x in PdfReader(out).pages)
        self.assertIn('DEMO-PC', text); self.assertIn('SIMULATION', text)
        self.assertIn('Non déterminé', text)

    def test_index_flags_mismatched_host(self):
        result = self.worker(); path = result.records[0][1].path
        report=load_report(path); report['computer']['N° de série']='OTHER-HOST'
        path.write_text(serialize_report(report), encoding='utf-8')
        issues=build_index(self.root).issues
        self.assertTrue(any(x.code=='INCONSISTENT_REPORT_REFERENCE' and 'processing_computer' in x.detail for x in issues))

    def test_recap_rejects_missing_host_and_mixed_role(self):
        self.worker(); r = load_recap(list_recaps(self.root)[0])
        for mutate in (lambda x: x.pop('computer'), lambda x: x['supports'][0].update(system_disk=False)):
            copy=deepcopy(r); mutate(copy)
            with self.assertRaises(ValueError): validate_recap(copy)
