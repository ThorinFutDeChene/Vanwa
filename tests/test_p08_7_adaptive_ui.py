"""Non-destructive DEV11 client, UI, reports and portable PDF qualification."""
from contextlib import ExitStack
from dataclasses import asdict, replace
from datetime import datetime, timezone, timedelta
from pathlib import Path
import copy
import io
import json
import os
import queue
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
from core import Disk
from native_methods import ATA_CLEAR_METHOD, ATA_CLEAR_VERIFICATION
from physical_result import PhysicalResult, validate
from ssd_preflight_error import SSDPreflightBlocked
import live_ssd_client as client
from report_schema import create_report, validate_report, serialize_report, deserialize_report
from native_report import NATIVE_STATES
from report_detail import build_sections, document_disclaimer
from operation_report import record_operation, OperationReport
from report_storage import load_report
from recap_bridge import build_support
from recap_schema import create_recap, serialize_recap, deserialize_recap, validate_recap
from recap_detail import build_recap_sections
from report_index import build_index
from batch_control import BatchControl
from diagnostic_view import entries
from ui import App, ClearConsentDialog, ask_clear_offer, ask_clear_plan, clear_offer_text, clear_plan_text

DISK=Disk("/dev/fake-dev11", "Fixture", "SSD test", "SSD-FIXTURE", 8192, "SSD", "sata", "8:91")
HOST={"Marque":"Fixture PC","Modèle":"Fixture","N° de série":"HOST-FIXTURE"}
PLAN=dict(path=DISK.path,major_minor=DISK.major_minor,serial=DISK.serial,
          capacity=DISK.size,method=ATA_CLEAR_METHOD,logical_sector_size=512,
          identity_evidence="e"*64)
RESULT=PhysicalResult("SSD",ATA_CLEAR_METHOD,DISK.size,"completed",2.,None,True,
                      ATA_CLEAR_VERIFICATION,DISK.size,DISK.size,"Fixture logical readback")
FROZEN=SSDPreflightBlocked("ATA_FROZEN")
TOKEN="a"*64


class RecordingInput(io.StringIO):
    def close(self):
        if not self.closed:
            self.frames=[json.loads(line) for line in self.getvalue().splitlines()]
        super().close()


def proc(events, rc=0):
    p=Mock()
    p.stdin=RecordingInput()
    p.stdout=io.StringIO("".join(json.dumps(event)+"\n" for event in events))
    p.wait.return_value=rc
    p.__enter__=Mock(return_value=p)
    p.__exit__=Mock(return_value=False)
    return p


def refusal(cause=FROZEN, **extra):
    return {"type":"error","error":"SSDPreflightBlocked","blocked":cause.public(),**extra}


def prepared(plan=PLAN):
    return {"type":"prepared","confirmation_token":TOKEN,"plan":plan}


