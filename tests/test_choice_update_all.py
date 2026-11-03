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
        with patch.object(choice, "choice_fetch_github_bundle_incremental",
                          return_value=files) as fetch:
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
        with patch.object(choice, "choice_fetch_github_bundle_incremental",
                          return_value=files):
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
