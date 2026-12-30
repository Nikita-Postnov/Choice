import tempfile
import time
import unittest
from pathlib import Path

from choice_maintenance import candidates, remove_selected


class SafeCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.logs = self.root / "Data" / "Logs"
        self.logs.mkdir(parents=True)
        self.old = time.time() - 12 * 86400

    def tearDown(self):
        self.temp.cleanup()

    def make_file(self, name, folder=None, old=True):
        file = (folder or self.logs) / name
        file.write_text("test", encoding="utf-8")
        if old:
            import os
            os.utime(file, (self.old, self.old))
        return file

    def test_only_known_suffixes_are_selected(self):
        safe = self.make_file("old.log")
        private = self.make_file("notes.json")
        found = candidates(self.root, "Все", 7)
        self.assertEqual([row[1] for row in found], [safe])
        self.assertTrue(private.exists())

    def test_recent_logs_are_preserved(self):
        recent = self.make_file("new.log", old=False)
        self.assertEqual(candidates(self.root, "Журналы", 7), [])
        self.assertTrue(recent.exists())

    def test_nested_directories_are_not_traversed(self):
        sub = self.logs / "Nested"
        sub.mkdir()
        nested = self.make_file("nested.log", sub)
        self.assertEqual(candidates(self.root, "Журналы", 7), [])
        self.assertTrue(nested.exists())

    def test_changed_file_is_not_removed(self):
        old = self.make_file("old.log")
        selected = candidates(self.root, "Журналы", 7)
        old.write_text("changed content", encoding="utf-8")
        deleted, skipped = remove_selected(self.root, "Журналы", 7, selected)
        self.assertEqual((deleted, skipped), (0, 1))
        self.assertTrue(old.exists())

    def test_selected_stale_log_is_removed(self):
        old = self.make_file("old.log")
        selected = candidates(self.root, "Журналы", 7)
        deleted, skipped = remove_selected(self.root, "Журналы", 7, selected)
        self.assertEqual((deleted, skipped), (1, 0))
        self.assertFalse(old.exists())

    def test_source_file_is_never_a_candidate(self):
        script = self.make_file("Nicholas.py")
        self.assertEqual(candidates(self.root, "Все", 7), [])
        self.assertTrue(script.exists())


if __name__ == "__main__":
    unittest.main()
