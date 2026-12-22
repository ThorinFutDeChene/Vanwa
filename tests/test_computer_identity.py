"""Non-destructive computer identity tests."""

import ast
import sys
import unittest

from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from computer_identity import (
    FIELDS,
    UNKNOWN,
    capture_identity,
    normalize_identity,
    identity_for_support,
)


class ComputerIdentityTests(unittest.TestCase):

    def sample(self):
        return {
            "Marque": "Lenovo",
            "Modèle": "ThinkPad",
            "N° de série": "TEST-PC-001",
        }

    def test_real_identity(self):
        reader = Mock(return_value=self.sample())

        snapshot = capture_identity(
            True, {"disk1": True}, reader
        )

        self.assertEqual(snapshot, self.sample())
        reader.assert_called_once_with()

    def test_single_capture_multiple_supports(self):
        reader = Mock(return_value=self.sample())

        snapshot = capture_identity(
            True,
            {
                "disk1": True,
                "disk2": False,
                "disk3": False,
            },
            reader,
        )

        identity_for_support(snapshot, True)
        identity_for_support(snapshot, False)
        identity_for_support(snapshot, False)

        reader.assert_called_once_with()

    def test_no_system_disk(self):
        reader = Mock()

        self.assertEqual(
            capture_identity(
                True, {"disk1": False}, reader
            ),
            {},
        )

        reader.assert_not_called()

    def test_demo_identity(self):
        reader = Mock()

        snapshot = capture_identity(
            False, {"disk1": True}, reader
        )

        self.assertEqual(
            snapshot["N° de série"],
            "DEMO-PC",
        )

        reader.assert_not_called()

    def test_demo_no_system_disk(self):
        self.assertEqual(
            capture_identity(
                False, {"disk1": False}
            ),
            {},
        )

    def test_missing_fields(self):
        result = normalize_identity({})

        self.assertEqual(
            result,
            {field: UNKNOWN for field in FIELDS},
        )

    def test_invalid_source(self):
        result = normalize_identity(None)

        self.assertEqual(
            result,
            {field: UNKNOWN for field in FIELDS},
        )

    def test_placeholder_values(self):
        result = normalize_identity({
            "Marque": "Default string",
            "Modèle": "To Be Filled By O.E.M.",
            "N° de série": "System Serial Number",
        })

        self.assertEqual(
            result,
            {field: UNKNOWN for field in FIELDS},
        )

    def test_trim_values(self):
        result = normalize_identity({
            "Marque": " Lenovo ",
            "Modèle": " ThinkPad ",
            "N° de série": " TEST-PC-001 ",
        })

        self.assertEqual(result, self.sample())

    def test_read_failure(self):
        reader = Mock(
            side_effect=PermissionError("DMI inaccessible")
        )

        result = capture_identity(
            True, {"disk1": True}, reader
        )

        self.assertEqual(
            result,
            {field: UNKNOWN for field in FIELDS},
        )

    def test_primary_identity(self):
        self.assertEqual(
            identity_for_support(self.sample(), True),
            self.sample(),
        )

    def test_secondary_identity(self):
        self.assertEqual(
            identity_for_support(self.sample(), False),
            {},
        )

    def test_snapshot_independent(self):
        original = self.sample()
        reader = Mock(return_value=original)

        snapshot = capture_identity(
            True, {"disk1": True}, reader
        )

        original["N° de série"] = "CHANGED"

        self.assertEqual(
            snapshot["N° de série"],
            "TEST-PC-001",
        )

    def test_report_identity_independent(self):
        snapshot = self.sample()
        result = identity_for_support(snapshot, True)

        result["Marque"] = "CHANGED"

        self.assertEqual(snapshot["Marque"], "Lenovo")

    def test_invalid_primary_flag(self):
        with self.assertRaises(ValueError):
            identity_for_support(self.sample(), 1)

    def test_capture_before_processing(self):
        tree = ast.parse(
            (ROOT / "app" / "ui.py").read_text(
                encoding="utf-8"
            )
        )

        workers = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name == "worker"
        ]

        self.assertEqual(len(workers), 1)

        calls = [
            node for node in ast.walk(workers[0])
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
        ]

        captures = [
            node for node in calls
            if node.func.id == "capture_identity"
        ]

        executions = [
            node for node in calls
            if node.func.id == "execute_recipe"
        ]

        self.assertEqual(len(captures), 1)
        self.assertEqual(len(executions), 1)

        self.assertLess(
            captures[0].lineno,
            executions[0].lineno,
        )


if __name__ == "__main__":
    unittest.main()
