"""Isolated regression tests for the Choice self-updater and its required modules.

The tests extract the pure/worker functions from Choice.pyw, so PySide6 and a
Windows desktop are not required.
"""
import ast
import hashlib
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace


CHOICE_SOURCE = Path(__file__).resolve().parents[1] / "Choice.pyw"
MODULES = ("choice_automations.py", "choice_maintenance.py")


class CaptureSignal:
    def __init__(self):
        self.calls = []

    def emit(self, *args):
        self.calls.append(args)


def functions_from_choice(namespace):
    tree = ast.parse(CHOICE_SOURCE.read_text(encoding="utf-8-sig"))
    names = (
        "choice_fetch_required_modules",
        "choice_module_differences",
        "_choice_update_check_worker",
        "_self_update_worker",
    )
    found = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name in names
    }
    if set(found) != set(names):
        raise AssertionError("Updater functions are missing")
    module = ast.Module(body=[found[name] for name in names], type_ignores=[])
    exec(compile(ast.fix_missing_locations(module), str(CHOICE_SOURCE), "exec"), namespace)
    return namespace


class RequiredModuleTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.remote = {
            "Choice.pyw": b"pass\n",
            "choice_automations.py": b"pass\n",
            "choice_maintenance.py": b"pass\n",
            "choice_self_update.py": b"pass\n",
        }
        (self.root / "Choice.pyw").write_bytes(self.remote["Choice.pyw"])
        self.calls = []
        self.progress = CaptureSignal()
        self.finished = CaptureSignal()

        def fetch(config, token, fresh=False):
            assert fresh
            name = config["path"]
            self.calls.append(name)
            return {"content": self.remote[name], "sha": "fixture-sha"}

        self.ns = functions_from_choice({
            "Path": Path,
            "ast": ast,
            "hashlib": hashlib,
            "app_folder": lambda: self.root,
            "CHOICE_UPDATE_SOURCE": {"path": "Choice.pyw"},
            "CHOICE_REQUIRED_MODULES": MODULES,
            "github_api_script": fetch,
            "choice_token_read": lambda: "fixture",
        })
        self.app = SimpleNamespace(
            _choice_check_signal=SimpleNamespace(finished=self.finished),
            _self_update_signal=SimpleNamespace(
                finished=self.finished, progress=self.progress),
        )

    def write_modules(self):
        for name in MODULES:
            (self.root / name).write_bytes(self.remote[name])

    def test_complete_matching_installation_has_no_update(self):
        self.write_modules()
        self.ns["_choice_update_check_worker"](self.app)
        result, error = self.finished.calls[-1]
        self.assertIsNone(error)
        self.assertFalse(result["available"])
        self.assertEqual(result["changed_modules"], ())
        self.ns["_self_update_worker"](self.app, "fixture")
        self.assertEqual(self.finished.calls[-1], ({"unchanged": True}, None))
        self.assertNotIn("choice_self_update.py", self.calls)

    def test_missing_companion_is_detected_even_if_choice_matches(self):
        self.write_modules()
        (self.root / MODULES[0]).unlink()
        self.ns["_choice_update_check_worker"](self.app)
        result, error = self.finished.calls[-1]
        self.assertIsNone(error)
        self.assertTrue(result["available"])
        self.assertEqual(result["changed_modules"], (MODULES[0],))
        self.ns["_self_update_worker"](self.app, "fixture")
        staged, error = self.finished.calls[-1]
        self.assertIsNone(error)
        self.assertFalse(staged["unchanged"])
        self.assertEqual(staged["changed_modules"], (MODULES[0],))
        self.assertEqual(Path(staged["staged"]).read_bytes(),
                         self.remote["Choice.pyw"])
        self.assertEqual(
            (Path(staged["extras_dir"]) / MODULES[0]).read_bytes(),
            self.remote[MODULES[0]])

    def test_stale_companion_is_detected_even_if_choice_matches(self):
        self.write_modules()
        (self.root / MODULES[1]).write_bytes(b"pass  # older\n")
        self.ns["_choice_update_check_worker"](self.app)
        result, error = self.finished.calls[-1]
        self.assertIsNone(error)
        self.assertTrue(result["available"])
        self.assertEqual(result["changed_modules"], (MODULES[1],))

    def test_invalid_remote_module_prevents_update(self):
        self.remote[MODULES[1]] = b"def syntax_error(:\n"
        self.ns["_self_update_worker"](self.app, "fixture")
        result, error = self.finished.calls[-1]
        self.assertIsNone(result)
        self.assertIn("invalid syntax", error)
        self.assertFalse((self.root / "Data" / "choice_update").exists())

    def test_symlink_is_never_automatically_replaced(self):
        self.write_modules()
        (self.root / MODULES[0]).unlink()
        try:
            (self.root / MODULES[0]).symlink_to(self.root / "Choice.pyw")
        except (OSError, NotImplementedError):
            self.skipTest("Symlink creation prohibited on this system")
        with self.assertRaisesRegex(ValueError, "Небезопасный путь"):
            self.ns["choice_module_differences"](self.root, self.remote)


if __name__ == "__main__":
    unittest.main()
