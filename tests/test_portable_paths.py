"""Статические проверки переносимых путей Choice."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Choice.pyw"

class PortableLaunchTests(unittest.TestCase):
    def test_launcher_root_points_to_parent_not_data(self):
        code = SOURCE.read_text(encoding="utf-8-sig")
        ast.parse(code, filename=str(SOURCE))
        self.assertNotIn('env.insert("LAUNCHER_ROOT", str(data_dir()))', code)
        self.assertEqual(code.count('env.insert("LAUNCHER_ROOT", str(app_folder()))'), 2)

    def test_portable_root_is_relative_for_saved_paths(self):
        code = SOURCE.read_text(encoding="utf-8-sig")
        self.assertIn('def to_portable(path: str) -> str:', code)
        self.assertIn('def from_portable(path: str, old_root: str = ""', code)
        self.assertIn('data = portable_dump(data)', code)

if __name__ == "__main__":
    unittest.main()
