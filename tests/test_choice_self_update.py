import tempfile
import unittest
from pathlib import Path
from choice_self_update import replace_with_backup, validate_source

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

if __name__ == "__main__":
    unittest.main()
