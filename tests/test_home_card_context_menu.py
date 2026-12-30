"""Regression tests for the right-click menu of Choice home cards."""
import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QMenu, QPushButton


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Choice.pyw"
loader = importlib.machinery.SourceFileLoader("choice_home_context_test", str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
choice = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = choice
loader.exec_module(choice)


class InterceptMenu(QMenu):
    instances = []
    selected_text = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        type(self).instances.append(self)

    def exec(self, *args, **kwargs):
        self.action_states = {}
        self._retained = []
        def snapshot(menu):
            for action in menu.actions():
                self._retained.append(action)
                self.action_states[action.text()] = (action.isEnabled(), action.isChecked())
                child = action.menu()
                if child is not None:
                    self._retained.append(child)
                    snapshot(child)
        snapshot(self)
        wanted = type(self).selected_text
        if wanted is None:
            return None
        matches = self.find_actions(wanted)
        if len(matches) != 1:
            raise AssertionError("Expected one action %r, found %d" % (wanted, len(matches)))
        return matches[0]

    def find_actions(self, text):
        found = []
        def walk(menu):
            for action in menu.actions():
                if action.text() == text:
                    found.append(action)
                child = action.menu()
                if child is not None:
                    walk(child)
        walk(self)
        return found


class HomeCardContextMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name).resolve()
        self.one = root / "first.py"
        self.two = root / "second.pyw"
        self.one.write_text("pass\n", encoding="utf-8")
        self.two.write_text("pass\n", encoding="utf-8")
        config = root / "Data" / "launcher_config.json"
        config.parent.mkdir()
        settings_patch = patch.object(choice, "config_file", return_value=config)
        settings_patch.start()
        self.addCleanup(settings_patch.stop)
        self.window = choice.FriendlyLauncher()
        self.addCleanup(self.close_window)
        self.window._startup_deferred()
        self.window.settings.home_cards = [str(self.one), str(self.two)]
        self.window.settings.home_cards_seeded = True
        self.window._refresh_home_cards()
        self.window.show()
        QApplication.processEvents()

        self.menu_patch = patch.object(choice, "QMenu", InterceptMenu)
        self.menu_patch.start()
        self.addCleanup(self.menu_patch.stop)
        InterceptMenu.instances.clear()
        InterceptMenu.selected_text = None

    def close_window(self):
        self.window._allow_quit = True
        self.window.close()

    def open_menu(self, script, selected_text=None):
        InterceptMenu.selected_text = selected_text
        self.window._home_card_context_menu(str(script), QPoint(100, 100))
        self.assertTrue(InterceptMenu.instances)
        return InterceptMenu.instances[-1]

    def test_card_body_and_both_buttons_forward_context_event(self):
        tile = self.window.cards_home._tiles[str(self.one)]
        buttons = tile.findChildren(QPushButton)
        self.assertEqual(len(buttons), 2)
        for widget in [tile] + buttons:
            InterceptMenu.instances.clear()
            self.window.cards_home.select_card(str(self.two))
            event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse,
                                      QPoint(8, 8), QPoint(100, 100))
            QApplication.sendEvent(widget, event)
            self.assertTrue(event.isAccepted())
            self.assertTrue(InterceptMenu.instances)
            self.assertEqual(self.window.cards_home.selected_path, str(self.one))

    def test_cancel_is_non_destructive_and_does_not_run_script(self):
        with patch.object(self.window, "run_script") as run, \
             patch.object(self.window, "_stop_run_ids") as stop:
            menu = self.open_menu(self.two)
        self.assertEqual(menu.objectName(), "ChoiceHomeCardContextMenu")
        self.assertEqual(self.window.cards_home.selected_path, str(self.two))
        run.assert_not_called()
        stop.assert_not_called()

    def test_has_all_management_groups_and_actions(self):
        menu = self.open_menu(self.one)
        for title in ("▶ Запустить", "■ Остановить", "⟳ Перезапустить",
                      "Файл и редактор", "GitHub", "Управление скриптом",
                      "Оформление и ярлыки", "Параметры запуска и вывод…",
                      "Автозапуск", "Автоперезапуск (Watchdog)", "Избранное",
                      "Назначить горячую клавишу…", "Управление тегами…",
                      "Копировать команду запуска", "Обновить скрипт с GitHub",
                      "× Убрать карточку из «Мои приложения»"):
            if title == "Обновить скрипт с GitHub":
                title = "↓ Обновить скрипт с GitHub"
            self.assertEqual(len(menu.find_actions(title)), 1, title)
        self.assertTrue(menu.find_actions("▶ Запустить")[0].isEnabled())
        self.assertFalse(menu.find_actions("■ Остановить")[0].isEnabled())

    def test_context_starts_exact_card_and_preserves_other_selection(self):
        with patch.object(self.window, "_launch_home_card") as start:
            self.open_menu(self.two, "▶ Запустить")
        start.assert_called_once_with(str(self.two))

    def test_stop_targets_only_selected_card_process(self):
        class Running:
            def state(self):
                return choice.QProcess.Running

        self.window.proc_info = {1: {"script": str(self.one)}, 2: {"script": str(self.two)}}
        self.window.processes = {1: Running(), 2: Running()}
        with patch.object(self.window, "_stop_run_ids") as stop:
            menu = self.open_menu(self.two, "■ Остановить")
            stop.assert_called_once_with([2])
            self.assertFalse(menu.find_actions("▶ Запустить")[0].isEnabled())

    def test_running_card_allows_update_from_github_without_manual_stop(self):
        class Running:
            def state(self):
                return choice.QProcess.Running

        self.window.proc_info = {1: {"script": str(self.one)}}
        self.window.processes = {1: Running()}
        menu = self.open_menu(self.one)
        self.assertTrue(menu.action_states["↓ Обновить скрипт с GitHub"][0])
        with patch.object(self.window, "_github_start") as github:
            self.open_menu(self.one, "↓ Обновить скрипт с GitHub")
        github.assert_called_once_with("pull")

    def test_restart_targets_own_process_and_uses_existing_async_restart(self):
        class Running:
            def state(self):
                return choice.QProcess.Running

        self.window.proc_info = {1: {"script": str(self.one)}, 2: {"script": str(self.two)}}
        self.window.processes = {1: Running(), 2: Running()}
        with patch.object(self.window, "_stop_run_ids") as stop:
            self.open_menu(self.one, "⟳ Перезапустить")
        stop.assert_called_once_with([1])
        self.assertEqual(self.window._pending_restarts.get(1), str(self.one))
        self.assertNotIn(2, self.window._pending_restarts)

    def test_favorite_and_autostart_are_persistent(self):
        self.open_menu(self.one, "Избранное")
        self.assertIn(str(self.one), self.window.settings.favorites)
        self.open_menu(self.one, "Автозапуск")
        self.assertIn(str(self.one), self.window.settings.autostart_scripts)
        menu = self.open_menu(self.one)
        self.assertTrue(menu.action_states["Избранное"][1])
        self.assertTrue(menu.action_states["Автозапуск"][1])

    def test_github_pull_uses_existing_safe_handler(self):
        with patch.object(self.window, "_github_start") as github:
            self.open_menu(self.two, "↓ Обновить скрипт с GitHub")
        github.assert_called_once_with("pull")

    def test_remove_card_never_deletes_script(self):
        self.open_menu(self.one, "× Убрать карточку из «Мои приложения»")
        self.assertTrue(self.one.is_file())
        self.assertNotIn(str(self.one), self.window.cards_home._paths)
        self.assertIn(str(self.two), self.window.cards_home._paths)

    def test_missing_script_disables_invalid_actions_but_keeps_management(self):
        self.two.unlink()
        menu = self.open_menu(self.two)
        self.assertFalse(menu.find_actions("▶ Запустить")[0].isEnabled())
        self.assertFalse(menu.find_actions("⟳ Перезапустить")[0].isEnabled())
        self.assertFalse(menu.find_actions("↓ Обновить скрипт с GitHub")[0].isEnabled())
        self.assertTrue(menu.find_actions("Копировать путь")[0].isEnabled())
        self.assertTrue(menu.find_actions("× Убрать карточку из «Мои приложения»")[0].isEnabled())


if __name__ == "__main__":
    unittest.main()
