"""Non-destructive tests for the simplified progress screen."""

import ast
import sys
import queue
import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from ui import App
from core import fixtures
from batch_control import BatchControl


class ProgressScreenTests(unittest.TestCase):

    def setUp(self):
        self.source = (ROOT / "app/ui.py").read_text(
            encoding="utf-8"
        )

        tree = ast.parse(self.source)

        self.methods = {
            node.name: ast.get_source_segment(
                self.source, node
            )
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
        }

    def test_no_progress_table(self):
        self.assertNotIn(
            "self.batch_table",
            self.source,
        )

    def test_no_table_update(self):
        self.assertNotIn(
            "update_batch",
            self.methods,
        )

    def test_inventory_table_preserved(self):
        self.assertIn(
            "ttk.Treeview",
            self.methods["home"],
        )

    def test_history_preserved_on_home(self):
        self.assertIn(
            "self.history",
            self.methods["home"],
        )

    def test_no_history_on_completion(self):
        self.assertNotIn(
            "self.history",
            self.methods["poll"],
        )

    def test_no_output_path_on_completion(self):
        self.assertNotIn(
            "self.output",
            self.methods["poll"],
        )

    def test_cancel_button_hidden(self):
        self.assertIn(
            "self.cancel_button.pack_forget()",
            self.methods["poll"],
        )

    def test_return_button_preserved(self):
        self.assertIn(
            '"Retour"',
            self.methods["poll"],
        )

    def test_report_count_preserved(self):
        self.assertIn(
            "Rapports enregistrés",
            self.methods["poll"],
        )

    def test_failure_count_preserved(self):
        self.assertIn(
            "échec(s) technique(s)",
            self.methods["poll"],
        )

    def test_cancellation_count_preserved(self):
        self.assertIn(
            "annulation(s)",
            self.methods["poll"],
        )

    def test_export_error_count_preserved(self):
        self.assertIn(
            "erreur(s) d'enregistrement",
            self.methods["poll"],
        )

    def test_no_premature_hundred_percent(self):
        app = SimpleNamespace(
            stop_animation=Mock(),
            pct=Mock(),
            detail=Mock(),
            render_progress=Mock(),
        )

        App.update(app, 99.9, "Verification")

        self.assertEqual(
            app.pct.configure.call_args.kwargs["text"],
            "99 %",
        )

    def test_completed_hundred_percent(self):
        app = SimpleNamespace(
            stop_animation=Mock(),
            pct=Mock(),
            detail=Mock(),
            render_progress=Mock(),
        )

        App.update(app, 100, "Termine")

        self.assertEqual(
            app.pct.configure.call_args.kwargs["text"],
            "100 %",
        )

    def test_indeterminate_progress(self):
        app = SimpleNamespace(
            stop_animation=Mock(),
            pct=Mock(),
            detail=Mock(),
            animate_progress=Mock(),
        )

        App.update(app, None, "Simulation")

        app.animate_progress.assert_called_once()

    def test_support_numbering(self):
        with tempfile.TemporaryDirectory() as temp:
            app = SimpleNamespace(
                output=Path(temp) / "certificat",
                inventory=False,
                events=queue.Queue(),
                batch_control=BatchControl(),
            )

            disks = fixtures()[:3]

            def engine(disk, progress, **kwargs):
                progress(50, "Simulation")
                return "Verification simulee"

            with patch(
                "ui.execute_recipe",
                side_effect=engine,
            ):
                App.worker(
                    app,
                    disks,
                    {d.path: False for d in disks},
                    "Client test",
                    "Technicien test",
                )

            messages = []

            while not app.events.empty():
                kind, value = app.events.get_nowait()

                if kind == "batch":
                    messages.append(value[1])

            for index in range(1, 4):
                self.assertTrue(
                    any(
                        f"Support {index}/3" in message
                        for message in messages
                    )
                )

    def test_cancel_confirmation_race(self):
        app = SimpleNamespace(
            running=True,
            batch_control=BatchControl(),
            cancel_button=Mock(),
        )

        def confirm(*args, **kwargs):
            app.running = False
            return True

        with patch(
            "ui.messagebox.askyesno",
            side_effect=confirm,
        ):
            App.request_cancel(app)

        self.assertFalse(
            app.batch_control.cancelled()
        )

        app.cancel_button.configure.assert_not_called()


