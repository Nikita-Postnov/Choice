"""Проверка размеров нижней кнопки обновления Choice и кнопок главной страницы."""
import ast
import unittest
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / "Choice.pyw").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


class ChoiceFooterButtonSizeTests(unittest.TestCase):
    def test_footer_matches_home_action_buttons(self):
        home = next(node for node in TREE.body if isinstance(node, ast.ClassDef) and node.name == "ManualCardsHome")
        home_init = next(node for node in home.body if isinstance(node, ast.FunctionDef) and node.name == "__init__")
        home_sizes = [
            (call.args[0].value, call.args[1].value)
            for call in ast.walk(home_init)
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and call.func.attr == "setFixedSize" and len(call.args) == 2
            and all(isinstance(v, ast.Constant) and isinstance(v.value, int) for v in call.args)
        ]
        self.assertIn((230, 38), home_sizes)
        footer = next(
            node for node in ast.walk(TREE)
            if isinstance(node, ast.FunctionDef) and node.name == "_add_visible_update_button"
        )
        footer_sizes = [
            (call.args[0].value, call.args[1].value)
            for call in ast.walk(footer)
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and call.func.attr == "setFixedSize" and len(call.args) == 2
            and all(isinstance(v, ast.Constant) and isinstance(v.value, int) for v in call.args)
        ]
        self.assertIn((230, 38), footer_sizes)


if __name__ == "__main__":
    unittest.main()
