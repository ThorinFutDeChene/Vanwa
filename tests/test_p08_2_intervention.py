"""Non-destructive DEV6 regression of the ZBook preflight refusal and UI outcome."""
import copy
import queue
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from core import Disk
from ui import App
from batch_control import BatchControl
from ssd_preflight_error import SSDPreflightBlocked
from report_schema import create_report, validate_report
from report_storage import load_report
from report_index import build_index
from recap_storage import load_recap
from recap_bridge import record_recap
from report_detail import document_disclaimer, build_sections
from recap_detail import build_recap_sections
from operation_report import OperationReport, record_operation, retry_operation_export
from intervention_result import InterventionResult
from document_recovery import recovery_required, recovery_possible
from diagnostic_view import entries
from shutdown_control import request_poweroff, shutdown_message

HOST = {"Marque": "HP-test", "Modèle": "ZBook-test", "N° de série": "HOST-TEST"}
JOURNAL = "VANWA-DIAG-12345678-1234-1234-1234-123456789abc.jsonl"
CAUSE = SSDPreflightBlocked("ATA_FROZEN")
ATTEMPT = {"status": "not_started", "code": CAUSE.code, "phase": "preflight", "journal_id": JOURNAL}


def fake_disk(index=1, kind="SSD"):
    # Never actual block devices.
    transport = "nvme" if kind == "NVMe" else "sata"
    return Disk(f"/dev/fake-p08-{index}", "Test", "SSD test", f"SERIAL-{index}", 8 * 1024,
                kind, transport, f"8:{index}")


class PhysicalAttemptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "certificat"
        self.disk = fake_disk()
        self.t = datetime.now(timezone.utc)

    def report(self, primary=None):
        return create_report(
            self.disk, primary, HOST, self.t, self.t,
            "Methode native determinee par precontrole", "BLOQUÉ", CAUSE.reason,
            physical_attempt=ATTEMPT,
        )

    def save(self, disk=None, primary=None):
        return record_operation(
            self.root, disk or self.disk, primary, HOST, self.t, self.t,
            "BLOQUÉ", CAUSE.reason, physical_attempt=ATTEMPT,
            attempted_method="Methode native determinee par precontrole",
        )

    def test_not_simulated_not_certified_and_no_fabricated_measurements(self):
        doc = self.report()
        self.assertEqual(doc["schema_version"], 4)
        self.assertFalse(doc["simulation"])
        self.assertFalse(doc["physical_verified"])
        self.assertEqual(doc["operation"]["result"], "BLOQUÉ")
        self.assertEqual(doc["computer"], HOST)
        self.assertNotIn("native_ssd_metrics", doc)
        self.assertNotIn("physical_hdd_metrics", doc)
        self.assertNotIn("virtual_hdd_metrics", doc)
        self.assertIsNone(doc["technical_metrics"]["bytes_erased"]["value"])
        self.assertIsNone(doc["technical_metrics"]["percent_erased"]["value"])
        self.assertIn("NON CERTIFIÉ", document_disclaimer(doc))
        rendered = str(build_sections(doc))
        self.assertIn("Effacement non démarré", rendered)
        self.assertIn("ATA_FROZEN", rendered)
        self.assertIn(JOURNAL, rendered)
        self.assertIn("SSD gelé", rendered)

    def test_classified_legacy_roles_preserved(self):
        for primary in (True, False, None):
            with self.subTest(primary=primary):
                self.assertEqual(self.report(primary)["support"]["system_disk"], primary)

    def test_reject_false_certification_fake_success_and_fabricated_bytes(self):
        for tamper in (
            lambda d: d.update(physical_verified=True),
            lambda d: d.update(simulation=True),
            lambda d: d.update(schema_version=3),
            lambda d: d.update(native_ssd_metrics={}),
            lambda d: d["operation"].update(result="SUCCÈS"),
            lambda d: d["technical_metrics"]["bytes_erased"].update(value=0, status="measured"),
            lambda d: d["physical_attempt"].update(journal_id="../../secret.jsonl"),
            lambda d: d["physical_attempt"].update(phase="execution"),
        ):
            with self.subTest(tamper=tamper):
                doc = copy.deepcopy(self.report())
                tamper(doc)
                with self.assertRaises(ValueError):
                    validate_report(doc)

    def test_storage_and_search(self):
        outcome = self.save()
        self.assertTrue(outcome.exported)
        self.assertFalse(outcome.successful)
        self.assertEqual(load_report(outcome.path)["physical_attempt"], ATTEMPT)
        index = build_index(self.root)
        self.assertFalse(index.issues)
        self.assertEqual(index.reports[0].result, "BLOQUÉ")

    def test_recovery_same_payload_no_overwrite(self):
        with patch("operation_report.save_report", side_effect=OSError("test I/O failure")):
            failed = self.save()
        self.assertTrue(failed.recoverable)
        result = InterventionResult(((self.disk, failed),))
        self.assertTrue(recovery_required(result))
        self.assertTrue(recovery_possible(result))
        recovered = retry_operation_export(self.root, failed)
        self.assertTrue(recovered.exported)
        self.assertEqual(recovered.payload, failed.payload)
        self.assertEqual(recovered.technical_result, "BLOQUÉ")
        self.assertEqual(retry_operation_export(self.root, failed).path, recovered.path)

    def test_multi_support_recap_noncertified(self):
        disks = [self.disk, fake_disk(2)]
        records = tuple((d, self.save(d)) for d in disks)
        path = record_recap(self.root, records, {d.path: None for d in disks},
                            self.t, self.t, computer_snapshot=HOST)
        recap = load_recap(path)
        self.assertEqual(recap["schema_version"], 4)
        self.assertFalse(recap["simulation"])
        self.assertFalse(recap["physical_verified"])
        self.assertEqual(recap["counts"]["technical_failure"], 2)
        self.assertEqual(recap["counts"]["technical_success"], 0)
        self.assertIn("NON CERTIFIÉ", document_disclaimer(recap))
        self.assertIn("ATA_FROZEN", str(build_recap_sections(recap)))
        self.assertFalse(build_index(self.root).issues)

    def test_unrecoverable_no_useless_retry(self):
        outcome = OperationReport("BLOQUÉ", CAUSE.reason, "Test", export_error="Non disponible")
        result = InterventionResult(((self.disk, outcome),))
        self.assertTrue(recovery_required(result))
        self.assertFalse(recovery_possible(result))

    def test_actual_ui_worker_known_preflight_block(self):
        # Actual App.worker entry point; all real engine and hardware calls mocked.
        app = SimpleNamespace(
            output=self.root, inventory=True, physical_mode=True,
            events=queue.Queue(), batch_control=BatchControl(),
        )
        with patch("ui.capture_identity", return_value=HOST), \
             patch("live_ssd_client.execute", side_effect=CAUSE) as engine, \
             patch("ui.diag.environment", return_value={}), \
             patch("ui.diag.runtime_snapshot", return_value={}), \
             patch("ui.diag.power_snapshot", return_value={}):
            App.worker(app, [self.disk], {self.disk.path: None}, "", "")
        engine.assert_called_once()
        result = [value for kind, value in list(app.events.queue) if kind == "done"][0]
        self.assertEqual(result.status, "FAILED")
        self.assertEqual(result.export_failed, 0)
        self.assertEqual(result.final_percent, 0)
        self.assertEqual(result.records[0][1].technical_result, "BLOQUÉ")
        doc = load_report(result.records[0][1].path)
        self.assertEqual(doc["physical_attempt"]["code"], "ATA_FROZEN")
        self.assertFalse(doc["physical_verified"])
        journals = entries(self.root.parent)
        self.assertEqual(len(journals), 1)
        self.assertEqual(doc["physical_attempt"]["journal_id"], journals[0].name)
        self.assertIn('"retained":true', journals[0].read_text())

    def test_general_hdd_or_ssd_exception_unknown_not_false_blocked(self):
        for kind, entry in (("HDD", "live_client.execute"), ("SSD", "live_ssd_client.execute"), ("NVMe", "live_ssd_client.execute")):
            with self.subTest(kind=kind):
                disk = fake_disk(kind=kind)
                app = SimpleNamespace(output=self.root, inventory=True, physical_mode=True,
                                      events=queue.Queue(), batch_control=BatchControl())
                with patch("ui.capture_identity", return_value=HOST), \
                     patch(entry, side_effect=RuntimeError("test process failed")), \
                     patch("ui.diag.environment", return_value={}), \
                     patch("ui.diag.runtime_snapshot", return_value={}), \
                     patch("ui.diag.power_snapshot", return_value={}):
                    App.worker(app, [disk], {disk.path: None}, "", "")
                result = [value for typ, value in list(app.events.queue) if typ == "done"][0]
                self.assertEqual(result.records[0][1].technical_result, "INDÉTERMINÉ")
                doc = load_report(result.records[0][1].path)
                self.assertEqual(doc["physical_attempt"]["status"], "unconfirmed")
                self.assertFalse(doc["physical_verified"])

    def test_cancel_before_native_confirmation_not_started(self):
        app = SimpleNamespace(output=self.root, inventory=True, physical_mode=True,
                              events=queue.Queue(), batch_control=BatchControl())
        with patch("ui.capture_identity", return_value=HOST), \
             patch("live_ssd_client.execute", return_value=None), \
             patch("ui.diag.environment", return_value={}), \
             patch("ui.diag.runtime_snapshot", return_value={}), \
             patch("ui.diag.power_snapshot", return_value={}):
            App.worker(app, [self.disk], {self.disk.path: None}, "", "")
        result = [value for kind, value in list(app.events.queue) if kind == "done"][0]
        self.assertEqual(result.status, "CANCELLED")
        doc = load_report(result.records[0][1].path)
        self.assertEqual(doc["physical_attempt"]["status"], "not_started")
        self.assertFalse(doc["physical_verified"])


