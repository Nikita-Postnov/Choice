from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)


class ChoiceAutomationManager:
    def __init__(self, launcher):
        self.launcher = launcher
        self.path = Path(__file__).resolve().parent / "Data" / "choice_automations.json"
        self.rules = self.load()
        self.last_run = {}
        self.timer = QTimer(launcher)
        self.timer.setInterval(10000)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                return []
            return [rule for rule in data[:40]
                    if isinstance(rule, dict)
                    and isinstance(rule.get("steps"), list)
                    and isinstance(rule.get("name"), str)
                    and isinstance(rule.get("id"), str)
                    and rule.get("trigger") in ("startup", "interval")]
        except (OSError, ValueError):
            return []

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.rules, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.path)

    def script_path(self, value):
        path = Path(str(value))
        return str((path if path.is_absolute() else self.path.parent.parent / path).resolve(strict=False))

    def stored_path(self, value):
        path = Path(value).resolve(strict=False)
        root = self.path.parent.parent.resolve(strict=False)
        try:
            return str(path.relative_to(root))
        except ValueError:
            return str(path)

    def targets(self):
        settings = self.launcher.settings
        candidates = list(getattr(self.launcher, "all_scripts", ()) or ())
        for field in ("home_cards", "favorites", "autostart_scripts"):
            candidates.extend(getattr(settings, field, None) or [])
        github_scripts = getattr(settings, "github_scripts", None)
        if isinstance(github_scripts, dict):
            candidates.extend(github_scripts.keys())
        root = self.path.parent.parent.resolve(strict=False)
        internal = {root / name for name in (
            "Choice.pyw", "choice_automations.py", "choice_maintenance.py",
            "choice_self_update.py", "choice_shutdown.py",
        )}
        available = {}
        for value in candidates:
            if not isinstance(value, (str, Path)) or not str(value).strip():
                continue
            try:
                path = Path(value)
                if not path.is_absolute():
                    path = root / path
                if path.suffix.lower() not in (".py", ".pyw") or path.is_symlink():
                    continue
                resolved = path.resolve(strict=True)
                if (resolved.is_file() and resolved not in internal
                        and not resolved.is_relative_to(root / "Data" / "choice_update")
                        and ".choice_backups" not in resolved.parts):
                    available[str(resolved)] = resolved.name
            except (OSError, RuntimeError, ValueError):
                continue
        return dict(sorted(available.items(),
                           key=lambda item: (item[1].casefold(), item[0].casefold())))

    def choose_target(self, parent, targets):
        dialog = QDialog(parent)
        dialog.setWindowTitle("Выбор приложения для автоматизации")
        dialog.resize(800, 510)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Все Python-приложения из «Программы и процессы», "
                                "включая избранные и настроенные отдельно."))
        search = QLineEdit(dialog)
        search.setPlaceholderText("Найти приложение по названию или пути…")
        search.setClearButtonEnabled(True)
        layout.addWidget(search)
        listing = QListWidget(dialog)
        layout.addWidget(listing)
        counter = QLabel(dialog)
        layout.addWidget(counter)
        controls = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
                                    dialog)
        controls.button(QDialogButtonBox.Ok).setText("Выбрать")
        controls.button(QDialogButtonBox.Cancel).setText("Отмена")
        controls.accepted.connect(dialog.accept)
        controls.rejected.connect(dialog.reject)
        layout.addWidget(controls)
        visible = []

        def update_list():
            query = search.text().strip().casefold()
            visible[:] = [path for path, name in targets.items()
                          if not query or query in name.casefold()
                          or query in path.casefold()]
            listing.clear()
            for path in visible:
                listing.addItem(f"{targets[path]} — {path}")
            if visible:
                listing.setCurrentRow(0)
            controls.button(QDialogButtonBox.Ok).setEnabled(bool(visible))
            counter.setText(f"Найдено: {len(visible)} из {len(targets)}")

        search.textChanged.connect(update_list)
        listing.itemDoubleClicked.connect(lambda _item: dialog.accept())
        update_list()
        search.setFocus()
        if dialog.exec() != QDialog.Accepted:
            return None
        index = listing.currentRow()
        return visible[index] if 0 <= index < len(visible) else None

    def execute(self, rule):
        targets = self.targets()
        if not isinstance(rule, dict) or not isinstance(rule.get("steps"), list):
            return
        for index, step in enumerate(rule["steps"][:12]):
            if not isinstance(step, dict):
                continue
            try:
                value = step.get("script")
                if not isinstance(value, str) or not value.strip():
                    raise ValueError("Путь отсутствует")
                path = self.script_path(value)
            except (OSError, RuntimeError, ValueError):
                self.launcher._append_error("Автоматизация: некорректный путь приложения")
                continue
            if path not in targets:
                self.launcher._append_error("Автоматизация: файл отсутствует в списке программ Choice")
                continue
            action = step.get("action")
            if action not in ("start", "stop"):
                continue

            def apply_step(p=path, op=action):
                # За время ожидания файл мог исчезнуть из разрешённого списка.
                if p not in self.targets():
                    self.launcher._append_error("Автоматизация: приложение больше недоступно")
                    return
                if op == "start":
                    self.launcher._start_script_direct(p, clear_output=False)
                else:
                    ids = self.launcher._run_ids_for_script(p)
                    if ids:
                        self.launcher._stop_run_ids(ids)

            QTimer.singleShot(index * 500, apply_step)

    def startup(self):
        for rule in self.rules:
            if isinstance(rule, dict) and rule.get("enabled") is True and rule.get("trigger") == "startup":
                self.execute(rule)

    def tick(self):
        now = time.monotonic()
        for rule in self.rules:
            if not isinstance(rule, dict) or rule.get("enabled") is not True or rule.get("trigger") != "interval":
                continue
            minutes, ident = rule.get("minutes"), str(rule.get("id", ""))
            if type(minutes) is not int or not 5 <= minutes <= 1440 or not ident:
                continue
            last = self.last_run.setdefault(ident, now)
            if now - last >= minutes * 60:
                self.last_run[ident] = now
                self.execute(rule)

    def open(self):
        window = QDialog(self.launcher)
        window.setWindowTitle("Конструктор автоматизаций")
        window.resize(900, 480)
        layout = QVBoxLayout(window)
        layout.addWidget(QLabel("Сценарии выполняются, пока Choice запущен. Разрешены только запуск и остановка приложений."))
        listing = QListWidget(window)
        layout.addWidget(listing)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        buttons = {}
        for label in ("Создать", "Добавить шаг", "Удалить шаг", "Включить/выключить", "Запустить сейчас", "Удалить сценарий"):
            button = QPushButton(label, window)
            buttons[label] = button
            actions.addWidget(button)
        close = QDialogButtonBox(QDialogButtonBox.Close, window)
        close.rejected.connect(window.reject)
        layout.addWidget(close)

        def current():
            index = listing.currentRow()
            return self.rules[index] if 0 <= index < len(self.rules) else None

        def refresh():
            index = max(0, listing.currentRow())
            listing.clear()
            for rule in self.rules:
                status = "ВКЛ" if rule.get("enabled") else "ВЫКЛ"
                trigger = "при запуске" if rule.get("trigger") == "startup" else f"каждые {rule.get('minutes', 30)} мин"
                listing.addItem(f"[{status}] {rule.get('name', 'Сценарий')} ({trigger}) — шагов: {len(rule.get('steps', []))}")
            if listing.count():
                listing.setCurrentRow(min(index, listing.count() - 1))

        def add():
            if len(self.rules) >= 40:
                return
            name, ok = QInputDialog.getText(window, "Автоматизация", "Название сценария:")
            if not ok or not name.strip():
                return
            trigger, ok = QInputDialog.getItem(window, "Условие", "Когда выполнять:",
                ["При запуске Choice", "Каждые 5 минут", "Каждые 15 минут", "Каждые 30 минут",
                 "Каждые 60 минут", "Каждые 180 минут"], 0, False)
            if not ok:
                return
            minutes = int(trigger.split()[1]) if trigger.startswith("Каждые") else 0
            self.rules.append({"id": uuid.uuid4().hex, "name": name.strip()[:80],
                "enabled": False, "trigger": "interval" if minutes else "startup",
                "minutes": minutes, "steps": []})
            self.save()
            refresh()
            listing.setCurrentRow(listing.count() - 1)

        def step_add():
            rule = current()
            targets = self.targets()
            if not rule:
                QMessageBox.information(window, "Автоматизация", "Сначала выбери сценарий.")
                return
            if not targets:
                QMessageBox.information(window, "Автоматизация",
                    "Приложения не найдены. Проверь папку скриптов на вкладке «Программы и процессы» "
                    "и нажми «Пересканировать».")
                return
            if len(rule.get("steps", [])) >= 12:
                QMessageBox.information(window, "Автоматизация",
                    "В одном сценарии допускается не более 12 шагов.")
                return
            action, ok = QInputDialog.getItem(window, "Шаг", "Действие:",
                                              ["Запустить", "Остановить"], 0, False)
            if not ok:
                return
            selected_path = self.choose_target(window, targets)
            if selected_path:
                rule.setdefault("steps", []).append({
                    "action": "start" if action == "Запустить" else "stop",
                    "script": self.stored_path(selected_path)})
                self.save()
                refresh()

        def step_remove():
            rule = current()
            if rule and rule.get("steps"):
                rule["steps"].pop()
                self.save()
                refresh()

        def toggle():
            rule = current()
            if rule:
                if not rule.get("enabled") and not rule.get("steps"):
                    QMessageBox.information(window, "Автоматизации", "Добавь хотя бы один шаг.")
                    return
                rule["enabled"] = not rule.get("enabled", False)
                self.last_run.pop(rule.get("id"), None)
                self.save()
                refresh()

        def run():
            rule = current()
            if rule and rule.get("steps") and QMessageBox.question(window,
                    "Выполнить сценарий", "Точно выполнить последовательность действий?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                self.execute(rule)

        def remove():
            rule = current()
            if rule and QMessageBox.question(window, "Удалить сценарий",
                    "Точно удалить выбранный сценарий?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                self.rules.remove(rule)
                self.save()
                refresh()

        for label, handler in (("Создать", add), ("Добавить шаг", step_add),
            ("Удалить шаг", step_remove), ("Включить/выключить", toggle),
            ("Запустить сейчас", run), ("Удалить сценарий", remove)):
            buttons[label].clicked.connect(handler)
        refresh()
        window.exec()