class AdaptiveClientTests(unittest.TestCase):
    def setUp(self):
        self.offer=Mock(return_value=True)
        self.confirm=Mock(return_value=True)
        self.progress=Mock()
        self.cancel=Mock(return_value=False)

    def invoke(self, processes, **kwargs):
        with patch.object(client,"live_environment",return_value=True), \
                patch.object(client.subprocess,"Popen",side_effect=processes) as popen:
            try:return client.execute_adaptive(DISK,self.confirm,self.progress,self.cancel,self.offer,**kwargs)
            finally:self.starts=popen.call_count

    def test_native_frozen_then_explicit_clear_plan_and_result(self):
        native=proc([refusal()],1)
        clear=proc([prepared(),{"type":"progress","percent":50,"phase":"Fixture"},
                    {"type":"result","result":RESULT.to_dict()}])
        self.assertEqual(self.invoke([native,clear]),RESULT)
        self.assertEqual(self.starts,2)
        self.offer.assert_called_once_with(unittest.mock.ANY)
        self.assertEqual(self.offer.call_args.args[0].code,"ATA_FROZEN")
        self.confirm.assert_called_once_with(PLAN)
        self.assertEqual(native.stdin.frames,[{"action":"prepare","disk":asdict(DISK),"method":None}])
        self.assertEqual(clear.stdin.frames,[
            {"action":"prepare","disk":asdict(DISK),"method":ATA_CLEAR_METHOD},
            {"action":"execute","confirmation_token":TOKEN,"plan":PLAN}])
        self.progress.assert_called_once_with(50,"Fixture")

    def test_declined_objective_preserves_native_refusal(self):
        self.offer.return_value=False
        native=proc([refusal()],1)
        with self.assertRaises(SSDPreflightBlocked):self.invoke([native])
        self.assertEqual(self.starts,1)
        self.confirm.assert_not_called()
        self.assertEqual(len(native.stdin.frames),1)

    def test_separate_plan_confirmation_declined(self):
        self.confirm.return_value=False
        native=proc([refusal(SSDPreflightBlocked("ATA_NO_METHOD"))],1)
        clear=proc([prepared(),{"type":"cancelled"}])
        self.assertIsNone(self.invoke([native,clear]))
        self.offer.assert_called_once()
        self.confirm.assert_called_once_with(PLAN)
        # Mock worker input may not close on cancellation; inspect exact frames.
        frames=[json.loads(line) for line in clear.stdin.getvalue().splitlines()]
        self.assertEqual(frames[-1],{"action":"cancel"})
        self.assertFalse(any(f["action"]=="execute" for f in frames))

    def test_locked_unknown_enabled_expired_never_offer(self):
        for code in ("ATA_LOCKED","ATA_SECURITY_UNKNOWN","ATA_SECURITY_ENABLED","ATA_COUNT_EXPIRED","SSD_PREFLIGHT_REFUSED"):
            with self.subTest(code=code), self.assertRaises(SSDPreflightBlocked):
                self.invoke([proc([refusal(SSDPreflightBlocked(code))],1)])
        self.offer.assert_not_called();self.confirm.assert_not_called()

    def test_uncertain_prior_state_or_cancel_never_offer(self):
        with self.assertRaises(SSDPreflightBlocked):self.invoke([proc([refusal()],1)],allow_clear=False)
        self.cancel.return_value=True
        with self.assertRaises(SSDPreflightBlocked):self.invoke([proc([refusal()],1)])
        self.offer.assert_not_called();self.confirm.assert_not_called()

    def test_forged_refusal_token_or_exit_never_offer(self):
        for events,rc in (([refusal(confirmation_token=TOKEN)],1),
                          ([refusal()],0),
                          ([refusal(),{"type":"result","result":RESULT.to_dict()}],1),
                          ([{"type":"error","error":"RuntimeError"}],1)):
            with self.subTest(events=events,rc=rc),self.assertRaises(RuntimeError):self.invoke([proc(events,rc)])
        self.offer.assert_not_called();self.confirm.assert_not_called()

    def test_post_confirmation_error_or_native_unknown_never_offer(self):
        native_plan={k:v for k,v in PLAN.items() if k not in ("logical_sector_size","identity_evidence")}
        native_plan["method"]="ATA Secure Erase"
        unknown=replace(RESULT,method=native_plan["method"],state="unknown",
                        completion_confirmed=False,native_return_code=0,
                        verification_method="",bytes_erased=None,bytes_verified=None)
        with self.assertRaises(RuntimeError):self.invoke([proc([prepared(native_plan),refusal()],1)])
        self.assertEqual(self.starts,1)
        self.assertEqual(self.invoke([proc([prepared(native_plan),{"type":"result","result":unknown.to_dict()}])]),unknown)
        self.assertEqual(self.starts,1)
        self.offer.assert_not_called()

    def test_guard_after_any_progress_and_plan_no_fallback(self):
        def bad_engine(disk, confirm, progress, cancelled):
            progress(20,"fixture")
            raise FROZEN
        with patch.object(client,"execute",side_effect=bad_engine):
            with self.assertRaises(RuntimeError):client.execute_adaptive(DISK,self.confirm,self.progress,self.cancel,self.offer)
        def after_confirm(disk, confirm, progress, cancelled):
            confirm({"method":"native"})
            raise FROZEN
        with patch.object(client,"execute",side_effect=after_confirm):
            with self.assertRaises(RuntimeError):client.execute_adaptive(DISK,self.confirm,self.progress,self.cancel,self.offer)
        self.offer.assert_not_called()

    def test_plan_proof_canonical_and_no_downgrade(self):
        self.assertEqual(client.validate_plan(DISK,PLAN,ATA_CLEAR_METHOD),PLAN)
        with self.assertRaises(PermissionError):client.validate_plan(DISK,PLAN,None)
        for changes in ({"identity_evidence":"x"*64},{"logical_sector_size":True},{"logical_sector_size":1024},
                        {"serial":"substituted"},{"capacity":DISK.size+512},{"extra":"unexpected"}):
            with self.subTest(changes=changes),self.assertRaises(PermissionError):
                client.validate_plan(DISK,{**PLAN,**changes},ATA_CLEAR_METHOD)
        for key in ("identity_evidence","logical_sector_size"):
            bad={**PLAN};bad.pop(key)
            with self.assertRaises(PermissionError):client.validate_plan(DISK,bad,ATA_CLEAR_METHOD)
        with self.assertRaises(PermissionError):client.validate_plan(replace(DISK,transport="usb"),PLAN,ATA_CLEAR_METHOD)

    def test_clear_bad_plan_never_confirms_or_executes(self):
        native=proc([refusal()],1)
        clear=proc([prepared({**PLAN,"identity_evidence":"invalid"})])
        with self.assertRaises(PermissionError):self.invoke([native,clear])
        self.confirm.assert_not_called()
        self.assertEqual([json.loads(l)["action"] for l in clear.stdin.getvalue().splitlines()],["prepare"])


