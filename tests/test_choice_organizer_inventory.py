"""Регрессии отчёта о структуре Launcher без импорта Qt."""
import ast
import tempfile
import unittest
from pathlib import Path


SOURCE = (Path(__file__).resolve().parents[1] / "Choice.pyw").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)
FUNCTION_NAMES = {"choice_organizer_topic", "choice_organizer_plan",
                  "choice_organizer_inventory", "choice_organizer_inventory_summary"}
CONSTANT_NAMES = {"_ORGANIZER_DIR", "_ORGANIZER_META", "_ORGANIZER_CACHE_NAMES",
                  "_ORGANIZER_STOP_DIRS", "_ORGANIZER_DOCUMENT_SUFFIXES",
                  "_ORGANIZER_KEEP_FILES", "_ORGANIZER_TOPICS"}
NODES = []
for node in TREE.body:
    if isinstance(node, ast.FunctionDef) and node.name in FUNCTION_NAMES:
        NODES.append(node)
    elif isinstance(node, ast.Assign) and any(
        isinstance(target, ast.Name) and target.id in CONSTANT_NAMES for target in node.targets
    ):
        NODES.append(node)
assert len(NODES) == len(FUNCTION_NAMES) + len(CONSTANT_NAMES)
NS = {"Path": Path}
exec(compile(ast.Module(body=NODES, type_ignores=[]), "Choice.pyw", "exec"), NS)


class OrganizerInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_protected_directories_are_visible_but_never_actionable(self):
        for name in ("Runtime", "Data", "NicholasVoice", "noteapp", ".git"):
            (self.root / name).mkdir()
            (self.root / name / "cached.pyc").write_bytes(b"important")
        (self.root / "Nicholas.py").write_text("print(123)", encoding="utf-8")
        inv = NS["choice_organizer_inventory"](self.root)
        plan = NS["choice_organizer_plan"](self.root)
        self.assertEqual(len(inv), 6)
        self.assertEqual(plan, [])
        self.assertIn("Распознавание речи", next(item for item in inv
                      if item["name"] == "NicholasVoice")["reason"])
        self.assertTrue(all(item["category"] in ("Папка", "Рабочий файл")
                            for item in inv))

    def test_inventory_shows_hidden_root_objects_but_no_subdirectory_content(self):
        (self.root / "noteapp").mkdir()
        (self.root / "noteapp" / "secret.db").write_bytes(b"never list")
        (self.root / "notes_app.py").write_text("print('x')", encoding="utf-8")
        (self.root / "screenshot-manual.pdf").write_bytes(b"manual")
        inv = NS["choice_organizer_inventory"](self.root)
        names = {item["name"] for item in inv}
        self.assertEqual(names, {"noteapp", "notes_app.py", "screenshot-manual.pdf"})
        self.assertEqual(len(NS["choice_organizer_plan"](self.root)), 1)
        self.assertEqual(NS["choice_organizer_inventory_summary"](
            inv, NS["choice_organizer_plan"](self.root))["candidates"], 1)

    def test_read_only_inventory_does_not_modify_files(self):
        path = self.root / "punto-help.txt"
        path.write_bytes(b"keep original")
        before = sorted(self.root.iterdir())
        NS["choice_organizer_inventory"](self.root)
        self.assertEqual(before, sorted(self.root.iterdir()))
        self.assertEqual(path.read_bytes(), b"keep original")

    def test_dialog_contains_separate_read_only_tab_and_report(self):
        self.assertIn('self.pages.addTab(inventory_page, "Структура Launcher (только просмотр)")',
                      SOURCE)
        self.assertIn('self.pages.addTab(self.listing, "Безопасные действия")', SOURCE)
        self.assertIn("def _save_inventory_report(self)", SOURCE)
        self.assertIn("def _render_inventory(self", SOURCE)


if __name__ == "__main__":
    unittest.main()