class ShutdownTerminalTests(unittest.TestCase):
    def app(self, outcome=None):
        disk = fake_disk()
        outcome = outcome or OperationReport("BLOQUÉ", CAUSE.reason, "Test", export_error="USB inaccessible")
        result = InterventionResult(((disk, outcome),))
        return SimpleNamespace(
            running=False, shutdown_pending=False, last_intervention_result=result,
            last_operation_records=result.records, summary_failed=False,
            live_shutdown=False, shutdown_button=Mock(), return_button=Mock(),
            status=Mock(), output=Path("/tmp/certificat"),
        )

    def test_pending_export_confirmation_calls_shutdown_not_silent_block(self):
        app = self.app()
        with patch("ui.messagebox.askyesno", return_value=True) as confirm, \
             patch("ui.request_poweroff", return_value="SIMULATED") as poweroff, \
             patch("ui.messagebox.showinfo"):
            App.shutdown(app)
        self.assertIn("abandonne explicitement", confirm.call_args.args[1])
        poweroff.assert_called_once()
        self.assertFalse(app.shutdown_pending)
        app.return_button.configure.assert_called_with(state="disabled")
        app.shutdown_button.configure.assert_called_with(state="normal")

    def test_pending_export_rejected_never_powers_off(self):
        app = self.app()
        with patch("ui.messagebox.askyesno", return_value=False), patch("ui.request_poweroff") as poweroff:
            App.shutdown(app)
        poweroff.assert_not_called()
        self.assertFalse(app.shutdown_pending)

    def test_empty_terminal_internal_error_confirmation_available(self):
        app = self.app()
        result = InterventionResult((), internal_error="test", unresolved=(fake_disk(),))
        app.last_intervention_result = result
        app.last_operation_records = ()
        with patch("ui.messagebox.askyesno", return_value=True), \
             patch("ui.request_poweroff", return_value="SIMULATED") as poweroff, \
             patch("ui.messagebox.showinfo"):
            App.shutdown(app)
        self.assertTrue(poweroff.call_args.kwargs["terminal"])
        self.assertIn("sans résultat confirmé", shutdown_message((), terminal=True, unresolved=1))
        self.assertEqual(request_poweroff(running=False, records=(), requested=False,
                         application="inert", output="inert", terminal=True), "SIMULATED")

    def test_audit_and_sync_sequence_without_actual_shutdown(self):
        app = self.app()
        app.live_shutdown = True
        audit = Mock(error="")
        with patch("ui.ShutdownAudit", return_value=audit), \
             patch("ui.messagebox.askyesno", return_value=True), \
             patch("ui.request_poweroff", return_value="REQUESTED") as poweroff:
            App.shutdown(app)
        self.assertEqual([x.args[0] for x in audit.emit.call_args_list],
                         ["shutdown.clicked", "shutdown.confirmed", "shutdown.request_accepted"])
        audit.finish.assert_called_once_with("SHUTDOWN_REQUEST_ACCEPTED")
        self.assertFalse(audit.emit.call_args.kwargs["completion_confirmed"])
        self.assertIs(poweroff.call_args.kwargs["audit"], audit)

    def test_poweroff_request_logged_after_sync_before_systemctl(self):
        calls = []
        audit = Mock()
        audit.emit.side_effect = lambda name, **_: calls.append(name)
        runner = lambda args, **_: calls.append(args[0])
        with patch("shutdown_control.live_authorized", return_value=True):
            self.assertEqual(request_poweroff(running=False, records=[(None, Mock())],
                             requested=True, application="inert", output="inert",
                             runner=runner, audit=audit), "REQUESTED")
        self.assertEqual(calls, ["/usr/bin/sync", "shutdown.request", "/usr/bin/systemctl"])