class ClearReports(unittest.TestCase):
    def setUp(self):
        self.start=datetime.now(timezone.utc)
        self.end=self.start+timedelta(seconds=2)
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)/"certificat"

    def report(self, result=RESULT, disk=DISK, role=None):
        return create_report(disk,role,HOST,self.start,self.end,result.method,
                             NATIVE_STATES[result.state],result.detail,native_metrics=result.to_dict())

    def test_valid_completed_clear_exact_bytes_and_no_native_code(self):
        doc=self.report()
        self.assertTrue(validate(RESULT).successful)
        self.assertTrue(doc["physical_verified"])
        self.assertEqual(doc["schema_version"],3)
        self.assertEqual(doc["native_ssd_metrics"]["bytes_erased"],DISK.size)
        self.assertEqual(doc["native_ssd_metrics"]["bytes_verified"],DISK.size)
        self.assertIsNone(doc["native_ssd_metrics"]["native_return_code"])
        self.assertEqual(deserialize_report(serialize_report(doc)),doc)
        sections=dict(build_sections(doc))
        rows=dict(sections["Assainissement logique CLEAR — preuves et limites"])
        self.assertEqual(rows["Niveau attesté"],"CLEAR")
        self.assertIn("logiquement adressables",rows["Périmètre"])
        self.assertIn("Aucune garantie PURGE",rows["Limites"])
        self.assertEqual(rows["Octets relus et vérifiés"],str(DISK.size))
        self.assertIn("CLEAR",document_disclaimer(doc))

    def test_reject_false_certification_counts_and_evidence(self):
        for changes in ({"bytes_erased":DISK.size-1},{"bytes_verified":DISK.size-1},
                        {"bytes_erased":None},{"bytes_verified":None},
                        {"native_return_code":0},{"verification_method":"Native"},
                        {"completion_confirmed":False},{"technology":"NVMe"},
                        {"technology":"HDD"}):
            invalid=replace(RESULT,**changes)
            with self.subTest(changes=changes):
                self.assertFalse(invalid.successful)
                with self.assertRaises(ValueError):validate(invalid)
        doc=self.report()
        for change in (lambda d:d["native_ssd_metrics"].update(bytes_verified=0),
                       lambda d:d["native_ssd_metrics"].update(method="ATA Secure Erase"),
                       lambda d:d["operation"].update(method="PURGE")):
            tampered=copy.deepcopy(doc);change(tampered)
            with self.assertRaises(ValueError):validate_report(tampered)

    def test_partial_or_uncertain_never_attests_clear(self):
        for state in ("failed","unknown","cancelled"):
            partial=replace(RESULT,state=state,completion_confirmed=False,
                            bytes_erased=4096,bytes_verified=0,verification_method="")
            doc=self.report(partial)
            self.assertFalse(doc["physical_verified"])
            self.assertIn("NON CERTIFIÉ",document_disclaimer(doc))
            rows=dict(dict(build_sections(doc))["Assainissement logique CLEAR — preuves et limites"])
            self.assertIn("Non attesté",rows["Niveau attesté"])

    def test_historical_native_and_v4_blocked_preserved(self):
        historical=replace(RESULT,method="ATA Secure Erase",native_return_code=0,
                           bytes_verified=None,bytes_erased=None,verification_method="Firmware status")
        native=self.report(historical)
        self.assertTrue(native["physical_verified"])
        self.assertNotIn("CLEAR",document_disclaimer(native))
        blocked=create_report(DISK,None,HOST,self.start,self.end,"Méthode native",
                              "BLOQUÉ",FROZEN.reason,physical_attempt={
                                  "status":"not_started","code":FROZEN.code,"phase":"preflight",
                                  "journal_id":"VANWA-DIAG-12345678-1234-1234-1234-123456789abc.jsonl"})
        self.assertEqual(blocked["schema_version"],4)
        self.assertEqual(deserialize_report(serialize_report(blocked)),blocked)
        self.assertFalse(blocked["physical_verified"])

    def test_exact_json_index_recap_and_manager_pdf(self):
        from manager import export_pdf
        from pypdf import PdfReader
        first=record_operation(self.root,DISK,None,HOST,self.start,self.end,"SUCCÈS",RESULT.detail,native_metrics=RESULT.to_dict())
        self.assertTrue(first.exported,first.export_error)
        self.assertEqual(load_report(first.path)["native_ssd_metrics"],RESULT.to_dict())
        disk2=replace(DISK,path="/dev/fake2",serial="SSD-2",major_minor="8:92")
        second=record_operation(self.root,disk2,None,HOST,self.start,self.end,"SUCCÈS",RESULT.detail,native_metrics=RESULT.to_dict())
        self.assertTrue(second.exported,second.export_error)
        recap=create_recap([build_support(DISK,first,None),build_support(disk2,second,None)],self.start,self.end,computer=HOST)
        self.assertEqual(deserialize_recap(serialize_recap(recap)),recap)
        self.assertIn("contient CLEAR",document_disclaimer(recap))
        self.assertIn("Niveau attesté",str(build_recap_sections(recap)))
        self.assertFalse(build_index(self.root).issues)
        for report_path in (first.path,second.path):
            pdf=self.root.parent/(report_path.stem+".pdf")
            export_pdf(report_path,pdf,{"nom":"Fixture Company"},self.root)
            text=" ".join(page.extract_text() for page in PdfReader(pdf).pages)
            self.assertIn("CLEAR",text)
            self.assertIn("Octets relus et vérifiés",text)
            self.assertIn("Aucune garantie PURGE",text)


