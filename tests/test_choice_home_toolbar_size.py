"""Регрессия одинакового размера кнопок на главной странице Choice."""
import ast
import unittest
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / "Choice.pyw").read_text(encoding="utf-8")


class HomeActionButtonsSizeTests(unittest.TestCase):
    def test_three_home_buttons_use_one_fixed_size(self):
        tree = ast.parse(SOURCE)
        cls = next(
            node for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name == "ManualCardsHome"
        )
        constructor = next(
            node for node in cls.body
            if isinstance(node, ast.FunctionDef) and node.name == "__init__"
        )
        fixed = [
            node for node in ast.walk(constructor)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "setFixedSize"
            and len(node.args) == 2
            and all(isinstance(arg, ast.Constant) and isinstance(arg.value, int) for arg in node.args)
            and [arg.value for arg in node.args] == [230, 38]
        ]
        # Отдельная кнопка органайзера тоже имеет тот же размер.
        self.assertEqual(len(fixed), 2)
        loop = next(
            node for node in ast.walk(constructor)
            if isinstance(node, ast.For)
            and any(
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "setFixedSize"
                for statement in node.body
                for call in ast.walk(statement)
            )
        )
        self.assertEqual(
            [elt.attr for elt in loop.iter.elts],
            ["add_button", "refresh_github_button", "update_all_button"],
        )


if __name__ == "__main__":
    unittest.main()
