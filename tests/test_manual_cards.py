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

    def test_custom_png_icon_is_visible_immediately_and_portable(self):
        from unittest.mock import patch
        self.window._pin_home_card(str(self.script))
        self.window._set_current_script(str(self.script))
        source = self.path / "brand-icon.png"
        image = QPixmap(80, 80)
        image.fill(QColor("#ED2537"))
        self.assertTrue(image.save(str(source), "PNG"))
        with patch.object(choice, "app_folder", return_value=self.path), \
             patch.object(choice.QFileDialog, "getOpenFileName",
                          return_value=(str(source), "Изображения")):
            self.window._pick_icon_for_current_script()
        mapped = self.window.settings.per_script_icon[str(self.script)]
        cached = Path(mapped)
        self.assertTrue(cached.is_file())
        self.assertEqual(cached.parent, self.path / "Data" / "choice_icons")
        self.assertNotEqual(cached, source)
        shortcut_icon = cached.with_suffix(".ico")
        self.assertTrue(shortcut_icon.is_file())
        self.assertEqual(shortcut_icon.read_bytes()[:6], b"\x00\x00\x01\x00\x01\x00")
        self.assertEqual(self.window._icon_for_script(str(self.script)), str(shortcut_icon))
        label = next(
            w for w in self.window.cards_home._tiles[str(self.script)].findChildren(QLabel)
            if w.pixmap() is not None and not w.pixmap().isNull()
        )
        self.assertEqual(label.pixmap().toImage().pixelColor(18, 18), QColor("#ED2537"))
        stored = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertTrue(stored["per_script_icon"])
        self.assertEqual(choice.Settings.load(self.config).per_script_icon[str(self.script)], mapped)

    def test_can_choose_real_ico_and_display_it_on_card(self):
        self.window._pin_home_card(str(self.script))
        self.window._set_current_script(str(self.script))
        png = self.path / "source-icon.png"
        pixmap = QPixmap(128, 128)
        pixmap.fill(QColor("#1565C0"))
        self.assertTrue(pixmap.save(str(png), "PNG"))
        ico = choice.choice_windows_ico_for_png(png)
        self.assertTrue(ico.is_file())
        with patch.object(choice, "app_folder", return_value=self.path), \
             patch.object(choice.QFileDialog, "getOpenFileName",
                          return_value=(str(ico), "Иконки")):
            self.window._pick_icon_for_current_script()
        cached = Path(self.window.settings.per_script_icon[str(self.script)])
        self.assertEqual(cached.suffix, ".png")
        self.assertTrue(cached.with_suffix(".ico").is_file())
        icon_label = next(
            w for w in self.window.cards_home._tiles[str(self.script)].findChildren(QLabel)
            if w.pixmap() is not None and not w.pixmap().isNull()
        )
        self.assertEqual(icon_label.pixmap().toImage().pixelColor(18, 18),
                         QColor("#1565C0"))

    def test_large_ico_frame_is_normalized_to_256_pixels(self):
        source = self.path / "large-icon.ico"
        source.write_bytes(b"existing ico data")
        large = QPixmap(512, 768)
        large.fill(QColor("#EF5350"))
        with patch.object(choice, "app_folder", return_value=self.path), \
             patch.object(choice, "choice_load_custom_icon", return_value=large):
            saved = choice.choice_save_custom_icon(str(self.script), source)
        image = QPixmap(str(saved))
        self.assertFalse(image.isNull())
        self.assertLessEqual(image.width(), 256)
        self.assertLessEqual(image.height(), 256)
        self.assertEqual((image.width(), image.height()), (171, 256))
        self.assertTrue(saved.with_suffix(".ico").is_file())

    def test_reset_icon_updates_card_immediately_and_preserves_source(self):
        self.window._pin_home_card(str(self.script))
        self.window._set_current_script(str(self.script))
        source = self.path / "brand-icon.png"
        image = QPixmap(64, 64)
        image.fill(QColor("#EE1100"))
        self.assertTrue(image.save(str(source), "PNG"))
        with patch.object(choice, "app_folder", return_value=self.path), \
             patch.object(choice.QFileDialog, "getOpenFileName",
                          return_value=(str(source), "Изображения")):
            self.window._pick_icon_for_current_script()
        self.window._clear_icon_for_current_script()
        self.assertNotIn(str(self.script), self.window.settings.per_script_icon)
        tile = self.window.cards_home._tiles[str(self.script)]
        icons = [lab.pixmap() for lab in tile.findChildren(QLabel)
                 if lab.pixmap() is not None and not lab.pixmap().isNull()]
        self.assertEqual(len(icons), 1)
        pixels = [icons[0].toImage().pixelColor(x, y)
                  for x in range(36) for y in range(36)]
        self.assertIn(QColor("#3776AB"), pixels)
        self.assertTrue(source.is_file())
        self.assertNotIn(str(self.script),
                         choice.Settings.load(self.config).per_script_icon or {})

    def test_invalid_icon_file_does_not_mutate_settings(self):
        self.window._pin_home_card(str(self.script))
        self.window._set_current_script(str(self.script))
        invalid = self.path / "not-an-icon.txt"
        invalid.write_text("not image", encoding="utf-8")
        with patch.object(choice.QFileDialog, "getOpenFileName",
                          return_value=(str(invalid), "Все файлы")), \
             patch.object(choice.QMessageBox, "warning") as warning:
            self.window._pick_icon_for_current_script()
        warning.assert_called_once()
        self.assertNotIn(str(self.script), self.window.settings.per_script_icon or {})

    def test_executable_icon_uses_native_file_icon_provider(self):
        from PySide6.QtGui import QIcon
        source = self.path / "custom.exe"
        source.write_bytes(b"MZ-test")
        color = QPixmap(80, 80)
        color.fill(QColor("#00DD99"))
        with patch.object(choice, "QFileIconProvider") as provider:
            provider.return_value.icon.return_value = QIcon(color)
            result = choice.choice_load_custom_icon(source)
        self.assertEqual(result.toImage().pixelColor(25, 25), QColor("#00DD99"))
        provider.return_value.icon.assert_called_once()

    def test_only_python_script_types_are_allowed(self):
        invalid = self.path / "anything.txt"
        invalid.write_text("nothing", encoding="utf-8")
        with patch.object(choice.QMessageBox, "warning", return_value=None):
            self.window._pin_home_card(str(invalid))
        self.assertEqual(self.window.settings.home_cards or [], [])
        self.assertTrue(invalid.exists())


if __name__ == "__main__":
    unittest.main()
