"""Изолированные тесты безопасной сортировки Launcher без Qt."""
import ast
import json
import hashlib
import os
import shutil
import tempfile
import time
import unittest
import uuid
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / "Choice.pyw").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)
FUNCTIONS = {
    "choice_organizer_topic", "choice_organizer_plan", "_choice_organizer_session_dir",
    "choice_organizer_apply", "choice_organizer_restore"
}
CONSTANTS = {
    "_ORGANIZER_DIR", "_ORGANIZER_META", "_ORGANIZER_CACHE_NAMES",
    "_ORGANIZER_STOP_DIRS", "_ORGANIZER_DOCUMENT_SUFFIXES",
    "_ORGANIZER_KEEP_FILES", "_ORGANIZER_TOPICS"
}
NODES = []
for node in TREE.body:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in FUNCTIONS:
        NODES.append(node)
    elif isinstance(node, ast.Assign) and any(
        isinstance(target, ast.Name) and target.id in CONSTANTS for target in node.targets
    ):
        NODES.append(node)

assert len(NODES) == len(FUNCTIONS) + len(CONSTANTS)
ENV = {
    "os": os, "Path": Path, "json": json, "shutil": shutil,
    "time": time, "uuid": uuid, "hashlib": hashlib,
}
exec(compile(ast.Module(body=NODES, type_ignores=[]), "choice_organizer", "exec"), ENV)


class ChoiceOrganizerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def test_classifies_root_documents_without_touching_scripts_or_data(self):
        (self.root / "Nicholas_notes.docx").write_text("Описание", encoding="utf-8")
        (self.root / "screenshot-guide.pdf").write_text("Памятка", encoding="utf-8")
        (self.root / "Choice.pyw").write_text("print('stay')", encoding="utf-8")
        (self.root / "requirements.txt").write_text("PySide6", encoding="utf-8")
        (self.root / "Runtime").mkdir()
        (self.root / "Runtime" / "punto.zip").write_text("system", encoding="utf-8")
        (self.root / "Data").mkdir()
        (self.root / "Data" / "notes.pdf").write_text("private", encoding="utf-8")
        plan = ENV["choice_organizer_plan"](self.root)
        self.assertEqual(len(plan), 2)
        self.assertEqual(
            sorted(entry["target"].relative_to(self.root).as_posix() for entry in plan),
            ["Разобранное Launcher/Nicholas/Nicholas_notes.docx",
             "Разобранное Launcher/Screenshot/screenshot-guide.pdf"],
        )

    def test_nested_caches_are_never_candidates(self):
        for folder_name in ("NicholasVoice", "noteapp", "Runtime", "Data", "vendor"):
            cache = self.root / folder_name / "vendor" / "lib" / "__pycache__"
            cache.mkdir(parents=True)
            (cache / "module.pyc").write_bytes(b"keep")
        root_cache = self.root / "__pycache__"
        root_cache.mkdir()
        (root_cache / "choice.pyc").write_bytes(b"keep")
        plan = ENV["choice_organizer_plan"](self.root)
        self.assertEqual(plan, [])
        self.assertTrue(root_cache.exists())

    def test_only_root_tool_cache_is_quarantined_and_restorable(self):
        cache = self.root / ".pytest_cache"
        cache.mkdir()
        (cache / "state").write_bytes(b"temporary")
        plan = ENV["choice_organizer_plan"](self.root)
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0]["kind"], "cache")
        count, errors = ENV["choice_organizer_apply"](self.root, plan)
        self.assertEqual((count, errors), (1, []))
        self.assertFalse(cache.exists())
        restored, errors = ENV["choice_organizer_restore"](self.root)
        self.assertEqual((restored, errors), (1, []))
        self.assertEqual((cache / "state").read_bytes(), b"temporary")

    def test_document_copy_keeps_original_and_restore_removes_only_copy(self):
        source = self.root / "punto-guide.pdf"
        source.write_bytes(b"manual")
        plan = ENV["choice_organizer_plan"](self.root)
        count, errors = ENV["choice_organizer_apply"](self.root, plan)
        self.assertEqual((count, errors), (1, []))
        target = self.root / "Разобранное Launcher" / "Punto" / source.name
        self.assertEqual(source.read_bytes(), b"manual")
        self.assertEqual(target.read_bytes(), b"manual")
        restored, errors = ENV["choice_organizer_restore"](self.root)
        self.assertEqual((restored, errors), (1, []))
        self.assertEqual(source.read_bytes(), b"manual")
        self.assertFalse(target.exists())

    def test_restore_preserves_modified_copy_and_original(self):
        source = self.root / "notes.pdf"
        source.write_bytes(b"original")
        plan = ENV["choice_organizer_plan"](self.root)
        ENV["choice_organizer_apply"](self.root, plan)
        target = self.root / "Разобранное Launcher" / "Notes" / "notes.pdf"
        target.write_bytes(b"changed")
        restored, errors = ENV["choice_organizer_restore"](self.root)
        self.assertEqual(restored, 0)
        self.assertTrue(errors)
        self.assertEqual(source.read_bytes(), b"original")
        self.assertEqual(target.read_bytes(), b"changed")

    def test_stale_plan_cannot_move_new_or_modified_file_target(self):
        source = self.root / "nicholas-export.zip"
        source.write_bytes(b"archive")
        plan = ENV["choice_organizer_plan"](self.root)
        forged = dict(plan[0], target=self.root / "Data" / "important.zip")
        count, _errors = ENV["choice_organizer_apply"](self.root, [forged])
        self.assertEqual(count, 0)
        self.assertTrue(source.exists())

    def test_interface_exposes_organizer_action_and_dialog(self):
        self.assertIn('QAction("Навести порядок в Launcher…", self)', SOURCE)
        self.assertIn('self.action_organize_launcher.triggered.connect(self._choice_organize_launcher)', SOURCE)
        self.assertIn("class ChoiceOrganizerDialog(QDialog):", SOURCE)
        self.assertIn('self.action_organize_launcher', SOURCE)


if __name__ == "__main__":
    unittest.main()
