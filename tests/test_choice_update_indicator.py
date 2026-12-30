import importlib.machinery
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Choice.pyw"
loader = importlib.machinery.SourceFileLoader("choice_update_indicator_test", str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
choice = importlib.util.module_from_spec(spec)
import sys
sys.modules[spec.name] = choice
loader.exec_module(choice)


class ChoiceUpdateIndicatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / "Data" / "launcher_config.json"
        self.config.parent.mkdir()
        self.config_patch = patch.object(choice, "config_file", return_value=self.config)
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.window = choice.FriendlyLauncher()
        self.addCleanup(self._close_window)

    def _close_window(self):
        self.window._allow_quit = True
        self.window.close()

    def test_indicator_is_left_of_update_button(self):
        children = self.window.statusBar().children()
        self.assertIn(self.window.choice_update_indicator, children)
        self.assertIn(self.window.choice_update_button, children)
        self.assertLess(
            self.window.statusBar().children().index(self.window.choice_update_indicator),
            self.window.statusBar().children().index(self.window.choice_update_button),
        )
        self.assertEqual(
            self.window._choice_check_timer.interval(),
            choice.CHOICE_UPDATE_CHECK_INTERVAL_MS,
        )
        self.assertEqual(choice.CHOICE_UPDATE_CHECK_INTERVAL_MS, 2 * 60 * 1000)

    def status(self, available=False):
        return {"available": available, "local_sha256": "a" * 64,
                "remote_sha256": ("b" if available else "a") * 64,
                "remote_blob_sha": "c" * 40, "changed_modules": ()}

    def test_current_version_status(self):
        self.window._choice_update_check_finished(self.status(), None)
        self.assertEqual(self.window.choice_update_indicator.text(), "● Актуальная версия")
        self.assertIn("Локальный SHA-256", self.window.choice_update_indicator.toolTip())
        self.assertIn("Обязательные модули: актуальны", self.window.choice_update_indicator.toolTip())

    def test_check_runs_in_background_without_duplicate_requests(self):
        with patch.object(choice.threading, "Thread") as worker:
            self.window._choice_update_check()
            self.window._choice_update_check()
        worker.assert_called_once_with(
            target=self.window._choice_update_check_worker, daemon=True
        )
        worker.return_value.start.assert_called_once()
        self.assertTrue(self.window._choice_check_busy)
        self.assertEqual(self.window.choice_update_indicator.text(), "● Проверка…")

    def test_repeated_check_does_not_flicker_or_lose_current_status(self):
        self.window._choice_update_check_finished(self.status(), None)
        with patch.object(choice.threading, "Thread"):
            self.window._choice_update_check()
        self.assertEqual(self.window.choice_update_indicator.text(), "● Актуальная версия")

    def test_foreground_check_respects_throttle(self):
        self.window._choice_check_last_started = 80
        with (
            patch.object(choice.time, "monotonic", return_value=100),
            patch.object(self.window, "_choice_update_check") as check,
        ):
            self.window._choice_update_check_if_stale()
        check.assert_not_called()
        with (
            patch.object(choice.time, "monotonic", return_value=120),
            patch.object(self.window, "_choice_update_check") as check,
        ):
            self.window._choice_update_check_if_stale()
        check.assert_called_once_with()

    def test_window_activation_requests_fresh_check(self):
        with patch.object(choice.QTimer, "singleShot") as scheduled:
            self.window.event(choice.QEvent(choice.QEvent.WindowActivate))
        scheduled.assert_called_once_with(0, self.window._choice_update_check_if_stale)

    def test_new_version_status(self):
        self.window._choice_update_check_finished(self.status(True), None)
        self.assertEqual(self.window.choice_update_indicator.text(), "● Есть обновление")

    def test_error_does_not_claim_up_to_date(self):
        self.window._choice_update_check_finished(None, "Не удалось подключиться")
        self.assertEqual(self.window.choice_update_indicator.text(), "● Не удалось проверить")
        self.assertIn("Не удалось подключиться", self.window.choice_update_indicator.toolTip())

    def test_check_uses_existing_token_and_compares_remote_bytes(self):
        local_file = self.root / "Choice.pyw"
        local_file.write_bytes(b"old")
        with (
            patch.object(choice, "app_folder", return_value=self.root),
            patch.object(choice, "choice_token_read", return_value="saved-token") as token,
            patch.object(choice, "github_api_script", return_value={"content": b"pass # new\n", "sha": "b" * 40}) as github,
            patch.object(choice.QMessageBox, "information") as modal,
        ):
            self.window._choice_check_busy = True
            self.window._choice_update_check_worker()
        token.assert_called_once_with()
        self.assertEqual(github.call_count, 1 + len(choice.CHOICE_REQUIRED_MODULES))
        github.assert_any_call(choice.CHOICE_UPDATE_SOURCE, "saved-token", fresh=True)
        modal.assert_not_called()
        self.assertEqual(self.window.choice_update_indicator.text(), "● Есть обновление")

    def test_check_same_content_reports_current(self):
        for name in ("Choice.pyw", *choice.CHOICE_REQUIRED_MODULES):
            (self.root / name).write_bytes(b"pass\n")
        with (
            patch.object(choice, "app_folder", return_value=self.root),
            patch.object(choice, "choice_token_read", return_value=""),
            patch.object(choice, "github_api_script", return_value={"content": b"pass\n", "sha": "a" * 40}),
        ):
            self.window._choice_check_busy = True
            self.window._choice_update_check_worker()
        self.assertEqual(self.window.choice_update_indicator.text(), "● Актуальная версия")

    def test_network_error_is_non_modal(self):
        (self.root / "Choice.pyw").write_bytes(b"same")
        with (
            patch.object(choice, "app_folder", return_value=self.root),
            patch.object(choice, "choice_token_read", return_value=""),
            patch.object(choice, "github_api_script", side_effect=ConnectionError("offline")),
            patch.object(choice.QMessageBox, "warning") as warning,
        ):
            self.window._choice_check_busy = True
            self.window._choice_update_check_worker()
        warning.assert_not_called()
        self.assertEqual(self.window.choice_update_indicator.text(), "● Не удалось проверить")

    def test_background_check_cannot_override_manual_update(self):
        self.window._self_update_busy = True
        self.window._set_choice_update_indicator("updating")
        self.window._choice_update_check_finished(self.status(), None)
        self.assertEqual(self.window.choice_update_indicator.text(), "● Проверка обновления…")

    def test_manual_update_result_refreshes_status_and_button(self):
        self.window._self_update_busy = True
        self.window.choice_update_button.setEnabled(False)
        with patch.object(choice.QMessageBox, "information"):
            self.window._self_update_finished({"unchanged": True}, None)
        self.assertTrue(self.window.choice_update_button.isEnabled())
        self.assertEqual(self.window.choice_update_indicator.text(), "● Актуальная версия")

    def test_declined_update_keeps_available_status(self):
        self.window._self_update_busy = True
        target = self.root / "Choice.pyw"
        target.write_bytes(b"pass # old\n")
        staged = self.root / "Choice.next.pyw"
        staged.write_bytes(b"pass # new\n")
        extras = self.root / "extras"
        extras.mkdir()
        for name in choice.CHOICE_REQUIRED_MODULES:
            (extras / name).write_bytes(b"pass\n")
        with patch.object(choice.QMessageBox, "question", return_value=QMessageBox.No), \
             patch.object(choice, "app_folder", return_value=self.root):
            self.window._self_update_finished({"unchanged": False, "target": str(target),
                "staged": str(staged), "extras_dir": str(extras)}, None)
        self.assertEqual(self.window.choice_update_indicator.text(), "● Есть обновление")


if __name__ == "__main__":
    unittest.main()
