import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Choice.pyw"
loader = importlib.machinery.SourceFileLoader("choice_update_fixes_test", str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
choice = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = choice
loader.exec_module(choice)


class UpdateRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "Choice"
        self.root.mkdir()
        self.system = Path(self.temp.name) / "Python314"
        self.system.mkdir()

    def _touch(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
        return path

    def test_portable_pythonw_wins(self):
        expected = self._touch(self.root / "Runtime" / "pythonw.exe")
        self._touch(self.root / "Runtime" / "python.exe")
        with patch.object(choice.sys, "executable", str(self._touch(self.system / "pythonw.exe"))):
            self.assertEqual(choice.choice_update_runner(self.root), expected)

    def test_portable_python_when_no_pythonw(self):
        expected = self._touch(self.root / "Runtime" / "python.exe")
        with patch.object(choice.sys, "executable", str(self._touch(self.system / "pythonw.exe"))):
            self.assertEqual(choice.choice_update_runner(self.root), expected)

    def test_system_python_without_runtime_prefers_pythonw(self):
        console = self._touch(self.system / "python.exe")
        windowless = self._touch(self.system / "pythonw.exe")
        with patch.object(choice.sys, "executable", str(console)):
            self.assertEqual(choice.choice_update_runner(self.root), windowless)

    def test_current_interpreter_as_last_resort(self):
        console = self._touch(self.system / "python.exe")
        with patch.object(choice.sys, "executable", str(console)):
            self.assertEqual(choice.choice_update_runner(self.root), console)

    def test_nothing_found(self):
        with patch.object(choice.sys, "executable", ""):
            self.assertIsNone(choice.choice_update_runner(self.root))


class LauncherFixesTests(unittest.TestCase):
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

    def _window(self):
        window = choice.FriendlyLauncher()

        def close():
            window._allow_quit = True
            window.close()
        self.addCleanup(close)
        return window

    def update_result(self):
        target = self.root / "Choice.pyw"
        target.write_bytes(b"print('old')\n")
        staged = self.root / "Choice.next.pyw"
        staged.write_bytes(b"print('new')\n")
        extras = self.root / "extras"
        extras.mkdir()
        for name in choice.CHOICE_REQUIRED_MODULES:
            (extras / name).write_bytes(b"pass\n")
        return {"unchanged": False, "target": str(target), "staged": str(staged),
                "helper": str(self.root / "helper.py"), "extras_dir": str(extras)}

    def test_update_question_uses_real_line_breaks(self):
        window = self._window()
        window._self_update_busy = True
        with patch.object(choice.QMessageBox, "question", return_value=QMessageBox.No) as ask, \
             patch.object(choice, "app_folder", return_value=self.root):
            window._self_update_finished(self.update_result(), None)
        text = ask.call_args.args[2]
        self.assertNotIn("\\n", text)
        self.assertIn("Обнаружены обновления или отсутствующие модули Choice.\n\n", text)
        self.assertTrue(text.rstrip().endswith("перезапустить Choice?"))

    def test_update_uses_system_python_when_runtime_is_missing(self):
        window = self._window()
        python = self.root / "Python314" / "pythonw.exe"
        python.parent.mkdir()
        python.write_bytes(b"")
        with (
            patch.object(choice, "app_folder", return_value=self.root),
            patch.object(choice, "choice_update_runner", return_value=python),
            patch.object(choice.QMessageBox, "question", return_value=QMessageBox.Yes),
            patch.object(choice.QMessageBox, "warning") as warning,
            patch.object(choice.subprocess, "Popen") as popen,
            patch.object(window, "_tray_quit") as quit_,
        ):
            window._self_update_finished(
                self.update_result(), None)
        warning.assert_not_called()
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[0], str(python))
        self.assertEqual(cmd[cmd.index("--runner") + 1], str(python))
        quit_.assert_called_once_with(editor_confirmed=True)

    def test_public_self_update_accepts_empty_token(self):
        window = self._window()
        with (patch.object(choice, "choice_token_read", return_value=""),
              patch.object(choice, "choice_token_save") as save,
              patch.object(choice.QInputDialog, "getText", return_value=("", True)),
              patch.object(choice.threading, "Thread") as thread):
            window._self_update_start()
        save.assert_not_called()
        thread.assert_called_once()
        self.assertEqual(thread.call_args.kwargs["args"], ("",))

    def test_no_helper_started_during_scheduled_shutdown(self):
        from types import SimpleNamespace
        window = self._window()
        window._choice_shutdown = SimpleNamespace(active=True, phase="waiting")
        with (patch.object(choice, "app_folder", return_value=self.root),
              patch.object(choice.QMessageBox, "question", return_value=QMessageBox.Yes),
              patch.object(choice.QMessageBox, "information"),
              patch.object(choice, "choice_update_runner", return_value=Path(sys.executable)),
              patch.object(choice.subprocess, "Popen") as launch):
            window._self_update_finished(self.update_result(), None)
        launch.assert_not_called()
        self.assertFalse(window._allow_quit)

    def test_tray_has_icon_even_without_ico_file(self):
        with patch.object(choice, "find_python_icon", return_value=None):
            window = self._window()
        self.assertFalse(window.tray.icon().isNull())
        self.assertFalse(choice.choice_fallback_icon().pixmap(16, 16).isNull())

    def test_repository_ships_choice_ico(self):
        self.assertTrue((ROOT / "choice.ico").is_file())
        self.assertEqual(choice.find_python_icon(), str(ROOT / "choice.ico"))


if __name__ == "__main__":
    unittest.main()
