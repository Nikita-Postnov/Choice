import importlib.machinery
import importlib.util
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Choice.pyw"
loader = importlib.machinery.SourceFileLoader("choice_np_theme_test", str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
choice = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = choice
loader.exec_module(choice)


class NpThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        self.app.setStyleSheet("")
        self.app.setPalette(QPalette())

    def test_palette_is_dark_with_purple_selection(self):
        choice.apply_np_theme(self.app)
        palette = self.app.palette()
        self.assertEqual(palette.color(QPalette.Window), QColor(choice.NP["bg"]))
        self.assertEqual(palette.color(QPalette.Highlight), QColor(choice.NP["select"]))
        self.assertLess(palette.color(QPalette.Window).lightness(), 40)
        self.assertGreater(palette.color(QPalette.WindowText).lightness(), 200)

    def test_stylesheet_uses_accent_and_is_well_formed(self):
        css = choice.np_stylesheet()
        self.assertIn(choice.NP["neon"], css)
        self.assertEqual(css.count("{"), css.count("}"))
        self.assertNotIn("{c[", css)

    def test_old_blue_accents_are_gone(self):
        text = SOURCE.read_text(encoding="utf-8")
        for blue in ("#2266D4", "#195DAE", "#3079ED", "#8AC1FF", "#2876CF"):
            self.assertNotIn(blue, text)

    def test_theme_colors_are_valid(self):
        for name, value in choice.NP.items():
            self.assertTrue(re.fullmatch(r"#[0-9a-fA-F]{6}", value), name)

    def test_setting_round_trip_and_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Data" / "launcher_config.json"
            path.parent.mkdir()
            self.assertEqual(choice.Settings.load(path).ui_theme, "np")
            settings = choice.Settings()
            settings.ui_theme = "system"
            settings.save(path)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["ui_theme"], "system")
            self.assertEqual(choice.Settings.load(path).ui_theme, "system")

    def test_active_card_has_green_border(self):
        home = choice.ManualCardsHome()
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "tool.py"
            script.write_text("print(1)\n", encoding="utf-8")
            home.set_cards([str(script)], {str(script)}, {})
            tiles = home.findChildren(choice.QFrame, "ChoiceManualCard")
            self.assertTrue(tiles)
            self.assertIn(choice.NP["green"], tiles[0].styleSheet())
            home.set_cards([str(script)], set(), {})
            tiles = home.findChildren(choice.QFrame, "ChoiceManualCard")
            self.assertNotIn(choice.NP["green"], tiles[-1].styleSheet())


if __name__ == "__main__":
    unittest.main()
