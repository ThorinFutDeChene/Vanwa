"""Shutdown tests. Never execute an actual poweroff."""

import sys
import unittest
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from shutdown_control import (
    live_authorized,
    shutdown_message,
    request_poweroff,
)

from ui import App


class ShutdownTests(unittest.TestCase):

    def setUp(self):
        self.records = [
            (
                None,
                SimpleNamespace(
                    exported=True,
                    technical_result="SIMULATION",
                ),
            )
        ]

        self.runner = Mock()

        self.options = dict(
            running=False,
            records=self.records,
            requested=False,
            application="/opt/vanwa/ui.py",
            output="/run/vanwa-data/certificat",
            runner=self.runner,
        )

    def test_simulation_default(self):
        self.assertEqual(
            request_poweroff(**self.options),
            "SIMULATED",
        )
        self.runner.assert_not_called()

    def test_running_blocked(self):
        self.options["running"] = True

        with self.assertRaises(RuntimeError):
            request_poweroff(**self.options)

        self.runner.assert_not_called()

    def test_no_records_blocked(self):
        self.options["records"] = []

        with self.assertRaises(RuntimeError):
            request_poweroff(**self.options)

        self.runner.assert_not_called()

    def test_live_requires_explicit_request(self):
        self.assertFalse(
            live_authorized(
                False,
                "/opt/vanwa/ui.py",
                "/run/vanwa-data/certificat",
            )
        )

    def test_wrong_application(self):
        self.assertFalse(
            live_authorized(
                True,
                "/tmp/ui.py",
                "/run/vanwa-data/certificat",
            )
        )

    def test_wrong_output(self):
        self.assertFalse(
            live_authorized(
                True,
                "/opt/vanwa/ui.py",
                "/tmp/certificat",
            )
        )

    def test_non_live_kernel(self):
        with patch(
            "shutdown_control.Path.read_text",
            return_value="quiet splash",
        ):
            self.assertFalse(
                live_authorized(
                    True,
                    self.options["application"],
                    self.options["output"],
                )
            )

    def test_missing_mount(self):
        with patch(
            "shutdown_control.Path.read_text",
            return_value="boot=live components",
        ), patch(
            "shutdown_control.os.path.ismount",
            return_value=False,
        ):
            self.assertFalse(
                live_authorized(
                    True,
                    self.options["application"],
                    self.options["output"],
                )
            )

    def test_missing_marker(self):
        with patch(
            "shutdown_control.Path.read_text",
            return_value="boot=live components",
        ), patch(
            "shutdown_control.os.path.ismount",
            return_value=True,
        ), patch(
            "shutdown_control.Path.is_file",
            return_value=False,
        ):
            self.assertFalse(
                live_authorized(
                    True,
                    self.options["application"],
                    self.options["output"],
                )
            )

    def test_valid_live_environment(self):
        with patch(
            "shutdown_control.Path.read_text",
            return_value="boot=live components",
        ), patch(
            "shutdown_control.os.path.ismount",
            return_value=True,
        ), patch(
            "shutdown_control.Path.is_file",
            return_value=True,
        ):
            self.assertTrue(
                live_authorized(
                    True,
                    self.options["application"],
                    self.options["output"],
                )
            )

    def test_unauthorized_live(self):
        self.options["requested"] = True

        with patch(
            "shutdown_control.live_authorized",
            return_value=False,
        ):
            with self.assertRaises(PermissionError):
                request_poweroff(**self.options)

        self.runner.assert_not_called()

    def test_sync_before_poweroff(self):
        self.options["requested"] = True

        with patch(
            "shutdown_control.live_authorized",
            return_value=True,
        ):
            self.assertEqual(
                request_poweroff(**self.options),
                "REQUESTED",
            )

        commands = [
            call.args[0]
            for call in self.runner.call_args_list
        ]

        self.assertEqual(commands, [
            [
                "/usr/bin/sync",
                "-f",
                "/run/vanwa-data",
            ],
            [
                "/usr/bin/systemctl",
                "poweroff",
            ],
        ])

    def test_sync_failure_blocks_poweroff(self):
        self.options["requested"] = True
        self.runner.side_effect = OSError("USB error")

        with patch(
            "shutdown_control.live_authorized",
            return_value=True,
        ):
            with self.assertRaises(OSError):
                request_poweroff(**self.options)

        self.runner.assert_called_once()

    def test_mount_lost_after_sync(self):
        self.options["requested"] = True

        with patch(
            "shutdown_control.live_authorized",
            side_effect=[True, False],
        ):
            with self.assertRaises(PermissionError):
                request_poweroff(**self.options)

        self.runner.assert_called_once()

    def test_poweroff_failure(self):
        self.options["requested"] = True

        self.runner.side_effect = [
            None,
            subprocess.CalledProcessError(
                1, "systemctl"
            ),
        ]

        with patch(
            "shutdown_control.live_authorized",
            return_value=True,
        ):
            with self.assertRaises(
                subprocess.CalledProcessError
            ):
                request_poweroff(**self.options)

        self.assertEqual(self.runner.call_count, 2)

    def test_normal_confirmation(self):
        message = shutdown_message(self.records)
        self.assertNotIn("ATTENTION", message)

    def test_missing_report_warning(self):
        self.records[0][1].exported = False

        message = shutdown_message(self.records)

        self.assertIn("non enregistré", message)
        self.assertIn("perdues", message)

    def test_technical_failure_warning(self):
        self.records[0][1].technical_result = "ÉCHEC"

        self.assertIn(
            "anomalie",
            shutdown_message(self.records),
        )

    def test_cancelled_warning(self):
        self.records[0][1].technical_result = "ANNULATION"

        self.assertIn(
            "annulation",
            shutdown_message(self.records),
        )

    def test_summary_warning(self):
        self.assertIn(
            "récapitulatif",
            shutdown_message(
                self.records,
                summary_failed=True,
            ),
        )

    def test_empty_confirmation(self):
        with self.assertRaises(ValueError):
            shutdown_message([])

    def mock_app(self):
        return SimpleNamespace(
            running=False,
            shutdown_pending=False,
            last_operation_records=self.records,
            summary_failed=False,
            live_shutdown=False,
            shutdown_button=Mock(),
            return_button=Mock(),
            status=Mock(),
            output=Path("/tmp/certificat"),
        )

    def test_gui_refused_confirmation(self):
        app = self.mock_app()

        with patch(
            "ui.messagebox.askyesno",
            return_value=False,
        ), patch(
            "ui.request_poweroff",
        ) as poweroff:
            App.shutdown(app)

        poweroff.assert_not_called()
        self.assertFalse(app.shutdown_pending)

    def test_gui_simulated_confirmation(self):
        app = self.mock_app()

        with patch(
            "ui.messagebox.askyesno",
            return_value=True,
        ), patch(
            "ui.messagebox.showinfo",
        ) as info, patch(
            "ui.request_poweroff",
            return_value="SIMULATED",
        ) as poweroff:
            App.shutdown(app)

        poweroff.assert_called_once()
        info.assert_called_once()
        self.assertFalse(app.shutdown_pending)

    def test_gui_error_recovery(self):
        app = self.mock_app()

        with patch(
            "ui.messagebox.askyesno",
            return_value=True,
        ), patch(
            "ui.messagebox.showerror",
        ) as error, patch(
            "ui.request_poweroff",
            side_effect=OSError("Sync error"),
        ):
            App.shutdown(app)

        error.assert_called_once()
        self.assertFalse(app.shutdown_pending)

        app.shutdown_button.configure.assert_called_with(
            state="normal"
        )

    def test_gui_running_guard(self):
        app = self.mock_app()
        app.running = True

        with patch("ui.request_poweroff") as poweroff:
            App.shutdown(app)

        poweroff.assert_not_called()

    def test_gui_duplicate_guard(self):
        app = self.mock_app()
        app.shutdown_pending = True

        with patch("ui.request_poweroff") as poweroff:
            App.shutdown(app)

        poweroff.assert_not_called()

    def test_gui_accepted_live_request(self):
        app = self.mock_app()
        app.live_shutdown = True

        with patch(
            "ui.messagebox.askyesno",
            return_value=True,
        ), patch(
            "ui.request_poweroff",
            return_value="REQUESTED",
        ):
            App.shutdown(app)

        self.assertTrue(app.shutdown_pending)

        app.shutdown_button.configure.assert_called_with(
            state="disabled"
        )

    def test_live_launcher_opt_in(self):
        source = (
            ROOT / "scripts/live-launch.sh"
        ).read_text(encoding="utf-8")

        self.assertIn("--live-shutdown", source)


if __name__ == "__main__":
    unittest.main()
