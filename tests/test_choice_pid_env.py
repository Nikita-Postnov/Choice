import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Choice.pyw"
loader = importlib.machinery.SourceFileLoader("choice_pid_env_test", str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
choice = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = choice
loader.exec_module(choice)


class ChoicePidEnvTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_both_launch_paths_pass_choice_pid(self):
        code = SOURCE.read_text(encoding="utf-8")
        self.assertEqual(code.count('env.insert("CHOICE_PID", str(os.getpid()))'), 2)

    def test_started_script_sees_choice_pid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "Data" / "launcher_config.json"
            config.parent.mkdir()
            out = root / "pid.txt"
            script = root / "probe.py"
            script.write_text(
                "import os, pathlib\n"
                f"pathlib.Path({str(out)!r}).write_text(os.environ.get('CHOICE_PID', ''))\n",
                encoding="utf-8")
            with patch.object(choice, "config_file", return_value=config):
                window = choice.FriendlyLauncher()
                try:
                    window.python_field.setText(sys.executable)
                    window._start_script_direct(str(script), clear_output=False)
                    deadline = time.monotonic() + 15
                    while not out.exists() and time.monotonic() < deadline:
                        self.app.processEvents()
                        time.sleep(0.05)
                    for process in list(window.processes.values()):
                        process.waitForFinished(5000)
                finally:
                    window._allow_quit = True
                    window.close()
            self.assertEqual(out.read_text(), str(os.getpid()))


if __name__ == "__main__":
    unittest.main()
