from __future__ import annotations

import math
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QDateTime, QProcess, QTimer, Qt
from PySide6.QtWidgets import (
    QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox, QFormLayout,
    QLabel, QMessageBox, QPushButton, QSpinBox, QVBoxLayout,
)


class _ShutdownProgressDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.allow_reject = False

    def reject(self):
        if self.allow_reject:
            super().reject()


class ChoiceShutdownManager:
    """Плановое выключение Windows с контролируемым завершением процессов Choice."""

    def __init__(self, launcher):
        self.launcher = launcher
        self.plan = None
        self.phase = "idle"
        self.timer = QTimer(launcher)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.tick)
        self.dialog = None
        self.countdown_label = None
        self.cancel_button = None
        self.warning_deadline = 0.0
        self.stop_deadline = 0.0
        self.terminate_deadline = 0.0
        self.pending = []
        self.observed_families = {}
        self.observed_names = {}
        self.saved_timers = {}
        self.force_used = False

    @property
    def active(self):
        return self.plan is not None

    def _running(self):
        result = []
        for rid, process in list(getattr(self.launcher, "processes", {}).items()):
            try:
                if process and process.state() != QProcess.NotRunning:
                    info = self.launcher.proc_info.get(rid, {})
                    result.append((rid, process, info))
            except RuntimeError:
                continue
        return result

    def observe_process(self, rid):
        process = self.launcher.processes.get(rid)
        info = self.launcher.proc_info.get(rid, {})
        pid = 0
        try:
            if process:
                pid = int(process.processId())
        except (RuntimeError, TypeError, ValueError):
            pid = 0
        if not pid:
            try:
                pid = int(info.get("pid", 0) or 0)
            except (TypeError, ValueError):
                pid = 0
        if not pid:
            return
        try:
            children = self.launcher._own_family(pid)
        except Exception:
            children = []
        family = self.observed_families.setdefault(rid, {})
        for child in children:
            try:
                family[int(child.pid)] = child
            except Exception:
                continue
        self.observed_names[rid] = Path(info.get("script") or "Скрипт").name

    def _observe_families(self):
        for rid, _process, _info in self._running():
            self.observe_process(rid)
        for item in self.pending:
            known = {int(child.pid): child for child in item["family"]
                     if getattr(child, "pid", None) is not None}
            for pid, child in self.observed_families.get(item["rid"], {}).items():
                known[pid] = child
            item["family"] = list(known.values())

    def _format_plan(self):
        if not self.plan:
            return ""
        trigger = self.plan["trigger"]
        if trigger == "after":
            return "через " + str(self.plan["minutes"]) + " мин."
        if trigger == "at":
            return "в " + datetime.fromtimestamp(self.plan["timestamp"]).strftime("%d.%m.%Y %H:%M")
        if trigger == "script":
            return "после завершения " + self.plan["script_name"]
        return "после завершения всех скриптов Choice"

    def open(self):
        if os.name != "nt":
            QMessageBox.information(self.launcher, "Плановое завершение",
                                    "Выключение Windows доступно только при запуске Choice в Windows.")
            return
        if self.active:
            self._show_active_plan()
            return
        if any(getattr(self.launcher, name, False) for name in
               ("_github_busy", "_self_update_busy", "_bulk_busy")):
            QMessageBox.information(self.launcher, "Плановое завершение",
                                    "Сначала дождись завершения текущего обновления.")
            return

        dialog = QDialog(self.launcher)
        dialog.setWindowTitle("Плановое завершение Windows")
        dialog.resize(520, 330)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(
            "Выбери условие выключения. Choice сначала штатно остановит все запущенные "
            "через него скрипты, дождётся их завершения и только затем выключит Windows."
        ))
        form = QFormLayout()
        layout.addLayout(form)

        trigger = QComboBox(dialog)
        trigger.addItem("Через заданное время", "after")
        trigger.addItem("Начать завершение в указанное время", "at")
        trigger.addItem("После завершения выбранного скрипта", "script")
        trigger.addItem("После завершения всех скриптов Choice", "all")

        minutes = QSpinBox(dialog)
        minutes.setRange(1, 10080)
        minutes.setValue(60)
        minutes.setSuffix(" мин.")

        at_time = QDateTimeEdit(dialog)
        at_time.setCalendarPopup(True)
        at_time.setDisplayFormat("dd.MM.yyyy HH:mm")
        at_time.setDateTime(QDateTime.currentDateTime().addSecs(3600))
        at_time.setMinimumDateTime(QDateTime.currentDateTime().addSecs(30))

        script = QComboBox(dialog)
        running = self._running()
        for rid, process, info in running:
            name = Path(info.get("script") or "Скрипт").name
            try:
                pid = int(process.processId())
            except (RuntimeError, TypeError, ValueError):
                pid = 0
            script.addItem(f"{name} · PID {pid}", rid)
        if not running:
            script.addItem("Нет запущенных скриптов", None)

        warning = QSpinBox(dialog)
        warning.setRange(0, 600)
        warning.setValue(60)
        warning.setSuffix(" сек.")

        grace = QSpinBox(dialog)
        grace.setRange(10, 300)
        grace.setValue(30)
        grace.setSuffix(" сек.")

        form.addRow("Условие:", trigger)
        form.addRow("Интервал:", minutes)
        form.addRow("Дата и время:", at_time)
        form.addRow("Скрипт:", script)
        form.addRow("Предупредить за:", warning)
        form.addRow("Ожидать штатное завершение:", grace)

        note = QLabel(
            "Указанное время — момент начала процедуры: сначала будет предупреждение, затем остановка скриптов. "
            "Если скрипт не завершится вовремя, выключение приостановится. "
            "Принудительное завершение возможно только после отдельного подтверждения."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        def update_fields():
            mode = trigger.currentData()
            minutes.setVisible(mode == "after")
            at_time.setVisible(mode == "at")
            script.setVisible(mode == "script")
            form.labelForField(minutes).setVisible(mode == "after")
            form.labelForField(at_time).setVisible(mode == "at")
            form.labelForField(script).setVisible(mode == "script")

        trigger.currentIndexChanged.connect(update_fields)
        update_fields()

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, dialog)
        buttons.button(QDialogButtonBox.Ok).setText("Запланировать")
        buttons.button(QDialogButtonBox.Cancel).setText("Отмена")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        if dialog.exec() != QDialog.Accepted:
            return

        mode = trigger.currentData()
        plan = {
            "trigger": mode,
            "warning_seconds": warning.value(),
            "grace_seconds": grace.value(),
        }
        if mode == "after":
            plan["minutes"] = minutes.value()
            plan["deadline"] = time.monotonic() + minutes.value() * 60
        elif mode == "at":
            timestamp = at_time.dateTime().toSecsSinceEpoch()
            if timestamp <= time.time():
                QMessageBox.warning(self.launcher, "Плановое завершение",
                                    "Укажи время в будущем.")
                return
            plan["timestamp"] = timestamp
        elif mode == "script":
            rid = script.currentData()
            selected = next((row for row in running if row[0] == rid), None)
            if (selected is None or selected[1].state() == QProcess.NotRunning
                    or rid not in self.launcher.processes):
                QMessageBox.warning(self.launcher, "Плановое завершение",
                                    "Выбранный скрипт уже не работает. Обнови список и повтори.")
                return
            plan["run_id"] = rid
            plan["script_name"] = Path(selected[2].get("script") or "Скрипт").name
        elif mode == "all":
            if not running or not self._running():
                QMessageBox.information(self.launcher, "Плановое завершение",
                                        "Сначала запусти хотя бы один скрипт Choice.")
                return
        self.plan = plan
        self.phase = "waiting"
        self.force_used = False
        self._observe_families()
        self.timer.start()
        message = "Плановое завершение запланировано: " + self._format_plan()
        self.launcher.statusBar().showMessage(message, 10000)
        self.launcher._tray_notify("Choice · Плановое завершение", message)

    def _show_active_plan(self):
        phase_names = {
            "waiting": "ожидание условия",
            "warning": "предупреждение перед остановкой",
            "stopping": "штатная остановка скриптов",
            "blocked": "ожидание решения пользователя",
            "finishing": "завершение Choice",
        }
        text = (f"Условие: {self._format_plan()}\n"
                f"Состояние: {phase_names.get(self.phase, self.phase)}")
        if self.phase in ("waiting", "warning"):
            answer = QMessageBox.question(
                self.launcher, "Плановое завершение",
                text + "\n\nОтменить запланированное выключение?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer == QMessageBox.Yes:
                self.cancel()
        else:
            QMessageBox.information(self.launcher, "Плановое завершение",
                                    text + "\nОстановка уже началась; смотри окно состояния.")

    def _condition_met(self):
        mode = self.plan["trigger"]
        if mode == "after":
            return time.monotonic() >= self.plan["deadline"]
        if mode == "at":
            return time.time() >= self.plan["timestamp"]
        if mode == "script":
            rid = self.plan["run_id"]
            process = self.launcher.processes.get(rid)
            return process is None or process.state() == QProcess.NotRunning
        if mode == "all":
            return not self._running()
        return False

    def process_finished(self, rid):
        self.observe_process(rid)
        if self.phase != "waiting" or not self.plan:
            return
        mode = self.plan.get("trigger")
        if mode == "script" and self.plan.get("run_id") == rid:
            self._trigger_reached()
        elif mode == "all" and not self._running():
            self._trigger_reached()

    def tick(self):
        if self.plan:
            self._observe_families()
        if self.phase == "waiting" and self._condition_met():
            self._trigger_reached()
        elif self.phase == "warning":
            remaining = max(0, math.ceil(self.warning_deadline - time.monotonic()))
            if self.countdown_label:
                self.countdown_label.setText(
                    f"Через {remaining} сек. Choice начнёт штатно останавливать скрипты. "
                    "После этого отмена выключения не вернёт уже завершённые процессы."
                )
            if remaining <= 0:
                self._begin_stopping()
        elif self.phase == "stopping":
            self._poll_stopping()

    def _pause_background_work(self):
        launcher = self.launcher
        self.saved_timers = {}
        for name in ("_choice_service_timer",):
            timer = getattr(launcher, name, None)
            if timer is not None:
                self.saved_timers[name] = timer.isActive()
                timer.stop()
        automation = getattr(launcher, "_choice_automations", None)
        timer = getattr(automation, "timer", None)
        if timer is not None:
            self.saved_timers["automation_timer"] = timer.isActive()
            timer.stop()
        launcher._planned_shutdown_active = True
        launcher._pending_restarts.clear()
        launcher._unregister_global_hotkeys()
        for name in ("action_run", "action_stop", "action_restart"):
            action = getattr(launcher, name, None)
            if action is not None:
                action.setEnabled(False)
        for name in ("run_button", "stop_button"):
            button = getattr(launcher, name, None)
            if button is not None:
                button.setEnabled(False)

    def _resume_background_work(self):
        launcher = self.launcher
        launcher._allow_quit = False
        launcher._planned_shutdown_active = False
        if hasattr(launcher, "action_run"):
            launcher.action_run.setEnabled(True)
        if hasattr(launcher, "action_restart"):
            launcher.action_restart.setEnabled(True)
        if hasattr(launcher, "run_button"):
            launcher.run_button.setEnabled(True)
        try:
            launcher._update_toolbar_selection()
        except Exception:
            pass
        try:
            launcher._update_stop_enabled()
        except Exception:
            if hasattr(launcher, "action_stop"):
                launcher.action_stop.setEnabled(False)
            if hasattr(launcher, "stop_button"):
                launcher.stop_button.setEnabled(False)
        try:
            launcher._rebuild_hotkeys()
        except Exception:
            pass
        for name, was_active in self.saved_timers.items():
            if not was_active:
                continue
            if name == "automation_timer":
                automation = getattr(launcher, "_choice_automations", None)
                timer = getattr(automation, "timer", None)
            else:
                timer = getattr(launcher, name, None)
            if timer is not None:
                timer.start()
        self.saved_timers = {}

    def _trigger_reached(self):
        if self.phase != "waiting":
            return
        self.launcher.show()
        self.launcher.raise_()
        self.launcher.activateWindow()
        if not self.launcher._editor_confirm_discard():
            self.cancel()
            return
        self._pause_background_work()
        self.phase = "warning"
        self.dialog = _ShutdownProgressDialog(self.launcher)
        self.dialog.setWindowTitle("Плановое завершение Windows")
        self.dialog.setWindowModality(Qt.NonModal)
        self.dialog.setWindowFlag(Qt.WindowCloseButtonHint, False)
        layout = QVBoxLayout(self.dialog)
        self.countdown_label = QLabel(self.dialog)
        self.countdown_label.setWordWrap(True)
        layout.addWidget(self.countdown_label)
        cancel = QPushButton("Отменить выключение", self.dialog)
        cancel.clicked.connect(self.cancel)
        self.cancel_button = cancel
        layout.addWidget(cancel)
        self.dialog.resize(460, 150)
        self.dialog.show()
        self.warning_deadline = time.monotonic() + self.plan["warning_seconds"]
        self.launcher._tray_notify(
            "Choice · Подготовка к выключению",
            "Условие выполнено. Начинается обратный отсчёт перед остановкой скриптов.",
        )
        if self.plan["warning_seconds"] <= 0:
            self._begin_stopping()

    def _begin_stopping(self):
        if self.phase != "warning":
            return
        self.phase = "stopping"
        if self.cancel_button is not None:
            try:
                self.cancel_button.clicked.disconnect()
            except Exception:
                pass
            self.cancel_button.setEnabled(True)
            self.cancel_button.setText("Отменить выключение")
            self.cancel_button.clicked.connect(lambda: self._cancel_after_stopping())
        self._observe_families()
        self.pending = []
        active_ids = set()
        for rid, process, info in self._running():
            active_ids.add(rid)
            try:
                pid = int(process.processId())
            except (RuntimeError, TypeError, ValueError):
                pid = 0
            family = dict(self.observed_families.get(rid, {}))
            if pid:
                for child in self.launcher._own_family(pid):
                    try:
                        family[int(child.pid)] = child
                    except Exception:
                        continue
            self.pending.append({
                "rid": rid, "process": process, "pid": pid,
                "family": list(family.values()),
                "name": Path(info.get("script") or "Скрипт").name,
                "terminate_sent": False,
            })
            self.launcher._manually_stopped.add(rid)
            try:
                process.write(b"\x03")
            except Exception:
                pass
        for rid, family in self.observed_families.items():
            if rid in active_ids:
                continue
            alive = [child for child in family.values() if self._family_alive([child])]
            if alive:
                self.pending.append({
                    "rid": rid, "process": None, "pid": 0, "family": alive,
                    "name": self.observed_names.get(rid, "Дочерний процесс"),
                })
        stop_started = time.monotonic()
        self.terminate_deadline = stop_started + 2
        self.stop_deadline = stop_started + self.plan["grace_seconds"]
        if self.countdown_label:
            self.countdown_label.setText("Ожидание штатного завершения скриптов…")
        if not self._pending_alive():
            self._finish_shutdown()

    @staticmethod
    def _family_alive(family):
        for child in family:
            try:
                if child.is_running():
                    return True
            except Exception as exc:
                if exc.__class__.__name__ in ("NoSuchProcess", "ZombieProcess"):
                    continue
                return True
        return False

    def _pending_alive(self):
        for item in self.pending:
            process = item["process"]
            try:
                if process and process.state() != QProcess.NotRunning:
                    return True
            except RuntimeError:
                return True
            if self._family_alive(item["family"]):
                return True
        return False

    def _poll_stopping(self):
        if not self._pending_alive():
            self._finish_shutdown()
            return
        now = time.monotonic()
        if now >= self.terminate_deadline:
            for item in self.pending:
                process = item["process"]
                if item.get("terminate_sent") or process is None:
                    continue
                try:
                    if process.state() != QProcess.NotRunning:
                        process.terminate()
                except Exception:
                    pass
                item["terminate_sent"] = True
            self.terminate_deadline = float("inf")
        remaining = max(0, math.ceil(self.stop_deadline - now))
        if self.countdown_label:
            self.countdown_label.setText(
                f"Ожидание штатного завершения скриптов: осталось {remaining} сек."
            )
        if remaining <= 0:
            self._show_blocked_dialog()

    def _blocked_details(self):
        lines = []
        for item in self.pending:
            process = item["process"]
            alive = False
            try:
                alive = bool(process and process.state() != QProcess.NotRunning)
            except RuntimeError:
                pass
            family = [child for child in item["family"] if self._family_alive([child])]
            if alive:
                lines.append(f"{item['name']} · PID {item['pid']}")
            for child in family:
                try:
                    lines.append(f"  └ {child.name()} · PID {child.pid}")
                except Exception:
                    lines.append("  └ дочерний процесс Choice")
        return lines

    def _show_blocked_dialog(self):
        self.phase = "blocked"
        details = self._blocked_details()
        box = QMessageBox(self.launcher)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Скрипты ещё работают")
        box.setText(
            "Не все процессы завершились штатно. Windows пока не будет выключен."
        )
        box.setInformativeText("\n".join(details[:20]) or "Оставшиеся процессы не удалось определить.")
        wait_button = box.addButton("Подождать ещё 30 секунд", QMessageBox.AcceptRole)
        force_button = box.addButton("Принудительно завершить", QMessageBox.DestructiveRole)
        force_button.setEnabled(not self.force_used)
        cancel_button = box.addButton("Отменить выключение", QMessageBox.RejectRole)
        box.setDefaultButton(wait_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is wait_button:
            self.phase = "stopping"
            self.terminate_deadline = float("inf")
            self.stop_deadline = time.monotonic() + 30
            return
        if clicked is force_button:
            self.force_used = True
            for item in self.pending:
                process = item["process"]
                try:
                    if process and process.state() != QProcess.NotRunning:
                        process.kill()
                except Exception:
                    pass
                self.launcher._kill_family(item["family"])
            self.phase = "stopping"
            self.terminate_deadline = float("inf")
            self.stop_deadline = time.monotonic() + 10
            return
        if clicked is cancel_button or clicked is None:
            self._cancel_after_stopping()

    def _cancel_after_stopping(self):
        if self.dialog is not None:
            self.dialog.allow_reject = True
            self.dialog.close()
            self.dialog = None
        self.countdown_label = None
        self.cancel_button = None
        self.timer.stop()
        self.plan = None
        self.phase = "idle"
        self.observed_families.clear()
        self.observed_names.clear()
        self.pending = []
        self._resume_background_work()
        message = "Выключение отменено. Уже отправленные запросы остановки не отменяются; завершившиеся скрипты автоматически не перезапускаются."
        self.launcher.statusBar().showMessage(message, 10000)
        self.launcher._tray_notify("Choice · Выключение отменено", message)
        QMessageBox.information(self.launcher, "Плановое завершение", message)

    def cancel(self, silent=False):
        if self.phase not in ("waiting", "warning"):
            return
        if self.dialog is not None:
            self.dialog.allow_reject = True
            self.dialog.close()
            self.dialog = None
        self.countdown_label = None
        self.cancel_button = None
        self.timer.stop()
        self.plan = None
        self.phase = "idle"
        self.observed_families.clear()
        self.observed_names.clear()
        self.pending = []
        if self.saved_timers:
            self._resume_background_work()
        if not silent:
            self.launcher.statusBar().showMessage("Плановое завершение отменено", 5000)

    def _finish_shutdown(self):
        if self.phase == "finishing":
            return
        if self._pending_alive():
            return
        if os.name != "nt":
            self._cancel_after_stopping()
            return
        root = Path(__file__).resolve().parent
        log_dir = root / "Data" / "Logs"
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / "choice_shutdown.log"
            helper = (
                "import ctypes,subprocess,sys\n"
                "pid=int(sys.argv[1]); log=sys.argv[2]\n"
                "try:\n"
                " k=ctypes.WinDLL('kernel32',use_last_error=True)\n"
                " k.OpenProcess.restype=ctypes.c_void_p\n"
                " k.OpenProcess.argtypes=[ctypes.c_uint32,ctypes.c_int,ctypes.c_uint32]\n"
                " k.WaitForSingleObject.argtypes=[ctypes.c_void_p,ctypes.c_uint32]\n"
                " k.CloseHandle.argtypes=[ctypes.c_void_p]\n"
                " h=k.OpenProcess(0x00100000,False,pid)\n"
                " if h:\n"
                "  try:\n"
                "   if k.WaitForSingleObject(h,0xFFFFFFFF)!=0: raise OSError(ctypes.get_last_error())\n"
                "  finally: k.CloseHandle(h)\n"
                " elif ctypes.get_last_error()!=87: raise OSError(ctypes.get_last_error())\n"
                " r=subprocess.run(['shutdown.exe','/s','/t','0','/c','Плановое завершение Choice'],"
                "capture_output=True,creationflags=0x08000000)\n"
                " with open(log,'a',encoding='utf-8') as f: f.write('shutdown exit='+str(r.returncode)+'\\n')\n"
                "except Exception as e:\n"
                " with open(log,'a',encoding='utf-8') as f: f.write('shutdown error='+repr(e)+'\\n')\n"
            )
            flags = (getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                     | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                     | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
            subprocess.Popen(
                [sys.executable, "-c", helper, str(os.getpid()), str(log_path)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, close_fds=True,
                creationflags=flags, cwd=str(root),
            )
        except Exception as exc:
            if self.dialog is not None:
                self.dialog.allow_reject = True
                self.dialog.close()
                self.dialog = None
            self.countdown_label = None
            self.cancel_button = None
            self.timer.stop()
            self.plan = None
            self.phase = "idle"
            self.observed_families.clear()
            self.observed_names.clear()
            self.pending = []
            self._resume_background_work()
            QMessageBox.warning(self.launcher, "Плановое завершение",
                                "Не удалось подготовить выключение Windows. "
                                "Choice останется открытым.\n" + str(exc)[:300])
            return

        self.phase = "finishing"
        self.observed_families.clear()
        self.observed_names.clear()
        self.pending = []
        self.plan = None
        self.timer.stop()
        if self.dialog is not None:
            self.dialog.allow_reject = True
            self.dialog.close()
            self.dialog = None
        self.countdown_label = None
        self.cancel_button = None
        try:
            self.launcher._save_settings()
        except Exception:
            pass
        try:
            self.launcher._unregister_global_hotkeys()
        except Exception:
            pass
        try:
            if getattr(self.launcher, "tray", None):
                self.launcher.tray.hide()
        except Exception:
            pass
        self.launcher._planned_shutdown_active = False
        self.launcher._allow_quit = True
        self.launcher.close()
