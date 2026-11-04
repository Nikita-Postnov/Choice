from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QInputDialog,
    QLabel, QListWidget, QMessageBox, QPushButton, QVBoxLayout, QWidget,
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
        return {str(Path(p).resolve(strict=False)): Path(p).name
                for p in (self.launcher.settings.home_cards or [])
                if isinstance(p, str) and Path(p).is_file()
                and Path(p).suffix.lower() in (".py", ".pyw")}

    def execute(self, rule):
        targets = self.targets()
        if not isinstance(rule, dict) or not isinstance(rule.get("steps"), list):
            return
        for index, step in enumerate(rule["steps"][:12]):
            if not isinstance(step, dict):
                continue
            path = self.script_path(step.get("script", ""))
            if path not in targets:
                self.launcher._append_error("Автоматизация: файл не найден в «Мои приложения»")
                continue
            action = step.get("action")
            if action == "start":
                QTimer.singleShot(index * 500,
                    lambda p=path: self.launcher._start_script_direct(p, clear_output=False))
            elif action == "stop":
                QTimer.singleShot(index * 500,
                    lambda p=path: self.launcher._stop_run_ids(
                        self.launcher._run_ids_for_script(p))
                    if self.launcher._run_ids_for_script(p) else None)

    def startup(self):
        for rule in self.rules:
            if isinstance(rule, dict) and rule.get("enabled") and rule.get("trigger") == "startup":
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
            if not rule or not targets or len(rule.get("steps", [])) >= 12:
                QMessageBox.information(window, "Автоматизация", "Выбери сценарий и добавь приложения на главную (не более 12 шагов).")
                return
            action, ok = QInputDialog.getItem(window, "Шаг", "Действие:", ["Запустить", "Остановить"], 0, False)
            if not ok:
                return
            paths = list(targets)
            options = [f"{targets[p]} — {p}" for p in paths]
            selected, ok = QInputDialog.getItem(window, "Шаг", "Приложение:", options, 0, False)
            if ok:
                rule.setdefault("steps", []).append({"action": "start" if action == "Запустить" else "stop",
                    "script": self.stored_path(paths[options.index(selected)])})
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
