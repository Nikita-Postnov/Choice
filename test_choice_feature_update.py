import ast
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "Choice.pyw"
HELPER = ROOT / "choice_self_update.py"
MODULES = ("choice_automations.py", "choice_maintenance.py", "choice_shutdown.py")


def helper_module():
    spec = importlib.util.spec_from_file_location("choice_self_update_features_test", HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ChoiceFeatureUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.staging = self.root / "stage"
        self.staging.mkdir()
        self.extras = self.staging / "extras"
        self.extras.mkdir()
        self.target = self.root / "Choice.pyw"
        self.staged = self.staging / "Choice.next.pyw"
        self.target.write_text("print('old')\n", encoding="utf-8")
        self.staged.write_text("print('new')\n", encoding="utf-8")
        (self.root / "pythonw.exe").write_bytes(b"test runner")
        for name in MODULES:
            (self.extras / name).write_text("print('new module')\n", encoding="utf-8")

    def argv(self):
        return ["choice_self_update.py", "--target", str(self.target),
                "--staged", str(self.staged), "--pid", "12345",
                "--runner", str(self.root / "pythonw.exe"),
                "--extras-dir", str(self.extras)]

    def test_features_are_lazy_loaded(self):
        source = SOURCE.read_text(encoding="utf-8-sig")
        ast.parse(source)
        self.assertNotIn("from choice_automations import ChoiceAutomationManager\nfrom", source)
        self.assertIn("def _choice_get_automations(self)", source)
        self.assertIn("def _choice_open_cleanup(self)", source)
        self.assertIn("def _choice_get_shutdown(self)", source)
        self.assertIn("def _choice_open_shutdown(self)", source)
        self.assertIn("extras_dir", source)

    def test_modules_are_installed_before_relaunch(self):
        module = helper_module()
        with patch.object(module, "wait_for_exit", return_value=True), \
             patch.object(module.subprocess, "Popen") as launch, \
             patch.object(sys, "argv", self.argv()):
            self.assertEqual(module.main(), 0)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "print('new')\n")
        for name in MODULES:
            self.assertEqual((self.root / name).read_text(encoding="utf-8"), "print('new module')\n")
        self.assertEqual((self.root / "Choice.pyw.before_update.bak").read_text(encoding="utf-8"), "print('old')\n")
        launch.assert_called_once()
        self.assertEqual(launch.call_args.kwargs["env"]["CHOICE_SHOW_AFTER_UPDATE"], "1")

    def test_legacy_stage_fetches_new_module_and_relaunches(self):
        # Previous Choice versions stage only automation and maintenance modules.
        (self.extras / "choice_shutdown.py").unlink()
        module = helper_module()
        with patch.object(module, "fetch_optional_module", return_value=b"print('new module')\n") as fetch, \
             patch.object(module, "wait_for_exit", return_value=True), \
             patch.object(module.subprocess, "Popen") as launch, \
             patch.object(sys, "argv", self.argv()):
            self.assertEqual(module.main(), 0)
        fetch.assert_called_once_with("choice_shutdown.py")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "print('new')\n")
        for name in MODULES:
            self.assertEqual((self.root / name).read_text(encoding="utf-8"), "print('new module')\n")
        launch.assert_called_once()
        self.assertEqual(launch.call_args.kwargs["env"]["CHOICE_SHOW_AFTER_UPDATE"], "1")
        log = (self.root / "Data" / "choice_update" / "self_update.log").read_text(encoding="utf-8")
        self.assertIn("module installed: choice_shutdown.py", log)
        self.assertIn("relaunch requested; pid=", log)

    def test_legacy_stage_without_saved_token_still_restarts_choice(self):
        (self.extras / "choice_shutdown.py").unlink()
        module = helper_module()
        with patch.object(module, "fetch_optional_module", return_value=None), \
             patch.object(module, "wait_for_exit", return_value=True), \
             patch.object(module.subprocess, "Popen") as launch, \
             patch.object(sys, "argv", self.argv()):
            self.assertEqual(module.main(), 0)
        self.assertFalse((self.root / "choice_shutdown.py").exists())
        launch.assert_called_once()
        log = (self.root / "Data" / "choice_update" / "self_update.log").read_text(encoding="utf-8")
        self.assertIn("deferred optional module from legacy updater: choice_shutdown.py", log)

    def test_missing_module_blocks_update_without_touching_choice(self):
        (self.extras / MODULES[1]).unlink()
        module = helper_module()
        with patch.object(module, "wait_for_exit", return_value=True), patch.object(module.subprocess, "Popen") as launch, patch.object(sys, "argv", self.argv()):
            self.assertEqual(module.main(), 3)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "print('old')\n")
        launch.assert_called_once()
        self.assertEqual(launch.call_args.args[0][1], str(self.target))
        self.assertEqual(launch.call_args.kwargs["env"]["CHOICE_SHOW_AFTER_UPDATE"], "1")

    def test_preflight_failure_relaunches_original_choice(self):
        module = helper_module()
        with patch.object(module, "prepare_extras", side_effect=FileNotFoundError("missing required module")), patch.object(module, "wait_for_exit", return_value=True), patch.object(module.subprocess, "Popen") as launch, patch.object(sys, "argv", self.argv()):
            self.assertEqual(module.main(), 3)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "print('old')\n")
        launch.assert_called_once()
        self.assertEqual(launch.call_args.args[0][1], str(self.target))
        log = (self.root / "Data" / "choice_update" / "self_update.log").read_text(encoding="utf-8")
        self.assertIn("preflight failed: missing required module", log)
        self.assertIn("original Choice relaunched after preflight failure", log)

    def test_relaunch_failure_rolls_back_choice_and_modules(self):
        module = helper_module()
        for name in MODULES:
            (self.root / name).write_text("print('old module')\n", encoding="utf-8")
        with patch.object(module, "wait_for_exit", return_value=True), \
             patch.object(module.subprocess, "Popen", side_effect=OSError("test")) as launch, \
             patch.object(sys, "argv", self.argv()):
            self.assertEqual(module.main(), 4)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "print('old')\n")
        for name in MODULES:
            self.assertEqual((self.root / name).read_text(encoding="utf-8"), "print('old module')\n")
        self.assertEqual(launch.call_count, 2)

    def test_normal_self_update_does_not_require_modules(self):
        module = helper_module()
        args = self.argv()[:-2]
        with patch.object(module, "wait_for_exit", return_value=True), \
             patch.object(module.subprocess, "Popen") as launch, \
             patch.object(sys, "argv", args):
            self.assertEqual(module.main(), 0)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "print('new')\n")
        launch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