class ActualUIWorker(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)/"certificat"

    def run_app(self, accepted):
        root=SimpleNamespace(after=lambda ms,fn:fn())
        app=SimpleNamespace(output=self.root,inventory=True,physical_mode=True,
                            events=queue.Queue(),batch_control=BatchControl(),root=root)
        def engine(disk,confirm,progress,cancelled,requested_method=None):
            if requested_method is None:raise FROZEN
            self.assertEqual(requested_method,ATA_CLEAR_METHOD)
            if not confirm(PLAN):return None
            progress(50,"fixture");progress(100,"fixture")
            return RESULT
        with patch("ui.capture_identity",return_value=HOST), \
                patch("live_ssd_client.execute",side_effect=engine) as execute, \
                patch("ui.ask_clear_offer",return_value=accepted) as offer, \
                patch("ui.ask_clear_plan",return_value=True) as confirm, \
                patch("ui.diag.environment",return_value={}), \
                patch("ui.diag.runtime_snapshot",return_value={}), \
                patch("ui.diag.power_snapshot",return_value={}):
            App.worker(app,[DISK],{DISK.path:None},"","")
        offer.assert_called_once()
        if accepted:
            self.assertEqual(execute.call_count,2);confirm.assert_called_once()
        else:
            execute.assert_called_once();confirm.assert_not_called()
        result=[v for k,v in app.events.queue if k=="done"][0]
        record=result.records[0][1]
        self.assertTrue(record.exported,record.export_error)
        self.assertEqual(record.technical_result,"SUCCÈS" if accepted else "BLOQUÉ")
        doc=load_report(record.path)
        self.assertEqual(doc["physical_verified"],accepted)
        journals=entries(self.root.parent)
        self.assertEqual(len(journals),1)
        self.assertIn('"retained":true',journals[0].read_text())
        if accepted:self.assertIn("CLEAR",doc["operation"]["method"])
        else:self.assertEqual(doc["physical_attempt"]["code"],"ATA_FROZEN")

    def test_actual_ui_worker_clear_requires_both_consents(self):self.run_app(True)
    def test_actual_ui_worker_refusal_no_second_prepare(self):self.run_app(False)


@unittest.skipUnless(os.environ.get("DISPLAY"),"Requires graphical X11 qualification")
class RealClearConsent(unittest.TestCase):
    def test_real_clear_confirmation_refusal_and_acceptance(self):
        import tkinter as tk
        win=tk.Tk()
        try:
            # Exercise the actual modal dialog UI twice. A refusal of the
            # change of objective never counts as a plan confirmation.
            offer=ClearConsentDialog(win,"Objectif",clear_offer_text(DISK,FROZEN),
                                    "Modifier l’objectif vers CLEAR","Conserver le refus")
            self.assertIn("Aucune garantie PURGE",offer.description.cget("text"))
            self.assertIn("pas encore admise",offer.description.cget("text"))
            offer.refuse_button.invoke();self.assertFalse(offer.answer)
            offer=ClearConsentDialog(win,"Objectif",clear_offer_text(DISK,FROZEN),
                                    "Modifier l’objectif vers CLEAR","Conserver le refus")
            offer.accept_button.invoke();self.assertTrue(offer.answer)
            plan=ClearConsentDialog(win,"Plan",clear_plan_text(DISK,PLAN),
                                   "Confirmer l’effacement CLEAR","Annuler")
            self.assertFalse(plan.answer)
            self.assertIn("8192",plan.description.cget("text").replace(",",""))
            self.assertIn("relecture et contrôle intégral",plan.description.cget("text"))
            plan.refuse_button.invoke();self.assertFalse(plan.answer)
            plan=ClearConsentDialog(win,"Plan",clear_plan_text(DISK,PLAN),
                                   "Confirmer l’effacement CLEAR","Annuler")
            plan.accept_button.invoke();self.assertTrue(plan.answer)
        finally:win.destroy()