class TerminalResultTests(unittest.TestCase):

    def render(self, result):
        app = SimpleNamespace(
            events=queue.Queue(),
            running=True,
            summary_failed=False,
            progress_clock=Mock(),
            clock_job=None,
            root=Mock(),
            clock_label=Mock(),
            stop_animation=Mock(),
            cancel_button=Mock(),
            status=Mock(),
            report=Mock(),
            detail=Mock(),
            update=Mock(),
            body=Mock(),
            button=Mock(),
            label=Mock(),
            home=Mock(),
            shutdown=Mock(),
        )

        app.events.put(("done", result))

        with patch("ui.tk.Frame"), patch(
            "ui.messagebox.showerror"
        ) as error:
            app.poll = lambda: App.poll(app)
            app.poll()

        app.root.after.assert_called_once_with(70, app.poll)

        self.assertFalse(app.running)
        self.assertEqual(
            app.last_operation_records, result.records
        )
        app.update.assert_called_once()
        self.assertEqual(
            app.update.call_args.args[0],
            result.final_percent,
        )
        app.progress_clock.stop.assert_called_once()
        app.shutdown.assert_not_called()
        labels=[c.args[1] for c in app.button.call_args_list]
        self.assertIn("Éteindre le PC", labels)
        self.assertIn("Redémarrer le PC", labels)
        app.root.destroy.assert_not_called()
        self.assertIn("aucune extinction automatique", app.detail.configure.call_args.kwargs["text"])

        return app, error

    def make_result(self, state="SIMULATION",
                    exported=True, recap_error=""):
        from intervention_result import InterventionResult
        from operation_report import OperationReport

        disks = fixtures()[:2 if recap_error else 1]

        records = [
            (
                disk,
                OperationReport(
                    technical_result=state,
                    technical_detail="Controle simule",
                    method="Simulation",
                    path=Path("rapport.json") if exported else None,
                    export_error="" if exported else "USB indisponible",
                ),
            )
            for disk in disks
        ]

        return InterventionResult(
            records, recap_error=recap_error
        )

    def test_terminal_internal_error_without_result(self):
        from intervention_result import InterventionResult
        app, error = self.render(InterventionResult((), internal_error="Erreur test"))
        self.assertEqual(app.status.configure.call_args.kwargs["text"], "ERREUR INTERNE")
        error.assert_called_once()
        app.shutdown_button.configure.assert_not_called()

    def test_terminal_success(self):
        app, error = self.render(self.make_result())
        self.assertEqual(
            app.status.configure.call_args.kwargs["text"],
            "SIMULATION TERMINÉE",
        )
        error.assert_not_called()

    def test_terminal_cancellation(self):
        app, error = self.render(
            self.make_result(state="ANNULATION")
        )
        self.assertEqual(
            app.status.configure.call_args.kwargs["text"],
            "SIMULATION ANNULÉE",
        )
        error.assert_not_called()

    def test_terminal_technical_failure(self):
        app, error = self.render(
            self.make_result(state="ÉCHEC")
        )
        self.assertEqual(
            app.status.configure.call_args.kwargs["text"],
            "SIMULATION AVEC ANOMALIES",
        )

    def test_terminal_individual_export_failure(self):
        app, error = self.render(
            self.make_result(exported=False)
        )
        self.assertEqual(
            app.status.configure.call_args.kwargs["text"],
            "ERREUR D'ENREGISTREMENT",
        )
        error.assert_called_once()

    def test_terminal_recap_failure(self):
        app, error = self.render(
            self.make_result(recap_error="Recap impossible")
        )
        self.assertTrue(app.summary_failed)
        self.assertIn(
            "Récapitulatif non enregistré",
            app.report.configure.call_args.kwargs["text"],
        )
        error.assert_called_once()

    def test_terminal_recap_preserves_individual_records(self):
        result = self.make_result(
            recap_error="Recap impossible"
        )
        app, error = self.render(result)
        self.assertEqual(
            len(app.last_operation_records), 2
        )
        self.assertTrue(
            all(
                outcome.exported
                for _, outcome in app.last_operation_records
            )
        )


if __name__ == "__main__":
    unittest.main()
