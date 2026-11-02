"""Регрессии русского stdout/stderr при запуске Python через Choice."""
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

from PySide6.QtCore import QProcessEnvironment
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Choice.pyw"
loader = importlib.machinery.SourceFileLoader("choice_unicode_output_test", str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
choice = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = choice
loader.exec_module(choice)


class ChoiceUnicodeOutputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        config = self.root / "Data" / "launcher_config.json"
        config.parent.mkdir()
        patcher = patch.object(choice, "config_file", return_value=config)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.window = choice.FriendlyLauncher()
        self.addCleanup(self.close_window)

    def close_window(self):
        self.window._allow_quit = True
        self.window.close()

    def test_default_python_output_is_utf8(self):
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "cp1251")
        codec = choice.choice_prepare_process_output(env, {})
        self.assertEqual(codec, "utf-8")
        self.assertEqual(env.value("PYTHONIOENCODING"), "utf-8:replace")

    def test_user_explicit_encoding_is_honored(self):
        env = QProcessEnvironment.systemEnvironment()
        codec = choice.choice_prepare_process_output(
            env, {"PYTHONIOENCODING": "cp1251:replace", "CUSTOM_VALUE": "да"})
        self.assertEqual(codec, "cp1251")
        self.assertEqual(env.value("CUSTOM_VALUE"), "да")

    def test_split_multibyte_russian_stderr_remains_intact(self):
        rid = 123
        self.window.proc_info[rid] = {"script": "Screenshot.py", "output_encoding": "utf-8"}
        payload = "горячие клавиши: зарегистрированы".encode("utf-8")
        decoded = [self.window._decode_process_output(rid, "stderr", bytes([b]))
                   for b in payload]
        decoded.append(self.window._decode_process_output(rid, "stderr", b"", final=True))
        self.assertEqual("".join(decoded), "горячие клавиши: зарегистрированы")
        self.assertNotIn("\ufffd", "".join(decoded))
        self.assertNotIn((rid, "stderr"), self.window._output_decoders)

    def test_stdout_and_stderr_are_independent(self):
        rid = 42
        self.window.proc_info[rid] = {"script": "probe.py", "output_encoding": "utf-8"}
        self.assertEqual(self.window._decode_process_output(rid, "stdout", b"\xd0"), "")
        self.assertEqual(self.window._decode_process_output(rid, "stderr", b"OK"), "OK")
        self.assertEqual(self.window._decode_process_output(rid, "stdout", b"\x94"), "Д")
        self.window._decode_process_output(rid, "stdout", b"", final=True)
        self.window._decode_process_output(rid, "stderr", b"", final=True)

    def test_python_logging_and_print_show_correct_russian(self):
        script = self.root / "screenshot_log_probe.py"
        script.write_text(
            "import logging\n"
            "logging.basicConfig(level=logging.INFO)\n"
            "logging.info('Горячие клавиши: PrintScreen зарегистрирован')\n"
            "print('Снимок экрана готов', flush=True)\n",
            encoding="utf-8")
        self.window.python_field.setText(sys.executable)
        self.window._start_script_direct(str(script), clear_output=False)
        deadline = time.monotonic() + 15.0
        while self.window.processes and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.025)
        self.app.processEvents()
        self.assertFalse(self.window.processes, "Дочерний Python не завершился")
        out = self.window.output_text.toPlainText()
        err = self.window.error_text.toPlainText()
        self.assertIn("Снимок экрана готов", out)
        self.assertIn("Горячие клавиши: PrintScreen зарегистрирован", err)
        self.assertNotIn("\ufffd", out + err)


if __name__ == "__main__":
    unittest.main()
