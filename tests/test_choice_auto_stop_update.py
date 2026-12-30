"""Регрессия автоматической остановки и повторного запуска при GitHub pull."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("choice_auto_stop_update_test", str(ROOT / "Choice.pyw"))
spec = importlib.util.spec_from_loader(loader.name, loader)
choice = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = choice
loader.exec_module(choice)


def launcher():
    app = Mock()
    app._github_busy = True
    app._self_update_busy = False
    app._bulk_busy = False
    app._allow_quit = False
    app._planned_shutdown_active = False
    app._github_pending_update = None
    app._github_stop_wait_checks = 0
    app._editor_file_path = ""
    app._github_token = "token"
    app._is_same_script_running.return_value = False
    app._run_ids_for_script.return_value = []
    return app


def update_result(script, new=b"print('updated')\n"):
    return {"script": str(script), "operation": "pull", "data": new,
            "bundle": None, "unchanged": False}


class AutoStopSingleUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.script = Path(self.temp.name) / "example.py"
        self.script.write_bytes(b"print('original')\n")
        self.result = update_result(self.script)

    def test_github_pull_may_begin_while_script_runs(self):
        app = launcher()
        app._github_busy = False
        app._current_script_path.return_value = str(self.script)
        app.settings.github_scripts = {str(self.script): {
            "owner": "owner", "repo": "repo", "branch": "main", "path": "example.py"}}
        app._is_same_script_running.return_value = True
        with patch.object(choice.threading, "Thread") as thread:
            choice.FriendlyLauncher._github_start(app, "pull")
        thread.assert_called_once()
        self.assertTrue(app._github_busy)
        app._stop_run_ids.assert_not_called()

    def test_current_version_does_not_stop_running_process(self):
        app = launcher()
        app._is_same_script_running.return_value = True
        result = {**self.result, "unchanged": True}
        with patch.object(choice.QMessageBox, "information"):
            choice.FriendlyLauncher._github_finished(app, result, None)
        app._stop_run_ids.assert_not_called()
        app._github_install_ready.assert_not_called()
        self.assertEqual(self.script.read_bytes(), b"print('original')\n")

    def test_refusal_does_not_stop_or_replace_files(self):
        app = launcher()
        app._is_same_script_running.return_value = True
        with patch.object(choice.QMessageBox, "question", return_value=choice.QMessageBox.No):
            choice.FriendlyLauncher._github_finished(app, self.result, None)
        app._stop_run_ids.assert_not_called()
        app._github_install_ready.assert_not_called()
        self.assertEqual(self.script.read_bytes(), b"print('original')\n")

    def test_running_script_is_stopped_only_after_user_confirms_update(self):
        app = launcher()
        app._is_same_script_running.return_value = True
        app._run_ids_for_script.return_value = [31]
        with patch.object(choice.QMessageBox, "question", return_value=choice.QMessageBox.Yes), \
             patch.object(choice.QTimer, "singleShot") as schedule:
            choice.FriendlyLauncher._github_finished(app, self.result, None)
        app._stop_run_ids.assert_called_once_with([31])
        self.assertIs(app._github_pending_update, self.result)
        self.assertTrue(app._github_busy)
        app._github_install_ready.assert_not_called()
        schedule.assert_called_once()
        self.assertGreaterEqual(schedule.call_args.args[0], 2600)
        self.assertEqual(self.script.read_bytes(), b"print('original')\n")

    def test_unrelated_process_is_not_targeted(self):
        app = launcher()
        app._is_same_script_running.return_value = True
        app._run_ids_for_script.return_value = [9]
        with patch.object(choice.QMessageBox, "question", return_value=choice.QMessageBox.Yes), \
             patch.object(choice.QTimer, "singleShot"):
            choice.FriendlyLauncher._github_finished(app, self.result, None)
        app._run_ids_for_script.assert_called_once_with(str(self.script))
        app._stop_run_ids.assert_called_once_with([9])

    def test_waits_while_original_process_is_running(self):
        app = launcher()
        app._github_pending_update = self.result
        app._is_same_script_running.return_value = True
        with patch.object(choice.QTimer, "singleShot") as schedule:
            choice.FriendlyLauncher._github_install_pending(app)
        schedule.assert_called_once()
        app._github_install_ready.assert_not_called()
        self.assertEqual(app._github_stop_wait_checks, 1)
        self.assertEqual(self.script.read_bytes(), b"print('original')\n")

    def test_aborts_after_timeout_and_keeps_original_file(self):
        app = launcher()
        app._github_pending_update = self.result
        app._github_stop_wait_checks = 39
        app._is_same_script_running.return_value = True
        with patch.object(choice.QMessageBox, "warning"):
            choice.FriendlyLauncher._github_install_pending(app)
        app._github_install_ready.assert_not_called()
        self.assertIsNone(app._github_pending_update)
        self.assertFalse(app._github_busy)
        self.assertEqual(self.script.read_bytes(), b"print('original')\n")

    def test_installs_only_after_exit_and_requests_restart(self):
        app = launcher()
        app._github_pending_update = self.result
        app._github_busy = True
        choice.FriendlyLauncher._github_install_pending(app)
        app._github_install_ready.assert_called_once_with(self.result, restart=True)
        self.assertIsNone(app._github_pending_update)
        self.assertFalse(app._github_busy)

    def test_actual_file_replacement_restarts_previously_running_script(self):
        app = launcher()
        with patch.object(choice.QMessageBox, "information"):
            choice.FriendlyLauncher._github_install_ready(app, self.result, restart=True)
        self.assertEqual(self.script.read_bytes(), self.result["data"])
        app._start_script_direct.assert_called_once_with(str(self.script), clear_output=False)
        backups = list((self.script.parent / ".choice_backups").glob("example.py.*.bak"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), b"print('original')\n")

    def test_bundle_install_uses_transaction_and_restarts_once(self):
        app = launcher()
        bundle = {"example.py": b"print('bundle')\\n", "modules/__init__.py": b""}
        result = {**self.result, "bundle": bundle, "stats": {"checked": 2, "downloaded": 2}}
        with patch.object(choice, "choice_install_github_bundle",
                          return_value=(self.script.parent / "backup", 2)) as install:
            choice.FriendlyLauncher._github_install_ready(app, result, restart=True)
        install.assert_called_once_with(str(self.script), bundle)
        app._start_script_direct.assert_called_once_with(str(self.script), clear_output=False)

    def test_install_error_restarts_previous_version(self):
        app = launcher()
        with patch.object(choice.os, "replace", side_effect=OSError("locked")), \
             patch.object(choice.QMessageBox, "warning"):
            choice.FriendlyLauncher._github_install_ready(app, self.result, restart=True)
        self.assertEqual(self.script.read_bytes(), b"print('original')\n")
        app._start_script_direct.assert_called_once_with(str(self.script), clear_output=False)

    def test_no_restart_when_script_was_not_running(self):
        app = launcher()
        with patch.object(choice.QMessageBox, "information"):
            choice.FriendlyLauncher._github_install_ready(app, self.result)
        app._start_script_direct.assert_not_called()

    def test_never_replaces_file_if_process_still_running(self):
        app = launcher()
        app._is_same_script_running.return_value = True
        with patch.object(choice.QMessageBox, "warning"):
            choice.FriendlyLauncher._github_install_ready(app, self.result, restart=True)
        self.assertEqual(self.script.read_bytes(), b"print('original')\n")
        app._start_script_direct.assert_not_called()


if __name__ == "__main__":
    unittest.main()
