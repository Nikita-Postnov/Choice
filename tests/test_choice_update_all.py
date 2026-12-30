"""Массовое обновление Choice: не скачивать и не заменять актуальные скрипты."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("choice_update_all_test", str(ROOT / "Choice.pyw"))
spec = importlib.util.spec_from_loader(loader.name, loader)
choice = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = choice
loader.exec_module(choice)

CONFIG = {
    "owner": "Nikita-Postnov", "repo": "CODE",
    "branch": "main", "path": "Other_dev/screenshot.py",
}


def remote_entry(data):
    return {"type": "file", "path": CONFIG["path"],
            "sha": choice.choice_git_blob_sha(data), "size": len(data)}


class GitHubSelectiveDownloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.script = Path(self.temp.name) / "screenshot.py"
        self.script.write_bytes(b"print('old')\n")

    def test_equal_sha_skips_download_and_returns_no_update(self):
        entry = remote_entry(self.script.read_bytes())
        with patch.object(choice, "choice_github_directory", return_value=[entry]) as directory, \
             patch.object(choice, "github_api_script") as download, \
             patch.object(choice, "choice_install_github_bundle") as install:
            result = choice.choice_bulk_prepare_update(str(self.script), CONFIG, "")
        self.assertIsNone(result)
        directory.assert_called_once_with(CONFIG, "", "Other_dev")
        download.assert_not_called()
        install.assert_not_called()
        self.assertEqual(self.script.read_bytes(), b"print('old')\n")

    def test_changed_sha_downloads_and_checks_payload(self):
        payload = b"print('new')\n"
        with patch.object(choice, "choice_github_directory", return_value=[remote_entry(payload)]), \
             patch.object(choice, "github_api_script",
                          return_value={"content": payload, "sha": remote_entry(payload)["sha"]}) as download:
            result = choice.choice_bulk_prepare_update(str(self.script), CONFIG, "")
        self.assertEqual(result, {"screenshot.py": payload})
        download.assert_called_once_with(CONFIG, "")
        self.assertEqual(self.script.read_bytes(), b"print('old')\n")

    def test_remote_changes_mid_download_is_rejected_without_install(self):
        with patch.object(choice, "choice_github_directory", return_value=[remote_entry(b"print('v2')\n")]), \
             patch.object(choice, "github_api_script",
                          return_value={"content": b"print('v3')\n"}):
            with self.assertRaisesRegex(RuntimeError, "изменился"):
                choice.choice_bulk_prepare_update(str(self.script), CONFIG, "")
        self.assertEqual(self.script.read_bytes(), b"print('old')\n")

    def test_invalid_python_does_not_change_disk(self):
        broken = b"def broken(:\n"
        with patch.object(choice, "choice_github_directory", return_value=[remote_entry(broken)]), \
             patch.object(choice, "github_api_script",
                          return_value={"content": broken}):
            with self.assertRaises(SyntaxError):
                choice.choice_bulk_prepare_update(str(self.script), CONFIG, "")
        self.assertEqual(self.script.read_bytes(), b"print('old')\n")

    def test_remote_file_missing_does_not_download(self):
        with patch.object(choice, "choice_github_directory", return_value=[]), \
             patch.object(choice, "github_api_script") as download:
            with self.assertRaises(FileNotFoundError):
                choice.choice_bulk_prepare_update(str(self.script), CONFIG, "")
        download.assert_not_called()

    def test_bundle_unchanged_skips_install(self):
        script = Path(self.temp.name) / "notes_app.py"
        script.write_bytes(b"print('notes')\n")
        files = {"notes_app.py": script.read_bytes()}
        with patch.object(choice, "choice_notes_release_prepare",
                          return_value=(files, {"checked": len(files), "downloaded": 0})) as fetch:
            result = choice.choice_bulk_prepare_update(
                str(script), {**CONFIG, "path": "Other_dev/notes_app.py"}, "")
        self.assertIsNone(result)
        fetch.assert_called_once()

    def test_bundle_changed_is_returned_for_transactional_install(self):
        script = Path(self.temp.name) / "notes_app.py"
        script.write_bytes(b"print('notes')\n")
        files = {
            "notes_app.py": script.read_bytes(),
            "noteapp/app/tray.py": b"TRAY=2\n",
        }
        with patch.object(choice, "choice_notes_release_prepare",
                          return_value=(files, {"checked": len(files), "downloaded": 0})):
            result = choice.choice_bulk_prepare_update(
                str(script), {**CONFIG, "path": "Other_dev/notes_app.py"}, "")
        self.assertEqual(result, files)
        self.assertFalse((script.parent / "noteapp/app/tray.py").exists())


class BulkWorkerTests(unittest.TestCase):
    def test_summary_keeps_current_and_updates_separate(self):
        with tempfile.TemporaryDirectory() as folder:
            old = Path(folder) / "one.py"
            current = Path(folder) / "two.py"
            old.write_bytes(b"print('one')\n")
            current.write_bytes(b"print('two')\n")
            signal = types.SimpleNamespace(progress=Mock(), finished=Mock())
            app = types.SimpleNamespace(_bulk_signal=signal)
            with patch.object(choice, "choice_bulk_prepare_update",
                    side_effect=[{"one.py": b"print('new')\n"}, None]) as prepare:
                choice.FriendlyLauncher._bulk_update_worker(
                    app, [(str(old), CONFIG), (str(current), CONFIG)], "")
            result, error = signal.finished.emit.call_args.args
            self.assertIsNone(error)
            self.assertEqual(result["updates"], [(str(old), {"one.py": b"print('new')\n"})])
            self.assertEqual(result["current"], ["two.py"])
            self.assertEqual(result["errors"], [])
            self.assertEqual(prepare.call_count, 2)


class BulkLifecycleTests(unittest.TestCase):
    def make_launcher(self):
        app = Mock()
        app._editor_file_path = ""
        app._allow_quit = False
        app._github_progress_update = Mock()
        app._github_progress_begin = Mock()
        app._github_progress_end = Mock()
        app._bulk_finish_ui = Mock()
        app._bulk_apply_updates = Mock()
        app._bulk_install_pending = Mock()
        app._is_same_script_running.return_value = False
        app._run_ids_for_script.return_value = []
        app.code_editor.document().isModified.return_value = False
        app._bulk_busy = True
        return app

    def test_already_current_app_is_never_stopped_or_restarted(self):
        app = self.make_launcher()
        result = {"updates": [], "current": ["notes_app.py"],
                  "errors": []}
        with patch.object(choice.QMessageBox, "information"):
            choice.FriendlyLauncher._bulk_update_finished(app, result, None)
        app._stop_run_ids.assert_not_called()
        app._bulk_apply_updates.assert_not_called()
        app._bulk_finish_ui.assert_called_once()

    def test_only_changed_running_scripts_are_stopped_and_restarted(self):
        app = self.make_launcher()
        app._is_same_script_running.side_effect = lambda path: path == "changed.py"
        app._run_ids_for_script.return_value = [4]
        result = {
            "updates": [("changed.py", {"changed.py": b"print(2)\n"})],
            "current": ["already_current.py"], "errors": [],
        }
        with patch.object(choice.QMessageBox, "question",
                          return_value=choice.QMessageBox.Yes), \
             patch.object(choice.QTimer, "singleShot") as delay:
            choice.FriendlyLauncher._bulk_update_finished(app, result, None)
        app._stop_run_ids.assert_called_once_with([4])
        self.assertEqual(app._bulk_pending_update[1], ["changed.py"])
        self.assertEqual(app._bulk_pending_update[2], ["already_current.py"])
        app._bulk_apply_updates.assert_not_called()
        self.assertEqual(delay.call_count, 1)

    def test_user_refusal_does_not_stop_or_install(self):
        app = self.make_launcher()
        result = {
            "updates": [("changed.py", {"changed.py": b"print(2)\n"})],
            "current": [], "errors": [],
        }
        with patch.object(choice.QMessageBox, "question",
                          return_value=choice.QMessageBox.No):
            choice.FriendlyLauncher._bulk_update_finished(app, result, None)
        app._stop_run_ids.assert_not_called()
        app._bulk_apply_updates.assert_not_called()
        app._bulk_finish_ui.assert_called_once()

    def test_installation_is_not_attempted_while_process_still_running(self):
        app = self.make_launcher()
        app._bulk_pending_update = (
            [("still_running.py", {"still_running.py": b"print(2)\n"})],
            ["still_running.py"], [], [],
        )
        app._bulk_wait_checks = 0
        app._is_same_script_running.return_value = True
        with patch.object(choice.QTimer, "singleShot") as delay:
            choice.FriendlyLauncher._bulk_install_pending(app)
        app._bulk_apply_updates.assert_not_called()
        delay.assert_called_once()

    def test_changed_files_install_only_after_process_exits(self):
        app = self.make_launcher()
        app._bulk_pending_update = (
            [("changed.py", {"changed.py": b"print(2)\n"})],
            ["changed.py"], ["same.py"], [],
        )
        app._bulk_wait_checks = 0
        choice.FriendlyLauncher._bulk_install_pending(app)
        app._bulk_apply_updates.assert_called_once()
        self.assertEqual(app._bulk_apply_updates.call_args.args[1], ["changed.py"])

    def test_successful_install_restarts_changed_running_script_only(self):
        app = self.make_launcher()
        app._is_same_script_running.return_value = False
        app._editor_file_path = None
        with patch.object(choice, "choice_install_github_bundle",
                          return_value=(None, 1)) as install, \
             patch.object(choice.QMessageBox, "information"):
            choice.FriendlyLauncher._bulk_apply_updates(
                app, [("changed.py", {"changed.py": b"print(2)\n"})],
                ["changed.py"], ["already_current.py"], [])
        install.assert_called_once()
        app._start_script_direct.assert_called_once_with(
            "changed.py", clear_output=False)
        app._bulk_finish_ui.assert_called_once()


class BulkToolbarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_explicit_bulk_update_button_exists(self):
        with tempfile.TemporaryDirectory() as root:
            config = Path(root) / "Data" / "launcher_config.json"
            config.parent.mkdir()
            with patch.object(choice, "config_file", return_value=config):
                window = choice.FriendlyLauncher()
                try:
                    action = window.action_github_all
                    self.assertEqual(action.text(), "↓ Обновить все скрипты с GitHub")
                    self.assertEqual(action.objectName(), "ChoiceGitHubUpdateAll")
                    self.assertIn("SHA", action.toolTip())
                    home_button = window.cards_home.update_all_button
                    self.assertEqual(home_button.text(), "↓ Обновить все скрипты с GitHub")
                    self.assertEqual(home_button.objectName(), "ChoiceCardGitHubUpdateAll")
                    self.assertTrue(home_button.isEnabled())
                finally:
                    window._allow_quit = True
                    window.close()

    def test_all_script_discovery_includes_unpinned_known_apps(self):
        import inspect
        src = inspect.getsource(choice.FriendlyLauncher._bulk_update_start)
        self.assertIn("self.all_scripts", src)
        self.assertIn("choice_known_github_source", src)


if __name__ == "__main__":
    unittest.main()
