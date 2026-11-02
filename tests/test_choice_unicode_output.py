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

    def test_screenshot_info_from_stderr_goes_to_output(self):
        rid = 31
        self.window.proc_info[rid] = {"script": "Screenshot.py", "output_encoding": "utf-8"}
        sample = (
            "2026-11-02 14:50:16,766 INFO main: hotkey: хук клавиатуры: ок (отдельный поток)\n"
            "2026-11-02 14:50:16,767 INFO main: hotkey: RegisterHotKey PrintScreen: ок\n"
            "2026-11-02 14:50:16,767 INFO main: hotkey: активны: PrintScreen, Ctrl+Alt+PrintScreen\n"
        )
        self.window._show_process_output(rid, "stderr", sample[:28])
        self.assertNotIn("хук клавиатуры", self.window.output_text.toPlainText())
        self.window._show_process_output(rid, "stderr", sample[28:])
        result = self.window.output_text.toPlainText()
        self.assertIn("хук клавиатуры: ок", result)
        self.assertIn("RegisterHotKey PrintScreen: ок", result)
        self.assertNotIn("хук клавиатуры", self.window.error_text.toPlainText())
        self.assertNotIn("RegisterHotKey", self.window.error_text.toPlainText())

    def test_warning_error_and_traceback_stay_in_errors(self):
        rid = 32
        self.window.proc_info[rid] = {"script": "Screenshot.py", "output_encoding": "utf-8"}
        source = (
            "2026-11-02 14:50:16,800 WARNING main: горячая клавиша занята\n"
            "2026-11-02 14:50:16,801 ERROR main: ошибка захвата\n"
            "Traceback (most recent call last):\n"
            "RuntimeError: ошибка захвата\n"
        )
        self.window._show_process_output(rid, "stderr", source[:27])
        self.window._show_process_output(rid, "stderr", source[27:])
        errors = self.window.error_text.toPlainText()
        for expected in ("WARNING main", "ERROR main", "Traceback", "RuntimeError"):
            self.assertIn(expected, errors)
        self.assertNotIn("WARNING main", self.window.output_text.toPlainText())

    def test_info_log_containing_word_error_does_not_switch_to_errors(self):
        rid = 33
        self.window.proc_info[rid] = {"script": "Screenshot.py", "output_encoding": "utf-8"}
        self.window._show_process_output(rid, "stderr",
            "2026-11-02 14:50:16,808 INFO main: error count: 0\\n")
        self.window._flush_process_output(rid)
        self.assertIn("error count: 0", self.window.output_text.toPlainText())
        self.assertNotIn("error count: 0", self.window.error_text.toPlainText())

    def test_unterminated_stderr_message_is_flushed_on_exit(self):
        rid = 34
        self.window.proc_info[rid] = {"script": "Screenshot.py", "output_encoding": "utf-8"}
        self.window._show_process_output(rid, "stderr",
            "2026-11-02 14:50:16,808 INFO main: лог без перевода строки")
        self.window._flush_process_output(rid)
        self.assertIn("лог без перевода строки", self.window.output_text.toPlainText())
        self.assertNotIn(rid, self.window._stderr_line_buffers)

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
        self.assertIn("Горячие клавиши: PrintScreen зарегистрирован", out)
        self.assertNotIn("Горячие клавиши: PrintScreen зарегистрирован", err)
        self.assertNotIn("\ufffd", out + err)


if __name__ == "__main__":
    unittest.main()
