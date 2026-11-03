"""Проверки доступности организатора Launcher на главной странице Choice."""
import ast
import unittest
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / "Choice.pyw").read_text(encoding="utf-8")


class OrganizerHomeVisibilityTests(unittest.TestCase):
    def test_home_page_has_visible_organizer_button(self):
        tree = ast.parse(SOURCE)
        home = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                    and node.name == "ManualCardsHome")
        constructor = next(node for node in home.body
                           if isinstance(node, ast.FunctionDef) and node.name == "__init__")
        segment = ast.get_source_segment(SOURCE, constructor)
        self.assertIn('self.organize_launcher_button = QPushButton(', segment)
        self.assertIn('self.organize_launcher_button.setFixedSize(230, 38)', segment)
        self.assertIn('organizer_row.addWidget(self.organize_launcher_button)', segment)
        self.assertIn('layout.addLayout(organizer_row)', segment)

    def test_home_button_opens_same_dialog_as_toolbar_action(self):
        tree = ast.parse(SOURCE)
        launcher = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                        and node.name == "FriendlyLauncher")
        methods = {node.name: node for node in launcher.body
                   if isinstance(node, ast.FunctionDef)}
        body = ast.get_source_segment(SOURCE, methods["_create_main_pages"]) if "_create_main_pages" in methods else SOURCE
        self.assertIn(
            'self.cards_home.organize_launcher_button.clicked.connect(self._choice_organize_launcher)',
            body,
        )
        self.assertIn('ChoiceOrganizerDialog(self, app_folder()).exec()', SOURCE)


if __name__ == "__main__":
    unittest.main()
