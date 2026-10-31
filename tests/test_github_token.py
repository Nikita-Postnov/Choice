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
loader = importlib.machinery.SourceFileLoader("choice_github_token_test", str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
choice = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = choice
loader.exec_module(choice)


@unittest.skipUnless(os.name == "nt", "DPAPI есть только в Windows")
class DpapiTokenStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        env = patch.dict(os.environ, {"LOCALAPPDATA": self.temp.name})
        env.start()
        self.addCleanup(env.stop)

    def test_token_round_trip_is_encrypted_on_disk(self):
        self.assertTrue(choice.choice_token_save("  ghp_example_token  "))
        stored = choice.choice_token_path().read_bytes()
        self.assertNotIn(b"ghp_example_token", stored)
        self.assertEqual(choice.choice_token_read(), "ghp_example_token")

    def test_clear_removes_token(self):
        choice.choice_token_save("token")
        choice.choice_token_clear()
        self.assertFalse(choice.choice_token_path().exists())
        self.assertEqual(choice.choice_token_read(), "")

    def test_corrupted_file_reads_as_empty(self):
        path = choice.choice_token_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not a dpapi blob")
        self.assertEqual(choice.choice_token_read(), "")

    def test_empty_token_is_not_saved(self):
        self.assertFalse(choice.choice_token_save("   "))
        self.assertFalse(choice.choice_token_path().exists())


class ScriptSyncUsesSavedTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        config = self.root / "Data" / "launcher_config.json"
        config.parent.mkdir()
        config_patch = patch.object(choice, "config_file", return_value=config)
        config_patch.start()
        self.addCleanup(config_patch.stop)
        self.window = choice.FriendlyLauncher()
        self.addCleanup(self._close_window)
        self.script = self.root / "tool.py"
        self.script.write_text("print('hi')\n", encoding="utf-8")
        self.window.settings.github_scripts = {
            str(self.script): {"owner": "Nikita-Postnov", "repo": "Nicholas",
                               "branch": "main", "path": "tool.py"}}
        self.window._editor_file_path = ""

    def _close_window(self):
        self.window._allow_quit = True
        self.window.close()

    def _start_pull(self, **patches):
        with (
            patch.object(self.window, "_current_script_path", return_value=str(self.script)),
            patch.object(choice.threading, "Thread") as thread,
            patch.object(choice, "choice_token_read", return_value=patches.get("saved", "")),
            patch.object(choice, "choice_token_save", return_value=True) as save,
            patch.object(choice.QInputDialog, "getText",
                         return_value=(patches.get("typed", ""), True)) as ask,
        ):
            self.window._github_start("pull")
        return thread, save, ask

    def test_saved_token_is_used_without_prompt(self):
        thread, save, ask = self._start_pull(saved="saved-token")
        ask.assert_not_called()
        save.assert_not_called()
        self.assertEqual(thread.call_args.kwargs["args"][3], "saved-token")

    def test_typed_token_is_saved(self):
        thread, save, ask = self._start_pull(typed=" new-token ")
        ask.assert_called_once()
        save.assert_called_once_with("new-token")
        self.assertEqual(thread.call_args.kwargs["args"][3], "new-token")

    def test_empty_token_for_public_file_is_not_saved(self):
        thread, save, ask = self._start_pull(typed="")
        save.assert_not_called()
        thread.assert_called_once()

    def test_access_error_forgets_saved_token(self):
        self.window._github_token = "revoked"
        with (
            patch.object(choice, "choice_token_clear") as clear,
            patch.object(choice.QMessageBox, "warning"),
        ):
            self.window._github_finished(
                None, "Нет доступа к GitHub. Проверь токен и разрешение Contents: Read and write.")
        clear.assert_called_once_with()
        self.assertEqual(self.window._github_token, "")

    def test_other_errors_keep_token(self):
        self.window._github_token = "good"
        with (
            patch.object(choice, "choice_token_clear") as clear,
            patch.object(choice.QMessageBox, "warning"),
        ):
            self.window._github_finished(None, "Нет соединения с GitHub: timeout")
        clear.assert_not_called()
        self.assertEqual(self.window._github_token, "good")


if __name__ == "__main__":
    unittest.main()
