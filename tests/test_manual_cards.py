import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QTabWidget


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Choice.pyw"
loader = importlib.machinery.SourceFileLoader("choice_manual_cards_test", str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
choice = importlib.util.module_from_spec(spec)
import sys
sys.modules[spec.name] = choice
loader.exec_module(choice)


class ManualChoiceCardsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.script = self.path / "card_script.pyw"
        self.script.write_text("x = 2\n", encoding="utf-8")
        self.other = self.path / "other.py"
        self.other.write_text("x = 3\n", encoding="utf-8")
        self.config = self.path / "Data" / "launcher_config.json"
        self.config.parent.mkdir()
        self.patch_config = patch.object(choice, "config_file", return_value=self.config)
        self.patch_config.start()
        self.addCleanup(self.patch_config.stop)
        self.window = choice.FriendlyLauncher()
        self.addCleanup(self._close_window)
        self.window._startup_deferred()

    def _close_window(self):
        self.window._allow_quit = True
        self.window.close()

    def test_home_is_first_tab_and_empty_until_manually_pinned(self):
        self.assertEqual(self.window.main_pages.tabText(0), "Главная")
        self.assertIs(self.window.main_pages.currentWidget(), self.window.cards_home)
        self.assertIsInstance(self.window.main_pages, QTabWidget)
        self.assertEqual(self.window.settings.home_cards or [], [])
        self.assertEqual(self.window.cards_home._paths, [])
        self.assertEqual(self.window.scripts_list.selectedItems(), [])

    def test_manual_pin_persists_and_remains_portable(self):
        self.window._pin_home_card(str(self.script))
        self.assertEqual(len(self.window.settings.home_cards), 1)
        self.assertTrue(Path(self.window.settings.home_cards[0]).samefile(self.script))
        self.assertEqual(len(self.window.cards_home._paths), 1)
        self.assertTrue(Path(self.window.cards_home._paths[0]).samefile(self.script))
        saved = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(len(saved["home_cards"]), 1)
        self.assertTrue(Path(saved["home_cards"][0]).samefile(self.script))
        self.window._pin_home_card(str(self.script))
        self.assertEqual(len(self.window.settings.home_cards), 1)

    def test_removing_card_does_not_remove_file(self):
        self.window._pin_home_card(str(self.script))
        self.window._remove_home_card(str(self.script))
        self.assertTrue(self.script.is_file())
        self.assertEqual(self.window.cards_home._paths, [])
        saved = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(saved["home_cards"], [])

    def test_running_state_and_existing_icon_are_displayed(self):
        self.window._pin_home_card(str(self.script))
        self.window.cards_home.set_cards([str(self.script)], {str(self.script)}, {})
        self.assertEqual(self.window.cards_home._active, {str(self.script)})
        self.assertEqual(self.window.cards_home._paths, [str(self.script)])

    def test_only_python_script_types_are_allowed(self):
        invalid = self.path / "anything.txt"
        invalid.write_text("nothing", encoding="utf-8")
        with patch.object(choice.QMessageBox, "warning", return_value=None):
            self.window._pin_home_card(str(invalid))
        self.assertEqual(self.window.settings.home_cards or [], [])
        self.assertTrue(invalid.exists())


if __name__ == "__main__":
    unittest.main()
