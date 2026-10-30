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
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QTabWidget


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

    def test_home_has_compact_personal_header_without_help_text(self):
        home = self.window.cards_home
        texts = [label.text() for label in home.findChildren(QLabel)]
        self.assertIn("Мои приложения", texts)
        self.assertIn("Нет приложений", texts)
        self.assertEqual(home.add_button.text(), "＋ Добавить карточку")
        self.assertNotIn(
            "Карточки твоих приложений. Их можно добавлять и убирать вручную.",
            texts,
        )
        self.assertFalse(any("Нажми" in text for text in texts))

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

    def test_six_cards_are_prepared_automatically_on_first_start(self):
        expected = list(choice.DEFAULT_HOME_CARD_FILES)
        for name in expected:
            (self.path / name).write_text("pass\n", encoding="utf-8")
        self.window.settings.scripts_folder = str(self.path)
        self.window._seed_home_cards_if_needed()
        actual = self.window.settings.home_cards
        self.assertEqual([Path(path).name for path in actual], expected)
        self.assertTrue(self.window.settings.home_cards_seeded)
        self.assertEqual([Path(path).name for path in self.window.cards_home._paths], expected)
        saved = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertTrue(saved["home_cards_seeded"])
        self.assertEqual([Path(path).name for path in saved["home_cards"]], expected)

    def test_card_removed_by_user_does_not_reappear_after_restart(self):
        for name in choice.DEFAULT_HOME_CARD_FILES:
            (self.path / name).write_text("pass\n", encoding="utf-8")
        self.window.settings.scripts_folder = str(self.path)
        self.window._seed_home_cards_if_needed()
        path = next(p for p in self.window.settings.home_cards
                    if Path(p).name == "Nicholas.py")
        self.window._remove_home_card(path)
        self.window._seed_home_cards_if_needed()
        self.assertEqual(len(self.window.settings.home_cards), 5)
        self.assertNotIn(path, self.window.settings.home_cards)
        restored = choice.Settings.load(self.config)
        self.assertTrue(restored.home_cards_seeded)
        self.assertEqual(len(restored.home_cards), 5)
        self.assertTrue(Path(path).is_file())

    def test_existing_card_is_not_duplicated_by_initial_fill(self):
        for name in choice.DEFAULT_HOME_CARD_FILES:
            (self.path / name).write_text("pass\n", encoding="utf-8")
        self.window._pin_home_card(str(self.path / "Nicholas.py"))
        self.window.settings.scripts_folder = str(self.path)
        self.window._seed_home_cards_if_needed()
        self.assertEqual(len(self.window.settings.home_cards), 6)
        self.assertEqual(
            [Path(p).name for p in self.window.settings.home_cards].count("Nicholas.py"), 1
        )

    def test_only_existing_known_applications_are_seeded(self):
        self.window.settings.scripts_folder = str(self.path)
        self.window._seed_home_cards_if_needed()
        self.assertFalse(self.window.settings.home_cards_seeded)
        (self.path / "Screenshot.py").write_text("pass\n", encoding="utf-8")
        (self.path / "unrelated.py").write_text("pass\n", encoding="utf-8")
        self.window._seed_home_cards_if_needed()
        self.assertEqual(
            [Path(path).name for path in self.window.settings.home_cards],
            ["Screenshot.py"],
        )
        self.assertTrue(self.window.settings.home_cards_seeded)

    def test_python_icon_has_blue_and_yellow_shapes(self):
        icon = choice.python_card_icon()
        self.assertFalse(icon.isNull())
        img = icon.pixmap(64, 64).toImage()
        blue = QColor("#3776AB")
        yellow = QColor("#FFD43B")
        colors = [img.pixelColor(x, y) for x in range(64) for y in range(64)]
        self.assertTrue(any(pixel == blue for pixel in colors))
        self.assertTrue(any(pixel == yellow for pixel in colors))

    def test_card_displays_python_badge_and_generated_logo(self):
        self.window._pin_home_card(str(self.script))
        tile = self.window.cards_home._make_card(str(self.script))
        badges = tile.findChildren(QLabel, "ChoicePythonBadge")
        self.assertEqual(len(badges), 1)
        self.assertEqual(badges[0].text(), "Python")
        icons = [
            label for label in tile.findChildren(QLabel)
            if label.pixmap() and not label.pixmap().isNull()
        ]
        self.assertEqual(len(icons), 1)
        self.assertFalse(icons[0].pixmap().isNull())
        tile.deleteLater()

    def test_user_supplied_icon_overrides_python_logo(self):
        icon_path = self.path / "specific.png"
        img = QPixmap(64, 64)
        img.fill(QColor("#E020AF"))
        self.assertTrue(img.save(str(icon_path)))
        self.window.cards_home.set_cards(
            [str(self.script)], set(), {str(self.script): str(icon_path)}
        )
        tile = self.window.cards_home._make_card(str(self.script))
        icons = [
            label for label in tile.findChildren(QLabel)
            if label.pixmap() and not label.pixmap().isNull()
        ]
        self.assertEqual(len(icons), 1)
        self.assertEqual(icons[0].pixmap().toImage().pixelColor(18, 18), QColor("#E020AF"))
        self.assertEqual(tile.findChildren(QLabel, "ChoicePythonBadge")[0].text(), "Python")
        tile.deleteLater()

    def test_only_python_script_types_are_allowed(self):
        invalid = self.path / "anything.txt"
        invalid.write_text("nothing", encoding="utf-8")
        with patch.object(choice.QMessageBox, "warning", return_value=None):
            self.window._pin_home_card(str(invalid))
        self.assertEqual(self.window.settings.home_cards or [], [])
        self.assertTrue(invalid.exists())


if __name__ == "__main__":
    unittest.main()
