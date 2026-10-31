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
        config = root / "Data" / "launcher_config.json"
        config.parent.mkdir()
        config_patch = patch.object(choice, "config_file", return_value=config)
        config_patch.start()
        self.addCleanup(config_patch.stop)
        self.window = choice.FriendlyLauncher()
        self.addCleanup(self._close)
        self.window._startup_deferred()
        self.window._pin_home_card(str(self.nicholas))
        self.window._pin_home_card(str(self.screenshot))
        self.home = self.window.cards_home
        self.window.show()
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


if __name__ == "__main__":
    unittest.main()
