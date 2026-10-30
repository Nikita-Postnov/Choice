import ast
from pathlib import Path
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "Choice.pyw"


class FilterSessionTests(unittest.TestCase):
    def test_filter_state_persisted(self):
        source = SOURCE.read_text(encoding="utf-8-sig")
        tree = ast.parse(source, filename=str(SOURCE))
        settings = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Settings")
        fields = {node.target.id for node in settings.body if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)}
        for name in ("filter_favorites_only", "filter_tag", "filter_search"):
            with self.subTest(field=name):
                self.assertIn(name, fields)
                self.assertIn(f'"{name}": self.{name}', source)
                self.assertIn(f"self.settings.{name} =", source)

    def test_controls_restore_saved_state(self):
        source = SOURCE.read_text(encoding="utf-8-sig")
        self.assertIn("self.fav_only_checkbox.setChecked(bool(self.settings.filter_favorites_only))", source)
        self.assertIn("self.tag_filter_combo.setCurrentText(self.settings.filter_tag or TAG_ALL)", source)
        self.assertIn("self.search_field.setText(self.settings.filter_search or \"\")", source)


if __name__ == "__main__":
    unittest.main()
