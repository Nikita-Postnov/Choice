"""Пакетное обновление Choice: скачать только изменённые файлы и сохранить запущенные приложения."""
import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QMessageBox

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader(
    "choice_update_all_test", str(ROOT / "Choice.pyw"))
spec = importlib.util.spec_from_loader(loader.name, loader)
choice = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = choice
loader.exec_module(choice)

CONFIG = {
    "owner": "Nikita-Postnov", "repo": "CODE", "branch": "main",
    "path": "Other_dev/screenshot.py",
}


class GithubMetadataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def local(self, name, data):
        file = self.root / name
        file.write_bytes(data)
        return str(file)

    def listing(self, data):
        return [{
            "type": "file", "path": CONFIG["path"],
            "sha": choice.choice_git_blob_sha(data), "size": len(data),
        }]

    def test_metadata_check_does_not_fetch_content(self):
        payload = b"print('current')\n"
        with patch.object(choice, "choice_github_directory",
                          return_value=self.listing(payload)) as listing, \
             patch.object(choice, "github_api_script") as download:
            meta = choice.choice_github_primary_metadata(CONFIG, "")
        self.assertEqual(meta["size"], len(payload))
        self.assertEqual(meta["sha"], choice.choice_git_blob_sha(payload))
        listing.assert_called_once_with(CONFIG, "", "Other_dev")
        download.assert_not_called()

    def test_identical_script_is_not_downloaded_or_marked_outdated(self):
        payload = b"print('current')\n"
        script = self.local("screenshot.py", payload)
        with patch.object(choice, "choice_github_directory",
                          return_value=self.listing(payload)), \
             patch.object(choice, "github_api_script") as download:
            result = choice.choice_bulk_prepare_updates([(script, CONFIG)], "")
        self.assertEqual(result["updates"], [])
        self.assertEqual(result["current"], ["screenshot.py"])
        self.assertEqual(result["downloaded_files"], 0)
        self.assertEqual(result["checked_files"], 1)
        download.assert_not_called()

    def test_only_outdated_script_is_downloaded(self):
        old = b"print('old')\n"
        new = b"print('new')\n"
        script = self.local("screenshot.py", old)
        with patch.object(choice, "choice_github_directory",
                          return_value=self.listing(new)), \
             patch.object(choice, "github_api_script",
                          return_value={"sha":choice.choice_git_blob_sha(new),
                                        "content":new}) as download:
            result = choice.choice_bulk_prepare_updates([(script, CONFIG)], "")
        self.assertEqual(result["updates"], [(script, {"screenshot.py": new})])
        self.assertEqual(result["downloaded_files"], 1)
        self.assertEqual(result["current"], [])
        download.assert_called_once_with(CONFIG, "")
        self.assertEqual(Path(script).read_bytes(), old)

    def test_one_network_failure_does_not_block_other_script(self):
        data = b"print('same')\n"
        changed = b"print('changed')\n"
        old = self.local("screenshot.py", data)
        second = self.local("laptop_care.py", data)
        third = self.local("bad.py", data)
        config2 = dict(CONFIG, path="Other_dev/laptop_care.py")
        config3 = dict(CONFIG, path="Other_dev/bad.py")

        def directory(config, token, folder):
            if config["path"].endswith("bad.py"):
                raise ConnectionError("HTTP 502")
            raw = changed if config["path"].endswith("laptop_care.py") else data
            return [{"type":"file", "path":config["path"],
                     "sha":choice.choice_git_blob_sha(raw), "size":len(raw)}]

        with patch.object(choice, "choice_github_directory", side_effect=directory), \
             patch.object(choice, "github_api_script",
                          return_value={"sha":choice.choice_git_blob_sha(changed),
                                        "content":changed}) as download:
            result = choice.choice_bulk_prepare_updates([
                (old, CONFIG), (third, config3), (second, config2)], "")
        self.assertEqual(result["current"], ["screenshot.py"])
        self.assertEqual(len(result["updates"]), 1)
        self.assertEqual(result["updates"][0][0], second)
        self.assertEqual(result["downloaded_files"], 1)
        self.assertIn("bad.py: HTTP 502", result["errors"])
        download.assert_called_once_with(config2, "")

    def test_github_content_change_mid_check_is_not_installed(self):
        new = b"print('new')\n"
        other = b"print('another')\n"
        script = self.local("screenshot.py", b"print('old')\n")
        with patch.object(choice, "choice_github_directory",
                          return_value=self.listing(new)), \
             patch.object(choice, "github_api_script",
                          return_value={"sha":choice.choice_git_blob_sha(other),
                                        "content":other}):
            result = choice.choice_bulk_prepare_updates([(script, CONFIG)], "")
        self.assertEqual(result["updates"], [])
        self.assertIn("изменилась во время проверки", result["errors"][0])


class UpdateAllButtonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / "Data" / "launcher_config.json"
        self.config.parent.mkdir()
        self.config_patch = patch.object(choice, "config_file", return_value=self.config)
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.window = choice.FriendlyLauncher()
        self.addCleanup(self.close)

    def close(self):
        self.window._allow_quit = True
        self.window.close()

    def test_button_present_and_connected_to_bulk_install(self):
        home = self.window.cards_home
        self.assertEqual(
            home.update_all_button.text(), "↓ Обновить все скрипты с GitHub")
        self.assertTrue(home.update_all_button.isEnabled())
        with patch.object(self.window, "_bulk_update_start") as start:
            home.update_all_button.click()
        start.assert_called_once_with(install=True)

    def test_toolbar_action_triggers_same_install_workflow(self):
        with patch.object(self.window, "_bulk_update_start") as start:
            self.window.action_github_update_all.trigger()
        start.assert_called_once_with(install=True)
        self.assertEqual(
            self.window.action_github_all.text(), "Проверить все обновления")

    def test_stopped_script_updates_once_with_backup_and_no_restart(self):
        script = self.root / "screenshot.py"
        script.write_text("print('old')\n", encoding="utf-8")
        data = b"print('new')\n"
        result = {
            "updates":[(str(script), {"screenshot.py":data})],
            "current":["Nicholas.py"],
            "errors":[], "downloaded_files":1,
        }
        self.window._bulk_busy = True
        self.window._bulk_auto_install = True
        with patch.object(choice.QMessageBox, "question", return_value=QMessageBox.Yes), \
             patch.object(choice.QMessageBox, "information"), \
             patch.object(self.window, "_run_ids_for_script", return_value=[]), \
             patch.object(self.window, "_check_card_github_statuses"), \
             patch.object(self.window, "_start_script_direct") as restart:
            self.window._bulk_update_finished(result, None)
        self.assertEqual(script.read_bytes(), data)
        restart.assert_not_called()
        self.assertFalse(self.window._bulk_busy)
        self.assertTrue(self.window.cards_home.update_all_button.isEnabled())
        self.assertTrue(list((self.root / ".choice_backups").glob("bundle_*")))

    def test_running_script_stops_then_restarts_after_file_is_replaced(self):
        script = self.root / "screenshot.py"
        script.write_text("print('old')\n", encoding="utf-8")
        data = b"print('new')\n"
        result = {
            "updates":[(str(script), {"screenshot.py":data})],
            "current":[], "errors":[], "downloaded_files":1,
        }
        running = [[24], []]
        self.window._bulk_busy = True
        self.window._bulk_auto_install = True
        with patch.object(choice.QMessageBox, "question", return_value=QMessageBox.Yes), \
             patch.object(choice.QMessageBox, "information"), \
             patch.object(choice.QTimer, "singleShot"), \
             patch.object(self.window, "_run_ids_for_script",
                          side_effect=lambda name: running[0]), \
             patch.object(self.window, "_stop_run_ids") as stop, \
             patch.object(self.window, "_check_card_github_statuses"), \
             patch.object(self.window, "_start_script_direct") as restart:
            self.window._bulk_update_finished(result, None)
            stop.assert_called_once_with([24])
            self.assertEqual(script.read_text(encoding="utf-8"), "print('old')\n")
            running.pop(0)
            self.window._bulk_complete_pending_installs()
        self.assertEqual(script.read_bytes(), data)
        restart.assert_called_once_with(str(script), clear_output=False)
        self.assertFalse(self.window._bulk_pending_installs)

    def test_if_process_cannot_stop_original_code_remains(self):
        script = self.root / "screenshot.py"
        script.write_text("print('old')\n", encoding="utf-8")
        result = {"updates":[(str(script), {"screenshot.py":b"print('new')\n"})],
                  "current":[], "errors":[], "downloaded_files":1}
        self.window._bulk_auto_install = True
        self.window._bulk_busy = True
        with patch.object(choice.QMessageBox, "question", return_value=QMessageBox.Yes), \
             patch.object(choice.QMessageBox, "information"), \
             patch.object(choice.QTimer, "singleShot"), \
             patch.object(self.window, "_run_ids_for_script", return_value=[24]), \
             patch.object(self.window, "_stop_run_ids"), \
             patch.object(self.window, "_check_card_github_statuses"), \
             patch.object(self.window, "_start_script_direct") as restart:
            self.window._bulk_update_finished(result, None)
            self.window._bulk_pending_installs[str(script)]["deadline"] = -1
            self.window._bulk_complete_pending_installs()
        self.assertEqual(script.read_text(encoding="utf-8"), "print('old')\n")
        self.assertTrue(self.window._bulk_install_report["failed"])
        restart.assert_not_called()

    def test_update_all_uses_only_registered_paths_not_scanned_backups(self):
        script = self.root / "screenshot.py"
        script.write_text("print('registered')\n", encoding="utf-8")
        old_folder = self.root / "old_backup"
        old_folder.mkdir()
        copy = old_folder / "screenshot.py"
        copy.write_text("print('backup')\n", encoding="utf-8")
        self.window.settings.home_cards = [str(script)]
        self.window.settings.favorites = [str(script)]
        self.window.all_scripts = [copy]
        with patch.object(choice.threading, "Thread") as worker, \
             patch.object(self.window, "_github_progress_begin"), \
             patch.object(choice, "choice_token_read", return_value=""):
            self.window._bulk_update_start(install=True)
        worker.assert_called_once()
        targets = worker.call_args.kwargs["args"][0]
        self.assertEqual([path for path, cfg in targets], [str(script)])
        self.assertTrue(self.window._bulk_auto_install)
        self.window._bulk_enable_controls()

    def test_other_update_modes_are_blocked_during_batch(self):
        self.window._bulk_busy = True
        with patch.object(choice.QMessageBox, "information") as info, \
             patch.object(choice, "choice_token_read") as token:
            self.window._github_start("pull")
            self.window._self_update_start()
        self.assertEqual(info.call_count, 2)
        token.assert_not_called()
        self.window._bulk_enable_controls()

    def test_nothing_new_does_not_request_install_confirmation(self):
        self.window._bulk_auto_install = True
        self.window._bulk_busy = True
        result = {"updates":[], "current":["A.py", "B.py"],
                  "errors":[], "downloaded_files":0}
        with patch.object(choice.QMessageBox, "question") as question, \
             patch.object(choice.QMessageBox, "information") as info:
            self.window._bulk_update_finished(result, None)
        question.assert_not_called()
        self.assertIn("Актуальных (без скачивания): 2", info.call_args.args[2])
        self.assertFalse(self.window._bulk_busy)


if __name__ == "__main__":
    unittest.main()
