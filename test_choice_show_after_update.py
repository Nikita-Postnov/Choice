import ast
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
CHOICE = ROOT / "Choice.pyw"
HELPER = ROOT / "choice_self_update.py"


class ShowChoiceAfterUpdateTests(unittest.TestCase):
    def test_main_shows_window_after_update(self):
        source = CHOICE.read_text(encoding="utf-8-sig")
        tree = ast.parse(source)
        main = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main")
        snippet = ast.get_source_segment(source, main)
        self.assertIn('os.environ.get("CHOICE_SHOW_AFTER_UPDATE") == "1"', snippet)
        self.assertIn("window.show()", snippet)

    def test_deferred_start_does_not_hide_updated_window(self):
        source = CHOICE.read_text(encoding="utf-8-sig")
        tree = ast.parse(source)
        launcher = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "FriendlyLauncher")
        deferred = next(node for node in launcher.body if isinstance(node, ast.FunctionDef) and node.name == "_startup_deferred")
        snippet = ast.get_source_segment(source, deferred)
        self.assertIn('os.environ.get("CHOICE_SHOW_AFTER_UPDATE") != "1"', snippet)
        self.assertIn("self._tray_hide_window()", snippet)

    def test_helper_marks_relaunched_process_visible(self):
        spec = importlib.util.spec_from_file_location("choice_self_update_test", HELPER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "Choice.pyw"
            staged = root / "Choice.next.pyw"
            target.write_text("print('old')\n", encoding="utf-8")
            staged.write_text("print('new')\n", encoding="utf-8")
            (root / "pythonw.exe").write_bytes(b"mock runner")
            args = ["choice_self_update.py", "--target", str(target),
                    "--staged", str(staged), "--pid", "98765",
                    "--runner", str(root / "pythonw.exe")]
            with patch.object(module, "wait_for_exit", return_value=True), \
                 patch.object(module.subprocess, "Popen") as popen, \
                 patch.object(sys, "argv", args):
                self.assertEqual(module.main(), 0)
            self.assertEqual(target.read_text(encoding="utf-8"), "print('new')\n")
            self.assertTrue((root / "Choice.pyw.before_update.bak").exists())
            popen.assert_called_once()
            environment = popen.call_args.kwargs["env"]
            self.assertEqual(environment["CHOICE_SHOW_AFTER_UPDATE"], "1")
            self.assertEqual(popen.call_args.args[0][-1], str(target))


if __name__ == "__main__":
    unittest.main()
