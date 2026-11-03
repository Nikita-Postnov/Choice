"""Регрессии индикаторов GitHub на карточках Choice."""
import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QLabel

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("choice_card_github_test", str(ROOT / "Choice.pyw"))
spec = importlib.util.spec_from_loader(loader.name, loader)
choice = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = choice
loader.exec_module(choice)


class GitHubCardComparisonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_same_file_is_current(self):
        script = self.root / "Screenshot.py"
        script.write_bytes(b"print('same')\n")
        with patch.object(choice, "choice_github_primary_metadata",
                          return_value={"sha": choice.choice_git_blob_sha(script.read_bytes()),
                                        "size": script.stat().st_size}) as fetch:
            result = choice.choice_card_github_check(str(script),
                {"owner": "Nikita-Postnov", "repo": "CODE", "branch": "main",
                 "path": "Other_dev/screenshot.py"}, "")
        self.assertEqual(result["state"], "current")
        self.assertIn("совпадает", result["detail"])
        fetch.assert_called_once()

    def test_different_file_is_available(self):
        script = self.root / "Screenshot.py"
        script.write_bytes(b"print('old')\n")
        with patch.object(choice, "choice_github_primary_metadata",
                          return_value={"sha": choice.choice_git_blob_sha(b"print('new')\n"),
                                        "size": len(b"print('new')\n")}):
            result = choice.choice_card_github_check(str(script),
                {"owner": "Nikita-Postnov", "repo": "CODE", "branch": "main",
                 "path": "Other_dev/screenshot.py"}, "")
        self.assertEqual(result["state"], "available")
        self.assertIn("отличается", result["detail"])

    def test_missing_local_file_does_not_access_github(self):
        with patch.object(choice, "github_api_script") as fetch:
            result = choice.choice_card_github_check(str(self.root / "Screenshot.py"),
                {"owner": "Nikita-Postnov", "repo": "CODE", "branch": "main",
                 "path": "Other_dev/screenshot.py"}, "")
        self.assertEqual(result["state"], "missing")
        fetch.assert_not_called()

    def test_notes_compares_package_by_shas_without_blob_download(self):
        primary = self.root / "notes_app.py"
        package = self.root / "noteapp"
        app = package / "app"
        app.mkdir(parents=True)
        files = {
            "notes_app.py": b"print('notes')\n",
            "noteapp/__init__.py": b"",
            "noteapp/app/__init__.py": b"",
            "noteapp/app/tray.py": b"print('old')\n",
        }
        for name, body in files.items():
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        sha = lambda data: choice.choice_git_blob_sha(data)
        listings = {
            "Other_dev": [
                {"type": "file", "path": "Other_dev/notes_app.py",
                 "sha": sha(files["notes_app.py"]), "size": len(files["notes_app.py"])},
            ],
            "Other_dev/noteapp": [
                {"type": "file", "path": "Other_dev/noteapp/__init__.py",
                 "sha": sha(b""), "size": 0},
                {"type": "dir", "path": "Other_dev/noteapp/app"},
            ],
            "Other_dev/noteapp/app": [
                {"type": "file", "path": "Other_dev/noteapp/app/__init__.py",
                 "sha": sha(b""), "size": 0},
                {"type": "file", "path": "Other_dev/noteapp/app/tray.py",
                 "sha": sha(files["noteapp/app/tray.py"]), "size": len(files["noteapp/app/tray.py"])},
            ],
        }
        config = {"owner": "Nikita-Postnov", "repo": "CODE",
                  "branch": "main", "path": "Other_dev/notes_app.py"}
        with patch.object(choice, "choice_github_directory",
                          side_effect=lambda _cfg, _token, path: listings[path]), \
             patch.object(choice, "choice_github_blob") as blob:
            self.assertEqual(choice.choice_card_github_check(str(primary), config, "")["state"], "current")
            listings["Other_dev/noteapp/app"][-1]["sha"] = sha(b"print('new')\n")
            self.assertEqual(choice.choice_card_github_check(str(primary), config, "")["state"], "available")
            blob.assert_not_called()


class GitHubCardUITests(unittest.TestCase):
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
        self.addCleanup(self.close)
        self.script = self.root / "Screenshot.py"
        self.script.write_text("print('screen')", encoding="utf-8")
        self.unknown = self.root / "custom.py"
        self.unknown.write_text("pass", encoding="utf-8")
        self.home = self.window.cards_home
        self.window._startup_deferred()
        self.window.show()
        QApplication.processEvents()
        self.window.settings.home_cards = [str(self.script), str(self.unknown)]
        self.home.set_cards([str(self.script), str(self.unknown)], set(), {})
        QApplication.processEvents()

    def close(self):
        self.window._allow_quit = True
        self.window.close()

    def label(self, path):
        return self.home._tiles[str(path)].findChild(QLabel, "ChoiceCardGitHubStatus")

    def test_status_changes_without_recreating_cards_or_losing_selection(self):
        self.home.select_card(str(self.script))
        original = self.home._tiles[str(self.script)]
        self.home.set_github_statuses({str(self.script): {"state": "checking"}})
        self.assertIn("проверка", self.label(self.script).text())
        self.home.set_github_statuses({str(self.script): {
            "state": "current", "detail": "Проверено сейчас"}})
        self.assertIn("актуальная", self.label(self.script).text())
        self.assertEqual(self.label(self.script).toolTip(), "Проверено сейчас")
        self.home.set_github_statuses({str(self.script): {"state": "available"}})
        self.assertIn("есть обновление", self.label(self.script).text())
        self.home.set_github_statuses({str(self.script): {
            "state": "error", "detail": "HTTP 403"}})
        self.assertIn("ошибка", self.label(self.script).text())
        self.assertEqual(self.label(self.script).toolTip(), "HTTP 403")
        self.assertIs(self.home._tiles[str(self.script)], original)
        self.assertEqual(self.home.selected_path, str(self.script))

    def test_unconfigured_and_missing_are_not_shown_as_current(self):
        with patch.object(choice.threading, "Thread") as thread:
            self.window._check_card_github_statuses()
        self.assertIn("проверка", self.label(self.script).text())
        self.assertIn("не настроен", self.label(self.unknown).text())
        thread.assert_called_once()
        self.window._card_github_check_finished({
            str(self.script): {"state": "current"}}, None)
        self.unknown.unlink()
        with patch.object(choice.threading, "Thread"):
            self.window._check_card_github_statuses()
        self.assertIn("файл не найден", self.label(self.unknown).text())

    def test_worker_network_error_is_rendered_not_current(self):
        with patch.object(choice, "choice_card_github_check",
                          side_effect=PermissionError("Нет доступа к GitHub")):
            self.window._card_github_worker([
                (str(self.script), choice.choice_known_github_source(str(self.script)))
            ], "")
        QApplication.processEvents()
        self.assertIn("ошибка", self.label(self.script).text())
        self.assertIn("Нет доступа", self.label(self.script).toolTip())

    def test_manual_refresh_is_wired(self):
        with patch.object(self.window, "_check_card_github_statuses") as check:
            self.home.refresh_github_button.click()
        check.assert_called_once_with(force=True)


if __name__ == "__main__":
    unittest.main()
