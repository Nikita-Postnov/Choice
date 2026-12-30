"""Choice: regression tests for safe settings, editor, profiles and launcher controls."""
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QMessageBox

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("choice_management_test", str(ROOT / "Choice.pyw"))
spec = importlib.util.spec_from_loader(loader.name, loader)
choice = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = choice
loader.exec_module(choice)


class PortableSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "Data").mkdir()
        self.path = self.root / "Data" / "launcher_config.json"
        p = patch.object(choice, "app_folder", return_value=self.root)
        p.start()
        self.addCleanup(p.stop)

    def test_backup_recovers_last_valid_configuration(self):
        first = choice.Settings()
        first.filter_search = "original"
        first.save(self.path)
        second = choice.Settings()
        second.filter_search = "updated"
        second.save(self.path)
        self.assertTrue(self.path.with_name(self.path.name + ".bak").is_file())
        self.path.write_text('{"broken":', encoding="utf-8")
        restored = choice.Settings.load(self.path)
        self.assertEqual(restored.filter_search, "original")

    def test_profiles_and_resume_stay_portable(self):
        script = self.root / "Nicholas.py"
        script.write_text("pass", encoding="utf-8")
        settings = choice.Settings()
        settings.launch_profiles = {"Работа": [str(script)]}
        settings.resume_after_update = [str(script)]
        settings.save(self.path)
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(raw["launch_profiles"], {"Работа": ["Nicholas.py"]})
        self.assertEqual(raw["resume_after_update"], ["Nicholas.py"])
        restored = choice.Settings.load(self.path)
        self.assertEqual(restored.launch_profiles, settings.launch_profiles)
        self.assertEqual(restored.resume_after_update, settings.resume_after_update)

    def test_global_hotkey_requires_safe_modifier_pair(self):
        self.assertEqual(choice.parse_global_hotkey("Ctrl+Alt+F5"), (0x4003, 0x74))
        self.assertEqual(choice.parse_global_hotkey("Ctrl+Shift+1"), (0x4006, ord("1")))
        for invalid in ("", "F5", "Alt+F5", "Ctrl+F4", "Ctrl+Alt+X+X", "Ctrl+Alt+Invalid"):
            self.assertIsNone(choice.parse_global_hotkey(invalid))

    def test_builtin_sources_match_known_repositories(self):
        self.assertEqual(choice.choice_known_github_source("Nicholas.py")["repo"], "Nicholas")
        self.assertEqual(choice.choice_known_github_source("notes_app.py")["path"],
                         "Other_dev/notes_app.py")
        self.assertIsNone(choice.choice_known_github_source("private_script.py"))


class ChoiceEditorAndProfilesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "Data").mkdir()
        self.config = self.root / "Data" / "launcher_config.json"
        self.old = self.root / "old.py"
        self.other = self.root / "other.py"
        self.old.write_text("print('old')\n", encoding="utf-8")
        self.other.write_text("print('other')\n", encoding="utf-8")
        p = patch.object(choice, "config_file", return_value=self.config)
        p.start()
        self.addCleanup(p.stop)
        self.window = choice.FriendlyLauncher()
        self.addCleanup(self.close_window)
        self.window._startup_deferred()

    def close_window(self):
        self.window._allow_quit = True
        self.window.close()

    def test_editor_refuses_to_discard_modified_source(self):
        self.window._editor_load_file(str(self.old))
        self.window.code_editor.moveCursor(choice.QTextCursor.End)
        self.window.code_editor.insertPlainText("print('unsaved')\n")
        with patch.object(choice.QMessageBox, "question",
                          return_value=QMessageBox.Cancel):
            self.window._editor_load_file(str(self.other))
        self.assertEqual(self.window._editor_file_path, str(self.old))
        self.assertTrue(self.window.code_editor.toPlainText().endswith("print('unsaved')\n"))
        self.assertTrue(self.window.code_editor.document().isModified())
        self.assertEqual(self.old.read_text(encoding="utf-8"), "print('old')\n")

    def test_editor_save_is_atomic_and_creates_backup(self):
        self.window._editor_load_file(str(self.old))
        self.window.code_editor.setPlainText("print('new')\n")
        self.assertTrue(self.window._editor_save())
        self.assertEqual(self.old.read_text(encoding="utf-8"), "print('new')\n")
        self.assertEqual((self.root / "old.py.choice.bak").read_text(encoding="utf-8"),
                         "print('old')\n")
        self.assertFalse(self.window.code_editor.document().isModified())

    def test_per_script_arguments_are_not_inherited(self):
        self.window.settings.per_script_args = {str(self.old): "--profile old"}
        self.window._set_current_script(str(self.old))
        self.assertEqual(self.window.args_field.text(), "--profile old")
        self.window._set_current_script(str(self.other))
        self.assertEqual(self.window.args_field.text(), "")
        self.assertEqual(self.window._args_for_script(str(self.other)), [])

    def test_profiles_can_launch_only_missing_processes(self):
        self.window.settings.launch_profiles = {"Работа": [str(self.old), str(self.other)]}
        with patch.object(self.window, "_is_same_script_running", side_effect=[True, False]), \
             patch.object(self.window, "_start_script_direct") as launching, \
             patch.object(choice.QTimer, "singleShot", side_effect=lambda delay, fn: fn()):
            self.window._activate_profile("Работа")
        launching.assert_called_once_with(str(self.other), clear_output=False)

    def test_bulk_update_refuses_to_overwrite_running_application(self):
        payload = {self.old.name: b"print('updated')\\n"}
        self.window._editor_file_path = ""
        with patch.object(self.window, "_is_same_script_running", return_value=True), \
             patch.object(choice, "choice_install_github_bundle") as install, \
             patch.object(choice.QMessageBox, "question", return_value=QMessageBox.No) as message, \
             patch.object(self.window, "_stop_run_ids") as stop:
            self.window._bulk_update_finished(
                {"updates": [(str(self.old), payload)], "current": [], "errors": []}, None)
        install.assert_not_called()
        stop.assert_not_called()
        self.assertIn("остановлены", message.call_args.args[2])

    def test_bulk_update_installs_verified_stopped_scripts(self):
        payload = {self.old.name: b"print('updated')\\n"}
        self.window._editor_file_path = ""
        with patch.object(self.window, "_is_same_script_running", return_value=False), \
             patch.object(choice.QMessageBox, "question", return_value=QMessageBox.Yes), \
             patch.object(choice.QMessageBox, "information"), \
             patch.object(choice, "choice_install_github_bundle", return_value=(self.root, 1)) as install:
            self.window._bulk_update_finished(
                {"updates": [(str(self.old), payload)], "current": [], "errors": []}, None)
        install.assert_called_once_with(str(self.old), payload)

    def test_switch_profile_requires_confirmation_to_stop_other_programs(self):
        self.window.settings.launch_profiles = {"Работа": [str(self.old)]}
        self.window.proc_info = {12: {"script": str(self.other)}}
        class Running:
            def state(self):
                return choice.QProcess.Running
        self.window.processes = {12: Running()}
        with patch.object(choice.QMessageBox, "question", return_value=QMessageBox.No), \
             patch.object(self.window, "_stop_run_ids") as stop, \
             patch.object(self.window, "_start_script_direct") as launch:
            self.window._activate_profile("Работа", replace=True)
        stop.assert_not_called()
        launch.assert_not_called()

    def test_diagnostics_keep_existing_card_selection(self):
        self.window.settings.home_cards = [str(self.old)]
        self.window.settings.process_health = {
            str(self.old): {"starts": 5, "crashes": 2, "last_code": 1}}
        self.window.cards_home.set_cards([str(self.old)], set(), {},
                                         self.window.settings.process_health)
        self.window.cards_home.select_card(str(self.old))
        tile = self.window.cards_home._tiles[str(self.old)]
        labels = [widget.text() for widget in tile.findChildren(choice.QLabel)]
        self.assertTrue(any("Сбоев: 2" in label for label in labels))
        self.assertEqual(self.window.cards_home.selected_path, str(self.old))


if __name__ == "__main__":
    unittest.main()
