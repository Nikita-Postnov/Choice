"""Регрессия кнопки по умолчанию в диалогах установки обновлений Choice."""
import ast
import unittest
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / "Choice.pyw").read_text(encoding="utf-8")


class GithubUpdateConfirmationTests(unittest.TestCase):
    def test_update_confirmations_default_to_yes(self):
        tree = ast.parse(SOURCE)
        dialogs = {}
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call):
                continue
            fn = call.func
            if not (isinstance(fn, ast.Attribute) and fn.attr == "question"
                    and isinstance(fn.value, ast.Name) and fn.value.id == "QMessageBox"):
                continue
            if len(call.args) < 5:
                continue
            title = call.args[1]
            if not isinstance(title, ast.Constant) or not isinstance(title.value, str):
                continue
            if title.value not in (
                "Обновление Choice",
                "Обновить все скрипты с GitHub",
                "Обновление с GitHub",
            ):
                continue
            default = call.args[4]
            self.assertIsInstance(default, ast.Attribute, title.value)
            self.assertIsInstance(default.value, ast.Name, title.value)
            self.assertEqual(default.value.id, "QMessageBox", title.value)
            self.assertEqual(default.attr, "Yes", title.value)
            dialogs[title.value] = True
        self.assertEqual(set(dialogs), {
            "Обновление Choice",
            "Обновить все скрипты с GitHub",
            "Обновление с GitHub",
        })

    def test_other_confirmations_keep_their_original_defaults(self):
        self.assertIn(
            'self, "Отправка на GitHub",', SOURCE
        )
        self.assertIn(
            'QMessageBox.Yes | QMessageBox.No, QMessageBox.No',
            SOURCE,
        )


if __name__ == "__main__":
    unittest.main()
