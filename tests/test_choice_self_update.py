import tempfile
import unittest
from pathlib import Path
from choice_self_update import replace_with_backup, validate_source, prepare_extras

class UpdateTests(unittest.TestCase):
    def test_valid_python(self):
        validate_source(b'print("ok")\n')

    def test_invalid_python(self):
        with self.assertRaises(SyntaxError):
            validate_source(b'def broken(:')

    def test_backup_and_replace(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            target = root / "Choice.pyw"
            staged = root / "new.pyw"
            target.write_text('print("old")\n')
            staged.write_text('print("new")\n')
            backup = replace_with_backup(target, staged)
            self.assertEqual(target.read_text(), 'print("new")\n')
            self.assertEqual(backup.read_text(), 'print("old")\n')

    def test_invalid_update_preserves_original(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            target = root / "Choice.pyw"
            staged = root / "new.pyw"
            target.write_text('print("old")\n')
            staged.write_text('invalid python !')
            with self.assertRaises(SyntaxError):
                replace_with_backup(target, staged)
            self.assertEqual(target.read_text(), 'print("old")\n')

    def test_matching_extras_are_left_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            extras = root / "extras"
            extras.mkdir()
            for name in ("choice_automations.py", "choice_maintenance.py"):
                (extras / name).write_bytes(b"pass\n")
                (root / name).write_bytes(b"pass\n")
            self.assertEqual(prepare_extras(extras, root), [])

    def test_missing_or_outdated_extras_are_staged_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            extras = root / "extras"
            extras.mkdir()
            for name in ("choice_automations.py", "choice_maintenance.py"):
                (extras / name).write_bytes(b"pass\n")
            (root / "choice_maintenance.py").write_bytes(b"pass\n")
            staged = prepare_extras(extras, root)
            self.assertEqual([entry[0].name for entry in staged],
                             ["choice_automations.py"])
            self.assertIsNone(staged[0][2])

    def test_invalid_module_prevents_staging(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            extras = root / "extras"
            extras.mkdir()
            (extras / "choice_automations.py").write_bytes(b"pass\n")
            (extras / "choice_maintenance.py").write_bytes(b"def bad(:\n")
            with self.assertRaises(SyntaxError):
                prepare_extras(extras, root)

if __name__ == "__main__":
    unittest.main()
