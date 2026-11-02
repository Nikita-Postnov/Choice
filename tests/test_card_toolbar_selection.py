import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Choice.pyw"
loader = importlib.machinery.SourceFileLoader("choice_selected_cards_test", str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
choice = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = choice
loader.exec_module(choice)


class SelectedHomeCardsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.nicholas = root / "Nicholas.py"
        self.screenshot = root / "Screenshot.py"
        self.nicholas.write_text("pass\n", encoding="utf-8")
        self.screenshot.write_text("pass\n", encoding="utf-8")
        self.nicholas = self.nicholas.resolve()
        self.screenshot = self.screenshot.resolve()
        config = root / "Data" / "launcher_config.json"
        config.parent.mkdir()
        config_patch = patch.object(choice, "config_file", return_value=config)
        config_patch.start()
        self.addCleanup(config_patch.stop)
        self.window = choice.FriendlyLauncher()
        self.addCleanup(self._close)
        self.window._startup_deferred()
        self.window.show()
        QApplication.processEvents()
        self.window.settings.home_cards = [str(self.nicholas), str(self.screenshot)]
        self.window.settings.home_cards_seeded = True
        self.window._refresh_home_cards()
        self.home = self.window.cards_home
        QApplication.processEvents()

    def _close(self):
        self.window._allow_quit = True
        self.window.close()

    def _card(self, path):
        return self.home._tiles[str(path)]

    def test_startup_does_not_preselect_previous_script(self):
        self.home.select_card(str(self.nicholas))
        self.window.settings.last_script_path = str(self.nicholas)
        self.window._startup_deferred()
        self.assertEqual(self.home.selected_path, "")
        self.assertEqual(self.window.selected_script_indicator.text(), "Скрипт не выбран")
        self.assertFalse(self.window.action_run.isEnabled())
        self.assertEqual(self.window.settings.last_script_path, str(self.nicholas))

    def test_no_selection_does_not_target_previous_script(self):
        self.home.select_card("")
        self.window.settings.last_script_path = str(self.nicholas)
        self.window._update_toolbar_selection()
        self.assertEqual(self.home.selected_path, "")
        self.assertEqual(self.window.selected_script_indicator.text(), "Скрипт не выбран")
        for action in (
            self.window.action_run,
            self.window.action_restart,
            self.window.action_github_pull,
            self.window.action_github_push,
            self.window.action_open_in_editor,
        ):
            self.assertFalse(action.isEnabled())

    def test_click_selects_exact_card_and_updates_toolbar(self):
        QTest.mouseClick(self._card(self.screenshot), Qt.MouseButton.LeftButton)
        self.assertEqual(self.home.selected_path, str(self.screenshot))
        self.assertEqual(self.window._current_script_path(), str(self.screenshot))
        self.assertEqual(self.window.selected_script_indicator.text(), "Выбран: Screenshot.py")
        self.assertIn(choice.NP["neon"], self._card(self.screenshot).styleSheet())
        self.assertIn("2px solid", self._card(self.screenshot).styleSheet())
        self.assertTrue(self.window.action_run.isEnabled())
        self.assertTrue(self.window.action_github_pull.isEnabled())

        QTest.mouseClick(self._card(self.nicholas), Qt.MouseButton.LeftButton)
        self.assertEqual(self.home.selected_path, str(self.nicholas))
        self.assertEqual(self.window._current_script_path(), str(self.nicholas))
        self.assertNotIn("2px solid", self._card(self.screenshot).styleSheet())
        self.assertIn("2px solid", self._card(self.nicholas).styleSheet())

    def test_selection_persists_when_cards_are_redrawn(self):
        self.home.select_card(str(self.nicholas))
        self.home.set_cards([str(self.nicholas), str(self.screenshot)],
                            {str(self.screenshot)}, {})
        self.assertEqual(self.home.selected_path, str(self.nicholas))
        self.assertIn("2px solid", self._card(self.nicholas).styleSheet())
        self.assertIn(choice.NP["green"], self._card(self.screenshot).styleSheet())

    def test_removing_selected_card_clears_toolbar(self):
        self.home.select_card(str(self.nicholas))
        self.window._remove_home_card(str(self.nicholas))
        self.assertEqual(self.home.selected_path, "")
        self.assertFalse(self.window.action_run.isEnabled())
        self.assertFalse(self.window.action_github_push.isEnabled())
        self.assertTrue(self.nicholas.is_file())

    def test_stop_on_home_only_targets_selected_card(self):
        class Running:
            def state(self):
                return choice.QProcess.Running

        self.window.proc_info = {
            1: {"script": str(self.nicholas)},
            2: {"script": str(self.screenshot)},
        }
        self.window.processes = {1: Running(), 2: Running()}
        self.home.select_card(str(self.screenshot))
        self.assertEqual(self.window._selected_run_ids(), [2])
        self.home.select_card(str(self.nicholas))
        self.assertEqual(self.window._selected_run_ids(), [1])
        self.home.select_card("")
        self.assertEqual(self.window._selected_run_ids(), [])


    def test_card_action_switches_between_launch_and_stop(self):
        from PySide6.QtWidgets import QPushButton

        self.home.set_cards([str(self.nicholas), str(self.screenshot)], set(), {})
        action = self._card(self.nicholas).findChild(QPushButton, "ChoiceCardAction")
        self.assertEqual(action.text(), "▶ Запустить")
        self.assertTrue(action.isEnabled())
        self.home.set_cards([str(self.nicholas), str(self.screenshot)],
                            {str(self.nicholas)}, {})
        action = self._card(self.nicholas).findChild(QPushButton, "ChoiceCardAction")
        self.assertEqual(action.text(), "■ Остановить")
        self.assertTrue(action.isEnabled())
        other = self._card(self.screenshot).findChild(QPushButton, "ChoiceCardAction")
        self.assertEqual(other.text(), "▶ Запустить")

    def test_card_stop_targets_only_its_own_running_process(self):
        from PySide6.QtWidgets import QPushButton

        class Running:
            def state(self):
                return choice.QProcess.Running

        previous_processes = self.window.processes
        previous_info = self.window.proc_info
        try:
            self.window.proc_info = {
                17: {"script": str(self.nicholas)},
                18: {"script": str(self.screenshot)},
            }
            self.window.processes = {17: Running(), 18: Running()}
            self.home.set_cards([str(self.nicholas), str(self.screenshot)],
                                {str(self.nicholas), str(self.screenshot)}, {})
            self.home.select_card(str(self.screenshot))
            with patch.object(self.window, "_stop_run_ids") as stopping:
                button = self._card(self.nicholas).findChild(QPushButton, "ChoiceCardAction")
                button.click()
                stopping.assert_called_once_with([17])
            self.assertEqual(self.home.selected_path, str(self.nicholas))
            self.assertEqual(self.window._run_ids_for_script(str(self.screenshot)), [18])
        finally:
            self.window.processes = previous_processes
            self.window.proc_info = previous_info
            self.home.set_cards([str(self.nicholas), str(self.screenshot)], set(), {})

    def test_github_download_progress_is_visible_and_tracks_actual_count(self):
        bar = self.window.github_progress_bar
        label = self.window.github_progress_label
        self.assertFalse(bar.isVisible())
        self.window._github_progress_begin("Получаю список файлов…")
        self.assertFalse(bar.isHidden())
        self.assertEqual((bar.minimum(), bar.maximum()), (0, 0))
        self.window._github_progress_update(5, 12, "Загружен noteapp/app/tray.py")
        self.assertEqual((bar.minimum(), bar.maximum(), bar.value()), (0, 12, 5))
        self.assertIn("Файлов: 5/12", label.text())
        self.assertIn("tray.py", label.toolTip())
        self.window._github_progress_end()
        self.assertTrue(bar.isHidden())
        self.assertTrue(label.isHidden())


    def test_github_unchanged_bundle_shows_persistent_result_and_dialog(self):
        from PySide6.QtWidgets import QMessageBox

        script = str(self.nicholas)
        self.home.select_card(script)
        result = {
            "operation": "pull", "script": script,
            "unchanged": True, "stats": {"checked": 31, "downloaded": 0},
        }
        with patch.object(QMessageBox, "information") as information:
            self.window._github_finished(result, None)
        label = self.home.github_result_label
        self.assertFalse(label.isHidden())
        self.assertIn("Nicholas.py", label.text())
        self.assertIn("31 файлов", label.text())
        self.assertIn("скачано 0", label.text())
        self.assertIn("обновлено 0", label.text())
        information.assert_called_once()
        self.assertIn("Обновление не требуется", information.call_args.args[2])
        self.assertIn("Скачано файлов: 0", information.call_args.args[2])

        self.home.select_card(str(self.screenshot))
        QApplication.processEvents()
        self.assertFalse(label.isHidden())
        self.assertIn("Nicholas.py", label.text())

    def test_github_failure_remains_visible_and_reports_error(self):
        from PySide6.QtWidgets import QMessageBox

        with patch.object(QMessageBox, "warning") as warning:
            self.window._github_finished(None, "GitHub: HTTP 503")
        label = self.home.github_result_label
        self.assertFalse(label.isHidden())
        self.assertIn("HTTP 503", label.text())
        self.assertIn(choice.NP["red"], label.styleSheet())
        warning.assert_called_once()

    def test_github_new_operation_replaces_previous_result(self):
        self.window._github_show_result("notes_app.py: установлена актуальная версия.")
        self.window._github_show_result("Screenshot.py: проверяю…", "info")
        label = self.home.github_result_label
        self.assertIn("Screenshot.py", label.text())
        self.assertNotIn("notes_app.py", label.text())
        self.assertIn(choice.NP["accent_hi"], label.styleSheet())


if __name__ == "__main__":
    unittest.main()
