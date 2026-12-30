"""Choice — лаунчер Python-скриптов (portable-версия).

Исходник восстановлен из Choice.exe (choice_dev.py, Python 3.13) один в один,
сверено по байткоду; оригинал лежит в dev/choice_dev_original.py.

Отличия portable-версии от оригинала:
  * Python по умолчанию — Runtime/python.exe из папки лаунчера
    (папку Runtime собирает make_portable.py).
  * Пути внутри папки лаунчера хранятся в Data/launcher_config.json
    относительными, поэтому папку можно переносить куда угодно.
  * Старый конфиг с абсолютными путями переводится один раз автоматически,
    копия сохраняется в Data/launcher_config.before_portable.json.
  * Скриптам, запущенным через Runtime, не подмешиваются пакеты и
    переменные системного Python (PYTHONHOME, PYTHONPATH, user site).
  * Папка Runtime не сканируется как папка скриптов.

>_ np::core
"""
from __future__ import annotations

import ast
import base64
import codecs
import hashlib
import threading
import urllib.error
import urllib.parse
import urllib.request
import ctypes
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import time
import uuid
import zipfile
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Optional

from PySide6.QtCore import (
    Qt,
    QFileInfo,
    QByteArray,
    QProcess,
    QProcessEnvironment,
    QAbstractNativeEventFilter,
    QRegularExpression,
    QRectF,
    QSize,
    QTimer,
    QObject,
    QEvent,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QShortcut,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPalette,
    QKeySequence,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QScrollArea,
    QStyle,
    QComboBox,
    QFileDialog,
    QFileIconProvider,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QDialog,
    QDialogButtonBox,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStatusBar,
    QSystemTrayIcon,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

try:
    import psutil

    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False


# ============================================================
# Константы
# ============================================================
MAX_LOG_LINES = 5000
APP_TITLE = "Choice"
CONFIG_FILENAME = "launcher_config.json"
DATA_DIRNAME = "Data"
TAG_ALL = "— Все —"
TAG_UNTAGGED = "— Без тегов —"
DEFAULT_HOME_CARD_FILES = (
    "Nicholas.py",
    "notes_app.py",
    "Screenshot.py",
    "laptop_care.py",
    "Language_indicator.py",
    "punto_like_work_safe.py",
)
CHOICE_UPDATE_SOURCE = {
    "owner": "Nikita-Postnov",
    "repo": "Choice",
    "branch": "main",
    "path": "Choice.pyw",
}
CHOICE_UPDATE_CHECK_INTERVAL_MS = 2 * 60 * 1000
CHOICE_CARD_CHECK_INTERVAL_MS = 5 * 60 * 1000
CHOICE_UPDATE_FOCUS_MIN_SECONDS = 30
CHOICE_REQUIRED_MODULES = ("choice_automations.py", "choice_maintenance.py", "choice_shutdown.py")


def choice_fetch_required_modules(config: dict, token: str) -> dict[str, bytes]:
    """Получить обязательные файлы Choice с проверкой синтаксиса."""
    modules = {}
    for name in CHOICE_REQUIRED_MODULES:
        content = github_api_script(dict(config, path=name), token, fresh=True)["content"]
        compile(content.decode("utf-8-sig"), name, "exec", dont_inherit=True)
        modules[name] = content
    return modules


def choice_module_differences(root: Path, remote_modules: dict[str, bytes]) -> tuple[str, ...]:
    """Сравнить обязательные файлы; никогда не следовать по ссылкам при замене."""
    changed = []
    for name in CHOICE_REQUIRED_MODULES:
        path = root / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("Небезопасный путь модуля Choice: " + name)
        if not path.is_file() or path.read_bytes() != remote_modules[name]:
            changed.append(name)
    return tuple(changed)


def control_dir(root: Path) -> Path:
    return Path(root) / "Data" / "Choice" / "control"


def heartbeat_file(root: Path, script: str) -> Path:
    identity = os.path.normcase(os.path.abspath(script)).encode("utf-8", errors="surrogatepass")
    return control_dir(root) / "health" / (hashlib.sha256(identity).hexdigest()[:24] + ".json")


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def health_status(path: Path, *, key: str, started: float, now: float | None = None) -> tuple[str, str]:
    now = time.time() if now is None else now
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return ("ожидание", "От приложения пока нет диагностического сигнала") if now - started < 15 else ("ошибка", "Диагностический сигнал не поступает")
    if not isinstance(data, dict) or data.get("key") != key:
        return ("ожидание", "Ожидание сигнала от текущего экземпляра") if now - started < 15 else ("ошибка", "Нет сигнала текущего экземпляра")
    timestamp = data.get("ts")
    if not isinstance(timestamp, (int, float)) or timestamp > now + 3 or timestamp < started - 3:
        return ("ошибка", "Некорректное время диагностического сигнала")
    if now - timestamp > 9:
        return ("ошибка", "Диагностический сигнал устарел")
    if data.get("ok") is not True:
        return ("ошибка", str(data.get("detail") or "Основные компоненты не отвечают")[:200])
    return "исправен", str(data.get("detail") or "Основные компоненты отвечают")[:200]


def supported_probe(script: str) -> bool:
    return Path(script).stem.casefold().startswith("punto_like_work_safe")


def app_aliases(name: str) -> set[str]:
    name = Path(name).stem.casefold().replace("_", " ").replace("-", " ").strip()
    result = {name, re.sub(r"\s+", " ", name)}
    if "punto" in name:
        result.update(("punto", "пунто", "punto like", "пунто лайк"))
    if "nicholas" in name or "никол" in name:
        result.update(("nicholas", "николас", "ник"))
    return result


def resolve_script(target: str, entries: list[dict]) -> tuple[str | None, str]:
    target = re.sub(r"\s+", " ", str(target or "").casefold().strip(" .!?")).strip()
    if not target:
        return None, "Название приложения не указано"
    matches = []
    for entry in entries:
        path = str(entry.get("path") or "")
        name = str(entry.get("name") or Path(path).stem)
        aliases = app_aliases(name) | app_aliases(path)
        if target in aliases or target == name.casefold() or target == Path(path).name.casefold():
            if path not in matches:
                matches.append(path)
    if len(matches) == 1:
        return matches[0], ""
    if not matches:
        return None, "Приложение не найдено в Choice. Уточни название."
    return None, "Найдено несколько приложений с таким названием. Уточни название."


def send_request(root: Path, action: str, target: str = "") -> str:
    if action not in ("status", "start", "stop", "restart"):
        raise ValueError("Недопустимая команда")
    request_id = uuid.uuid4().hex
    atomic_json(control_dir(root) / "inbox" / (request_id + ".json"), {
        "id": request_id, "ts": time.time(), "action": action, "target": target[:180],
    })
    return request_id


def read_reply(root: Path, request_id: str, *, remove: bool = True) -> dict | None:
    if not re.fullmatch(r"[a-f0-9]{32}", request_id):
        return None
    path = control_dir(root) / "outbox" / (request_id + ".json")
    try:
        answer = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    if remove:
        path.unlink(missing_ok=True)
    return answer if isinstance(answer, dict) else None


def receive_requests(root: Path, handler, *, limit: int = 12) -> int:
    base = control_dir(root)
    inbox = base / "inbox"
    if not inbox.is_dir():
        return 0
    handled = 0
    for path in sorted(inbox.glob("*.json"))[:limit]:
        if not re.fullmatch(r"[a-f0-9]{32}\.json", path.name):
            continue
        try:
            if path.stat().st_size > 8192:
                path.unlink(missing_ok=True)
                continue
            request = json.loads(path.read_text(encoding="utf-8"))
            path.unlink(missing_ok=True)
            if not isinstance(request, dict) or request.get("id") != path.stem:
                continue
            if request.get("action") not in ("status", "start", "stop", "restart"):
                response = {"ok": False, "message": "Недопустимая команда"}
            elif not isinstance(request.get("ts"), (int, float)) or abs(time.time() - request["ts"]) > 60:
                response = {"ok": False, "message": "Команда устарела"}
            elif not isinstance(request.get("target", ""), str) or len(request.get("target", "")) > 180:
                response = {"ok": False, "message": "Недопустимое название"}
            else:
                try:
                    response = handler(request["action"], request.get("target", ""))
                except Exception:
                    response = {"ok": False, "message": "Ошибка обработки команды Choice"}
            atomic_json(base / "outbox" / path.name, response)
            handled += 1
        except (OSError, ValueError, UnicodeError):
            path.unlink(missing_ok=True)
            continue
    for folder in (base / "outbox",):
        if folder.is_dir():
            now = time.time()
            for old in list(folder.glob("*.json"))[:80]:
                try:
                    if now - old.stat().st_mtime > 3600:
                        old.unlink(missing_ok=True)
                except OSError:
                    pass
    return handled


def choice_export_bundle(destination: Path) -> int:
    root = app_folder()
    current = config_file()
    data = json.loads(current.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Файл настроек повреждён")
    icons = []
    for icon in (data.get("per_script_icon") or {}).values():
        if not isinstance(icon, str):
            continue
        source = Path(from_portable(icon)).resolve(strict=False)
        try:
            rel = source.relative_to(root.resolve(strict=False))
        except ValueError:
            continue
        if source.is_file() and not source.is_symlink() and source.suffix.casefold() in (".ico", ".png", ".jpg", ".jpeg", ".webp"):
            icons.append(rel)
    destination.parent.mkdir(parents=True, exist_ok=True)
    staged = destination.with_name(destination.name + ".tmp")
    try:
        with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("launcher_config.json", json.dumps(data, ensure_ascii=False, indent=2))
            for rel in sorted(set(icons)):
                archive.write(root / rel, "assets/" + rel.as_posix())
        os.replace(staged, destination)
    finally:
        staged.unlink(missing_ok=True)
    return len(set(icons))


def choice_import_bundle(source: Path) -> int:
    root = app_folder().resolve(strict=False)
    with zipfile.ZipFile(source) as archive:
        files = archive.infolist()
        if len(files) > 200 or sum(info.file_size for info in files) > 30_000_000:
            raise ValueError("Архив превышает допустимый размер")
        if "launcher_config.json" not in archive.namelist():
            raise ValueError("В архиве отсутствует launcher_config.json")
        cfg = archive.read("launcher_config.json")
        data = json.loads(cfg.decode("utf-8"))
        if len(cfg) > 2_000_000 or not isinstance(data, dict):
            raise ValueError("Некорректный файл настроек")
        assets = []
        for item in files:
            if item.is_dir() or item.filename == "launcher_config.json":
                continue
            if not item.filename.startswith("assets/"):
                raise ValueError("Посторонний файл в архиве")
            relative = Path(item.filename[len("assets/"):])
            if (relative.is_absolute() or ".." in relative.parts
                    or relative.suffix.casefold() not in (".ico", ".png", ".jpg", ".jpeg", ".webp")
                    or item.external_attr >> 16 & 0o170000 == 0o120000):
                raise ValueError("Некорректный путь в архиве")
            target = (root / relative).resolve(strict=False)
            if not target.is_relative_to(root) or target.is_symlink():
                raise ValueError("Файл выходит за пределы Launcher")
            assets.append((item, target))
        for info, target in assets:
            target.parent.mkdir(parents=True, exist_ok=True)
            stage = target.with_name(target.name + ".choice-import.tmp")
            try:
                stage.write_bytes(archive.read(info))
                os.replace(stage, target)
            finally:
                stage.unlink(missing_ok=True)
    current = config_file()
    current.parent.mkdir(parents=True, exist_ok=True)
    if current.exists():
        shutil.copy2(current, current.with_name("launcher_config.before_choice_import.json"))
    temp = current.with_name(current.name + ".choice-import.tmp")
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, current)
    finally:
        temp.unlink(missing_ok=True)
    return len(assets)


# ============================================================
# Тема NP: тёмный фон, фиолетовый акцент, зелёные статусы
# ============================================================
NP = {
    "bg": "#16141f",          # окно
    "base": "#1d1a29",        # поля ввода, списки, вывод
    "surface": "#221f30",     # карточки, панели
    "surface_hi": "#2b273d",  # наведение
    "border": "#3a3452",
    "text": "#ece9f5",
    "muted": "#a59fba",
    "faint": "#6f6887",
    "accent": "#a855f7",      # кнопки, выделение
    "accent_hi": "#c084fc",
    "accent_lo": "#3b2556",
    "neon": "#d10ff7",        # рамки фокуса, свечение — как полоса прогресса на обоях
    "select": "#6d28d9",
    "green": "#4ade80",
    "amber": "#fbbf24",
    "red": "#f87171",
    "cyan": "#22d3ee",
}


def np_stylesheet() -> str:
    c = NP
    return f"""
    QToolTip {{ color: {c["text"]}; background: {c["surface"]}; border: 1px solid {c["neon"]};
               padding: 4px 6px; border-radius: 4px; }}
    QToolBar {{ background: {c["bg"]}; border: none; border-bottom: 1px solid {c["border"]}; spacing: 2px; padding: 2px; }}
    QToolBar::separator {{ background: {c["border"]}; width: 1px; margin: 6px 4px; }}
    QToolButton {{ color: {c["text"]}; background: transparent; border: 1px solid transparent;
                  border-radius: 6px; padding: 4px 8px; }}
    QToolButton:hover {{ background: {c["surface_hi"]}; border-color: {c["border"]}; }}
    QToolButton:pressed, QToolButton:checked {{ background: {c["accent_lo"]}; border-color: {c["accent"]}; }}
    QToolButton:disabled {{ color: {c["faint"]}; }}
    QPushButton {{ color: {c["text"]}; background: {c["surface"]}; border: 1px solid {c["border"]};
                  border-radius: 6px; padding: 5px 12px; }}
    QPushButton:hover {{ background: {c["surface_hi"]}; border-color: {c["accent"]}; }}
    QPushButton:pressed {{ background: {c["accent_lo"]}; }}
    QPushButton:focus {{ border-color: {c["neon"]}; }}
    QPushButton:disabled {{ color: {c["faint"]}; background: {c["base"]}; border-color: {c["base"]}; }}
    QLineEdit, QComboBox, QPlainTextEdit, QListWidget {{
        color: {c["text"]}; background: {c["base"]}; border: 1px solid {c["border"]}; border-radius: 6px;
        selection-background-color: {c["select"]}; selection-color: #ffffff; }}
    QLineEdit, QComboBox {{ padding: 3px 6px; }}
    QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QListWidget:focus {{ border-color: {c["neon"]}; }}
    QComboBox::drop-down {{ border: none; width: 20px; }}
    QComboBox QAbstractItemView {{ background: {c["surface"]}; border: 1px solid {c["border"]};
                                   selection-background-color: {c["select"]}; }}
    QListWidget::item {{ padding: 2px 4px; border-radius: 4px; }}
    QListWidget::item:hover {{ background: {c["surface_hi"]}; }}
    QListWidget::item:selected, QListWidget::item:selected:!active {{
        background: {c["select"]}; color: #ffffff; border-left: 3px solid {c["neon"]}; }}
    QGroupBox {{ border: 1px solid {c["border"]}; border-radius: 8px; margin-top: 14px; padding-top: 6px; }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {c["muted"]}; }}
    QTabWidget::pane {{ border: 1px solid {c["border"]}; border-radius: 8px; top: -1px; background: {c["bg"]}; }}
    QTabBar::tab {{ color: {c["muted"]}; background: transparent; border: 1px solid transparent;
                   border-bottom: 2px solid transparent; padding: 6px 14px; margin-right: 2px; }}
    QTabBar::tab:hover {{ color: {c["text"]}; background: {c["surface"]}; }}
    QTabBar::tab:selected {{ color: {c["text"]}; background: {c["surface"]}; border-color: {c["border"]};
                            border-bottom: 2px solid {c["neon"]}; border-top-left-radius: 6px;
                            border-top-right-radius: 6px; }}
    QCheckBox::indicator {{ width: 15px; height: 15px; border: 1px solid {c["border"]};
                           border-radius: 4px; background: {c["base"]}; }}
    QCheckBox::indicator:hover {{ border-color: {c["accent"]}; }}
    QCheckBox::indicator:checked {{ background: {c["accent"]}; border-color: {c["accent_hi"]}; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
    QScrollBar::handle {{ background: {c["border"]}; border-radius: 4px; min-height: 24px; min-width: 24px; }}
    QScrollBar::handle:hover {{ background: {c["accent"]}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QMenu {{ background: {c["surface"]}; color: {c["text"]}; border: 1px solid {c["border"]};
            border-radius: 6px; padding: 4px; }}
    QMenu::item {{ padding: 5px 18px; border-radius: 4px; }}
    QMenu::item:selected {{ background: {c["select"]}; color: #ffffff; }}
    QMenu::separator {{ height: 1px; background: {c["border"]}; margin: 4px 6px; }}
    QStatusBar {{ background: {c["bg"]}; border-top: 1px solid {c["border"]}; color: {c["muted"]}; }}
    QSplitter::handle {{ background: {c["bg"]}; }}
    QSplitter::handle:hover {{ background: {c["accent_lo"]}; }}
    QDialog, QMessageBox, QInputDialog {{ background: {c["bg"]}; }}
    """


def apply_np_theme(app) -> None:
    """Палитра и стиль NP для всего приложения (не зависит от системной темы)."""
    c = NP
    palette = QPalette()
    roles = {
        QPalette.Window: c["bg"], QPalette.WindowText: c["text"],
        QPalette.Base: c["base"], QPalette.AlternateBase: c["surface"],
        QPalette.Text: c["text"], QPalette.Button: c["surface"], QPalette.ButtonText: c["text"],
        QPalette.ToolTipBase: c["surface"], QPalette.ToolTipText: c["text"],
        QPalette.Highlight: c["select"], QPalette.HighlightedText: "#ffffff",
        QPalette.PlaceholderText: c["faint"], QPalette.Link: c["accent_hi"],
        QPalette.BrightText: c["red"],
    }
    for role, color in roles.items():
        palette.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor(c["faint"]))
    app.setPalette(palette)
    app.setStyleSheet(np_stylesheet())


# ============================================================
# Пути и утилиты
# ============================================================
def app_folder() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def data_dir() -> Path:
    return app_folder() / DATA_DIRNAME


def _ensure_data_dir() -> None:
    data_dir().mkdir(parents=True, exist_ok=True)


def config_file() -> Path:
    _ensure_data_dir()
    return data_dir() / CONFIG_FILENAME


def running_on_windows() -> bool:
    return sys.platform.startswith("win")


def split_command_line(s: str) -> list[str]:
    s = (s or "").strip()
    if not s:
        return []
    return shlex.split(s, posix=not running_on_windows())


def detect_system_python() -> str:
    # Portable: свой Python из папки Runtime важнее любого системного.
    rt = runtime_python()
    if rt is not None:
        return str(rt)
    if sys.executable:
        exe = Path(sys.executable)
        # Под pythonw.exe (или его копией Choice.exe) скрипты лучше запускать
        # консольным python.exe из той же папки: так работает вывод в окно.
        if exe.stem.lower() != "python" and (exe.parent / "python.exe").is_file():
            return str(exe.parent / "python.exe")
        return sys.executable
    return "python.exe" if running_on_windows() else "python"


def find_python_icon() -> Optional[str]:
    candidates = []
    try:
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    except Exception:
        base = Path(__file__).resolve().parent
    candidates.append(base / "choice.ico")
    candidates.append(Path(__file__).resolve().parent / "choice.ico")
    candidates.append(data_dir() / "choice.ico")
    try:
        candidates.append(Path(sys.executable).resolve().parent / "choice.ico")
    except Exception:
        pass
    for p in candidates:
        try:
            if p.exists():
                return str(p)
        except Exception:
            continue
    return None


def choice_update_runner(root: Path) -> Optional[Path]:
    """Python для перезапуска Choice после обновления.

    Сначала переносимый Runtime, затем интерпретатор, которым запущен сам Choice
    (системный Python без папки Runtime). Предпочтение — pythonw.exe, без консоли.
    """
    candidates = [root / "Runtime" / "pythonw.exe", root / "Runtime" / "python.exe"]
    if sys.executable:
        current = Path(sys.executable)
        candidates += [current.with_name("pythonw.exe"), current]
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def choice_fallback_icon() -> QIcon:
    """Иконка Choice, нарисованная в коде, — на случай, если choice.ico рядом нет."""
    icon = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 128, 256):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        k = size / 256.0
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#a855f7"))
        painter.drawRoundedRect(QRectF(4 * k, 4 * k, 248 * k, 248 * k), 54 * k, 54 * k)
        painter.setBrush(QColor("#16141f"))
        painter.drawRoundedRect(QRectF(16 * k, 16 * k, 224 * k, 224 * k), 46 * k, 46 * k)
        pen_width = max(1.5, 30 * k)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor("#a78bfa"), pen_width, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(QRectF(44 * k, 44 * k, 168 * k, 168 * k), 50 * 16, 260 * 16)
        painter.setPen(QPen(QColor("#4ade80"), pen_width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        check = QPainterPath()
        check.moveTo(100 * k, 128 * k)
        check.lineTo(126 * k, 154 * k)
        check.lineTo(176 * k, 98 * k)
        painter.drawPath(check)
        painter.end()
        icon.addPixmap(pixmap)
    return icon


def choice_app_icon() -> QIcon:
    icon_path = find_python_icon()
    if icon_path:
        icon = QIcon(icon_path)
        if not icon.isNull():
            return icon
    return choice_fallback_icon()


def list_python_files(root: Path, recursive: bool) -> list[Path]:
    if not root.exists() or not root.is_dir():
        return []
    launcher_path = Path(__file__).resolve()

    def excluded(p: Path) -> bool:
        if any(part.lower() == "plugins" for part in p.parts):
            return True
        try:
            return p.resolve() == launcher_path
        except Exception:
            return False

    found = _walk_py(root) if recursive else (p for p in root.iterdir() if p.suffix.lower() in (".py", ".pyw"))
    files = [p for p in found if p.is_file() if not excluded(p)]
    files.sort(key=lambda p: (p.name.lower(), str(p).lower()))
    return files


def _walk_py(root: Path):
    """rglob('*.py'), но не заходя в Runtime (там тысячи .py стандартной библиотеки)."""
    skip = os.path.normcase(str(runtime_dir()))
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d for d in dirnames
            if d != "__pycache__" and os.path.normcase(os.path.join(dirpath, d)) != skip
        ]
        for name in filenames:
            if name.lower().endswith((".py", ".pyw")):
                yield Path(dirpath) / name


def safe_open(p: Path) -> bool:
    p = Path(p)
    if not p.exists():
        return False
    try:
        if running_on_windows():
            os.startfile(str(p))
            return True
        rc = subprocess.call(["xdg-open", str(p)])
        return rc == 0
    except Exception:
        return False


def time_stamp() -> str:
    return time.strftime("%Y-%m-%d_%H-%M-%S")


def fmt_duration(seconds: float) -> str:
    s = int(seconds)
    if s < 60:
        return f"{s}с"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m}м{s:02d}с"
    h, m = divmod(m, 60)
    return f"{h}ч{m:02d}м{s:02d}с"


# ============================================================
# Portable-режим
# ============================================================
# Внутри программы пути абсолютные, как в оригинале. Относительными они
# становятся только в launcher_config.json: перевод — при чтении и записи.
RUNTIME_DIRNAME = "Runtime"
PORTABLE_LOG: list[str] = []

_PATH_FIELDS = ("python_executable", "scripts_folder", "last_script_path", "last_workdir")
_LIST_FIELDS = ("autostart_scripts", "favorites", "home_cards", "resume_after_update")
_KEYED_FIELDS = (
    "per_script_workdir", "per_script_args", "per_script_shortcut", "per_script_icon",
    "per_script_hotkey", "per_script_tags", "per_script_watchdog", "github_scripts",
)
_VALUE_PATH_FIELDS = ("per_script_workdir", "per_script_shortcut", "per_script_icon")
_RECENT_PATH_KEYS = ("script", "workdir", "py")


def runtime_dir() -> Path:
    return app_folder() / RUNTIME_DIRNAME


def runtime_python() -> Optional[Path]:
    exe = runtime_dir() / ("python.exe" if running_on_windows() else "bin/python3")
    return exe if exe.is_file() else None


def is_portable_python(py: str) -> bool:
    try:
        return _rel_inside(os.path.abspath(py), str(runtime_dir())) is not None
    except Exception:
        return False


# Скрипты со своей копией pythonw в Runtime (её делает make_portable.py).
# Choice запускает их сразу этой копией: иначе скрипт сам перезапустится под
# ней и отцепится — такой процесс не виден в «Запущенных», и закрыть его
# вместе с Choice нельзя. Runtime/apps.json (от make_portable) дополняет список.
DEFAULT_RUNTIME_APPS = {
    "notes_app.py": "NP_Notes.exe",
    "Screenshot.py": "NP_Screenshot.exe",
    "Language_indicator.py": "NP_LangIndicator.exe",
    "punto_like_work_safe.py": "NP_Punto.exe",
}


def _runtime_apps() -> dict[str, str]:
    apps = dict(DEFAULT_RUNTIME_APPS)
    try:
        extra = json.loads((runtime_dir() / "apps.json").read_text(encoding="utf-8"))
        if isinstance(extra, dict):
            apps.update({str(k): str(v) for k, v in extra.items()})
    except Exception:
        pass
    return {os.path.normcase(k.replace("\\", "/")): v for k, v in apps.items()}


def program_for_script(script: str, py: str) -> str:
    """Чем запускать скрипт: своей копией pythonw из Runtime, если она есть."""
    if not is_portable_python(py):
        return py
    name = _runtime_apps().get(os.path.normcase(to_portable(script)))
    if name:
        exe = runtime_dir() / name
        if exe.is_file():
            return str(exe)
    return py


def choice_is_informational_stderr(line: str) -> bool:
    """Python logging по умолчанию пишет INFO/DEBUG в stderr: это не ошибки."""
    return bool(re.match(
        r"^\s*(?:(?:\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[,.]\d+)?\s+)"
        r"|(?:\[[^\]]+\]\s+))?(?:DEBUG|INFO|NOTSET)\b",
        line, re.IGNORECASE,
    ))


def choice_output_encoding(env: QProcessEnvironment) -> str:
    setting = (env.value("PYTHONIOENCODING") or "utf-8").split(":", 1)[0].strip()
    try:
        return codecs.lookup(setting or "utf-8").name
    except LookupError:
        return "utf-8"


def choice_prepare_process_output(env: QProcessEnvironment, overrides: dict) -> str:
    """Принудительно используем UTF-8 для Python, сохраняя явную настройку пользователя."""
    env.insert("PYTHONIOENCODING", "utf-8:replace")
    for key, value in overrides.items():
        env.insert(key, value)
    return choice_output_encoding(env)


def apply_portable_env(env: QProcessEnvironment) -> None:
    """Скрипт под Runtime не должен видеть пакеты и настройки системного Python."""
    env.insert("PYTHONNOUSERSITE", "1")
    for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONEXECUTABLE"):
        env.remove(name)


def _rel_inside(path: str, root: str) -> Optional[str]:
    """Путь относительно root, если path лежит внутри root; иначе None."""
    try:
        rel = os.path.relpath(path, root)
    except ValueError:  # другой диск
        return None
    if rel == os.pardir or rel.startswith(os.pardir + os.sep):
        return None
    return rel


def to_portable(path: str) -> str:
    """Абсолютный путь внутри папки лаунчера → относительный ('Data/Notes')."""
    s = (path or "").strip()
    if not s or not os.path.isabs(s):
        return s
    rel = _rel_inside(s, str(app_folder()))
    if rel is None:
        return s
    return "." if rel == os.curdir else Path(rel).as_posix()


def from_portable(path: str, old_root: str = "", command_ok: bool = False) -> str:
    """Путь из конфига → абсолютный путь в текущей папке лаунчера.

    old_root — где лежал лаунчер, когда конфиг писался с абсолютными путями:
    такие пути переносятся в текущую папку.
    command_ok — голое имя без разделителей ('python.exe') оставить командой.
    """
    s = (path or "").strip()
    if not s:
        return s
    root = app_folder()
    if not os.path.isabs(s):
        if command_ok and not any(c in s for c in "\\/"):
            return s
        return str(root) if s in (".", "./", ".\\") else str(root / s)
    rel = _rel_inside(s, str(root))
    if rel is None and old_root and not os.path.exists(s):
        rel = _rel_inside(s, old_root)
    if rel is None:
        return s
    return str(root) if rel == os.curdir else str(root / rel)


def portable_load(data: dict, cfg_path: Path) -> dict:
    """Конфиг с диска → абсолютные пути. Первый раз — ещё и чистка мусора."""
    if not isinstance(data, dict):
        return data
    first = "portable_root" not in data
    old_root = str(data.get("portable_root") or data.get("scripts_folder") or "")
    if not os.path.isabs(old_root):
        old_root = ""

    def conv(s):
        return from_portable(s, old_root) if isinstance(s, str) else s

    for k in _PATH_FIELDS:
        if isinstance(data.get(k), str):
            data[k] = from_portable(data[k], old_root, command_ok=(k == "python_executable"))
    if first and data.get("last_script_path") and not Path(data["last_script_path"]).exists():
        data["last_script_path"] = ""

    dropped = 0
    for k in _LIST_FIELDS:
        items = data.get(k)
        if not isinstance(items, list):
            continue
        out = []
        for s in items:
            if not isinstance(s, str) or not s.strip():
                continue
            s2 = conv(s)
            if first and not Path(s2).exists():
                dropped += 1
                continue
            if s2 not in out:
                out.append(s2)
        data[k] = out

    for k in _KEYED_FIELDS:
        d = data.get(k)
        if not isinstance(d, dict):
            continue
        out = {}
        for key, val in d.items():
            key2 = conv(key)
            if first and not Path(key2).exists():
                dropped += 1
                continue
            if k in _VALUE_PATH_FIELDS and isinstance(val, str):
                val = conv(val)
            out[key2] = val
        data[k] = out

    profiles = data.get("launch_profiles")
    if isinstance(profiles, dict):
        data["launch_profiles"] = {
            name: [conv(path) for path in paths if isinstance(path, str)]
            for name, paths in profiles.items()
            if isinstance(name, str) and isinstance(paths, list)
        }

    recent = data.get("recent_runs")
    if isinstance(recent, list):
        out = []
        for r in recent:
            if not isinstance(r, dict):
                continue
            r = dict(r)
            for rk in _RECENT_PATH_KEYS:
                if isinstance(r.get(rk), str):
                    r[rk] = from_portable(r[rk], old_root, command_ok=(rk == "py"))
            if first and r.get("script") and not Path(r["script"]).exists():
                dropped += 1
                continue
            out.append(r)
        data["recent_runs"] = out

    # Интерпретатор: при переходе на portable (или если прежний пропал) — Runtime.
    rt = runtime_python()
    py = (data.get("python_executable") or "").strip()
    py_missing = not py or (any(c in py for c in "\\/") and not Path(py).exists())
    if rt is not None and (first or py_missing) and py != str(rt):
        data["python_executable"] = str(rt)
        PORTABLE_LOG.append(f"> Portable: Python -> {rt}")

    if first:
        backup = cfg_path.with_name("launcher_config.before_portable.json")
        try:
            if cfg_path.exists() and not backup.exists():
                shutil.copy2(cfg_path, backup)
                PORTABLE_LOG.append(f"> Portable: копия старого конфига -> {backup.name}")
        except Exception:
            pass
        PORTABLE_LOG.append(
            f"> Portable: пути в конфиге переведены на папку {app_folder()}"
            + (f", удалено записей о несуществующих файлах: {dropped}" if dropped else "")
        )
    return data


def portable_dump(data: dict) -> dict:
    """Абсолютные пути → относительные (то, что внутри папки лаунчера)."""
    out = dict(data)
    for k in _PATH_FIELDS:
        out[k] = to_portable(out.get(k) or "")
    for k in _LIST_FIELDS:
        out[k] = [to_portable(s) for s in (out.get(k) or []) if isinstance(s, str)]
    for k in _KEYED_FIELDS:
        d = out.get(k) or {}
        out[k] = {
            to_portable(key): (to_portable(v) if k in _VALUE_PATH_FIELDS and isinstance(v, str) else v)
            for key, v in d.items()
        }
    profiles = out.get("launch_profiles") or {}
    if isinstance(profiles, dict):
        out["launch_profiles"] = {
            name: [to_portable(path) for path in paths if isinstance(path, str)]
            for name, paths in profiles.items()
            if isinstance(name, str) and isinstance(paths, list)
        }
    recent = []
    for r in out.get("recent_runs") or []:
        if isinstance(r, dict):
            r = dict(r)
            for rk in _RECENT_PATH_KEYS:
                if isinstance(r.get(rk), str):
                    r[rk] = to_portable(r[rk])
            recent.append(r)
    out["recent_runs"] = recent
    out["portable_root"] = str(app_folder())
    return out


# ============================================================
# Подсветка Python
# ============================================================
class PythonHighlighter(QSyntaxHighlighter):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._rules = []

        kw_fmt = QTextCharFormat()
        kw_fmt.setForeground(QColor("#CC7832"))
        kw_fmt.setFontWeight(QFont.Bold)
        keywords = [
            "False", "None", "True", "and", "as", "assert", "async", "await",
            "break", "class", "continue", "def", "del", "elif", "else", "except",
            "finally", "for", "from", "global", "if", "import", "in", "is",
            "lambda", "nonlocal", "not", "or", "pass", "raise", "return", "try",
            "while", "with", "yield",
        ]
        for w in keywords:
            self._rules.append(
                (QRegularExpression(f"\\b{w}\\b"),
                 kw_fmt)
            )

        builtin_fmt = QTextCharFormat()
        builtin_fmt.setForeground(QColor("#8888C6"))
        builtins = [
            "print", "len", "range", "int", "str", "float", "list", "dict",
            "set", "tuple", "type", "isinstance", "hasattr", "getattr", "setattr",
            "open", "super", "self", "cls", "enumerate", "zip", "map", "filter",
            "sorted", "reversed", "any", "all", "min", "max",
        ]
        for w in builtins:
            self._rules.append(
                (QRegularExpression(f"\\b{w}\\b"),
                 builtin_fmt)
            )

        str_fmt = QTextCharFormat()
        str_fmt.setForeground(QColor("#6A8759"))
        self._rules.append((QRegularExpression('""".*?"""'), str_fmt))
        self._rules.append((QRegularExpression("'''.*?'''"), str_fmt))
        self._rules.append((QRegularExpression('"[^"\\\\]*(\\\\.[^"\\\\]*)*"'), str_fmt))
        self._rules.append((QRegularExpression("'[^'\\\\]*(\\\\.[^'\\\\]*)*'"), str_fmt))

        num_fmt = QTextCharFormat()
        num_fmt.setForeground(QColor("#6897BB"))
        self._rules.append((QRegularExpression("\\b\\d+\\.?\\d*\\b"), num_fmt))

        dec_fmt = QTextCharFormat()
        dec_fmt.setForeground(QColor("#BBB529"))
        self._rules.append((QRegularExpression("@\\w+"), dec_fmt))

        self._comment_fmt = QTextCharFormat()
        self._comment_fmt.setForeground(QColor("#808080"))
        self._comment_fmt.setFontItalic(True)

    def highlightBlock(self, text: str) -> None:
        for pattern, fmt in self._rules:
            it = pattern.globalMatch(text)
            while it.hasNext():
                m = it.next()
                self.setFormat(m.capturedStart(), m.capturedLength(), fmt)

        idx = text.find("#")
        if idx >= 0:
            in_str = False
            q = None
            for i, ch in enumerate(text):
                if i >= idx and not in_str:
                    self.setFormat(idx, len(text) - idx, self._comment_fmt)
                    return
                if ch in ('"', "'") and not in_str:
                    in_str = True
                    q = ch
                elif ch == q and in_str:
                    in_str = False


# ============================================================
# Настройки
# ============================================================
@dataclass
class Settings:
    autostart_scripts: list[str] | None = None
    python_executable: str = ""
    scripts_folder: str = ""
    last_script_path: str = ""
    last_arguments: str = ""
    last_workdir: str = ""
    scan_subfolders: bool = False
    clear_output_on_start: bool = True
    favorites: list[str] | None = None
    home_cards: list[str] | None = None
    home_cards_seeded: bool = False
    filter_favorites_only: bool = False
    filter_tag: str = TAG_ALL
    filter_search: str = ""
    autoscroll_output: bool = True
    show_errors_tab: bool = True
    per_script_workdir: dict[str, str] | None = None
    per_script_args: dict[str, str] | None = None
    per_script_shortcut: dict[str, str] | None = None
    per_script_icon: dict[str, str] | None = None
    per_script_hotkey: dict[str, str] | None = None
    per_script_tags: dict[str, list[str]] | None = None
    per_script_watchdog: dict[str, bool] | None = None
    recent_runs: list[dict] | None = None
    github_scripts: dict[str, dict[str, str]] | None = None
    launch_profiles: dict[str, list[str]] | None = None
    process_health: dict[str, dict] | None = None
    resume_after_update: list[str] | None = None
    editor_command: str = ""
    env_text: str = ""
    window_geometry_b64: str = ""
    splitter_state_b64: str = ""
    ui_theme: str = "np"            # "np" — тёмная тема NP, "system" — системные цвета

    @staticmethod
    def load(path: Path) -> "Settings":
        backup = path.with_name(path.name + ".bak")
        for source in (path, backup):
            try:
                data = json.loads(source.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    continue
                data = portable_load(data, path)
                s = Settings()
                for k, v in data.items():
                    if hasattr(s, k):
                        setattr(s, k, v)
                if source == backup:
                    PORTABLE_LOG.append("Настройки восстановлены из резервной копии")
                return s
            except (OSError, ValueError, TypeError, AttributeError):
                continue
        return Settings()

    def save(self, path: Path) -> None:
        data = {
            "autostart_scripts": self.autostart_scripts or [],
            "python_executable": self.python_executable,
            "scripts_folder": self.scripts_folder,
            "last_script_path": self.last_script_path,
            "last_arguments": self.last_arguments,
            "last_workdir": self.last_workdir,
            "scan_subfolders": self.scan_subfolders,
            "clear_output_on_start": self.clear_output_on_start,
            "favorites": self.favorites or [],
            "home_cards": self.home_cards or [],
            "home_cards_seeded": bool(self.home_cards_seeded),
            "filter_favorites_only": self.filter_favorites_only,
            "filter_tag": self.filter_tag,
            "filter_search": self.filter_search,
            "autoscroll_output": self.autoscroll_output,
            "show_errors_tab": self.show_errors_tab,
            "per_script_workdir": self.per_script_workdir or {},
            "per_script_args": self.per_script_args or {},
            "per_script_shortcut": self.per_script_shortcut or {},
            "per_script_icon": self.per_script_icon or {},
            "per_script_hotkey": self.per_script_hotkey or {},
            "per_script_tags": self.per_script_tags or {},
            "per_script_watchdog": self.per_script_watchdog or {},
            "recent_runs": self.recent_runs or [],
            "github_scripts": self.github_scripts or {},
            "launch_profiles": self.launch_profiles or {},
            "process_health": self.process_health or {},
            "resume_after_update": self.resume_after_update or [],
            "editor_command": self.editor_command,
            "env_text": self.env_text,
            "window_geometry_b64": self.window_geometry_b64,
            "splitter_state_b64": self.splitter_state_b64,
            "ui_theme": self.ui_theme,
        }
        data = portable_dump(data)
        # Через временный файл: оборванная запись не испортит конфиг.
        tmp = path.with_name(path.name + ".tmp")
        backup = path.with_name(path.name + ".bak")
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with tmp.open("w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            if path.is_file():
                try:
                    previous = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(previous, dict):
                        backup_tmp = backup.with_name(backup.name + ".tmp")
                        try:
                            shutil.copy2(path, backup_tmp)
                            os.replace(backup_tmp, backup)
                        finally:
                            backup_tmp.unlink(missing_ok=True)
                except (ValueError, OSError, TypeError):
                    pass
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


# ============================================================
# Синхронизация отдельных скриптов с GitHub
# ============================================================
def github_validate_config(config: dict) -> dict[str, str]:
    import re
    if not isinstance(config, dict):
        raise ValueError("Настройки GitHub отсутствуют")
    owner = str(config.get("owner", "")).strip()
    repo = str(config.get("repo", "")).strip()
    branch = str(config.get("branch", "main")).strip()
    remote_path = str(config.get("path", "")).strip().replace("\\", "/")
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", owner):
        raise ValueError("Недопустимый владелец репозитория")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", repo) or repo in (".", ".."):
        raise ValueError("Недопустимое имя репозитория")
    if (not branch or len(branch) > 120 or branch.startswith("/") or ".." in branch
            or any(c.isspace() or ord(c) < 32 for c in branch)
            or any(c in "~^:?*[\\" for c in branch)):
        raise ValueError("Недопустимое имя ветки")
    parts = remote_path.split("/")
    if (len(remote_path) > 250 or not remote_path or any(not part or part in (".", "..") for part in parts)
            or any(ord(c) < 32 or c in "?#" for c in remote_path)
            or not remote_path.lower().endswith((".py", ".pyw"))):
        raise ValueError("Укажи корректный путь .py или .pyw внутри репозитория")
    return {"owner": owner, "repo": repo, "branch": branch, "path": remote_path}


def github_api_script(config: dict, token: str, *, updated: bytes | None = None,
                      old_sha: str | None = None, fresh: bool = False) -> dict:
    config = github_validate_config(config)
    quoted_path = "/".join(urllib.parse.quote(part, safe="") for part in config["path"].split("/"))
    url = ("https://api.github.com/repos/" + config["owner"] + "/" + config["repo"]
           + "/contents/" + quoted_path)
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "Choice-Portable-GitHub",
               "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = "Bearer " + token.strip()
    payload = None
    if updated is None:
        query = {"ref": config["branch"]}
        if fresh:
            query["_choice_request"] = uuid.uuid4().hex
            headers["Cache-Control"] = "no-cache, no-store, max-age=0"
            headers["Pragma"] = "no-cache"
        url += "?" + urllib.parse.urlencode(query)
    else:
        body = {"message": "Choice: обновить " + config["path"],
                "content": base64.b64encode(updated).decode("ascii"),
                "branch": config["branch"]}
        if old_sha:
            body["sha"] = old_sha
        payload = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=payload, headers=headers,
                                     method="PUT" if updated is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            result = json.loads(response.read(16_000_000).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise FileNotFoundError("Файл или репозиторий не найден. Проверь адрес, ветку и права токена.") from None
        if exc.code in (401, 403):
            raise PermissionError("Нет доступа к GitHub. Проверь токен и разрешение Contents: Read and write.") from None
        if exc.code in (409, 412, 422):
            raise RuntimeError("Файл на GitHub изменился или ветка защищена. Обнови сведения и повтори.") from None
        raise RuntimeError("Ошибка GitHub HTTP " + str(exc.code)) from None
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ConnectionError("Нет соединения с GitHub: " + str(exc.reason if hasattr(exc, "reason") else exc)) from None
    if not isinstance(result, dict):
        raise ValueError("Неожиданный ответ GitHub")
    if updated is None:
        if result.get("type") != "file" or result.get("encoding") != "base64":
            raise ValueError("По указанному пути нет обычного файла GitHub")
        raw = base64.b64decode(result.get("content", ""), validate=False)
        if len(raw) > 8_000_000:
            raise ValueError("Скрипт на GitHub превышает лимит 8 МБ")
        if hashlib.sha1(b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw).hexdigest() != result.get("sha"):
            raise ValueError("Контрольная сумма файла GitHub не совпадает")
        return {"content": raw, "sha": result["sha"]}
    return {"commit": (result.get("commit") or {}).get("sha", "")}




#НП: Описываем многомодульные приложения явно: чужой каталог из GitHub не обновляем.
CHOICE_GITHUB_BUNDLES = {
    ("nikita-postnov", "code", "other_dev/notes_app.py"): "Other_dev/noteapp",
}
CHOICE_BUNDLE_MAX_FILES = 100
CHOICE_BUNDLE_MAX_TOTAL = 16_000_000
CHOICE_BUNDLE_MAX_FILE = 8_000_000
CHOICE_BUNDLE_ALLOWED = {".py", ".pyw", ".json", ".toml", ".txt", ".ico", ".png", ".svg"}


def choice_known_github_source(script: str) -> dict | None:
    name = Path(script).name.casefold()
    known = {
        "nicholas.py": ("Nicholas", "Nicholas.py"),
        "notes_app.py": ("CODE", "Other_dev/notes_app.py"),
        "screenshot.py": ("CODE", "Other_dev/screenshot.py"),
        "laptop_care.py": ("CODE", "Other_dev/laptop_care.py"),
        "language_indicator.py": ("CODE", "Other_dev/Language_indicator.py"),
        "punto_like_work_safe.py": ("CODE", "Other_dev/punto_like_work_safe.py"),
    }
    if name not in known:
        return None
    repo, remote = known[name]
    return {"owner": "Nikita-Postnov", "repo": repo, "branch": "main", "path": remote}


# Release-aware NP Notes: pin the entire package, never replace only notes_app.py.
CHOICE_NOTES_RELEASE_URL = (
    "https://raw.githubusercontent.com/Nikita-Postnov/CODE/main/"
    "tools/np_notes_release.json"
)


def choice_notes_release_manifest(config: dict, token: str) -> dict | None:
    if choice_bundle_root(config, "notes_app.py") != "Other_dev/noteapp":
        return None
    # The public manifest must never receive the user's private token.
    headers = {"Accept": "application/json",
               "User-Agent": "Choice-Notes-Release/1.0",
               "Cache-Control": "no-cache", "Pragma": "no-cache"}
    data = choice_github_request_json(CHOICE_NOTES_RELEASE_URL, headers,
                                      100_000, "релиз NP Notes")
    if (not isinstance(data, dict) or data.get("schema") != 1
            or data.get("source_repository") != "Nikita-Postnov/CODE"
            or data.get("source_directory") != "Other_dev"
            or data.get("install_scope") != ["notes_app.py", "noteapp"]
            or not re.fullmatch(r"[0-9a-f]{40}", str(data.get("source_commit", "")))):
        raise ValueError("Недопустимый манифест релиза NP Notes")
    entries = data.get("files")
    if not isinstance(entries, list) or not 2 <= len(entries) <= CHOICE_BUNDLE_MAX_FILES:
        raise ValueError("Неполный манифест NP Notes")
    seen = set()
    for item in entries:
        if not isinstance(item, dict):
            raise ValueError("Повреждённая запись релиза NP Notes")
        relative = item.get("path")
        digest = item.get("git_blob_sha")
        if (not isinstance(relative, str) or not isinstance(digest, str)
                or not re.fullmatch(r"[0-9a-f]{40}", digest)):
            raise ValueError("Неверный SHA или путь в релизе NP Notes")
        if relative != "notes_app.py":
            choice_bundle_relative_path(relative)
        key = relative.casefold()
        if key in seen:
            raise ValueError("Повторяющийся файл NP Notes")
        seen.add(key)
    for required in ("notes_app.py", "noteapp/__init__.py", "noteapp/app/__init__.py"):
        if required not in seen:
            raise ValueError("В релизе NP Notes отсутствует обязательный файл")
    return data


def choice_notes_release_inventory(script: str, manifest: dict) -> dict:
    root = Path(script).parent
    different = []
    for item in manifest["files"]:
        relative = item["path"]
        target = root / relative
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError("Небезопасный локальный путь: " + relative)
        if target.is_file() and choice_git_blob_sha(target.read_bytes()) == item["git_blob_sha"]:
            continue
        different.append(relative)
    return {"checked": len(manifest["files"]),
            "different": different, "commit": manifest["source_commit"]}


def choice_notes_release_prepare(script: str, config: dict, token: str,
                                 progress=None) -> tuple[dict[str, bytes], dict]:
    manifest = choice_notes_release_manifest(config, token)
    if manifest is None:
        raise ValueError("Не настроен релиз NP Notes")
    inventory = choice_notes_release_inventory(script, manifest)
    root = Path(script).parent
    files = {}
    differences = set(inventory["different"])
    for index, item in enumerate(manifest["files"], 1):
        relative, sha = item["path"], item["git_blob_sha"]
        if progress:
            progress(index - 1, len(manifest["files"]), "NP Notes: " + relative)
        if relative in differences:
            payload = choice_github_blob(config, token, sha)
        else:
            payload = (root / relative).read_bytes()
        if choice_git_blob_sha(payload) != sha:
            raise ValueError("Не совпадает SHA NP Notes: " + relative)
        if relative.endswith((".py", ".pyw")):
            compile(payload.decode("utf-8-sig"), relative, "exec", dont_inherit=True)
        files[relative] = payload
    inventory["downloaded"] = len(differences)
    if progress:
        progress(len(files), len(files), "Все файлы NP Notes проверены")
    return files, inventory


def choice_notes_running() -> bool:
    """Never update a Notes instance still running in the Windows tray."""
    if os.name != "nt":
        return False
    try:
        output = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq NP_Notes.exe", "/FO", "CSV", "/NH"],
            stderr=subprocess.DEVNULL, timeout=8)
        return '"np_notes.exe"' in output.decode("utf-8", errors="replace").casefold()
    except (OSError, subprocess.SubprocessError):
        return True


def choice_notes_make_backup(script: str) -> Path:
    """Verified Notes-only backup before replacing code. No credentials accessed."""
    import datetime
    root = Path(script).parent
    source = root / "Data" / "Notes"
    if source.is_symlink() or not source.is_dir():
        raise ValueError("Не найдена безопасная папка заметок для резервирования")
    destination = root / ".choice_backups" / (
        "notes_data_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    if destination.exists():
        raise FileExistsError("Папка копии уже существует")
    for item in source.rglob("*"):
        if item.is_symlink():
            raise ValueError("Символическая ссылка в папке заметок")
    shutil.copytree(source, destination, symlinks=False)
    count = 0
    for item in source.rglob("*"):
        if item.is_file():
            count += 1
            other = destination / item.relative_to(source)
            if (not other.is_file() or other.is_symlink()
                    or hashlib.sha256(item.read_bytes()).digest()
                    != hashlib.sha256(other.read_bytes()).digest()):
                raise OSError("Не прошла проверка резервной копии NP Notes")
    if count < 1:
        raise ValueError("Резервная копия заметок пуста")
    return destination


def choice_card_github_check(script: str, config: dict, token: str) -> dict:
    """Проверяем SHA локальных файлов, не скачивая пакет и не устанавливая обновления."""
    config = github_validate_config(config)
    local = Path(script)
    if not local.is_file():
        return {"state": "missing", "detail": "Локальный файл отсутствует: " + str(local)}
    source = "{owner}/{repo} · {branch} · {path}".format(**config)
    root = choice_bundle_root(config, script)
    if root is not None:
        manifest = choice_notes_release_manifest(config, token)
        if manifest is not None:
            info = choice_notes_release_inventory(script, manifest)
            count = len(info["different"])
            return {"state": "current" if count == 0 else "available",
                    "detail": source + "\nРелиз: " + info["commit"][:12]
                              + f"; файлов: {info['checked']}; отличается: {count}."}
    if root is None:
        remote = github_api_script(config, token)
        same = choice_git_blob_sha(local.read_bytes()) == remote["sha"]
        return {"state": "current" if same else "available",
                "detail": source + ("\nЛокальный файл совпадает с GitHub."
                                    if same else "\nЛокальный файл отличается от GitHub.")}

    primary_path = config["path"]
    primary_dir = primary_path.rsplit("/", 1)[0] if "/" in primary_path else ""
    primary_items = choice_github_directory(config, token, primary_dir)
    primary = next((item for item in primary_items if item.get("type") == "file"
                    and item.get("path") == primary_path), None)
    if primary is None:
        raise FileNotFoundError("Основной файл пакета не найден на GitHub")
    pending = [root]
    found = {local.name: (primary.get("sha"), primary.get("size"))}
    while pending:
        folder = pending.pop()
        if folder != root and not folder.startswith(root + "/"):
            raise ValueError("Некорректный каталог пакета")
        if folder.count("/") - root.count("/") > 5:
            raise ValueError("Слишком глубокая структура пакета")
        for entry in choice_github_directory(config, token, folder):
            remote_path = entry.get("path")
            if not isinstance(remote_path, str) or not remote_path.startswith(root + "/"):
                raise ValueError("Некорректный путь файла на GitHub")
            relative = "noteapp/" + remote_path[len(root) + 1:]
            if entry.get("type") == "dir":
                choice_bundle_relative_path(relative + "/__init__.py")
                pending.append(remote_path)
            elif entry.get("type") == "file":
                key = choice_bundle_relative_path(relative).as_posix()
                if key in found:
                    raise ValueError("Дубликат файла пакета")
                found[key] = (entry.get("sha"), entry.get("size"))
            else:
                raise ValueError("Неподдерживаемый тип файла пакета")
            if len(found) + len(pending) > CHOICE_BUNDLE_MAX_FILES:
                raise ValueError("Превышено количество файлов пакета")
    for required in ("noteapp/__init__.py", "noteapp/app/__init__.py"):
        if required not in found:
            raise ValueError("Неполный пакет Notes: " + required)
    import re
    total = 0
    changed = 0
    for key, (sha, size) in found.items():
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("Некорректный SHA файла пакета")
        if not isinstance(size, int) or not 0 <= size <= CHOICE_BUNDLE_MAX_FILE:
            raise ValueError("Некорректный размер файла пакета")
        total += size
        if total > CHOICE_BUNDLE_MAX_TOTAL:
            raise ValueError("Превышен размер пакета")
        relative = Path(local.name) if key == local.name else choice_bundle_relative_path(key)
        target = local.parent / relative
        if not target.is_file() or target.stat().st_size != size or choice_git_blob_sha(target.read_bytes()) != sha:
            changed += 1
    return {"state": "current" if changed == 0 else "available",
            "detail": source + f"\nСверено файлов: {len(found)}; отличается: {changed}."}


def choice_bulk_prepare_update(script: str, config: dict, token: str) -> dict[str, bytes] | None:
    """Проверяем SHA и скачиваем только изменившиеся файлы приложения."""
    config = github_validate_config(config)
    local = Path(script)
    if not local.is_file():
        raise FileNotFoundError("Локальный скрипт отсутствует: " + str(local))
    if choice_bundle_root(config, script):
        files, _info = choice_notes_release_prepare(script, config, token)
        if all((local.parent / relative).is_file()
               and (local.parent / relative).read_bytes() == content
               for relative, content in files.items()):
            return None
        return files

    remote = config["path"]
    parent = remote.rsplit("/", 1)[0] if "/" in remote else ""
    listing = choice_github_directory(config, token, parent)
    entry = next((item for item in listing
                  if item.get("type") == "file" and item.get("path") == remote), None)
    if entry is None:
        raise FileNotFoundError("Скрипт не найден в GitHub: " + remote)
    import re
    sha = entry.get("sha")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("GitHub вернул некорректный SHA файла: " + remote)
    if choice_git_blob_sha(local.read_bytes()) == sha:
        return None

    payload = github_api_script(config, token)["content"]
    if choice_git_blob_sha(payload) != sha:
        raise RuntimeError("Файл на GitHub изменился во время проверки; повтори обновление")
    compile(payload.decode("utf-8-sig"), str(local), "exec", dont_inherit=True)
    return {local.name: payload}


def choice_bundle_root(config: dict, script: str) -> str | None:
    key = (config["owner"].lower(), config["repo"].lower(), config["path"].lower())
    if Path(script).name.lower() != "notes_app.py":
        return None
    return CHOICE_GITHUB_BUNDLES.get(key)


def choice_bundle_relative_path(value: str) -> Path:
    """Отсекаем неожиданные пути и служебные файлы до записи на диск."""
    from pathlib import PurePosixPath
    if not isinstance(value, str) or len(value) > 260 or chr(92) in value or ':' in value:
        raise ValueError("Недопустимый путь внутри пакета")
    parsed = PurePosixPath(value)
    parts = parsed.parts
    if (not parts or parsed.is_absolute() or len(parts) > 8
            or any(part in (".", "..") or part.startswith(".") for part in parts)
            or parts[0].lower() != "noteapp"
            or any(part.lower() in ("data", "notes", "runtime", "__pycache__", ".git") for part in parts[:-1])
            or parsed.suffix.lower() not in CHOICE_BUNDLE_ALLOWED):
        raise ValueError("Небезопасный путь файла пакета: " + value)
    return Path(*parts)


def choice_github_request_json(url: str, headers: dict, max_bytes: int,
                               stage: str) -> object:
    """Повторяем временные сбои GitHub, сохраняя исходную причину ошибки."""
    attempts = 3
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=25) as response:
                raw = response.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise ValueError("GitHub: слишком большой ответ (" + stage + ")")
            return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise PermissionError(
                    "GitHub: отказано в доступе (HTTP " + str(exc.code) + ", "
                    + stage + "). Проверь токен и лимиты API."
                ) from None
            if exc.code not in (408, 429, 500, 502, 503, 504):
                raise RuntimeError("GitHub: HTTP " + str(exc.code) + " (" + stage + ")") from None
            reason = "HTTP " + str(exc.code)
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            reason = str(getattr(exc, "reason", None) or exc)
        if attempt == attempts - 1:
            raise ConnectionError(
                "GitHub: " + stage + " — " + reason
                + " (не удалось после " + str(attempts) + " попыток)"
            ) from None
        time.sleep(0.7 * (2 ** attempt))
    raise ConnectionError("GitHub: запрос не выполнен (" + stage + ")")


def choice_github_directory(config: dict, token: str, remote_path: str) -> list[dict]:
    """Получаем каталог GitHub Contents API с повторами временных сетевых сбоев."""
    quoted = "/".join(urllib.parse.quote(part, safe="") for part in remote_path.split("/"))
    url = ("https://api.github.com/repos/" + config["owner"] + "/" + config["repo"]
           + "/contents/" + quoted + "?" + urllib.parse.urlencode({"ref": config["branch"]}))
    headers = {"Accept": "application/vnd.github+json",
               "User-Agent": "Choice-Portable-GitHub",
               "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = "Bearer " + token.strip()
    listing = choice_github_request_json(url, headers, 1_500_000, "каталог " + remote_path)
    if not isinstance(listing, list) or len(listing) > CHOICE_BUNDLE_MAX_FILES:
        raise ValueError("Некорректный список файлов пакета в GitHub")
    return listing


def choice_github_blob(config: dict, token: str, sha: str) -> bytes:
    """Получаем неизменяемый Git blob и проверяем SHA-1 от содержимого."""
    import re
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Недопустимая контрольная сумма GitHub")
    url = ("https://api.github.com/repos/" + config["owner"] + "/" + config["repo"]
           + "/git/blobs/" + sha)
    headers = {"Accept": "application/vnd.github+json",
               "User-Agent": "Choice-Portable-GitHub",
               "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = "Bearer " + token.strip()
    data = choice_github_request_json(url, headers, 11_000_000, "файл " + sha[:12])
    if not isinstance(data, dict) or data.get("encoding") != "base64":
        raise ValueError("GitHub вернул неверный формат файла")
    payload = base64.b64decode(data.get("content", ""), validate=False)
    if (len(payload) > CHOICE_BUNDLE_MAX_FILE
            or hashlib.sha1(b"blob " + str(len(payload)).encode("ascii") + b"\0" + payload).hexdigest() != sha):
        raise ValueError("Файл пакета повреждён или превышен лимит размера")
    return payload


def choice_fetch_github_bundle(config: dict, token: str, script: str,
                               primary: bytes, progress=None) -> dict[str, bytes] | None:
    """Сначала скачиваем и проверяем все модули. Локальные файлы пока не меняем."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    root = choice_bundle_root(config, script)
    if root is None:
        return None
    pending = [root]
    found: dict[str, str] = {}
    if progress:
        progress(0, 0, "Получаю список модулей noteapp…")
    while pending:
        directory = pending.pop()
        if directory != root and not directory.startswith(root + "/"):
            raise ValueError("Выход за пределы каталога приложения")
        if directory.count("/") - root.count("/") > 5:
            raise ValueError("Слишком глубокая структура пакета")
        if progress:
            progress(0, 0, "Проверяю каталог " + directory + "…")
        for entry in choice_github_directory(config, token, directory):
            remote = entry.get("path")
            if not isinstance(remote, str) or not remote.startswith(root + "/"):
                raise ValueError("GitHub вернул путь за пределами пакета")
            relative = "noteapp/" + remote[len(root) + 1:]
            if entry.get("type") == "dir":
                choice_bundle_relative_path(relative + "/__init__.py")
                pending.append(remote)
            elif entry.get("type") == "file":
                key = choice_bundle_relative_path(relative).as_posix()
                if key in found or not isinstance(entry.get("sha"), str):
                    raise ValueError("Повтор или повреждённая запись в каталоге GitHub")
                if int(entry.get("size", -1)) < 0 or int(entry["size"]) > CHOICE_BUNDLE_MAX_FILE:
                    raise ValueError("Недопустимый размер файла пакета")
                found[key] = entry["sha"]
            else:
                raise ValueError("Неподдерживаемый тип файла внутри приложения")
            if len(found) + len(pending) > CHOICE_BUNDLE_MAX_FILES:
                raise ValueError("Слишком много файлов в пакете")
    for required in ("noteapp/__init__.py", "noteapp/app/__init__.py"):
        if required not in found:
            raise ValueError("Неполный пакет заметок на GitHub: " + required)
    files = {Path(script).name: primary}
    count = 1
    total_count = len(found) + 1
    if progress:
        progress(count, total_count, "Загружен " + Path(script).name)
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {pool.submit(choice_github_blob, config, token, sha): path
                for path, sha in found.items()}
        total = len(primary)
        for future in as_completed(jobs):
            value = future.result()
            total += len(value)
            if total > CHOICE_BUNDLE_MAX_TOTAL:
                raise ValueError("Размер пакета превышает безопасный лимит")
            files[jobs[future]] = value
            count += 1
            if progress:
                progress(count, total_count, "Загружен " + jobs[future])
    if progress:
        progress(total_count, total_count, "Проверяю синтаксис пакета…")
    for path, payload in files.items():
        if path.endswith((".py", ".pyw")):
            compile(payload.decode("utf-8-sig"), path, "exec", dont_inherit=True)
    return files


def choice_git_blob_sha(payload: bytes) -> str:
    return hashlib.sha1(
        b"blob " + str(len(payload)).encode("ascii") + b"\0" + payload
    ).hexdigest()


def choice_fetch_github_bundle_incremental(config: dict, token: str, script: str,
                                           progress=None, stats=None) -> dict[str, bytes]:
    """Читаем SHA файлов с GitHub и скачиваем только отличающиеся от локальных."""
    import re
    from concurrent.futures import ThreadPoolExecutor, as_completed

    root = choice_bundle_root(config, script)
    if root is None:
        raise ValueError("Для скрипта не настроено пакетное обновление")
    local_root = Path(script).resolve().parent
    main = Path(script).name
    main_remote = config["path"]
    main_parent = main_remote.rsplit("/", 1)[0]
    if progress:
        progress(0, 0, "Получаю SHA файлов с GitHub…")

    main_entry = next(
        (entry for entry in choice_github_directory(config, token, main_parent)
         if entry.get("path") == main_remote and entry.get("type") == "file"),
        None)
    if main_entry is None:
        raise FileNotFoundError("Основной файл заметок отсутствует на GitHub")

    found = {}
    sizes = {}
    pending = [root]

    def remember(label: str, entry: dict) -> None:
        sha = entry.get("sha")
        try:
            size = int(entry.get("size", -1))
        except (TypeError, ValueError) as exc:
            raise ValueError("GitHub вернул неверный размер файла: " + label) from exc
        if (label in found or not isinstance(sha, str)
                or not re.fullmatch(r"[0-9a-f]{40}", sha)
                or size < 0 or size > CHOICE_BUNDLE_MAX_FILE):
            raise ValueError("Некорректные сведения о файле GitHub: " + label)
        found[label] = sha
        sizes[label] = size

    remember(main, main_entry)
    while pending:
        directory = pending.pop()
        if directory != root and not directory.startswith(root + "/"):
            raise ValueError("Выход за пределы каталога приложения")
        if directory.count("/") - root.count("/") > 5:
            raise ValueError("Слишком глубокая структура пакета")
        if progress:
            progress(0, 0, "Проверяю каталог " + directory + "…")
        for entry in choice_github_directory(config, token, directory):
            remote = entry.get("path")
            if not isinstance(remote, str) or not remote.startswith(root + "/"):
                raise ValueError("GitHub вернул путь за пределами пакета")
            relative = "noteapp/" + remote[len(root) + 1:]
            if entry.get("type") == "dir":
                choice_bundle_relative_path(relative + "/__init__.py")
                pending.append(remote)
            elif entry.get("type") == "file":
                key = choice_bundle_relative_path(relative).as_posix()
                remember(key, entry)
            else:
                raise ValueError("Неподдерживаемый тип файла внутри приложения")
            if len(found) + len(pending) > CHOICE_BUNDLE_MAX_FILES:
                raise ValueError("Слишком много файлов в пакете")

    for required in ("noteapp/__init__.py", "noteapp/app/__init__.py"):
        if required not in found:
            raise ValueError("Неполный пакет заметок на GitHub: " + required)
    if sum(sizes.values()) > CHOICE_BUNDLE_MAX_TOTAL:
        raise ValueError("Размер пакета превышает безопасный лимит")

    files = {}
    download = {}
    for label, sha in found.items():
        relative = Path(main) if label == main else choice_bundle_relative_path(label)
        target = local_root / relative
        if (target.is_symlink() or
                any(parent.is_symlink() for parent in target.parents
                    if parent != local_root and local_root in parent.parents)):
            raise ValueError("Символическая ссылка в локальном пакете: " + label)
        local = target.read_bytes() if target.is_file() else None
        if (local is not None and len(local) == sizes[label]
                and choice_git_blob_sha(local) == sha):
            files[label] = local
        else:
            download[label] = sha

    if stats is not None:
        stats.update({"checked": len(found), "downloaded": len(download)})
    if progress:
        progress(0, len(download),
                 f"Проверено файлов: {len(found)}; требуется скачать: {len(download)}")

    total_bytes = sum(map(len, files.values()))
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {pool.submit(choice_github_blob, config, token, sha): label
                for label, sha in download.items()}
        for completed, future in enumerate(as_completed(jobs), 1):
            payload = future.result()
            label = jobs[future]
            if len(payload) != sizes[label]:
                raise ValueError("Размер полученного файла не совпадает: " + label)
            total_bytes += len(payload)
            if total_bytes > CHOICE_BUNDLE_MAX_TOTAL:
                raise ValueError("Размер пакета превышает безопасный лимит")
            files[label] = payload
            if progress:
                progress(completed, len(download), "Загружен " + label)

    if progress:
        if download:
            progress(len(download), len(download), "Проверяю синтаксис пакета…")
        else:
            progress(0, 0, f"Все {len(found)} файлов актуальны — скачивание не требуется")
    for label, payload in files.items():
        if label.endswith((".py", ".pyw")):
            compile(payload.decode("utf-8-sig"), label, "exec", dont_inherit=True)
    return files


def choice_install_github_bundle(script: str, files: dict[str, bytes], *,
                                 replace=None) -> tuple[Path | None, int]:
    """Резервируем все изменяемые файлы и откатываем ВСЁ при ошибке замены."""
    import datetime
    import tempfile
    root = Path(script).resolve().parent
    main = Path(script).name
    if main not in files or not Path(script).is_file():
        raise ValueError("Не найден основной скрипт")
    changes = {}
    for label, payload in files.items():
        if label != main:
            relative = choice_bundle_relative_path(label)
        else:
            relative = Path(main)
        target = root / relative
        if (target.is_symlink()
                or any(parent.is_symlink() for parent in list(target.parents) if parent != root and root in parent.parents)
                or not target.resolve().is_relative_to(root)):
            raise ValueError("Обновление через символическую ссылку запрещено: " + label)
        if not isinstance(payload, bytes):
            raise ValueError("Некорректное содержимое обновления")
        if target.suffix.lower() in (".py", ".pyw"):
            compile(payload.decode("utf-8-sig"), str(relative), "exec", dont_inherit=True)
        if not target.is_file() or target.read_bytes() != payload:
            changes[relative] = payload
    if not changes:
        return None, 0
    backup = root / ".choice_backups" / (
        "bundle_" + Path(main).stem + "_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    staged = {}
    installed = []
    swap = replace or os.replace
    with tempfile.TemporaryDirectory(prefix=".choice_git_stage_", dir=root) as directory:
        stage = Path(directory)
        for relative, payload in changes.items():
            destination = stage / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(payload)
            staged[relative] = destination
        backup.mkdir(parents=True, exist_ok=False)
        try:
            existed = []
            for relative in changes:
                target = root / relative
                if target.exists():
                    saved = backup / relative
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, saved)
                    existed.append(relative.as_posix())
            manifest = {"existing": existed,
                        "changed": [path.as_posix() for path in changes]}
            (backup / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            for relative in changes:
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                swap(staged[relative], target)
                installed.append(relative)
        except Exception as error:
            for relative in reversed(installed):
                target = root / relative
                saved = backup / relative
                try:
                    if saved.is_file():
                        shutil.copy2(saved, target)
                    else:
                        target.unlink(missing_ok=True)
                except Exception as rollback_error:
                    raise RuntimeError("Откат не завершён: " + str(rollback_error)
                                       + ". Резервная копия: " + str(backup)) from error
            raise RuntimeError("Обновление отменено, прежние файлы восстановлены: " + str(error)) from error
    return backup, len(changes)



def choice_token_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Choice" / "github_token.dpapi"


class _DpapiBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_ulong), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    """Шифрование Windows DPAPI для текущего пользователя через ctypes (без pywin32).

    Формат совместим с win32crypt.CryptProtectData, поэтому ранее сохранённый
    токен читается без повторного ввода.
    """
    if os.name != "nt":
        raise OSError("DPAPI доступен только в Windows")
    from ctypes import wintypes
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data, len(data))
    blob_in = _DpapiBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DpapiBlob()
    ui_forbidden = 0x1
    if protect:
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DpapiBlob), wintypes.LPCWSTR, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DpapiBlob)]
        crypt32.CryptProtectData.restype = wintypes.BOOL
        ok = crypt32.CryptProtectData(ctypes.byref(blob_in), "Choice GitHub", None, None, None,
                                      ui_forbidden, ctypes.byref(blob_out))
    else:
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DpapiBlob), ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DpapiBlob)]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        ok = crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None,
                                        ui_forbidden, ctypes.byref(blob_out))
    if not ok:
        raise OSError("DPAPI: ошибка " + str(ctypes.GetLastError()))
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def choice_token_read() -> str:
    if os.name != "nt":
        return ""
    try:
        return _dpapi(choice_token_path().read_bytes(), protect=False).decode("utf-8").strip()
    except (OSError, ValueError):
        return ""


def choice_token_save(token: str) -> bool:
    token = (token or "").strip()
    if os.name != "nt" or not token:
        return False
    try:
        location = choice_token_path()
        location.parent.mkdir(parents=True, exist_ok=True)
        encrypted = _dpapi(token.encode("utf-8"), protect=True)
        temporary = location.with_name(location.name + ".tmp")
        temporary.write_bytes(encrypted)
        os.replace(temporary, location)
        return True
    except (OSError, ValueError):
        return False


def choice_token_clear() -> None:
    try:
        choice_token_path().unlink(missing_ok=True)
    except OSError:
        pass


class ChoiceGitHubSignal(QObject):
    finished = Signal(object, object)
    progress = Signal(int, int, str)


class ChoiceGitHubSettingsDialog(QDialog):
    def __init__(self, parent, script: str, values: dict):
        super().__init__(parent)
        self.setWindowTitle("GitHub · настройки скрипта")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        label = QLabel("Сопоставление для: " + Path(script).name)
        layout.addWidget(label)
        form = QFormLayout()
        self.fields = {}
        defaults = {"owner": "", "repo": "", "branch": "main", "path": Path(script).name}
        for key, name in (("owner", "Владелец GitHub"), ("repo", "Репозиторий"),
                          ("branch", "Ветка"), ("path", "Путь файла в GitHub")):
            field = QLineEdit(str(values.get(key) or defaults[key]))
            form.addRow(name + ":", field)
            self.fields[key] = field
        layout.addLayout(form)
        hint = QLabel("Пример: Nikita-Postnov / Nicholas / main / Nicholas.py. "
                      "Для приватного репозитория нужен токен; он сохраняется защищённо средствами Windows.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self):
        return github_validate_config({key: field.text() for key, field in self.fields.items()})


# ============================================================
# Главное окно
# ============================================================
CHOICE_ICON_IMAGE_EXTENSIONS = frozenset({
    ".ico", ".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".svg",
})
CHOICE_ICON_EXECUTABLE_EXTENSIONS = frozenset({".exe", ".dll"})


def choice_load_custom_icon(source: str | Path, size: int = 128) -> QPixmap:
    """Читает изображения и значки EXE/DLL через системный Qt/Windows API."""
    path = Path(source)
    if not path.is_file():
        return QPixmap()
    ext = path.suffix.casefold()
    if ext in CHOICE_ICON_IMAGE_EXTENSIONS:
        icon = QIcon(str(path))
    elif ext in CHOICE_ICON_EXECUTABLE_EXTENSIONS:
        icon = QFileIconProvider().icon(QFileInfo(str(path)))
    else:
        return QPixmap()
    if icon.isNull():
        return QPixmap()
    pixmap = icon.pixmap(size, size)
    return pixmap if not pixmap.isNull() else QPixmap()


def choice_windows_ico_for_png(png_file: str | Path) -> Path:
    """Windows ICO с PNG-кадром для ярлыков; не требует Pillow/установки."""
    source = Path(png_file)
    data = source.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Для ярлыка нужен корректный PNG-файл.")
    image = QPixmap(str(source))
    if image.isNull() or not (1 <= image.width() <= 256 and 1 <= image.height() <= 256):
        raise ValueError("Неверный размер PNG для значка Windows.")
    ico = source.with_suffix(".ico")
    tmp = ico.with_suffix(".ico.tmp")
    header = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack(
        "<BBBBHHII", image.width() % 256, image.height() % 256,
        0, 0, 1, 32, len(data), 22,
    )
    try:
        tmp.write_bytes(header + entry + data)
        os.replace(tmp, ico)
    finally:
        tmp.unlink(missing_ok=True)
    return ico


def choice_save_custom_icon(script: str, icon_file: str | Path) -> Path:
    """Хранит копию PNG внутри Data, обеспечивая переносимость папки Choice."""
    image = choice_load_custom_icon(icon_file, 256)
    if image.isNull():
        raise ValueError("Формат изображения не поддерживается или иконка отсутствует.")
    destination = app_folder() / DATA_DIRNAME / "choice_icons"
    destination.mkdir(parents=True, exist_ok=True)
    source = Path(icon_file)
    identity = "\0".join((
        str(Path(script).resolve(strict=False)).casefold(),
        str(source.resolve(strict=False)).casefold(),
        str(source.stat().st_mtime_ns),
        str(source.stat().st_size),
    ))
    name = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20] + ".png"
    target = destination / name
    temporary = destination / (name + ".tmp")
    try:
        if not image.save(str(temporary), "PNG"):
            raise OSError("Qt не смог сохранить изображение в PNG.")
        os.replace(temporary, target)
        choice_windows_ico_for_png(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def python_card_icon() -> QIcon:
    """Встроенная сине-жёлтая иконка Python без внешних ресурсов."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)

    blue = QPainterPath()
    blue.moveTo(34, 5)
    blue.cubicTo(45, 5, 49, 9, 49, 19)
    blue.lineTo(49, 29)
    blue.lineTo(32, 29)
    blue.cubicTo(26, 29, 24, 33, 24, 39)
    blue.lineTo(24, 41)
    blue.lineTo(13, 41)
    blue.cubicTo(7, 41, 4, 37, 4, 30)
    blue.lineTo(4, 25)
    blue.cubicTo(4, 18, 9, 15, 15, 15)
    blue.lineTo(21, 15)
    blue.lineTo(21, 13)
    blue.cubicTo(21, 7, 25, 5, 34, 5)
    blue.closeSubpath()
    painter.fillPath(blue, QColor("#3776AB"))

    yellow = QPainterPath()
    yellow.moveTo(30, 59)
    yellow.cubicTo(19, 59, 15, 55, 15, 45)
    yellow.lineTo(15, 35)
    yellow.lineTo(32, 35)
    yellow.cubicTo(38, 35, 40, 31, 40, 25)
    yellow.lineTo(40, 23)
    yellow.lineTo(51, 23)
    yellow.cubicTo(57, 23, 60, 27, 60, 34)
    yellow.lineTo(60, 39)
    yellow.cubicTo(60, 46, 55, 49, 49, 49)
    yellow.lineTo(43, 49)
    yellow.lineTo(43, 51)
    yellow.cubicTo(43, 57, 39, 59, 30, 59)
    yellow.closeSubpath()
    painter.fillPath(yellow, QColor("#FFD43B"))

    painter.setBrush(QColor("#FFFFFF"))
    painter.drawEllipse(QRectF(29, 11, 4, 4))
    painter.drawEllipse(QRectF(33, 49, 4, 4))
    painter.end()
    return QIcon(pixmap)


class SelectableChoiceCard(QFrame):
    selected = Signal(str)
    contextRequested = Signal(str, object)

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.path = path
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Карточка " + Path(path).stem)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self.path)
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.selected.emit(self.path)
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        self.contextRequested.emit(self.path, event.globalPos())
        event.accept()

    def eventFilter(self, watched, event):
        # Кнопки являются дочерними виджетами карточки. Их контекстное
        # событие перенаправляем на ту же карточку, не вызывая clicked().
        if event.type() == QEvent.Type.ContextMenu:
            self.contextRequested.emit(self.path, event.globalPos())
            event.accept()
            return True
        return super().eventFilter(watched, event)


class ManualCardsHome(QWidget):
    addRequested = Signal()
    contextRequested = Signal(str, object)
    launchRequested = Signal(str)
    stopRequested = Signal(str)
    removeRequested = Signal(str)
    selectionChanged = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._paths = []
        self._active = set()
        self._icons = {}
        self._columns = 0
        self._python_icon = python_card_icon()
        self._selected_path = ""
        self._tiles = {}
        self._github_statuses = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)
        heading = QHBoxLayout()
        title = QLabel("Мои приложения")
        title.setStyleSheet(f"font-size: 21px; font-weight: 700; color: {NP['text']};")
        heading.addWidget(title, 1)
        self.add_button = QPushButton("＋ Добавить карточку")
        self.add_button.setMinimumHeight(38)
        self.add_button.setStyleSheet(
            f"QPushButton {{ background: {NP['accent_lo']}; color: white; border: 1px solid {NP['neon']};"
            " border-radius: 8px; font-weight: 600; padding: 6px 14px; }"
            "QPushButton:hover { background: #55307d; }"
            "QPushButton:pressed { background: #2a1840; }"
        )
        self.add_button.clicked.connect(self.addRequested.emit)
        heading.addWidget(self.add_button)
        self.refresh_github_button = QPushButton("↻ Проверить GitHub")
        self.refresh_github_button.setObjectName("ChoiceCardGitHubRefresh")
        self.refresh_github_button.setToolTip("Проверить актуальность всех карточек по GitHub")
        heading.addWidget(self.refresh_github_button)
        self.update_all_button = QPushButton("↓ Обновить все скрипты с GitHub")
        self.update_all_button.setObjectName("ChoiceCardGitHubUpdateAll")
        self.update_all_button.setToolTip(
            "Скачать только новые версии; уже актуальные скрипты не изменять")
        self.update_all_button.setMinimumHeight(38)
        heading.addWidget(self.update_all_button)
        for button in (
            self.add_button,
            self.refresh_github_button,
            self.update_all_button,
        ):
            button.setFixedSize(230, 38)
        layout.addLayout(heading)

        organizer_row = QHBoxLayout()
        self.organize_launcher_button = QPushButton("🗂 Навести порядок в Launcher", self)
        self.organize_launcher_button.setObjectName("ChoiceLauncherOrganizerHomeButton")
        self.organize_launcher_button.setToolTip("Разложить сопутствующие файлы по папкам с предварительным просмотром и восстановлением")
        self.organize_launcher_button.setFixedSize(230, 38)
        organizer_row.addWidget(self.organize_launcher_button)
        organizer_row.addStretch(1)
        layout.addLayout(organizer_row)

        self.github_result_label = QLabel(self)
        self.github_result_label.setObjectName("ChoiceNotesGitHubResult")
        self.github_result_label.setWordWrap(True)
        self.github_result_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.github_result_label.setMinimumHeight(32)
        self.github_result_label.hide()
        layout.addWidget(self.github_result_label)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.content = QWidget()
        self.grid = QGridLayout(self.content)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(12)
        self.grid.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(self.content)
        # Пустая область сетки/scroll viewport снимает выбор, но дочерние
        # кнопки и сами карточки обрабатываются их штатными обработчиками.
        self.content.installEventFilter(self)
        self.scroll.viewport().installEventFilter(self)
        layout.addWidget(self.scroll, 1)
        self._render()

    def eventFilter(self, watched, event):
        if (watched is self.content or watched is self.scroll.viewport()) and (
            event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
        ):
            pos = self.content.mapFromGlobal(event.globalPosition().toPoint())
            child = self.content.childAt(pos)
            while child is not None and child is not self.content:
                if isinstance(child, SelectableChoiceCard):
                    return super().eventFilter(watched, event)
                child = child.parentWidget()
            self.select_card("")
        return super().eventFilter(watched, event)

    @property
    def selected_path(self):
        return self._selected_path

    def select_card(self, path, notify=True):
        chosen = next((p for p in self._paths if p.casefold() == str(path or "").casefold()), "")
        if chosen == self._selected_path:
            return
        self._selected_path = chosen
        for card_path, tile in self._tiles.items():
            self._style_card(tile, card_path)
        if notify:
            self.selectionChanged.emit(chosen)

    def _style_card(self, tile, path):
        selected = path == self._selected_path
        border = NP["neon"] if selected else NP["green"] if path in self._active else NP["border"]
        thickness = "2px" if selected else "1px"
        tile.setProperty("selectedCard", selected)
        tile.setStyleSheet(
            f"QFrame#ChoiceManualCard {{ background: {NP['surface']}; border: {thickness} solid {border};"
            " border-radius: 10px; }"
            f"QFrame#ChoiceManualCard:hover {{ border-color: {NP['neon']}; }}"
        )

    def _launch_card(self, path):
        self.select_card(path)
        self.launchRequested.emit(path)

    def _stop_card(self, path):
        self.select_card(path)
        self.stopRequested.emit(path)

    def set_cards(self, paths, active, icons, health=None, force=False):
        paths = list(paths)
        active = set(active)
        icons = dict(icons)
        health = dict(health or {})
        if (force or paths != self._paths or active != self._active or icons != self._icons
                or health != getattr(self, "_health", {})):
            self._paths, self._active, self._icons = paths, active, icons
            self._health = health
            if self._selected_path not in self._paths and self._selected_path:
                self._selected_path = ""
                self.selectionChanged.emit("")
            self._render()

    def set_github_statuses(self, statuses):
        statuses = dict(statuses or {})
        if statuses == self._github_statuses:
            return
        self._github_statuses = statuses
        for path, tile in self._tiles.items():
            label = tile.findChild(QLabel, "ChoiceCardGitHubStatus")
            if label is not None:
                self._apply_github_status(label, path)

    def _apply_github_status(self, label, path):
        data = self._github_statuses.get(path, {})
        state = data.get("state", "unknown")
        titles = {
            "checking": ("◌ GitHub: проверка…", NP["muted"]),
            "current": ("✓ GitHub: актуальная версия", NP["green"]),
            "available": ("● GitHub: есть обновление", NP["amber"]),
            "error": ("! GitHub: ошибка проверки", NP["red"]),
            "unconfigured": ("GitHub: не настроен", NP["muted"]),
            "missing": ("GitHub: файл не найден", NP["red"]),
            "unknown": ("GitHub: не проверено", NP["muted"]),
        }
        title, color = titles.get(state, titles["unknown"])
        label.setText(title)
        label.setStyleSheet(f"color: {color}; border: none; font-size: 11px;")
        label.setToolTip(data.get("detail", "Проверка соответствия локальных файлов GitHub."))
        
    def resizeEvent(self, event):
        super().resizeEvent(event)
        columns = max(1, min(4, max(1, self.width() - 40) // 260))
        if columns != self._columns:
            self._render()

    def _render(self):
        self._tiles = {}
        while self.grid.count():
            item = self.grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self._columns = max(1, min(4, max(1, self.width() - 40) // 260))
        for col in range(4):
            self.grid.setColumnStretch(col, 0)
        if not self._paths:
            label = QLabel("Нет приложений")
            label.setAlignment(Qt.AlignCenter)
            label.setWordWrap(True)
            label.setStyleSheet(f"color: {NP['muted']}; padding: 48px 12px; font-size: 14px;")
            self.grid.addWidget(label, 0, 0)
            return
        for i, path in enumerate(self._paths):
            tile = self._make_card(path)
            self._tiles[path] = tile
            self.grid.addWidget(tile, i // self._columns, i % self._columns)
        for col in range(self._columns):
            self.grid.setColumnStretch(col, 1)

    def _make_card(self, path):
        found = Path(path).is_file()
        active = path in self._active
        tile = SelectableChoiceCard(path, self.content)
        tile.setObjectName("ChoiceManualCard")
        tile.selected.connect(self.select_card)
        tile.contextRequested.connect(self.contextRequested)
        self._style_card(tile, path)
        tile.setMinimumWidth(190)
        tile.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        column = QVBoxLayout(tile)
        column.setContentsMargins(14, 13, 14, 13)
        column.setSpacing(10)

        top = QHBoxLayout()
        icon_label = QLabel(tile)
        icon_path = self._icons.get(path, "")
        pixmap = choice_load_custom_icon(icon_path, 72) if icon_path else QPixmap()
        if pixmap.isNull():
            pixmap = self._python_icon.pixmap(72, 72)
        icon_label.setPixmap(pixmap.scaled(36, 36, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        icon_label.setFixedSize(40, 40)
        icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        top.addWidget(icon_label)
        name = QLabel(Path(path).stem, tile)
        name.setStyleSheet(f"font-size: 14px; font-weight: 600; color: {NP['text']}; border: none;")
        name.setWordWrap(True)
        name.setToolTip(path)
        name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        top.addWidget(name, 1)
        column.addLayout(top)

        file_label = QLabel(Path(path).name, tile)
        file_label.setStyleSheet(f"color: {NP['muted']}; font-size: 11px; border: none;")
        file_label.setToolTip(path)
        file_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        file_row = QHBoxLayout()
        file_row.addWidget(file_label, 1)
        language_badge = QLabel("Python", tile)
        language_badge.setObjectName("ChoicePythonBadge")
        language_badge.setToolTip("Python-скрипт (.py / .pyw)")
        language_badge.setStyleSheet(
            f"QLabel#ChoicePythonBadge {{ color: {NP['accent_hi']}; background-color: {NP['accent_lo']};"
            f" border: 1px solid {NP['accent']}; border-radius: 5px;"
            " padding: 3px 6px; font-size: 10px; font-weight: 600; }"
        )
        language_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        file_row.addWidget(language_badge)
        column.addLayout(file_row)

        health = getattr(self, "_health", {}).get(path, {})
        crashes = int(health.get("crashes", 0)) if isinstance(health, dict) else 0
        status = QLabel(
            "● Работает" if active else "● Файл не найден" if not found
            else f"● Сбоев: {crashes}" if crashes else "● Доступно", tile
        )
        status.setStyleSheet(
            f"color: {NP['green'] if active else NP['muted'] if found else NP['red']}; border: none;"
        )
        status.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        column.addWidget(status)

        github_status = QLabel(tile)
        github_status.setObjectName("ChoiceCardGitHubStatus")
        github_status.setWordWrap(True)
        github_status.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        column.addWidget(github_status)
        self._apply_github_status(github_status, path)

        actions = QHBoxLayout()
        action = QPushButton("■ Остановить" if active else "▶ Запустить", tile)
        action.setObjectName("ChoiceCardAction")
        action.setEnabled(active or found)
        action.setToolTip("Остановить это приложение" if active else "Запустить программу")
        action.clicked.connect(
            lambda checked=False, p=path, running=active:
                self._stop_card(p) if running else self._launch_card(p))
        action.installEventFilter(tile)
        actions.addWidget(action, 1)
        remove = QPushButton("×", tile)
        remove.setFixedWidth(35)
        remove.setToolTip("Убрать только карточку (файл не удаляется)")
        remove.clicked.connect(lambda checked=False, p=path: self.removeRequested.emit(p))
        remove.installEventFilter(tile)
        actions.addWidget(remove)
        column.addLayout(actions)
        return tile


def parse_global_hotkey(value: str):
    """Допускаем только явные комбинации Ctrl+Alt/Shift+буква, цифра либо F-клавиша."""
    parts = [part.strip().upper() for part in str(value or "").split("+")]
    if len(parts) < 3 or len(set(parts)) != len(parts):
        return None
    mods = {"CTRL": 0x0002, "CONTROL": 0x0002,
            "ALT": 0x0001, "SHIFT": 0x0004, "WIN": 0x0008}
    key = parts[-1]
    if len(key) == 1 and key in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
        vk = ord(key)
    elif key.startswith("F") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x70 + int(key[1:]) - 1
    else:
        return None
    mask = 0
    for part in parts[:-1]:
        if part not in mods or mask & mods[part]:
            return None
        mask |= mods[part]
    if not (mask & 0x0002) or not (mask & (0x0001 | 0x0004)):
        return None
    return (mask | 0x4000, vk)


class ChoiceHotkeyEvents(QAbstractNativeEventFilter):
    def __init__(self, launcher):
        super().__init__()
        self.launcher = launcher

    def nativeEventFilter(self, event_type, message):
        if "windows_" not in str(event_type):
            return False, 0
        try:
            from ctypes import wintypes
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0312:
                script = self.launcher._global_hotkeys.get(int(msg.wParam))
                if script:
                    QTimer.singleShot(0, lambda path=script: self.launcher._hotkey_run_script(path))
                    return True, 0
        except (ValueError, TypeError, OSError):
            pass
        return False, 0



# ============================================================
# Сортировка Launcher: только сопутствующие файлы и кэши
# ============================================================
_ORGANIZER_DIR = "Разобранное Launcher"
_ORGANIZER_META = ("Data", "Choice", "organizer")
_ORGANIZER_CACHE_NAMES = frozenset({
    ".pytest_cache", ".mypy_cache", ".ruff_cache"
})
_ORGANIZER_STOP_DIRS = frozenset({
    "runtime", "data", "notes", "node_modules", "venv", ".venv", "env",
    ".git", ".choice_backups", "build", "dist", "site-packages",
    "сортировка launcher", "разобранное launcher", "архив", "backup",
    "backups", "logs", "media", "resources", "assets", "tests"
})
_ORGANIZER_DOCUMENT_SUFFIXES = frozenset({
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".txt", ".md",
    ".zip", ".7z", ".rar", ".png", ".jpg", ".jpeg", ".webp",
    ".mp4", ".mov", ".mkv", ".avi"
})
_ORGANIZER_KEEP_FILES = frozenset({
    "readme.md", "requirements.txt", "license", "license.txt",
    "changelog.md", "pyproject.toml", "setup.cfg", "desktop.ini",
    "launcher_config.json", "choice.ico", "choice_backup.zip"
})
_ORGANIZER_TOPICS = (
    ("Nicholas", ("nicholas", "николас", "npcore")),
    ("Notes", ("notes_app", "noteapp", "notes", "заметки")),
    ("Screenshot", ("screenshot", "screen_record", "скрин", "capture", "recording")),
    ("LaptopCare", ("laptop_care", "laptopcare")),
    ("Punto", ("punto_like", "punto", "раскладк")),
    ("LanguageIndicator", ("language_indicator", "langindicator", "индикатор")),
    ("Choice", ("choice", "launcher", "лаунчер")),
)


def choice_organizer_topic(name: str) -> str:
    lower = name.casefold()
    for topic, aliases in _ORGANIZER_TOPICS:
        if any(alias in lower for alias in aliases):
            return topic
    return "Разное"


def choice_organizer_plan(root: Path) -> list[dict]:
    """Консервативный план: копии документов и кэш инструментов только в корне.

    Вложенные каталоги приложений, vendor, noteapp и NicholasVoice не обходим.
    Даже __pycache__ в корне не предлагаем: это может быть активный кэш кода.
    """
    root = Path(root).resolve(strict=True)
    result = []
    for path in sorted(root.iterdir(), key=lambda item: item.name.casefold()):
        name = path.name.casefold()
        if path.is_symlink():
            continue
        if path.is_file():
            if name in _ORGANIZER_KEEP_FILES:
                continue
            if path.suffix.casefold() not in _ORGANIZER_DOCUMENT_SUFFIXES:
                continue
            if path.stat().st_size > 50 * 1024 * 1024:
                continue
            topic = choice_organizer_topic(path.name)
            target = root / _ORGANIZER_DIR / topic / path.name
            if target.exists():
                continue
            result.append({
                "kind": "document", "source": path, "target": target,
                "label": "Копия / " + topic + " / " + path.name,
                "size": path.stat().st_size
            })
        elif path.is_dir() and name in _ORGANIZER_CACHE_NAMES:
            result.append({
                "kind": "cache", "source": path,
                "target": root.joinpath(*_ORGANIZER_META) / "quarantine" / path.name,
                "label": "Кэш инструментов / " + path.name, "size": 0
            })
    return result


def choice_organizer_inventory(root: Path) -> list[dict]:
    """Инвентаризация только первого уровня Launcher без изменений и обхода содержимого."""
    root = Path(root).resolve(strict=True)
    records = []
    protected_dirs = {
        "runtime": "Портативный Python и библиотеки",
        "data": "Настройки и пользовательские данные",
        ".git": "История Git",
        "notes": "Личные заметки",
        "noteapp": "Рабочие модули Notes",
        "nicholasvoice": "Распознавание речи и зависимости Nicholas",
        ".choice_backups": "Резервные копии обновлений",
        "разобранное launcher": "Результаты предыдущей сортировки",
        "tests": "Тесты приложений",
    }
    program_extensions = {".py", ".pyw", ".exe", ".dll", ".pyd", ".bat",
                          ".cmd", ".ps1", ".vbs", ".json", ".ini", ".toml",
                          ".yaml", ".yml", ".db", ".sqlite", ".sqlite3"}
    for path in sorted(root.iterdir(), key=lambda item: item.name.casefold()):
        name = path.name.casefold()
        topic = choice_organizer_topic(path.name)
        if path.is_symlink():
            category, reason = "Защищено", "Ссылка или перенаправление; не трогать"
        elif path.is_dir():
            category = "Папка"
            reason = protected_dirs.get(name, "Содержимое папки не анализируется и не перемещается")
        elif path.is_file() and (name in _ORGANIZER_KEEP_FILES or
                                 path.suffix.casefold() in program_extensions):
            category, reason = "Рабочий файл", "Код, запуск, конфигурация или важный файл"
        elif path.is_file() and path.suffix.casefold() in _ORGANIZER_DOCUMENT_SUFFIXES:
            category, reason = "Документ / архив", "Можно создать тематическую копию, оригинал останется"
        else:
            category, reason = "Прочее", "Неизвестное назначение; автоматически не перемещается"
        if path.is_dir() and name in _ORGANIZER_CACHE_NAMES:
            category, reason = "Служебный кэш", "Карантин доступен по отдельному подтверждению"
        try:
            size = path.stat().st_size if path.is_file() else None
        except OSError:
            size = None
        records.append({
            "name": path.name, "path": path, "topic": topic,
            "category": category, "reason": reason, "size": size
        })
    return records


def choice_organizer_inventory_summary(records: list[dict], plan: list[dict]) -> dict:
    return {
        "items": len(records),
        "folders": sum(item["category"] in ("Папка", "Служебный кэш") for item in records),
        "files": sum(item["category"] not in ("Папка", "Служебный кэш") for item in records),
        "protected": sum(item["category"] in ("Защищено", "Рабочий файл") for item in records),
        "candidates": len(plan),
        "topics": len(set(item["topic"] for item in records)),
    }


def _choice_organizer_session_dir(root: Path) -> Path:
    return Path(root).joinpath(*_ORGANIZER_META) / "sessions"


def choice_organizer_apply(root: Path, selected: list[dict]) -> tuple[int, list[str]]:
    """Повторная проверка плана перед перемещением; без перезаписи файлов."""
    root = Path(root).resolve(strict=True)
    available = {str(entry["source"]): entry for entry in choice_organizer_plan(root)}
    chosen = []
    for item in selected:
        candidate = available.get(str(item.get("source")))
        if candidate is not None and candidate["target"] == item.get("target"):
            chosen.append(candidate)
    if not chosen:
        return 0, ["Нет допустимых файлов для переноса."]
    session_id = time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:8]
    session_dir = _choice_organizer_session_dir(root) / session_id
    session_dir.mkdir(parents=True, exist_ok=False)
    manifest_path = session_dir / "manifest.json"
    manifest = {"version": 1, "items": [], "restored": False}
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    errors = []
    for entry in chosen:
        source = entry["source"]
        target = entry["target"]
        if entry["kind"] == "cache":
            target = session_dir / "cache" / source.relative_to(root)
        if (source.is_symlink() or not source.exists() or target.exists()
                or not source.resolve(strict=False).is_relative_to(root)
                or not target.resolve(strict=False).is_relative_to(root)):
            errors.append("Пропущено (отсутствует, занято или небезопасный путь): " + str(source))
            continue
        if (entry["kind"] == "document" and (
                source.stat().st_size > 50 * 1024 * 1024
                or shutil.disk_usage(root).free < source.stat().st_size + 100 * 1024 * 1024)):
            errors.append("Недостаточно свободного места или слишком большой документ: " + str(source))
            continue
        record = None
        created_target = False
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            # Записываем запланированную операцию до переноса: восстановление
            # переживёт даже аварийное завершение после shutil.move().
            record = {"from": str(source.relative_to(root)),
                      "to": str(target.relative_to(root)),
                      "operation": "copy" if entry["kind"] == "document" else "move"}
            manifest["items"].append(record)
            manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            if entry["kind"] == "document":
                # Эксклюзивное создание: чужой файл никогда не перезаписываем.
                with source.open("rb") as input_file, target.open("xb") as output_file:
                    created_target = True
                    shutil.copyfileobj(input_file, output_file)
                shutil.copystat(source, target)
                record["sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()
                manifest_path.write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            else:
                shutil.move(str(source), str(target))
        except (OSError, shutil.Error) as exc:
            errors.append(str(source) + ": " + str(exc))
            if created_target and target.is_file() and not target.is_symlink():
                try:
                    target.unlink()
                except OSError:
                    pass
            if source.exists() and record in manifest["items"]:
                manifest["items"].remove(record)
                manifest_path.write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    count = sum(1 for item in manifest["items"]
                if (root / item["to"]).exists()
                and (item.get("operation") == "copy" or not (root / item["from"]).exists()))
    return count, errors


def choice_organizer_restore(root: Path) -> tuple[int, list[str]]:
    root = Path(root).resolve(strict=True)
    sessions = _choice_organizer_session_dir(root)
    if not sessions.is_dir():
        return 0, ["Сеансов сортировки пока нет."]
    for session in sorted(sessions.iterdir(), key=lambda path: path.name, reverse=True):
        manifest_path = session / "manifest.json"
        if not manifest_path.is_file() or manifest_path.is_symlink():
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("restored"):
            continue
        restored = 0
        errors = []
        for item in reversed(manifest.get("items", [])):
            source = root / item["to"]
            target = root / item["from"]
            try:
                if (not source.resolve(strict=False).is_relative_to(root)
                        or not target.resolve(strict=False).is_relative_to(root)):
                    errors.append("Небезопасный путь восстановления")
                    continue
                if item.get("operation") == "copy":
                    if not source.is_file() or source.is_symlink():
                        errors.append("Копия отсутствует или недоступна: " + str(source))
                        continue
                    digest = item.get("sha256")
                    if not digest or hashlib.sha256(source.read_bytes()).hexdigest() != digest:
                        errors.append("Копия изменена; оставлена без изменений: " + str(source))
                        continue
                    source.unlink()
                    restored += 1
                    continue
                if not source.exists() and target.exists():
                    continue
                if source.is_symlink() or target.is_symlink() or target.exists():
                    errors.append("Невозможно восстановить без замены: " + str(target))
                    continue
                if not source.exists():
                    if target.exists():
                        continue
                    errors.append("Файл перемещения отсутствует: " + str(source))
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(target))
                restored += 1
            except (OSError, ValueError, shutil.Error) as exc:
                errors.append(str(exc))
        if not errors:
            manifest["restored"] = True
            manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return restored, errors
    return 0, ["Нет сеансов для восстановления."]


class ChoiceOrganizerDialog(QDialog):
    """Предварительный просмотр и подтверждаемая сортировка Launcher."""

    def __init__(self, parent, root: Path):
        super().__init__(parent)
        self.root = Path(root)
        self.setWindowTitle("Навести порядок в Launcher")
        self.resize(820, 540)
        layout = QVBoxLayout(self)
        description = QLabel(
            "Безопасный режим: документы копируются по тематическим папкам,\n"
            "исходники остаются на месте. Только кэш инструментов в корне\n"
            "Launcher можно переместить в карантин. Вложенные кэши приложений\n"
            "и vendor никогда не предлагаются. Выбор — только вручную.")
        description.setWordWrap(True)
        layout.addWidget(description)
        self.entries = []
        self.inventory = []
        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)
        self.pages = QTabWidget(self)
        self.listing = QListWidget(self)
        self.pages.addTab(self.listing, "Безопасные действия")
        inventory_page = QWidget(self)
        inventory_layout = QVBoxLayout(inventory_page)
        inventory_top = QHBoxLayout()
        inventory_top.addWidget(QLabel("Тема:", self))
        self.topic_filter = QComboBox(self)
        self.topic_filter.addItem("Все темы")
        self.topic_filter.currentTextChanged.connect(self._render_inventory)
        inventory_top.addWidget(self.topic_filter, 1)
        inventory_layout.addLayout(inventory_top)
        self.inventory_list = QListWidget(self)
        self.inventory_list.setToolTip("Только просмотр; рабочие файлы и папки нельзя перемещать из этого списка")
        inventory_layout.addWidget(self.inventory_list, 1)
        self.pages.addTab(inventory_page, "Структура Launcher (только просмотр)")
        layout.addWidget(self.pages, 1)
        buttons = QHBoxLayout()
        refresh = QPushButton("Повторить анализ", self)
        refresh.clicked.connect(self._refresh)
        buttons.addWidget(refresh)
        move = QPushButton("Обработать выбранное безопасно", self)
        move.clicked.connect(self._apply)
        buttons.addWidget(move)
        restore = QPushButton("Восстановить последний перенос", self)
        restore.clicked.connect(self._restore)
        buttons.addWidget(restore)
        report = QPushButton("Сохранить отчёт", self)
        report.clicked.connect(self._save_inventory_report)
        buttons.addWidget(report)
        close = QPushButton("Закрыть", self)
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self._refresh()

    def _refresh(self) -> None:
        self.listing.clear()
        try:
            self.entries = choice_organizer_plan(self.root)
            self.inventory = choice_organizer_inventory(self.root)
        except OSError as exc:
            self.entries = []
            self.inventory = []
            QMessageBox.warning(self, "Проверка Launcher", str(exc))
            return
        summary = choice_organizer_inventory_summary(self.inventory, self.entries)
        self.summary_label.setText(
            "Объектов в корне: {items} · Папок: {folders} · Файлов: {files} · "
            "Рабочих/защищённых: {protected} · Доступных операций: {candidates}"
            .format(**summary))
        selected_topic = self.topic_filter.currentText()
        self.topic_filter.blockSignals(True)
        self.topic_filter.clear()
        self.topic_filter.addItem("Все темы")
        for name in sorted({item["topic"] for item in self.inventory}):
            self.topic_filter.addItem(name)
        index = self.topic_filter.findText(selected_topic)
        self.topic_filter.setCurrentIndex(index if index >= 0 else 0)
        self.topic_filter.blockSignals(False)
        self._render_inventory()
        if not self.entries:
            self.listing.addItem(
                "Безопасных кандидатов нет. Открой вкладку «Структура Launcher»: "
                "там показано, что обнаружено и почему это не перемещается.")
        for index, entry in enumerate(self.entries):
            size = (" · " + str(round(entry["size"] / 1024, 1)) + " КиБ"
                    if entry["size"] else "")
            suffix = (" → " + str(entry["target"].relative_to(self.root))
                      if entry["kind"] == "document" else " → карантин")
            item = QListWidgetItem(entry["label"] + size + suffix)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            item.setData(Qt.UserRole, index)
            self.listing.addItem(item)

    def _render_inventory(self, *_args) -> None:
        self.inventory_list.clear()
        topic = self.topic_filter.currentText()
        grouped = {}
        for entry in self.inventory:
            if topic != "Все темы" and entry["topic"] != topic:
                continue
            grouped.setdefault(entry["topic"], []).append(entry)
        for group_name in sorted(grouped):
            title = QListWidgetItem("━━ " + group_name + " (" + str(len(grouped[group_name])) + ") ━━")
            title.setFlags(Qt.NoItemFlags)
            self.inventory_list.addItem(title)
            for entry in grouped[group_name]:
                size = (" · " + str(round(entry["size"] / 1024, 1)) + " КиБ"
                        if entry["size"] is not None else "")
                icon_text = "📁" if entry["category"] in ("Папка", "Служебный кэш") else "📄"
                label = (icon_text + " " + entry["name"] + size +
                         " · " + entry["category"] + " — " + entry["reason"])
                item = QListWidgetItem(label)
                item.setToolTip(str(entry["path"]))
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                self.inventory_list.addItem(item)

    def _save_inventory_report(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Отчёт о папке Launcher",
            str(self.root / "Launcher_inventory.txt"), "Текстовый файл (*.txt)")
        if not path:
            return
        try:
            lines = ["Инвентаризация Launcher (без изменения файлов)", str(self.root), ""]
            for entry in self.inventory:
                size = str(entry["size"]) + " байт" if entry["size"] is not None else "каталог"
                lines.append(
                    entry["topic"] + " | " + entry["category"] + " | " +
                    entry["name"] + " | " + size + " | " + entry["reason"])
            Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Отчёт Launcher", str(exc))
            return
        QMessageBox.information(self, "Отчёт Launcher", "Отчёт сохранён:\n" + path)

    def _apply(self) -> None:
        selected = []
        for index in range(self.listing.count()):
            item = self.listing.item(index)
            if item.checkState() == Qt.Checked:
                entry_index = item.data(Qt.UserRole)
                if isinstance(entry_index, int):
                    selected.append(self.entries[entry_index])
        if not selected:
            QMessageBox.information(self, "Сортировка", "Сначала отметь файлы для переноса.")
            return
        if QMessageBox.question(
            self, "Подтвердить сортировку",
            "Обработать выбранные объекты (" + str(len(selected)) +
            ")?\nДокументы будут скопированы без изменения оригиналов. "
            "Только корневой служебный кэш перемещается в карантин.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        ) != QMessageBox.Yes:
            return
        count, errors = choice_organizer_apply(self.root, selected)
        self._refresh()
        message = "Обработано: " + str(count)
        if errors:
            message += "\nНе выполнено:\n" + "\n".join(errors[:8])
        QMessageBox.information(self, "Сортировка завершена", message)

    def _restore(self) -> None:
        if QMessageBox.question(
            self, "Восстановление",
            "Откатить последнюю операцию? Созданные копии удалятся, "
            "если они не изменились; служебный кэш вернётся обратно.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        ) != QMessageBox.Yes:
            return
        count, errors = choice_organizer_restore(self.root)
        self._refresh()
        message = "Восстановлено: " + str(count)
        if errors:
            message += "\n" + "\n".join(errors[:8])
        QMessageBox.information(self, "Восстановление", message)


class FriendlyLauncher(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setAcceptDrops(True)
        pending_bundle = config_file().with_name("choice_import_pending.zip")
        if pending_bundle.is_file():
            try:
                choice_import_bundle(pending_bundle)
                pending_bundle.unlink(missing_ok=True)
            except (OSError, ValueError, TypeError, zipfile.BadZipFile):
                pass
        self.settings = Settings.load(config_file())
        self.processes = {}
        self.proc_start_time = {}
        self.proc_info = {}
        self.proc_counter = 0
        self.all_scripts = []
        self._allow_quit = False
        self._planned_shutdown_active = False
        self._manually_stopped = set()
        self._pending_restarts = {}
        self._watchdog_failures = {}
        self._choice_probe_failures = {}
        self._choice_probe_restarts = {}
        self._choice_probe_last = {}
        self._psutil_procs = {}
        self._output_decoders = {}
        self._stderr_line_buffers = {}
        self._proc_resource_cache = {}
        self._last_resource_sample = 0.0
        self._home_running_signature = None
        self._hotkey_shortcuts = []
        self._global_hotkeys = {}
        self._native_hotkey_filter = None
        self._github_token = ""
        self._github_busy = False
        self._github_pending_update = None
        self._github_stop_wait_checks = 0
        self._github_signal = ChoiceGitHubSignal(self)
        self._github_signal.finished.connect(self._github_finished)
        self._github_signal.progress.connect(self._github_progress_update)
        self._self_update_signal = ChoiceGitHubSignal(self)
        self._self_update_signal.finished.connect(self._self_update_finished)
        self._self_update_signal.progress.connect(self._github_progress_update)
        self._self_update_busy = False
        self._choice_check_signal = ChoiceGitHubSignal(self)
        self._choice_check_signal.finished.connect(self._choice_update_check_finished)
        self._bulk_signal = ChoiceGitHubSignal(self)
        self._bulk_signal.finished.connect(self._bulk_update_finished)
        self._bulk_signal.progress.connect(self._github_progress_update)
        self._bulk_busy = False
        self._bulk_pending_update = None
        self._bulk_wait_checks = 0
        self._card_github_statuses = {}
        self._card_github_busy = False
        self._card_github_pending = False
        self._card_github_signal = ChoiceGitHubSignal(self)
        self._card_github_signal.finished.connect(self._card_github_check_finished)
        self._card_github_timer = QTimer(self)
        self._card_github_timer.setInterval(CHOICE_CARD_CHECK_INTERVAL_MS)
        self._card_github_timer.timeout.connect(self._check_card_github_statuses)
        self._card_github_timer.start()
        self._choice_check_busy = False
        self._choice_check_had_result = False
        self._choice_check_last_started = 0.0
        self._choice_check_timer = QTimer(self)
        self._choice_check_timer.setInterval(CHOICE_UPDATE_CHECK_INTERVAL_MS)
        self._choice_check_timer.timeout.connect(self._choice_update_check)
        self._choice_check_timer.start()

        self.setWindowTitle(APP_TITLE)
        self.setMinimumSize(QSize(1100, 700))

        # Debounce-таймеры
        self._save_debounce = QTimer(self)
        self._save_debounce.setSingleShot(True)
        self._save_debounce.timeout.connect(self._save_settings)

        self._scan_debounce = QTimer(self)
        self._scan_debounce.setSingleShot(True)
        self._scan_debounce.timeout.connect(self._refresh_script_list)

        self._env_save_debounce = QTimer(self)
        self._env_save_debounce.setSingleShot(True)
        self._env_save_debounce.timeout.connect(self._save_settings)

        # Аптайм запущенных процессов
        self._uptime_timer = QTimer(self)
        self._uptime_timer.setInterval(1000)
        self._uptime_timer.timeout.connect(self._update_running_uptimes)
        self._uptime_timer.start()

        self._choice_automations = None
        self._choice_shutdown = None
        self._create_actions()
        self._create_toolbar()
        self._create_main_ui()
        self._apply_selection_contrast()
        self.setStatusBar(QStatusBar(self))
        self._add_visible_update_button()
        self._init_tray()
        self._choice_service_timer = QTimer(self)
        self._choice_service_timer.setInterval(1800)
        self._choice_service_timer.timeout.connect(self._choice_service_tick)
        self._choice_service_timer.start()
        QTimer.singleShot(0, self._startup_deferred)
        QTimer.singleShot(1000, self._choice_update_check)
        QTimer.singleShot(1500, self._check_card_github_statuses)

    # ------------------------------------------------------------
    # Drag & drop .py
    # ------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        md = event.mimeData()
        if md and md.hasUrls():
            for url in md.urls():
                if url.toLocalFile().lower().endswith((".py", ".pyw")):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        md = event.mimeData()
        if not md or not md.hasUrls():
            return
        py_files = []
        for url in md.urls():
            path = url.toLocalFile()
            if path.lower().endswith((".py", ".pyw")) and Path(path).is_file():
                py_files.append(path)
        if not py_files:
            return
        event.acceptProposedAction()
        last = py_files[-1]
        self._set_current_script(last)
        self._highlight_script_in_list(last)
        if len(py_files) == 1:
            self.statusBar().showMessage(f"Добавлен: {Path(last).name}", 3000)
        else:
            self.statusBar().showMessage(
                f"Добавлено {len(py_files)} файлов, выбран: {Path(last).name}", 3000
            )
        for pf in py_files:
            pp = Path(pf).resolve()
            found = any(sp.resolve() == pp for sp in self.all_scripts)
            if found:
                continue
            self.all_scripts.append(pp)
        self.all_scripts.sort(key=lambda p: (str(p.parent).lower(), p.name.lower()))
        self._apply_filters()

    # ------------------------------------------------------------
    # Старт
    # ------------------------------------------------------------
    def _startup_deferred(self) -> None:
        self._seed_home_cards_if_needed()
        self._refresh_script_list(save=False)
        self._restore_previous()
        self._update_script_preview()
        self._restore_window_state()
        self._refresh_home_cards()
        self.cards_home.select_card("", notify=False)
        self._update_toolbar_selection()
        self._rebuild_hotkeys()
        for line in PORTABLE_LOG:
            self._append_output(line)
        if PORTABLE_LOG:
            self._save_settings()  # сразу записать конфиг с относительными путями

        scripts = [s for s in (self.settings.autostart_scripts or []) if (s or "").strip()]
        if scripts and os.environ.get("CHOICE_SHOW_AFTER_UPDATE") != "1":
            self._tray_hide_window()
        self._run_autostart_scripts()
        QTimer.singleShot(2000, self._choice_automation_startup)
        pending = [p for p in (self.settings.resume_after_update or [])
                   if isinstance(p, str) and p.strip() and Path(p).is_file()]
        self.settings.resume_after_update = []
        if pending:
            self._save_settings()
            for index, script in enumerate(dict.fromkeys(pending)):
                if script not in (self.settings.autostart_scripts or []):
                    QTimer.singleShot(800 + index * 400,
                        lambda name=script: self._start_script_direct(name, clear_output=False))

    # ------------------------------------------------------------
    # Горячие клавиши (внутри окна)
    # ------------------------------------------------------------
    def _unregister_global_hotkeys(self) -> None:
        if running_on_windows():
            try:
                for identifier in self._global_hotkeys:
                    ctypes.windll.user32.UnregisterHotKey(int(self.winId()), identifier)
            except (OSError, AttributeError):
                pass
        self._global_hotkeys.clear()

    def _rebuild_hotkeys(self) -> None:
        self._unregister_global_hotkeys()
        for sc in self._hotkey_shortcuts:
            try:
                sc.setEnabled(False)
                sc.deleteLater()
            except Exception:
                pass
        self._hotkey_shortcuts.clear()

        hotkeys = self.settings.per_script_hotkey or {}
        for script, key_str in hotkeys.items():
            key_str = (key_str or "").strip()
            if not key_str:
                continue
            if running_on_windows():
                combo = parse_global_hotkey(key_str)
                if combo:
                    identifier = 0xA000 + len(self._global_hotkeys)
                    try:
                        if ctypes.windll.user32.RegisterHotKey(
                                int(self.winId()), identifier, combo[0], combo[1]):
                            self._global_hotkeys[identifier] = script
                            continue
                    except (OSError, AttributeError):
                        pass
                    self._append_error("Горячая клавиша занята или недоступна: " + key_str)
            try:
                sc = QShortcut(QKeySequence(key_str), self)
                sc.activated.connect(partial(self._hotkey_run_script, script))
                self._hotkey_shortcuts.append(sc)
            except Exception:
                pass
        if self._native_hotkey_filter is None and running_on_windows():
            self._native_hotkey_filter = ChoiceHotkeyEvents(self)
            QApplication.instance().installNativeEventFilter(self._native_hotkey_filter)

    def _hotkey_run_script(self, script: str) -> None:
        script = (script or "").strip()
        if not script or not Path(script).exists():
            return
        ids = self._run_ids_for_script(script)
        if ids:
            self._stop_run_ids(ids)
            return
        self._set_current_script(script)
        self.run_script()

    def _set_hotkey_for_script(self, script: str) -> None:
        script = (script or "").strip()
        if not script:
            return
        current = ((self.settings.per_script_hotkey or {}).get(script, "") or "").strip()
        text, ok = QInputDialog.getText(
            self, "Горячая клавиша",
            "Введи комбинацию (Ctrl+Shift+1 или Ctrl+Alt+F5 — глобально).\n"
            "Повторное нажатие остановит приложение.\n\nСкрипт: "
            f"{Path(script).name}\nТекущая: "
            f"{current or '—'}",
            text=current,
        )
        if not ok:
            return
        self.settings.per_script_hotkey = self.settings.per_script_hotkey or {}
        text = (text or "").strip()
        if text:
            self.settings.per_script_hotkey[script] = text
        else:
            self.settings.per_script_hotkey.pop(script, None)
        self._save_settings()
        self._rebuild_hotkeys()
        self.statusBar().showMessage(
            f"Горячая клавиша для {Path(script).name}: {text or 'сброшена'}", 3000
        )

    # ------------------------------------------------------------
    # Аптайм / CPU / RAM в списке запущенных
    # ------------------------------------------------------------
    def _update_running_uptimes(self) -> None:
        now = time.monotonic()
        sample_resources = HAS_PSUTIL and now - self._last_resource_sample >= 3.0
        if sample_resources:
            self._last_resource_sample = now
        for i in range(self.running_list.count()):
            it = self.running_list.item(i)
            if not it:
                continue
            rid = it.data(Qt.UserRole)
            if not isinstance(rid, int):
                continue
            p = self.processes.get(rid)
            if not p or p.state() == QProcess.NotRunning:
                continue
            t0 = self.proc_start_time.get(rid)
            if t0 is None:
                continue

            elapsed = time.time() - t0
            name = Path(self.proc_info.get(rid, {}).get("script", "")).name
            dn = i + 1
            label = f"#{dn} {name}  [{fmt_duration(elapsed)}]"

            if HAS_PSUTIL:
                if sample_resources or rid not in self._proc_resource_cache:
                    try:
                        pid = int(p.processId())
                        if pid > 0:
                            if rid not in self._psutil_procs:
                                self._psutil_procs[rid] = psutil.Process(pid)
                                self._psutil_procs[rid].cpu_percent(interval=0)
                            proc = self._psutil_procs[rid]
                            mem_mb = proc.memory_info().rss / 1048576
                            cpu = proc.cpu_percent(interval=0)
                            self._proc_resource_cache[rid] = f"  CPU:{cpu:.0f}%  RAM:{mem_mb:.0f}MB"
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        self._psutil_procs.pop(rid, None)
                        self._proc_resource_cache.pop(rid, None)
                    except Exception:
                        pass
                label += self._proc_resource_cache.get(rid, "")

            if it.text() != label:
                it.setText(label)

        running_signature = frozenset(
            rid for rid, process in self.processes.items()
            if process and process.state() != QProcess.NotRunning
        )
        if running_signature != self._home_running_signature:
            self._home_running_signature = running_signature
            self._refresh_home_cards()

    # ------------------------------------------------------------
    # Теги
    # ------------------------------------------------------------
    def _all_known_tags(self) -> list[str]:
        tags = set()
        for tag_list in (self.settings.per_script_tags or {}).values():
            if not isinstance(tag_list, list):
                continue
            for t in tag_list:
                t2 = (t or "").strip()
                if not t2:
                    continue
                tags.add(t2)
        return sorted(tags)

    def _tags_for_script(self, script: str) -> list[str]:
        return list((self.settings.per_script_tags or {}).get(script, []) or [])

    def _manage_tags_for_script(self, script: str) -> None:
        script = (script or "").strip()
        if not script:
            return
        current_tags = self._tags_for_script(script)
        current_str = ", ".join(current_tags) if current_tags else ""

        all_tags = self._all_known_tags()
        hint = f"Существующие теги: {', '.join(all_tags)}" if all_tags else "Теги ещё не созданы"

        text, ok = QInputDialog.getText(
            self, "Теги / Категории",
            f"Теги для: {Path(script).name}\n(через запятую)\n\n"
            f"{hint}",
            text=current_str,
        )
        if not ok:
            return
        new_tags = [t.strip() for t in (text or "").split(",") if t.strip()]
        self.settings.per_script_tags = self.settings.per_script_tags or {}
        if new_tags:
            self.settings.per_script_tags[script] = new_tags
        else:
            self.settings.per_script_tags.pop(script, None)
        self._save_settings()
        self._rebuild_tag_filter()
        self._apply_filters()
        self.statusBar().showMessage(
            f"Теги для {Path(script).name}: {', '.join(new_tags) if new_tags else 'сброшены'}", 3000
        )

    def _rebuild_tag_filter(self) -> None:
        current = self.tag_filter_combo.currentText()
        self.tag_filter_combo.blockSignals(True)
        self.tag_filter_combo.clear()
        self.tag_filter_combo.addItem(TAG_ALL)
        self.tag_filter_combo.addItem(TAG_UNTAGGED)
        for t in self._all_known_tags():
            self.tag_filter_combo.addItem(t)
        idx = self.tag_filter_combo.findText(current)
        if idx >= 0:
            self.tag_filter_combo.setCurrentIndex(idx)
        self.tag_filter_combo.blockSignals(False)

    # ------------------------------------------------------------
    # Watchdog (авто-перезапуск при падении)
    # ------------------------------------------------------------
    def _is_watchdog_enabled(self, script: str) -> bool:
        return bool((self.settings.per_script_watchdog or {}).get(script, False))

    def _toggle_watchdog_for_script(self, script: str) -> None:
        script = (script or "").strip()
        if not script:
            return
        self.settings.per_script_watchdog = self.settings.per_script_watchdog or {}
        cur = self._is_watchdog_enabled(script)
        self.settings.per_script_watchdog[script] = not cur
        self._save_settings()
        state = "включён" if not cur else "выключен"
        self.statusBar().showMessage(f"Watchdog {state} для {Path(script).name}", 3000)
        self._apply_filters()

    # ------------------------------------------------------------
    # Трей
    # ------------------------------------------------------------
    def _sync_tray_menu(self) -> None:
        visible = self._is_window_effectively_visible()
        self.a_tray_show.setVisible(not visible)
        self.a_tray_hide.setVisible(visible)

    def _init_tray(self) -> None:
        ico = choice_app_icon()

        self.tray = QSystemTrayIcon(self)
        self.tray.setIcon(ico)
        self.tray.setToolTip(APP_TITLE)

        self.tray_menu = QMenu()
        self.a_tray_show = self.tray_menu.addAction("Открыть Choice")
        self.a_tray_hide = self.tray_menu.addAction("Свернуть в трей")
        self.tray_menu.addSeparator()
        self.a_tray_quit = self.tray_menu.addAction("Полностью закрыть")

        self.a_tray_show.triggered.connect(self._tray_show_window)
        self.a_tray_hide.triggered.connect(self._tray_hide_window)
        self.a_tray_quit.triggered.connect(self._tray_quit)
        self.tray_menu.aboutToShow.connect(self._sync_tray_menu)

        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._tray_toggle_window()

    def _tray_toggle_window(self) -> None:
        if self.isVisible() and not self.isMinimized():
            self._tray_hide_window()
        else:
            self._tray_show_window()

    def _tray_show_window(self) -> None:
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(0, self._choice_update_check_if_stale)

    def event(self, event) -> bool:
        if event.type() == QEvent.WindowActivate and hasattr(self, "choice_update_indicator"):
            QTimer.singleShot(0, self._choice_update_check_if_stale)
        return super().event(event)

    def _tray_hide_window(self) -> None:
        if self._planned_shutdown_active:
            self.statusBar().showMessage("Choice завершает работу; сворачивание временно недоступно.", 5000)
            return
        self.hide()

    def _tray_quit(self, *, editor_confirmed: bool = False) -> None:
        shutdown_manager = getattr(self, "_choice_shutdown", None)
        if shutdown_manager is not None and shutdown_manager.active:
            if shutdown_manager.phase != "waiting":
                QMessageBox.information(
                    self, "Плановое завершение",
                    "Подготовка к выключению уже началась. Используй окно планового завершения, "
                    "чтобы отменить операцию.")
                return
            answer = QMessageBox.question(
                self, "Плановое завершение",
                "Если полностью закрыть Choice сейчас, запланированное выключение будет отменено. Продолжить?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
            shutdown_manager.cancel(silent=True)
        if not editor_confirmed and not self._editor_confirm_discard():
            return
        self._unregister_global_hotkeys()
        self._allow_quit = True
        try:
            if hasattr(self, "tray") and self.tray:
                self.tray.hide()
        except Exception:
            pass
        try:
            self.close()
        finally:
            app = QApplication.instance()
            if app is not None:
                app.quit()

    def _is_window_effectively_visible(self) -> bool:
        return self.isVisible() and not self.isMinimized()

    def _tray_notify(self, title: str, message: str, icon=QSystemTrayIcon.Information,
                     duration_ms: int = 4000) -> None:
        try:
            if hasattr(self, "tray") and self.tray and self.tray.isVisible():
                self.tray.showMessage(title, message, icon, duration_ms)
        except Exception:
            return

    def closeEvent(self, event) -> None:
        if self._planned_shutdown_active and not self._allow_quit:
            self.show()
            self.raise_()
            self.activateWindow()
            event.ignore()
            return
        if not self._allow_quit:
            # Крестик — сворачиваем в трей, процессы продолжают работать
            try:
                self._save_settings()
            except Exception:
                pass
            self.hide()
            event.ignore()
            return

        try:
            self.settings.window_geometry_b64 = (
                bytes(self.saveGeometry().toBase64()).decode("ascii", errors="ignore")
            )
        except Exception:
            pass
        try:
            if hasattr(self, "splitter"):
                self.settings.splitter_state_b64 = (
                    bytes(self.splitter.saveState().toBase64()).decode("ascii", errors="ignore")
                )
        except Exception:
            pass
        try:
            self._shutdown_processes()
        except Exception:
            pass
        try:
            self._save_settings()
        except Exception:
            pass
        try:
            if hasattr(self, "tray") and self.tray:
                self.tray.hide()
        except Exception:
            pass
        event.accept()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _restore_window_state(self) -> None:
        try:
            g = (self.settings.window_geometry_b64 or "").strip()
            if g:
                ba = QByteArray.fromBase64(g.encode("ascii", errors="ignore"))
                if not ba.isEmpty():
                    self.restoreGeometry(ba)
        except Exception:
            pass
        try:
            s = (self.settings.splitter_state_b64 or "").strip()
            if s and hasattr(self, "splitter"):
                ba = QByteArray.fromBase64(s.encode("ascii", errors="ignore"))
                if not ba.isEmpty():
                    self.splitter.restoreState(ba)
        except Exception:
            return

    # ------------------------------------------------------------
    # Запущенные процессы
    # ------------------------------------------------------------
    def _has_running(self) -> bool:
        return any(p.state() != QProcess.NotRunning for p in self.processes.values())

    def _is_same_script_running(self, script: str) -> bool:
        for rid, info in self.proc_info.items():
            if (info.get("script") or "") == script:
                p = self.processes.get(rid)
                if p and p.state() != QProcess.NotRunning:
                    return True
        return False

    def _update_run_item_title(self, rid: int, pid: int) -> None:
        for i in range(self.running_list.count()):
            it = self.running_list.item(i)
            if it and it.data(Qt.UserRole) == rid:
                name = Path(self.proc_info.get(rid, {}).get("script", "")).name
                it.setText(f"#{i + 1} {name}")
                return

    def _remove_run_item(self, rid: int) -> None:
        self.processes.pop(rid, None)
        self.proc_start_time.pop(rid, None)
        self.proc_info.pop(rid, None)
        self._psutil_procs.pop(rid, None)
        self._proc_resource_cache.pop(rid, None)
        removed = False
        for i in range(self.running_list.count()):
            it = self.running_list.item(i)
            if it and it.data(Qt.UserRole) == rid:
                self.running_list.takeItem(i)
                removed = True
                break
        if removed:
            self._renumber_running_items()

    def _renumber_running_items(self) -> None:
        for i in range(self.running_list.count()):
            it = self.running_list.item(i)
            if not it:
                continue
            rid = it.data(Qt.UserRole)
            if not isinstance(rid, int):
                continue
            name = Path(self.proc_info.get(rid, {}).get("script", "")).name
            it.setText(f"#{i + 1} {name}")

    def _display_no_for_rid(self, rid: int) -> int:
        for i in range(self.running_list.count()):
            it = self.running_list.item(i)
            if it and it.data(Qt.UserRole) == rid:
                return i + 1
        return rid

    def _proc_prefix(self, rid: int) -> str:
        dn = self._display_no_for_rid(rid)
        script = (self.proc_info.get(rid, {}).get("script") or "").strip()
        name = Path(script).name if script else "process"
        return f"[#{dn} {name}]"

    def _run_ids_for_script(self, script: str) -> list[int]:
        if not script:
            return []
        target = str(Path(script).resolve(strict=False)).casefold()
        return [
            rid for rid, info in self.proc_info.items()
            if info.get("script")
            and str(Path(info["script"]).resolve(strict=False)).casefold() == target
            and rid in self.processes
            and self.processes[rid].state() != QProcess.NotRunning
        ]

    def _selected_run_ids(self) -> list[int]:
        if hasattr(self, "main_pages") and self.main_pages.currentWidget() is self.cards_home:
            return self._run_ids_for_script(self.cards_home.selected_path)
        ids = []
        for it in self.running_list.selectedItems():
            rid = it.data(Qt.UserRole)
            if isinstance(rid, int):
                ids.append(rid)
        return ids

    def _update_stop_enabled(self) -> None:
        has_selected = bool(self._selected_run_ids()) and not self._planned_shutdown_active
        self.stop_button.setEnabled(has_selected)
        self.action_stop.setEnabled(has_selected)

    def _send_stdin_to_selected(self) -> None:
        text = (self.stdin_field.text() or "").strip()
        if not text:
            return
        ids = self._selected_run_ids()
        if not ids:
            QMessageBox.information(self, "Ввод", "Выбери запущенный процесс в списке 'Запущенные процессы'.")
            return
        if len(ids) > 1:
            QMessageBox.information(self, "Ввод", "Выбери один процесс (сейчас выбрано несколько).")
            return
        rid = ids[0]
        p = self.processes.get(rid)
        if not p or p.state() == QProcess.NotRunning:
            QMessageBox.information(self, "Ввод", "Процесс не запущен.")
            return
        try:
            payload = (text + "\n").encode("utf-8", errors="replace")
            p.write(payload)
            p.waitForBytesWritten(500)
        except Exception as e:
            QMessageBox.warning(self, "Ввод", f"Не удалось отправить ввод в процесс: {e}")
            return
        self._append_output(f"[#{self._display_no_for_rid(rid)}] > {text}")
        self.stdin_field.clear()
        self.stdin_field.setFocus()

    def _run_item_activated(self, item: QListWidgetItem) -> None:
        if not item:
            return
        path = (item.data(Qt.UserRole) or "").strip()
        if path:
            self._set_current_script(path)
            self.run_script()

    # ------------------------------------------------------------
    # Служебное
    # ------------------------------------------------------------
    def _stdlib_names(self) -> set[str]:
        try:
            names = set(getattr(sys, "stdlib_module_names", set()) or set())
            if names:
                return names
        except Exception:
            pass
        return {
            "os", "sys", "re", "json", "time", "datetime", "pathlib", "subprocess",
            "shutil", "shlex", "typing", "dataclasses", "functools", "itertools",
            "collections", "math", "statistics", "logging", "threading", "asyncio",
            "socket", "http", "urllib", "email", "html", "xml", "csv", "sqlite3",
            "unittest", "traceback", "tkinter",
        }

    # ------------------------------------------------------------
    # UI
    # ------------------------------------------------------------
    def _choice_get_automations(self):
        if self._choice_automations is None:
            from choice_automations import ChoiceAutomationManager
            self._choice_automations = ChoiceAutomationManager(self)
        return self._choice_automations

    def _choice_get_shutdown(self):
        if self._choice_shutdown is None:
            from choice_shutdown import ChoiceShutdownManager
            self._choice_shutdown = ChoiceShutdownManager(self)
        return self._choice_shutdown

    def _choice_open_shutdown(self):
        try:
            self._choice_get_shutdown().open()
        except Exception as exc:
            QMessageBox.warning(self, "Плановое завершение",
                "Не удалось открыть планировщик. Работа Choice не затронута.\n"
                + str(exc)[:300])
            self._append_error("Плановое завершение: " + str(exc)[:200])

    def _choice_automation_startup(self):
        try:
            self._choice_get_automations().startup()
        except Exception as exc:
            self._append_error("Автоматизации: не удалось запустить сценарии: " + str(exc)[:200])

    def _choice_open_automations(self):
        if self._planned_shutdown_active:
            QMessageBox.information(self, "Автоматизации", "Choice уже завершает работу.")
            return
        try:
            self._choice_get_automations().open()
        except Exception as exc:
            QMessageBox.warning(self, "Автоматизации",
                "Не удалось открыть конструктор. Работа Choice не затронута.\\n"
                + str(exc)[:300])
            self._append_error("Автоматизации: " + str(exc)[:200])

    def _choice_open_cleanup(self):
        if self._planned_shutdown_active:
            QMessageBox.information(self, "Безопасная очистка", "Choice уже завершает работу.")
            return
        try:
            from choice_maintenance import open_cleanup
            open_cleanup(self)
        except Exception as exc:
            QMessageBox.warning(self, "Безопасная очистка",
                "Не удалось открыть инструмент. Файлы не удалялись автоматически.\\n"
                + str(exc)[:300])
            self._append_error("Безопасная очистка: " + str(exc)[:200])

    def _create_actions(self) -> None:
        self.action_run = QAction("Запустить", self)
        self.action_run.setShortcut(QKeySequence("Ctrl+R"))
        self.action_run.triggered.connect(self.run_script)

        self.action_stop = QAction("Остановить", self)
        self.action_stop.setShortcut(QKeySequence("Ctrl+E"))
        self.action_stop.triggered.connect(self.stop_script)
        self.action_stop.setEnabled(False)

        self.action_restart = QAction("Перезапустить", self)
        self.action_restart.setShortcut(QKeySequence("Ctrl+Shift+R"))
        self.action_restart.triggered.connect(self._restart_selected)

        self.action_rescan = QAction("Пересканировать", self)
        self.action_rescan.setShortcut(QKeySequence.Refresh)
        self.action_rescan.triggered.connect(self._refresh_script_list)

        self.action_open_folder = QAction("Открыть папку скриптов", self)
        self.action_open_folder.triggered.connect(self._open_scripts_folder)

        self.action_open_config = QAction("Открыть файл настроек", self)
        self.action_open_config.triggered.connect(self._open_config_file)

        self.action_save_log = QAction("Сохранить лог", self)
        self.action_save_log.triggered.connect(self._save_log)

        self.action_clear_output = QAction("Очистить вывод", self)
        self.action_clear_output.setShortcut(QKeySequence("Ctrl+L"))
        self.action_clear_output.triggered.connect(self._clear_output_clicked)

        self.action_check_env = QAction("Проверить окружение", self)
        self.action_check_env.setShortcut(QKeySequence("Ctrl+D"))
        self.action_check_env.triggered.connect(self._run_system_checks)
        self.action_health_report = QAction("Проверить фактическую работоспособность", self)
        self.action_health_report.triggered.connect(self._choice_health_report)
        self.action_portable_export = QAction("Экспортировать настройки Choice…", self)
        self.action_portable_export.triggered.connect(self._choice_export)
        self.action_portable_import = QAction("Импортировать настройки Choice…", self)
        self.action_portable_import.triggered.connect(self._choice_import)
        self.action_organize_launcher = QAction("Навести порядок в Launcher…", self)
        self.action_organize_launcher.triggered.connect(self._choice_organize_launcher)
        self.action_choice_automations = QAction("Автоматизации…", self)
        self.action_choice_automations.triggered.connect(self._choice_open_automations)
        self.action_choice_shutdown = QAction("Плановое завершение Windows…", self)
        self.action_choice_shutdown.triggered.connect(self._choice_open_shutdown)
        self.action_choice_cleanup = QAction("Безопасная очистка…", self)
        self.action_choice_cleanup.triggered.connect(self._choice_open_cleanup)


        self.action_open_in_editor = QAction("Открыть в редакторе", self)
        self.action_open_in_editor.setShortcut(QKeySequence("Ctrl+Shift+O"))
        self.action_open_in_editor.triggered.connect(self._open_current_script_in_editor)

        self.action_configure_editor = QAction("Настроить редактор", self)
        self.action_configure_editor.triggered.connect(self._configure_editor)

        self.action_check_requirements = QAction("Проверить требования (импорты)", self)
        self.action_check_requirements.setShortcut(QKeySequence("Ctrl+T"))
        self.action_check_requirements.triggered.connect(self._check_requirements_for_current_script)

        self.action_github_pull = QAction("↓ Загрузить скрипт с GitHub", self)
        self.action_github_pull.triggered.connect(lambda: self._github_start("pull"))
        self.action_github_push = QAction("↑ Отправить скрипт на GitHub", self)
        self.action_github_push.triggered.connect(lambda: self._github_start("push"))
        self.action_github_settings = QAction("Настроить GitHub для скрипта", self)
        self.action_github_settings.triggered.connect(self._github_configure_current)

        self.action_choice_update = QAction("Обновить Choice с GitHub", self)
        self.action_choice_update.triggered.connect(self._self_update_start)

    def _create_toolbar(self) -> None:
        tb = QToolBar("Главное", self)
        tb.setMovable(False)
        self.addToolBar(tb)
        self.toolbar_choice = tb
        for action in (self.action_run, self.action_stop, self.action_restart,
                       self.action_rescan, self.action_check_env,
                       self.action_open_in_editor, self.action_check_requirements):
            tb.addAction(action)
        tb.addSeparator()
        self.selected_script_indicator = QLabel("Скрипт не выбран", self)
        self.selected_script_indicator.setStyleSheet(
            f"color: {NP['text']}; font-weight: 600; padding: 0 8px;"
        )
        tb.addWidget(self.selected_script_indicator)

        self.addToolBarBreak()
        github_bar = QToolBar("GitHub и инструменты", self)
        github_bar.setMovable(False)
        self.addToolBar(github_bar)
        tools_button = QToolButton(self)
        tools_button.setText("Инструменты")
        tools_button.setPopupMode(QToolButton.InstantPopup)
        tools_menu = QMenu(tools_button)
        tools_menu.addAction(self.action_choice_automations)
        tools_menu.addAction(self.action_choice_shutdown)
        tools_menu.addAction(self.action_choice_cleanup)
        tools_button.setMenu(tools_menu)
        github_bar.addWidget(tools_button)
        github_bar.addSeparator()
        github_bar.addAction(self.action_github_pull)
        github_bar.addAction(self.action_github_push)
        self.action_github_all = QAction("↓ Обновить все скрипты с GitHub", self)
        self.action_github_all.setObjectName("ChoiceGitHubUpdateAll")
        self.action_github_all.setToolTip(
            "Сравнить файлы по SHA, загрузить только отличающиеся версии и предложить установку")
        self.action_github_all.triggered.connect(self._bulk_update_start)
        github_bar.addAction(self.action_github_all)
        github_bar.addSeparator()
        github_bar.addAction(self.action_open_folder)
        github_bar.addAction(self.action_open_config)
        github_bar.addAction(self.action_health_report)
        github_bar.addAction(self.action_portable_export)
        github_bar.addAction(self.action_portable_import)
        github_bar.addAction(self.action_organize_launcher)
        github_bar.addAction(self.action_configure_editor)
        github_bar.addAction(self.action_clear_output)
        github_bar.addAction(self.action_save_log)
        github_bar.addSeparator()
        profile_btn = QToolButton(self)
        profile_btn.setText("Профили")
        profile_btn.setPopupMode(QToolButton.InstantPopup)
        profile_btn.setToolTip("Сохранить, запустить или удалить профиль приложений")
        profile_menu = QMenu(profile_btn)
        profile_menu.aboutToShow.connect(self._populate_profiles_menu)
        profile_btn.setMenu(profile_menu)
        self.profiles_menu = profile_menu
        github_bar.addWidget(profile_btn)
        diag_btn = QToolButton(self)
        diag_btn.setText("Диагностика")
        diag_btn.setToolTip("Состояние выбранного приложения и история сбоев")
        diag_btn.clicked.connect(self._show_script_diagnostics)
        github_bar.addWidget(diag_btn)


    def _populate_profiles_menu(self) -> None:
        self.profiles_menu.clear()
        self.profiles_menu.addAction("Сохранить работающие приложения как профиль…",
                                     self._save_running_profile)
        self.profiles_menu.addSeparator()
        profiles = self.settings.launch_profiles or {}
        if not profiles:
            empty = self.profiles_menu.addAction("Профилей пока нет")
            empty.setEnabled(False)
            return
        for name in sorted(profiles):
            menu = self.profiles_menu.addMenu(name)
            menu.addAction("Запустить профиль", lambda n=name: self._activate_profile(n))
            menu.addAction("Переключиться на профиль…",
                           lambda n=name: self._activate_profile(n, replace=True))
            menu.addAction("Удалить профиль", lambda n=name: self._remove_profile(n))

    def _save_running_profile(self) -> None:
        paths = [
            info.get("script") for rid, info in self.proc_info.items()
            if rid in self.processes and self.processes[rid].state() != QProcess.NotRunning
            and isinstance(info.get("script"), str)
        ]
        paths = list(dict.fromkeys(paths))
        if not paths:
            QMessageBox.information(self, "Профили", "Нет запущенных приложений для сохранения.")
            return
        name, ok = QInputDialog.getText(self, "Новый профиль", "Название профиля:")
        name = (name or "").strip()[:60]
        if not ok or not name:
            return
        profiles = self.settings.launch_profiles or {}
        if name in profiles and QMessageBox.question(
                self, "Профили", "Заменить существующий профиль?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        profiles[name] = paths
        self.settings.launch_profiles = profiles
        self._save_settings()
        self.statusBar().showMessage(f"Профиль «{name}» сохранён: {len(paths)} приложений", 5000)

    def _remove_profile(self, name: str) -> None:
        if QMessageBox.question(self, "Профили", f"Удалить профиль «{name}»?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        (self.settings.launch_profiles or {}).pop(name, None)
        self._save_settings()

    def _activate_profile(self, name: str, *, replace: bool = False) -> None:
        scripts = (self.settings.launch_profiles or {}).get(name, [])
        if not isinstance(scripts, list):
            return
        missing = [p for p in scripts if not isinstance(p, str) or not Path(p).is_file()]
        if missing:
            QMessageBox.warning(self, "Профили",
                "Некоторые файлы профиля не найдены:\n" + "\n".join(map(str, missing[:8])))
            return
        selected = list(dict.fromkeys(scripts))
        delay = 0
        if replace:
            extras = [
                rid for rid, info in self.proc_info.items()
                if info.get("script") not in selected and rid in self.processes
                and self.processes[rid].state() != QProcess.NotRunning]
            if extras:
                message = ("Остановить " + str(len(extras)) +
                           " приложений вне профиля «" + name + "»?\n"
                           "Несохранённые данные в них могут быть потеряны.")
                if QMessageBox.question(self, "Переключение профиля", message,
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    return
                self._stop_run_ids(extras)
                delay = 3100
        for index, script in enumerate(selected):
            if not self._is_same_script_running(script):
                QTimer.singleShot(delay + index * 350,
                    lambda path=script: self._start_script_direct(path, clear_output=False))
        self.statusBar().showMessage("Запуск профиля: " + name, 5000)

    def _choice_entries(self) -> list[dict]:
        known = {}
        for path in [*(self.settings.home_cards or []),
                     *(self.settings.autostart_scripts or []),
                     *(self.settings.favorites or [])]:
            if isinstance(path, str) and path:
                known.setdefault(path, Path(path).stem)
        for path in self.all_scripts:
            known.setdefault(str(path), path.stem)
        result = []
        for script, name in known.items():
            active = self._run_ids_for_script(script)
            state, detail = "остановлен", "Не запущен через Choice"
            if active:
                state, detail = "запущен", "Работа функций не подтверждена"
                if supported_probe(script):
                    rid = active[-1]
                    key = str(self.proc_info.get(rid, {}).get("health_key") or "")
                    if key:
                        state, detail = health_status(
                            heartbeat_file(app_folder(), script), key=key,
                            started=self.proc_start_time.get(rid, time.time()))
            result.append({"path": script, "name": name, "running": bool(active),
                           "state": state, "detail": detail})
        return result

    def _choice_local_command(self, action: str, target: str) -> dict:
        entries = self._choice_entries()
        if action == "status" and not target.strip():
            active = [f"{x['name']}: {x['state']}" for x in entries if x["running"]]
            errors = [f"{x['name']}: {x['detail']}" for x in entries if x["state"] == "ошибка"]
            message = "Запущены: " + (", ".join(active[:12]) or "нет")
            if errors:
                message += "; проблемы: " + "; ".join(errors[:6])
            return {"ok": True, "message": message}
        script, error = resolve_script(target, entries)
        if not script:
            return {"ok": False, "message": error}
        entry = next(x for x in entries if x["path"] == script)
        if action == "status":
            return {"ok": True, "message": f"{entry['name']}: {entry['state']}. {entry['detail']}"}
        if not Path(script).is_file():
            return {"ok": False, "message": "Файл не найден"}
        ids = self._run_ids_for_script(script)
        if action == "start":
            if not ids:
                self._start_script_direct(script, clear_output=False)
            return {"ok": True, "message": f"{entry['name']}: запуск запрошен" if not ids else "Уже работает"}
        if action == "stop":
            if ids:
                self._stop_run_ids(ids)
            return {"ok": True, "message": f"{entry['name']}: остановка запрошена" if ids else "Уже остановлен"}
        if action == "restart":
            if ids:
                self._pending_restarts[ids[-1]] = script
                self._stop_run_ids(ids)
            else:
                self._start_script_direct(script, clear_output=False)
            return {"ok": True, "message": f"{entry['name']}: перезапуск запрошен"}
        return {"ok": False, "message": "Неизвестная команда"}

    def _choice_service_tick(self) -> None:
        try:
            entries = self._choice_entries()
            for entry in entries:
                script = entry["path"]
                if not entry["running"] or not supported_probe(script):
                    self._choice_probe_failures.pop(script, None)
                    continue
                state = entry["state"]
                if state == "ошибка" and self._choice_probe_last.get(script) != "ошибка":
                    self._append_error(f"Контроль {entry['name']}: {entry['detail']}")
                self._choice_probe_last[script] = state
                if state != "ошибка":
                    self._choice_probe_failures[script] = 0
                    continue
                bad = self._choice_probe_failures.get(script, 0) + 1
                self._choice_probe_failures[script] = bad
                history = [t for t in self._choice_probe_restarts.get(script, [])
                           if time.monotonic() - t < 600]
                self._choice_probe_restarts[script] = history
                if bad >= 3 and len(history) < 2 and self._is_watchdog_enabled(script):
                    self._choice_probe_restarts[script].append(time.monotonic())
                    self._choice_probe_failures[script] = 0
                    self._append_error(f"Контроль {entry['name']}: безопасный перезапуск Watchdog")
                    ids = self._run_ids_for_script(script)
                    if ids:
                        self._pending_restarts[ids[-1]] = script
                        self._stop_run_ids(ids)
            atomic_json(control_dir(app_folder()) / "status.json", {
                "ts": time.time(), "choice_pid": os.getpid(), "apps": entries})
            receive_requests(app_folder(), self._choice_local_command)
        except Exception as exc:
            self._append_error("Choice Control: " + str(exc)[:160])

    def _choice_health_report(self) -> None:
        entries = self._choice_entries()
        active = [f"{x['name']}: {x['state']} — {x['detail']}" for x in entries if x["running"]]
        if not active:
            active = ["Нет запущенных приложений"]
        QMessageBox.information(self, "Работоспособность Choice", "\n".join(active))

    def _choice_organize_launcher(self) -> None:
        ChoiceOrganizerDialog(self, app_folder()).exec()

    def _choice_export(self) -> None:
        self._save_settings()
        target, _ = QFileDialog.getSaveFileName(
            self, "Экспорт Choice", str(app_folder() / "Choice_backup.zip"), "ZIP (*.zip)")
        if not target:
            return
        try:
            count = choice_export_bundle(Path(target))
            QMessageBox.information(self, "Экспорт Choice",
                                    f"Настройки сохранены. Иконок: {count}.\n{target}")
        except (OSError, ValueError, TypeError, zipfile.BadZipFile) as exc:
            QMessageBox.warning(self, "Ошибка экспорта", str(exc))

    def _choice_import(self) -> None:
        source, _ = QFileDialog.getOpenFileName(
            self, "Импорт Choice", str(app_folder()), "ZIP (*.zip)")
        if not source:
            return
        if QMessageBox.question(
                self, "Импорт Choice", "Настройки будут восстановлены при следующем запуске Choice. Продолжить?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            stage = config_file().with_name("choice_import_pending.zip")
            shutil.copy2(source, stage)
            with zipfile.ZipFile(stage) as archive:
                if "launcher_config.json" not in archive.namelist():
                    raise ValueError("В архиве нет настроек Choice")
            QMessageBox.information(self, "Импорт подготовлен",
                                    "Импорт выполнится при следующем запуске Choice.\n"
                                    "Текущие приложения и процессы не будут прерваны.")
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            QMessageBox.warning(self, "Ошибка импорта", str(exc))

    def _show_script_diagnostics(self) -> None:
        script = self._current_script_path()
        if not script:
            QMessageBox.information(self, "Диагностика", "Сначала выбери приложение.")
            return
        health = (self.settings.process_health or {}).get(script, {})
        running = self._run_ids_for_script(script)
        lines = [
            "Файл: " + script,
            "Состояние: " + ("работает" if running else "остановлено"),
            "Запусков: " + str(health.get("starts", 0)),
            "Сбоев: " + str(health.get("crashes", 0)),
            "Последний выход: " + str(health.get("last_exit", "неизвестен")),
            "Последний код: " + str(health.get("last_code", "—")),
            "Watchdog: " + ("включён" if self._is_watchdog_enabled(script) else "выключен"),
        ]
        if running:
            for rid in running:
                process = self.processes.get(rid)
                lines.append("PID: " + str(int(process.processId()) if process else 0))
        QMessageBox.information(self, "Диагностика приложения", "\n".join(lines))

    def _add_visible_update_button(self) -> None:
        self.choice_update_indicator = QLabel(self)
        self.choice_update_indicator.setMinimumWidth(172)
        self.choice_update_indicator.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._set_choice_update_indicator("checking")
        self.statusBar().addPermanentWidget(self.choice_update_indicator)

        button = QPushButton("↓ Обновить Choice с GitHub")
        button.setFixedSize(230, 38)
        button.setToolTip("Проверить обновление самого лаунчера Choice")
        button.setStyleSheet(f"""
            QPushButton {{
                color: #FFFFFF;
                background-color: {NP["accent_lo"]};
                border: 1px solid {NP["neon"]};
                border-radius: 6px;
                font-weight: 600;
                padding: 5px 12px;
            }}
            QPushButton:hover {{ background-color: #55307d; }}
            QPushButton:pressed {{ background-color: #2a1840; }}
            QPushButton:disabled {{ color: {NP["faint"]}; background-color: {NP["base"]}; border-color: {NP["border"]}; }}
        """)
        button.clicked.connect(self._self_update_start)
        self.choice_update_button = button
        self.statusBar().addPermanentWidget(button)

        self.github_progress_label = QLabel(self)
        self.github_progress_label.setStyleSheet(f"color: {NP['text']}; font-size: 11px;")
        self.github_progress_label.setMinimumWidth(175)
        self.github_progress_label.setMaximumWidth(330)
        self.github_progress_bar = QProgressBar(self)
        self.github_progress_bar.setObjectName("ChoiceGitHubProgress")
        self.github_progress_bar.setTextVisible(True)
        self.github_progress_bar.setFixedWidth(145)
        self.github_progress_bar.setMaximumHeight(18)
        self.github_progress_bar.setStyleSheet(
            f"QProgressBar {{ border: 1px solid {NP['border']}; border-radius: 5px;"
            f" color: {NP['text']}; background: {NP['base']}; text-align: center; }}"
            f"QProgressBar::chunk {{ background-color: {NP['accent']}; border-radius: 4px; }}"
        )
        self.statusBar().addPermanentWidget(self.github_progress_label)
        self.statusBar().addPermanentWidget(self.github_progress_bar)
        self._github_progress_end()

    def _github_show_result(self, message: str, kind: str = "success") -> None:
        colors = {"success": NP["green"], "error": NP["red"],
                  "info": NP["accent_hi"]}
        color = colors.get(kind, NP["text"])
        label = self.cards_home.github_result_label
        label.setText("GitHub · " + time.strftime("%H:%M:%S") + " · " + message)
        label.setToolTip(message)
        label.setStyleSheet(
            f"QLabel#ChoiceNotesGitHubResult {{ color: {color};"
            f" background: {NP['surface']}; border: 1px solid {NP['border']};"
            " border-radius: 6px; padding: 8px 12px; font-size: 12px; }}"
        )
        label.show()

    def _github_progress_begin(self, message: str) -> None:
        self.github_progress_label.setText(message)
        self.github_progress_label.setToolTip(message)
        self.github_progress_bar.setRange(0, 0)
        self.github_progress_label.show()
        self.github_progress_bar.show()
        self.statusBar().showMessage("GitHub: " + message)

    def _github_progress_update(self, completed: int, total: int, message: str) -> None:
        if total > 0:
            self.github_progress_bar.setRange(0, total)
            self.github_progress_bar.setValue(min(max(0, completed), total))
            label = f"Файлов: {completed}/{total} · {message}"
        else:
            self.github_progress_bar.setRange(0, 0)
            label = message
        self.github_progress_label.setText(label)
        self.github_progress_label.setToolTip(label)
        self.statusBar().showMessage("GitHub: " + label)

    def _github_progress_end(self) -> None:
        self.github_progress_bar.hide()
        self.github_progress_label.hide()

    def _set_choice_update_indicator(self, state: str, detail: str = "") -> None:
        statuses = {
            "checking": ("● Проверка…", NP["muted"]),
            "current": ("● Актуальная версия", NP["green"]),
            "available": ("● Есть обновление", NP["amber"]),
            "error": ("● Не удалось проверить", NP["red"]),
            "updating": ("● Проверка обновления…", NP["accent_hi"]),
        }
        message, color = statuses.get(state, statuses["error"])
        self.choice_update_indicator.setText(message)
        self.choice_update_indicator.setStyleSheet(
            f"color: {color}; font-size: 12px; font-weight: 600; padding-right: 8px;"
        )
        self.choice_update_indicator.setToolTip(
            detail or (
                "Проверка GitHub при запуске, каждые 2 минуты и при возвращении в Choice. "
                "Обновление устанавливается только по нажатию кнопки «Обновить Choice с GitHub»."
            )
        )

    def _choice_update_check_if_stale(self) -> None:
        if time.monotonic() - self._choice_check_last_started >= CHOICE_UPDATE_FOCUS_MIN_SECONDS:
            self._choice_update_check()

    def _choice_update_check(self) -> None:
        if self._choice_check_busy or self._self_update_busy:
            return
        self._choice_check_busy = True
        self._choice_check_last_started = time.monotonic()
        if not self._choice_check_had_result:
            self._set_choice_update_indicator("checking")
        threading.Thread(target=self._choice_update_check_worker, daemon=True).start()

    def _choice_update_check_worker(self) -> None:
        try:
            target = app_folder() / "Choice.pyw"
            if not target.is_file():
                raise FileNotFoundError("Локальный файл Choice.pyw не найден")
            token = choice_token_read()
            remote = github_api_script(CHOICE_UPDATE_SOURCE, token, fresh=True)
            local_hash = hashlib.sha256(target.read_bytes()).hexdigest()
            remote_hash = hashlib.sha256(remote["content"]).hexdigest()
            changed_modules = choice_module_differences(
                target.parent, choice_fetch_required_modules(CHOICE_UPDATE_SOURCE, token))
            available = local_hash != remote_hash or bool(changed_modules)
            self._choice_check_signal.finished.emit({
                "available": available, "local_sha256": local_hash,
                "remote_sha256": remote_hash, "remote_blob_sha": remote["sha"],
                "changed_modules": changed_modules}, None)
        except Exception as exc:
            self._choice_check_signal.finished.emit(None, str(exc))

    def _choice_update_check_finished(self, result, problem) -> None:
        self._choice_check_busy = False
        if self._self_update_busy:
            return
        self._choice_check_had_result = True
        if problem:
            self._set_choice_update_indicator("error", str(problem))
            return
        modules = result.get("changed_modules", ())
        modules_detail = ("Отсутствуют или устарели: " + ", ".join(modules)
                          if modules else "Обязательные модули: актуальны")
        self._set_choice_update_indicator(
            "available" if result["available"] else "current",
            "Локальный SHA-256: " + result["local_sha256"] + "\n"
            "GitHub SHA-256: " + result["remote_sha256"] + "\n"
            "GitHub blob: " + result["remote_blob_sha"] + "\n"
            + modules_detail
        )
        self._append_output(
            "> Choice GitHub: local=" + result["local_sha256"][:16]
            + " remote=" + result["remote_sha256"][:16]
            + (" (отличаются)" if result["available"] else " (совпадают)")
            + ("; " + modules_detail if modules else ""))

    def _apply_selection_contrast(self) -> None:
        selection_background = QColor(NP["select"])
        selection_foreground = QColor("#FFFFFF")
        for widget in self.findChildren(QWidget):
            if isinstance(widget, (QListWidget, QComboBox, QLineEdit, QPlainTextEdit)):
                palette = widget.palette()
                for group in (QPalette.Active, QPalette.Inactive):
                    palette.setColor(group, QPalette.Highlight, selection_background)
                    palette.setColor(group, QPalette.HighlightedText, selection_foreground)
                widget.setPalette(palette)

    def _create_main_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(5, 5, 5, 5)
        self.main_pages = QTabWidget(central)
        main_layout.addWidget(self.main_pages, 1)

        self.cards_home = ManualCardsHome(self.main_pages)
        self.cards_home.addRequested.connect(self._choose_home_card)
        self.cards_home.refresh_github_button.clicked.connect(
            lambda: self._check_card_github_statuses(force=True))
        self.cards_home.update_all_button.clicked.connect(self._bulk_update_start)
        self.cards_home.organize_launcher_button.clicked.connect(self._choice_organize_launcher)
        self.cards_home.launchRequested.connect(self._launch_home_card)
        self.cards_home.stopRequested.connect(self._stop_home_card)
        self.cards_home.removeRequested.connect(self._remove_home_card)
        self.cards_home.selectionChanged.connect(self._on_home_card_selected)
        self.cards_home.contextRequested.connect(self._home_card_context_menu)
        self.main_pages.addTab(self.cards_home, "Главная")

        programs_page = QWidget(self.main_pages)
        programs_layout = QVBoxLayout(programs_page)
        programs_layout.setContentsMargins(0, 0, 0, 0)
        self.main_pages.addTab(programs_page, "Программы и процессы")
        self.main_pages.setCurrentWidget(self.cards_home)
        self.main_pages.currentChanged.connect(self._update_toolbar_selection)

        splitter = QSplitter(Qt.Horizontal, programs_page)
        self.splitter = splitter
        programs_layout.addWidget(splitter, 1)

        splitter.addWidget(self._build_left_panel())
        splitter.addWidget(self._build_middle_panel())
        splitter.addWidget(self._build_right_panel())

        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 3)
        splitter.setSizes([320, 320, 760])

    def _seed_home_cards_if_needed(self) -> None:
        if self.settings.home_cards_seeded:
            return
        roots = []
        for root in (app_folder(), self.settings.scripts_folder):
            if not root:
                continue
            candidate = Path(root).resolve(strict=False)
            if candidate.is_dir() and candidate not in roots:
                roots.append(candidate)
        available = {}
        for folder in roots:
            try:
                for file in folder.iterdir():
                    if file.is_file() and file.suffix.casefold() in (".py", ".pyw"):
                        available.setdefault(file.name.casefold(), str(file.resolve(strict=False)))
            except OSError:
                continue
        added = []
        existing = list(self.settings.home_cards or [])
        seen = {
            str(Path(path).resolve(strict=False)).casefold()
            for path in existing if isinstance(path, str) and path.strip()
        }
        for name in DEFAULT_HOME_CARD_FILES:
            path = available.get(name.casefold())
            if not path or path.casefold() in seen:
                continue
            existing.append(path)
            added.append(path)
            seen.add(path.casefold())
        if not added and not existing:
            return
        self.settings.home_cards = existing
        self.settings.home_cards_seeded = True
        self._refresh_home_cards()
        self._save_settings()
        self.statusBar().showMessage(
            f"Главная: подготовлено {len(added)} карточек приложений", 5000
        )

    def _refresh_home_cards(self, force=False) -> None:
        if not hasattr(self, "cards_home"):
            return
        chosen = []
        for item in self.settings.home_cards or []:
            if not isinstance(item, str) or not item.strip():
                continue
            path = str(Path(item).resolve(strict=False))
            if path.casefold() not in {p.casefold() for p in chosen}:
                chosen.append(path)
        running = {
            str(Path(info.get("script", "")).resolve(strict=False))
            for rid, info in self.proc_info.items()
            if rid in self.processes and self.processes[rid].state() != QProcess.NotRunning
        }
        self.cards_home.set_cards(chosen, running, self.settings.per_script_icon or {},
                                  self.settings.process_health or {}, force=force)
        self.cards_home.set_github_statuses(self._card_github_statuses)

    def _check_card_github_statuses(self, force=False) -> None:
        if self._card_github_busy:
            if force:
                self._card_github_pending = True
            return
        targets = []
        next_statuses = {}
        configs = self.settings.github_scripts or {}
        for path in self.cards_home._paths:
            if not Path(path).is_file():
                next_statuses[path] = {"state": "missing", "detail": "Файл не найден: " + path}
                continue
            config = configs.get(path) or choice_known_github_source(path)
            if not config:
                next_statuses[path] = {"state": "unconfigured",
                                       "detail": "Настрой GitHub в разделе «Программы и процессы»."}
                continue
            try:
                targets.append((path, github_validate_config(config)))
                next_statuses[path] = {"state": "checking", "detail": "Проверяю источник GitHub…"}
            except ValueError as exc:
                next_statuses[path] = {"state": "error", "detail": str(exc)}
        self._card_github_statuses = next_statuses
        self.cards_home.set_github_statuses(next_statuses)
        if not targets:
            return
        self._card_github_busy = True
        threading.Thread(target=self._card_github_worker,
                         args=(targets, self._github_token or choice_token_read()), daemon=True).start()

    def _card_github_worker(self, targets, token) -> None:
        results = {}
        for path, config in targets:
            try:
                results[path] = choice_card_github_check(path, config, token)
            except Exception as exc:
                results[path] = {"state": "error", "detail": "Не удалось проверить: " + str(exc)}
        self._card_github_signal.finished.emit(results, None)

    def _card_github_check_finished(self, result, problem) -> None:
        self._card_github_busy = False
        valid_paths = set(self.cards_home._paths)
        if problem:
            result = {path: {"state": "error", "detail": str(problem)}
                      for path in self._card_github_statuses}
        for path, data in (result or {}).items():
            if path in valid_paths:
                self._card_github_statuses[path] = data
        self.cards_home.set_github_statuses(self._card_github_statuses)
        if self._card_github_pending:
            self._card_github_pending = False
            QTimer.singleShot(0, lambda: self._check_card_github_statuses(force=True))

    def _on_home_card_selected(self, script):
        if script:
            self._set_current_script(script)
            self.statusBar().showMessage("Выбран скрипт: " + Path(script).name, 3500)
        self._update_toolbar_selection()

    def _update_toolbar_selection(self, *_):
        if not hasattr(self, "main_pages") or not hasattr(self, "cards_home"):
            return
        home = self.main_pages.currentWidget() is self.cards_home
        script = self.cards_home.selected_path if home else (self.settings.last_script_path or "").strip()
        label = ("Выбран: " + Path(script).name) if script else "Скрипт не выбран"
        self.selected_script_indicator.setText(label)
        self.selected_script_indicator.setToolTip(script or "Выбери карточку приложения")
        available = bool(script) and not self._planned_shutdown_active
        for action in (self.action_run, self.action_restart,
                       self.action_open_in_editor, self.action_check_requirements):
            action.setEnabled(available)
        self.action_github_pull.setEnabled(available and not self._github_busy)
        self.action_github_push.setEnabled(available and not self._github_busy)
        self._update_stop_enabled()

    def _choose_home_card(self) -> None:
        start = self.folder_field.text().strip() or str(app_folder())
        if not Path(start).is_dir():
            start = str(app_folder())
        path, _ = QFileDialog.getOpenFileName(
            self, "Добавить карточку приложения", start, "Python-программы (*.py *.pyw)"
        )
        if path:
            self._pin_home_card(path)

    def _pin_home_card(self, script: str) -> None:
        path = Path(script).resolve(strict=False)
        if not path.is_file() or path.suffix.casefold() not in (".py", ".pyw"):
            QMessageBox.warning(self, "Карточка", "Выбери существующий файл .py или .pyw.")
            return
        cards = list(self.settings.home_cards or [])
        if any(str(p).casefold() == str(path).casefold() for p in cards):
            self.main_pages.setCurrentWidget(self.cards_home)
            self.statusBar().showMessage("Карточка уже добавлена", 3000)
            return
        cards.append(str(path))
        self.settings.home_cards = cards
        self._refresh_home_cards()
        self._save_settings()
        self._check_card_github_statuses(force=True)
        self.main_pages.setCurrentWidget(self.cards_home)
        self.statusBar().showMessage(f"Карточка добавлена: {path.stem}", 3000)

    def _remove_home_card(self, script: str) -> None:
        removing = str(Path(script).resolve(strict=False)).casefold()
        self.settings.home_cards = [
            p for p in (self.settings.home_cards or [])
            if isinstance(p, str)
            and str(Path(p).resolve(strict=False)).casefold() != removing
        ]
        self._refresh_home_cards()
        self._save_settings()
        self.statusBar().showMessage("Карточка убрана", 3500)

    def _launch_home_card(self, script: str) -> None:
        if not any(str(p).casefold() == str(script).casefold() for p in self.settings.home_cards or []):
            return
        if not Path(script).is_file():
            QMessageBox.warning(self, "Карточка", f"Файл не найден:\n{script}")
            self._refresh_home_cards()
            return
        if self._is_same_script_running(script):
            self.statusBar().showMessage("Приложение уже запущено", 3500)
            self._refresh_home_cards()
            return
        self._set_current_script(script)
        self.run_script()
        self._refresh_home_cards()

    def _stop_home_card(self, script: str) -> None:
        if not any(str(path).casefold() == str(script).casefold()
                   for path in self.settings.home_cards or []):
            return
        ids = self._run_ids_for_script(script)
        if not ids:
            self._refresh_home_cards()
            return
        self._stop_run_ids(ids)

    def _restart_home_card(self, script: str) -> None:
        """Перезапускает именно эту карточку, не выделенный в другом списке процесс."""
        if not any(str(p).casefold() == str(script).casefold()
                   for p in self.settings.home_cards or []):
            return
        ids = self._run_ids_for_script(script)
        if not ids:
            self._launch_home_card(script)
            return
        # Один повторный запуск после закрытия всех экземпляров этого скрипта.
        self._pending_restarts[ids[-1]] = script
        self._stop_run_ids(ids)

    def _home_card_context_menu(self, script: str, global_pos) -> None:
        """ПКМ по карточке: те же штатные действия, что доступны в Choice."""
        if not any(str(p).casefold() == str(script).casefold()
                   for p in self.cards_home._paths):
            return
        # Выбор привязывается к реальной карточке, а не к последнему скрипту
        # из списка процессов. Отмена меню не запускает никаких команд.
        self.cards_home.select_card(script)
        exists = Path(script).is_file()
        running = bool(self._run_ids_for_script(script))
        menu = QMenu(self)
        menu.setObjectName("ChoiceHomeCardContextMenu")
        status = menu.addAction("● Работает" if running else
                                "● Доступно" if exists else "● Файл не найден")
        status.setEnabled(False)
        menu.addSeparator()

        start = menu.addAction("▶ Запустить")
        start.setEnabled(exists and not running)
        stop = menu.addAction("■ Остановить")
        stop.setEnabled(running)
        restart = menu.addAction("⟳ Перезапустить")
        restart.setEnabled(exists)
        menu.addSeparator()

        file_menu = menu.addMenu("Файл и редактор")
        open_file = file_menu.addAction("Открыть файл")
        edit_external = file_menu.addAction("Открыть во внешнем редакторе")
        edit_internal = file_menu.addAction("Открыть в мини-редакторе")
        open_folder = file_menu.addAction("Открыть папку скрипта")
        copy_path = file_menu.addAction("Копировать путь")
        copy_command = file_menu.addAction("Копировать команду запуска")
        for action in (open_file, edit_external, edit_internal, open_folder):
            action.setEnabled(exists)

        github_menu = menu.addMenu("GitHub")
        github_check = github_menu.addAction("Проверить наличие обновлений")
        github_pull = github_menu.addAction("↓ Обновить скрипт с GitHub")
        github_push = github_menu.addAction("↑ Отправить скрипт на GitHub")
        github_settings = github_menu.addAction("Настроить GitHub")
        github_pull.setEnabled(exists and not self._github_busy and not self._bulk_busy
                               and not self._self_update_busy)
        github_push.setEnabled(exists and not self._github_busy)
        github_settings.setEnabled(exists)

        manage_menu = menu.addMenu("Управление скриптом")
        program_settings = manage_menu.addAction("Параметры запуска и вывод…")
        manage_menu.addSeparator()
        fav = manage_menu.addAction("Избранное")
        fav.setCheckable(True)
        fav.setChecked(script in (self.settings.favorites or []))
        autostart = manage_menu.addAction("Автозапуск")
        autostart.setCheckable(True)
        autostart.setChecked(script in (self.settings.autostart_scripts or []))
        watchdog = manage_menu.addAction("Автоперезапуск (Watchdog)")
        watchdog.setCheckable(True)
        watchdog.setChecked(self._is_watchdog_enabled(script))
        manage_menu.addSeparator()
        tags = manage_menu.addAction("Управление тегами…")
        hotkey = manage_menu.addAction("Назначить горячую клавишу…")

        appearance_menu = menu.addMenu("Оформление и ярлыки")
        pick_icon = appearance_menu.addAction("Выбрать иконку…")
        reset_icon = appearance_menu.addAction("Сбросить иконку")
        appearance_menu.addSeparator()
        make_shortcut = appearance_menu.addAction("Создать/обновить ярлык")
        open_shortcut = appearance_menu.addAction("Открыть ярлык")
        open_shortcut.setEnabled(Path((self.settings.per_script_shortcut or {}).get(script, "") or "").is_file())
        for action in (pick_icon, make_shortcut):
            action.setEnabled(exists)

        menu.addSeparator()
        remove_card = menu.addAction("× Убрать карточку из «Мои приложения»")

        selected = menu.exec(global_pos)
        if selected is None:
            return

        # Все команды используют существующие обработчики без новой логики
        # запуска/остановки, обновлений GitHub или изменения конфигурации.
        if selected == start:
            self._launch_home_card(script)
        elif selected == stop:
            self._stop_home_card(script)
        elif selected == restart:
            self._restart_home_card(script)
        elif selected == open_file:
            self._open_current_script()
        elif selected == edit_external:
            self._open_current_script_in_editor()
        elif selected == edit_internal:
            self._editor_load_file(script)
        elif selected == open_folder:
            if exists:
                safe_open(Path(script).parent)
        elif selected == copy_path:
            QApplication.clipboard().setText(script)
            self.statusBar().showMessage("Путь скопирован", 2000)
        elif selected == copy_command:
            self._copy_preview()
        elif selected == github_check:
            self._check_card_github_statuses(force=True)
        elif selected == github_pull:
            self._github_start("pull")
        elif selected == github_push:
            self._github_start("push")
        elif selected == github_settings:
            self._github_configure_current()
        elif selected == program_settings:
            self.main_pages.setCurrentIndex(1)
            self._set_current_script(script)
            self._highlight_script_in_list(script)
        elif selected == fav:
            self._toggle_favorite()
        elif selected == autostart:
            self._toggle_autostart_for_script(script)
            self._apply_filters()
        elif selected == watchdog:
            self._toggle_watchdog_for_script(script)
        elif selected == tags:
            self._manage_tags_for_script(script)
        elif selected == hotkey:
            self._set_hotkey_for_script(script)
        elif selected == pick_icon:
            self._pick_icon_for_current_script()
        elif selected == reset_icon:
            self._clear_icon_for_current_script()
        elif selected == make_shortcut:
            self._create_or_update_shortcut_for_current()
        elif selected == open_shortcut:
            self._open_shortcut_for_current()
        elif selected == remove_card:
            self._remove_home_card(script)

    def _build_left_panel(self) -> QWidget:
        left_panel = QWidget(self)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(8, 8, 8, 8)

        # --- Папка скриптов ---
        folder_box = QGroupBox("Папка скриптов")
        folder_layout = QFormLayout(folder_box)

        self.python_field = QLineEdit(self.settings.python_executable or detect_system_python())
        self.python_field.textChanged.connect(lambda: self._save_debounce.start(400))
        btn_python = QPushButton("Интерпретатор")
        btn_python.clicked.connect(self._choose_python)
        python_row = QWidget()
        py_row_layout = QHBoxLayout(python_row)
        py_row_layout.setContentsMargins(0, 0, 0, 0)
        py_row_layout.addWidget(self.python_field, 1)
        py_row_layout.addWidget(btn_python)
        folder_layout.addRow("Python:", python_row)

        self.folder_field = QLineEdit(self.settings.scripts_folder or str(app_folder()))
        self.folder_field.textChanged.connect(lambda: self._save_debounce.start(400))
        btn_folder = QPushButton("Папка")
        btn_folder.clicked.connect(self._choose_scripts_folder)
        folder_row = QWidget()
        folder_row_layout = QHBoxLayout(folder_row)
        folder_row_layout.setContentsMargins(0, 0, 0, 0)
        folder_row_layout.addWidget(self.folder_field, 1)
        folder_row_layout.addWidget(btn_folder)
        folder_layout.addRow("Каталог:", folder_row)

        self.scan_checkbox = QCheckBox("Искать в подпапках")
        self.scan_checkbox.setChecked(bool(self.settings.scan_subfolders))
        self.scan_checkbox.stateChanged.connect(lambda: self._scan_debounce.start(300))
        folder_layout.addRow("", self.scan_checkbox)

        left_layout.addWidget(folder_box)

        # --- Скрипты ---
        selection_box = QGroupBox("Скрипты")
        selection_layout = QVBoxLayout(selection_box)

        # Фильтр по тегам + избранное
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.setSpacing(8)

        self.tag_filter_combo = QComboBox()
        self.tag_filter_combo.addItem(TAG_ALL)
        self.tag_filter_combo.addItem(TAG_UNTAGGED)
        for t in self._all_known_tags():
            self.tag_filter_combo.addItem(t)
        self.tag_filter_combo.setCurrentText(self.settings.filter_tag or TAG_ALL)
        self.tag_filter_combo.currentTextChanged.connect(self._apply_filters)
        self.tag_filter_combo.setMinimumWidth(120)
        filter_row.addWidget(QLabel("Тег:"))
        filter_row.addWidget(self.tag_filter_combo, 1)

        self.fav_only_checkbox = QCheckBox("★")
        self.fav_only_checkbox.setToolTip("Только избранные")
        self.fav_only_checkbox.setChecked(bool(self.settings.filter_favorites_only))
        self.fav_only_checkbox.stateChanged.connect(self._apply_filters)
        self.fav_only_checkbox.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        filter_row.addWidget(self.fav_only_checkbox)

        selection_layout.addLayout(filter_row)

        self.search_field = QLineEdit()
        self.search_field.setPlaceholderText("Поиск по имени")
        self.search_field.setClearButtonEnabled(True)
        self.search_field.setText(self.settings.filter_search or "")
        self.search_field.textChanged.connect(self._apply_filters)
        self.search_field.returnPressed.connect(self._run_first_visible_script)
        self.search_field.setMinimumWidth(220)
        self.search_field.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        selection_layout.addWidget(self.search_field)

        self.scripts_list = QListWidget()
        self.scripts_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.scripts_list.customContextMenuRequested.connect(self._scripts_context_menu)
        self.scripts_list.currentItemChanged.connect(self._on_script_selected)
        self.scripts_list.itemActivated.connect(self._run_item_activated)
        selection_layout.addWidget(self.scripts_list, 1)

        # Подсказка drag & drop
        drop_hint = QLabel("💡 Перетащи .py файлы сюда")
        drop_hint.setStyleSheet(f"color: {NP['faint']}; font-size: 11px;")
        drop_hint.setAlignment(Qt.AlignCenter)
        selection_layout.addWidget(drop_hint)

        list_buttons = QWidget()
        list_buttons_layout = QHBoxLayout(list_buttons)
        pick_btn = QPushButton("Выбрать файл")
        pick_btn.clicked.connect(self._pick_script_file)
        refresh_btn = QPushButton("Обновить")
        refresh_btn.clicked.connect(self._refresh_script_list)
        self.star_button = QPushButton("☆")
        self.star_button.setToolTip("Отметить/снять избранное")
        self.star_button.clicked.connect(self._toggle_favorite)
        list_buttons_layout.addWidget(pick_btn)
        list_buttons_layout.addWidget(refresh_btn)
        list_buttons_layout.addStretch(1)
        list_buttons_layout.addWidget(self.star_button)
        selection_layout.addWidget(list_buttons)

        left_layout.addWidget(selection_box, 1)
        return left_panel

    def _build_middle_panel(self) -> QWidget:
        middle_panel = QWidget(self)
        middle_layout = QVBoxLayout(middle_panel)
        middle_layout.setContentsMargins(8, 8, 8, 8)

        run_box = QGroupBox("Параметры запуска")
        run_layout = QFormLayout(run_box)

        self.args_field = QLineEdit(self.settings.last_arguments or "")
        self.args_field.setPlaceholderText('--name "test"')
        self.args_field.textChanged.connect(self._remember_args)
        run_layout.addRow("Аргументы:", self.args_field)

        self.workdir_field = QLineEdit(self.settings.last_workdir or "")
        self.workdir_field.textChanged.connect(lambda: self._save_debounce.start(400))
        self.workdir_field.setPlaceholderText("Рабочая папка скрипта")
        self.workdir_field.textChanged.connect(self._update_script_preview)
        btn_wd = QPushButton("Папка")
        btn_wd.clicked.connect(self._pick_workdir)
        wd_row = QWidget()
        wd_row_layout = QHBoxLayout(wd_row)
        wd_row_layout.setContentsMargins(0, 0, 0, 0)
        wd_row_layout.addWidget(self.workdir_field, 1)
        wd_row_layout.addWidget(btn_wd)
        run_layout.addRow("Рабочая папка:", wd_row)

        self.clear_checkbox = QCheckBox("Очищать вывод при запуске")
        self.clear_checkbox.setChecked(bool(self.settings.clear_output_on_start))
        run_layout.addRow("", self.clear_checkbox)

        self.autoscroll_checkbox = QCheckBox("Автопрокрутка")
        self.autoscroll_checkbox.setChecked(bool(self.settings.autoscroll_output))
        self.autoscroll_checkbox.stateChanged.connect(self._save_autoscroll)
        run_layout.addRow("", self.autoscroll_checkbox)

        self.env_toggle = QPushButton("Переменные окружения ▸")
        self.env_toggle.setToolTip("Показать или скрыть дополнительные параметры запуска")
        run_layout.addRow("", self.env_toggle)
        env_group = QGroupBox("Каждая строка ключ=значение")
        env_layout = QVBoxLayout(env_group)
        self.env_editor = QPlainTextEdit()
        self.env_editor.setPlainText(self.settings.env_text or "")
        self.env_editor.textChanged.connect(lambda: self._env_save_debounce.start(500))
        self.env_editor.setMaximumHeight(90)
        env_layout.addWidget(self.env_editor)
        run_layout.addRow(env_group)
        env_group.setVisible(False)
        self.env_toggle.clicked.connect(
            lambda: (env_group.setVisible(not env_group.isVisible()),
                     self.env_toggle.setText("Переменные окружения ▾" if env_group.isVisible()
                                             else "Переменные окружения ▸")))
        run_box.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        middle_layout.addWidget(run_box, 0)

        self.script_info_label = QLabel()
        self.script_info_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.script_info_label.setWordWrap(True)
        middle_layout.addWidget(self.script_info_label)

        controls_row = QWidget()
        controls_layout = QHBoxLayout(controls_row)
        self.run_button = QPushButton("▶")
        self.run_button.clicked.connect(self.run_script)
        self.run_button.setDefault(True)
        self.stop_button = QPushButton("■")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_script)
        self.restart_button = QPushButton("⟳")
        self.restart_button.setToolTip("Остановить и запустить заново")
        self.restart_button.clicked.connect(self._restart_selected)
        self.preview_button = QPushButton("Путь")
        self.preview_button.clicked.connect(self._copy_preview)
        controls_layout.addWidget(self.run_button)
        controls_layout.addWidget(self.stop_button)
        controls_layout.addWidget(self.restart_button)
        controls_layout.addWidget(self.preview_button)
        controls_layout.addStretch(1)
        middle_layout.addWidget(controls_row)

        running_box = QGroupBox("Запущенные процессы")
        running_layout = QVBoxLayout(running_box)
        self.running_list = QListWidget()
        self.running_list.setSelectionMode(QListWidget.ExtendedSelection)
        self.running_list.currentItemChanged.connect(lambda *_: self._update_stop_enabled())
        self.running_list.itemSelectionChanged.connect(self._update_stop_enabled)
        self.running_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.running_list.customContextMenuRequested.connect(self._running_context_menu)
        running_layout.addWidget(self.running_list)
        self._ensure_list_min_rows(self.running_list, 4)
        middle_layout.addWidget(running_box)

        recent_box = QGroupBox("История запусков")
        recent_layout = QVBoxLayout(recent_box)
        self.recent_list = QListWidget()
        self.recent_list.itemActivated.connect(self._apply_recent)
        recent_layout.addWidget(self.recent_list)
        recent_buttons = QWidget()
        recent_buttons_layout = QHBoxLayout(recent_buttons)
        clear_history_btn = QPushButton("Очистить историю")
        clear_history_btn.clicked.connect(self._clear_history)
        recent_buttons_layout.addStretch(1)
        recent_buttons_layout.addWidget(clear_history_btn)
        recent_layout.addWidget(recent_buttons)
        middle_layout.addWidget(recent_box, 1)

        return middle_panel

    def _build_right_panel(self) -> QWidget:
        right_panel = QWidget(self)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(8, 8, 8, 8)

        self.output_tabs = QTabWidget()

        # stdout
        self.output_text = QPlainTextEdit()
        self.output_text.setReadOnly(True)
        try:
            self.output_text.setFont(QFont("Consolas", 10))
        except Exception:
            pass
        self.output_text.setPlaceholderText("Стандартный вывод (stdout)")

        # stderr
        self.error_text = QPlainTextEdit()
        self.error_text.setReadOnly(True)
        try:
            self.error_text.setFont(QFont("Consolas", 10))
        except Exception:
            pass
        self.error_text.setPlaceholderText("Ошибки и диагностика (stderr)")

        # Встроенный редактор
        self.editor_widget = QWidget()
        editor_layout = QVBoxLayout(self.editor_widget)
        editor_layout.setContentsMargins(0, 0, 0, 0)

        editor_toolbar = QHBoxLayout()
        self.editor_file_label = QLabel("Файл не загружен")
        self.editor_file_label.setStyleSheet(f"color: {NP['faint']};")
        editor_toolbar.addWidget(self.editor_file_label, 1)

        self.editor_load_btn = QPushButton("Загрузить текущий")
        self.editor_load_btn.clicked.connect(self._editor_load_current)
        editor_toolbar.addWidget(self.editor_load_btn)

        self.editor_save_btn = QPushButton("💾 Сохранить")
        self.editor_save_btn.setShortcut(QKeySequence("Ctrl+S"))
        self.editor_save_btn.clicked.connect(self._editor_save)
        editor_toolbar.addWidget(self.editor_save_btn)

        self.editor_reload_btn = QPushButton("↻ Перезагрузить")
        self.editor_reload_btn.clicked.connect(self._editor_reload)
        editor_toolbar.addWidget(self.editor_reload_btn)

        editor_layout.addLayout(editor_toolbar)

        self.code_editor = QPlainTextEdit()
        try:
            self.code_editor.setFont(QFont("Consolas", 10))
        except Exception:
            pass
        self.code_editor.setPlaceholderText("Выбери скрипт и нажми 'Загрузить текущий'")
        self.code_editor.setLineWrapMode(QPlainTextEdit.NoWrap)
        self._highlighter = PythonHighlighter(self.code_editor.document())
        self._editor_file_path = ""
        editor_layout.addWidget(self.code_editor)

        for editor in (self.output_text, self.error_text, self.code_editor):
            palette = editor.palette()
            for group in (QPalette.Active, QPalette.Inactive, QPalette.Disabled):
                palette.setColor(group, QPalette.Highlight, QColor(NP["select"]))
                palette.setColor(group, QPalette.HighlightedText, QColor("#FFFFFF"))
            editor.setPalette(palette)
            editor.setStyleSheet(
                f"QPlainTextEdit {{ background: {NP['base']}; color: {NP['text']};"
                f" selection-background-color: {NP['select']}; selection-color: #FFFFFF; }}")

        self.output_tabs.addTab(self.output_text, "Вывод")
        if bool(self.settings.show_errors_tab):
            self.output_tabs.addTab(self.error_text, "Ошибки")
        self.output_tabs.addTab(self.editor_widget, "Редактор")

        bottom_row = QWidget()
        bottom_layout = QGridLayout(bottom_row)
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        bottom_layout.setHorizontalSpacing(8)
        bottom_layout.setVerticalSpacing(6)

        clear_out_btn = QPushButton("Очистить")
        clear_out_btn.clicked.connect(self._clear_output_clicked)
        save_log_btn = QPushButton("Сохранить лог")
        save_log_btn.clicked.connect(self._save_log)
        open_cfg_btn = QPushButton("Настройки")
        open_cfg_btn.clicked.connect(self._open_config_file)

        buttons_row = QWidget()
        buttons_layout = QHBoxLayout(buttons_row)
        buttons_layout.setContentsMargins(0, 0, 0, 0)
        buttons_layout.addWidget(clear_out_btn)
        buttons_layout.addWidget(save_log_btn)
        buttons_layout.addWidget(open_cfg_btn)
        buttons_layout.addStretch(1)

        self.stdin_field = QLineEdit()
        self.stdin_field.setPlaceholderText("Ввод для запущенного процесса (Enter — отправить)")
        self.stdin_field.setMinimumWidth(520)
        self.stdin_field.returnPressed.connect(self._send_stdin_to_selected)

        bottom_layout.addWidget(buttons_row, 0, 0, 1, 1)
        bottom_layout.addWidget(self.stdin_field, 1, 0, 1, 1)
        bottom_layout.setRowStretch(0, 0)
        bottom_layout.setRowStretch(1, 0)

        right_layout.addWidget(self.output_tabs, 1)
        right_layout.addWidget(bottom_row)
        return right_panel

    # ------------------------------------------------------------
    # Встроенный редактор
    # ------------------------------------------------------------
    def _editor_load_current(self) -> None:
        script = (self._current_script_path() or "").strip()
        if not script:
            QMessageBox.information(self, "Редактор", "Скрипт не выбран.")
            return
        self._editor_load_file(script)

    def _editor_load_file(self, path: str) -> None:
        if not self._editor_confirm_discard():
            return
        p = Path(path)
        if not p.exists():
            QMessageBox.warning(self, "Редактор", f"Файл не найден: {path}")
            return
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            QMessageBox.warning(self, "Редактор", f"Не удалось прочитать файл: {e}")
            return
        self._editor_file_path = str(p)
        self.code_editor.setPlainText(text)
        self.code_editor.document().setModified(False)
        self.editor_file_label.setText(f"📝 {p.name}")
        self.editor_file_label.setToolTip(str(p))
        self.statusBar().showMessage(f"Загружен в редактор: {p.name}", 3000)
        # Переключаемся на вкладку редактора
        for i in range(self.output_tabs.count()):
            if self.output_tabs.widget(i) is self.editor_widget:
                self.output_tabs.setCurrentIndex(i)
                return

    def _editor_confirm_discard(self) -> bool:
        if not self._editor_file_path or not self.code_editor.document().isModified():
            return True
        choice = QMessageBox.question(
            self, "Несохранённый код",
            "Изменения в редакторе ещё не сохранены. Сохранить их?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            QMessageBox.Save,
        )
        if choice == QMessageBox.Cancel:
            return False
        if choice == QMessageBox.Save:
            return self._editor_save()
        return choice == QMessageBox.Discard

    def _editor_save(self) -> bool:
        if not self._editor_file_path:
            QMessageBox.information(self, "Редактор", "Файл не загружен.")
            return False
        p = Path(self._editor_file_path)
        temp = p.with_name(p.name + ".choice.tmp")
        backup = p.with_name(p.name + ".choice.bak")
        try:
            text = self.code_editor.toPlainText()
            with temp.open("w", encoding="utf-8") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            if p.is_file():
                shutil.copy2(p, backup)
            os.replace(temp, p)
            self.code_editor.document().setModified(False)
            self.statusBar().showMessage(f"Сохранён: {p.name}", 3000)
            return True
        except Exception as e:
            QMessageBox.warning(self, "Редактор", f"Не удалось сохранить: {e}")
            return False
        finally:
            temp.unlink(missing_ok=True)

    def _editor_reload(self) -> None:
        if not self._editor_file_path:
            QMessageBox.information(self, "Редактор", "Файл не загружен.")
            return
        self._editor_load_file(self._editor_file_path)

    # ------------------------------------------------------------
    # Перезапуск
    # ------------------------------------------------------------
    def _restart_selected(self) -> None:
        """Асинхронно завершаем процесс и перезапускаем его после события finished."""
        ids = self._selected_run_ids()
        if not ids:
            self.run_script()
            return
        rid = ids[0]
        script = self.proc_info.get(rid, {}).get("script", "")
        if script and rid in self.processes:
            self._pending_restarts[rid] = script
            self._stop_run_ids([rid])

    def _run_first_visible_script(self) -> None:
        if self.scripts_list.count() <= 0:
            return
        it = self.scripts_list.item(0)
        if not it:
            return
        path = (it.data(Qt.UserRole) or "").strip()
        if not path:
            return
        self._set_current_script(path)
        self.run_script()

    # ------------------------------------------------------------
    # Выбор путей
    # ------------------------------------------------------------
    def _choose_python(self) -> None:
        start = self.python_field.text().strip()
        start_dir = str(Path(start).parent) if start and Path(start).exists() else str(app_folder())
        path, _ = QFileDialog.getOpenFileName(
            self, "Выбери интерпретатор Python", start_dir,
            "Python (python.exe);;Все файлы (*)" if running_on_windows() else "Все файлы (*)",
        )
        if path:
            self.python_field.setText(path)
            self._save_settings()

    def _configure_editor(self) -> None:
        current = (self.settings.editor_command or "").strip()
        text, ok = QInputDialog.getText(
            self, "Редактор",
            "Команда редактора (пример: code -g или путь до exe):",
            text=current,
        )
        if ok:
            self.settings.editor_command = (text or "").strip()
            self._save_settings()

    def _choose_scripts_folder(self) -> None:
        start = self.folder_field.text().strip() or str(app_folder())
        path = QFileDialog.getExistingDirectory(self, "Выбери папку со скриптами", start)
        if path:
            self.folder_field.setText(path)
            self._refresh_script_list()

    def _pick_workdir(self) -> None:
        start = self.workdir_field.text().strip() or str(app_folder())
        path = QFileDialog.getExistingDirectory(self, "Выбери рабочую папку", start)
        if path:
            self.workdir_field.setText(path)
            self.settings.last_workdir = path
            script = self._current_script_path()
            if script:
                self.settings.per_script_workdir = self.settings.per_script_workdir or {}
                self.settings.per_script_workdir[script] = path
            self._save_settings()
            self._update_script_preview()

    def _pick_script_file(self) -> None:
        start = self.folder_field.text().strip() or str(app_folder())
        path, _ = QFileDialog.getOpenFileName(
            self, "Выбери .py или .pyw", start, "Python (*.py *.pyw);;Все файлы (*)"
        )
        if path:
            self._set_current_script(path)
            self.statusBar().showMessage(f"Выбран: {os.path.basename(path)}", 2500)
            self._highlight_script_in_list(path)

    # ------------------------------------------------------------
    # Список скриптов
    # ------------------------------------------------------------
    def _refresh_script_list(self, save: bool = True) -> None:
        root = Path(self.folder_field.text().strip() or app_folder())
        recursive = self.scan_checkbox.isChecked()
        self.all_scripts = list_python_files(root, recursive)
        self.all_scripts.sort(key=lambda p: (str(p.parent).lower(), p.name.lower(), str(p).lower()))
        self._rebuild_tag_filter()
        self._apply_filters()
        if save:
            self._save_settings()

    def _apply_filters(self) -> None:
        self.settings.filter_favorites_only = self.fav_only_checkbox.isChecked()
        self.settings.filter_tag = self.tag_filter_combo.currentText() or TAG_ALL
        self.settings.filter_search = self.search_field.text()
        q = (self.search_field.text() or "").strip().lower()
        fav_only = self.fav_only_checkbox.isChecked()
        favorites = set(self.settings.favorites or [])
        autostart = set(self.settings.autostart_scripts or [])
        selected = self.scripts_list.currentItem()
        current = (selected.data(Qt.UserRole) or "").strip() if selected and selected.isSelected() else ""
        tag_filter = self.tag_filter_combo.currentText()
        watchdog_scripts = self.settings.per_script_watchdog or {}

        self.scripts_list.blockSignals(True)
        try:
            self.scripts_list.clear()
            root = Path(self.folder_field.text().strip() or app_folder()).resolve()

            for p in self.all_scripts:
                sp = str(p)

                if fav_only and sp not in favorites:
                    continue

                # Фильтр по тегу
                script_tags = self._tags_for_script(sp)
                if tag_filter == TAG_UNTAGGED:
                    if script_tags:
                        continue
                elif tag_filter != TAG_ALL:
                    if tag_filter not in script_tags:
                        continue

                try:
                    rel_parent = p.resolve().parent.relative_to(root)
                    rel_parent_s = str(rel_parent).replace("\\", "/")
                    if rel_parent_s == ".":
                        rel_parent_s = ""
                except Exception:
                    rel_parent_s = ""

                # Поиск по имени, пути и подпапке
                hay = (p.name + " " + sp + " " + rel_parent_s).lower()
                if q and q not in hay:
                    continue

                has_custom_icon = bool((self.settings.per_script_icon or {}).get(sp, "").strip())
                icons = []
                if sp in favorites:
                    icons.append("⭐")
                if sp in autostart:
                    icons.append("🚀")
                if watchdog_scripts.get(sp, False):
                    icons.append("🔄")
                if not icons:
                    icons.append("🖼️" if has_custom_icon else "📄")
                icon = "".join(icons)

                tags_str = ""
                if script_tags:
                    tags_str = "  [" + ", ".join(script_tags) + "]"
                second_line = (rel_parent_s if rel_parent_s else "(корень)") + tags_str

                hk = ((self.settings.per_script_hotkey or {}).get(sp, "") or "").strip()
                hk_str = f"  ({hk})" if hk else ""

                title = f"{icon} {p.name}{hk_str}\n{second_line}"

                item = QListWidgetItem(title)
                item.setData(Qt.UserRole, sp)
                item.setToolTip(sp)
                self.scripts_list.addItem(item)
        except Exception as e:
            try:
                self._append_error(f"! Ошибка в _apply_filters: {type(e).__name__}: {e}")
            except Exception:
                pass
        finally:
            self.scripts_list.blockSignals(False)

        if current:
            self._highlight_script_in_list(current)

        QTimer.singleShot(300, self._save_settings)

    def _highlight_script_in_list(self, script_path: str) -> None:
        script_path = (script_path or "").strip()
        if not script_path:
            return
        for i in range(self.scripts_list.count()):
            it = self.scripts_list.item(i)
            if it and it.data(Qt.UserRole) == script_path:
                self.scripts_list.setCurrentItem(it)
                return

    def _on_script_selected(self, current: QListWidgetItem, _prev: QListWidgetItem) -> None:
        if not current:
            return
        path = (current.data(Qt.UserRole) or "").strip()
        if path:
            self._set_current_script(path)
            self.statusBar().showMessage(f"Выбран: {os.path.basename(path)}", 2500)

    def _set_current_script(self, path: str) -> None:
        self.settings.last_script_path = path
        if hasattr(self, "cards_home"):
            self.cards_home.select_card(path, notify=False)
        self._apply_per_script_workdir(path)
        self._apply_per_script_args(path)
        self._update_star_button()
        self._update_script_preview()
        self._update_toolbar_selection()
        QTimer.singleShot(0, self._save_settings)

    def _apply_per_script_workdir(self, script_path: str) -> None:
        script_path = (script_path or "").strip()
        self.settings.per_script_workdir = self.settings.per_script_workdir or {}
        if not script_path:
            return
        wd = (self.settings.per_script_workdir.get(script_path, "") or "").strip()
        if wd:
            self.workdir_field.setText(wd)
        else:
            self.workdir_field.setText(str(Path(script_path).resolve().parent))

    def _apply_per_script_args(self, script_path: str) -> None:
        script_path = (script_path or "").strip()
        self.settings.per_script_args = self.settings.per_script_args or {}
        if not script_path:
            return
        a = (self.settings.per_script_args.get(script_path, "") or "").strip()
        if a:
            self.args_field.setText(a)
        else:
            self.args_field.setText("")

    def _remember_args(self) -> None:
        s = (self._current_script_path() or "").strip()
        if not s:
            return
        self.settings.per_script_args = self.settings.per_script_args or {}
        self.settings.per_script_args[s] = self.args_field.text()
        QTimer.singleShot(400, self._save_settings)

    def _toggle_favorite(self) -> None:
        s = (self._current_script_path() or "").strip()
        if not s:
            return
        fav = list(self.settings.favorites or [])
        if s in fav:
            fav.remove(s)
        else:
            fav.append(s)
        self.settings.favorites = fav
        self._apply_filters()
        self._update_star_button()
        self._save_settings()

    def _toggle_autostart_for_script(self, script: str) -> None:
        script = (script or "").strip()
        if not script:
            return
        cur = list(self.settings.autostart_scripts or [])
        if script in cur:
            cur.remove(script)
            self.statusBar().showMessage("Убрано из автозапуска", 2500)
        else:
            cur.append(script)
            self.statusBar().showMessage("Добавлено в автозапуск", 2500)
        self.settings.autostart_scripts = cur
        self._save_settings()

    def _args_for_script(self, script: str) -> list[str]:
        script = (script or "").strip()
        raw = ""
        if script:
            raw = (self.settings.per_script_args or {}).get(script, "") or ""
        return split_command_line(raw)

    def _workdir_for_script(self, script: str) -> str:
        script = (script or "").strip()
        wd = ""
        if script:
            wd = (self.settings.per_script_workdir or {}).get(script, "") or ""
        if not wd and script:
            wd = str(Path(script).resolve().parent)
        return wd

    # ------------------------------------------------------------
    # Автозапуск
    # ------------------------------------------------------------
    def _start_script_direct(self, script: str, clear_output: bool, *, autostart: bool = False) -> None:
        if self._allow_quit or self._planned_shutdown_active:
            return
        script = (script or "").strip()
        if not script:
            return
        if not Path(script).exists():
            self._append_error(f"! Autostart: файл не найден: {script}")
            return

        py = (self.python_field.text() or "").strip()
        if not py:
            self._append_error("! Autostart: не указан интерпретатор Python.")
            return

        if self._is_same_script_running(script):
            self._append_output(f"> Autostart: пропуск, уже запущен: {Path(script).name}")
            return
        py = program_for_script(script, py)

        args = self._args_for_script(script)
        workdir = self._workdir_for_script(script)

        if workdir and (not Path(workdir).exists() or not Path(workdir).is_dir()):
            self._append_error(f"! Autostart: некорректная рабочая папка: {workdir}")
            workdir = str(Path(script).resolve().parent)

        if clear_output:
            self._clear_output_texts()

        self._append_output(f"\n=== AUTOSTART: {time.strftime('%Y-%m-%d %H:%M:%S')} ===")
        self._append_output(f"> Python: {py}")
        self._append_output(f"> Script: {script}")
        self._append_output(f"> Args: {args if args else '—'}")
        self._append_output(f"> Workdir: {workdir if workdir else '—'}")
        self._append_output("")

        self.proc_counter += 1
        rid = self.proc_counter

        p = QProcess(self)
        p.setProcessChannelMode(QProcess.SeparateChannels)
        p.setInputChannelMode(QProcess.ManagedInputChannel)
        if workdir:
            p.setWorkingDirectory(workdir)

        p.readyReadStandardOutput.connect(partial(self._on_stdout, rid))
        p.readyReadStandardError.connect(partial(self._on_stderr, rid))
        p.started.connect(partial(self._on_process_started, rid))
        p.finished.connect(partial(self._on_finished, rid))
        p.errorOccurred.connect(partial(self._on_error, rid))

        env = QProcessEnvironment.systemEnvironment()
        env.insert("LAUNCHER_ROOT", str(app_folder()))
        env.insert("CHOICE_PID", str(os.getpid()))  # скрипт может закрыться вместе с Choice
        health_key = uuid.uuid4().hex if supported_probe(script) else ""
        if health_key:
            env.insert("CHOICE_HEALTH_FILE", str(heartbeat_file(app_folder(), script)))
            env.insert("CHOICE_HEALTH_KEY", health_key)
        if is_portable_python(py):
            apply_portable_env(env)
        if autostart:
            env.insert("CHOICE_AUTOSTART", "1")
        output_encoding = choice_prepare_process_output(env, self._parse_env_editor())
        p.setProcessEnvironment(env)

        self.processes[rid] = p
        self.proc_start_time[rid] = time.time()
        self.proc_info[rid] = {"script": script, "py": py, "args": args, "workdir": workdir,
                               "output_encoding": output_encoding, "health_key": health_key}
        health = self.settings.process_health or {}
        entry = health.setdefault(script, {})
        entry["starts"] = int(entry.get("starts", 0)) + 1
        self.settings.process_health = health

        item = QListWidgetItem(Path(script).name)
        item.setData(Qt.UserRole, rid)
        item.setToolTip(script)
        self.running_list.insertItem(0, item)
        self._renumber_running_items()

        p.start(py, ["-u", script] + list(args))
        self._update_stop_enabled()

    def _run_autostart_scripts(self) -> None:
        scripts = [s for s in (self.settings.autostart_scripts or []) if (s or "").strip()]
        if not scripts:
            return

        seen = set()
        uniq = []
        for s in scripts:
            s2 = s.strip()
            if s2 not in seen:
                seen.add(s2)
                uniq.append(s2)

        self._append_output(f"\n>>> Autostart queue: {len(uniq)} script(s)")

        def step(i: int) -> None:
            if i >= len(uniq):
                self._append_output(">>> Autostart done\n")
                return
            self._start_script_direct(uniq[i], clear_output=False, autostart=True)
            QTimer.singleShot(350, lambda: step(i + 1))

        QTimer.singleShot(350, lambda: step(0))

    def _update_star_button(self) -> None:
        s = (self._current_script_path() or "").strip()
        fav = set(self.settings.favorites or [])
        self.star_button.setText("★" if s and s in fav else "☆")

    # ------------------------------------------------------------
    # Контекстные меню
    # ------------------------------------------------------------
    def _running_context_menu(self, pos) -> None:
        it = self.running_list.itemAt(pos)
        if not it:
            return
        rid = it.data(Qt.UserRole)
        if not isinstance(rid, int):
            return

        menu = QMenu(self)
        a_stop = menu.addAction("Остановить")
        a_restart = menu.addAction("⟳ Перезапустить")
        menu.addSeparator()
        a_copy_cmd = menu.addAction("Копировать команду")
        a_open_wd = menu.addAction("Открыть рабочую папку")

        act = menu.exec(self.running_list.mapToGlobal(pos))
        if act == a_stop:
            self.stop_script()
            return

        if act == a_restart:
            self._restart_selected()
            return

        info = self.proc_info.get(rid, {})
        if act == a_copy_cmd:
            py = (info.get("py") or "").strip()
            script = (info.get("script") or "").strip()
            args = info.get("args") or []
            cmd = [py, "-u", script] + list(args)
            QApplication.clipboard().setText(
                subprocess.list2cmdline(cmd) if running_on_windows()
                else " ".join(shlex.quote(x) for x in cmd)
            )
            return

        if act == a_open_wd:
            wd = (info.get("workdir") or "").strip()
            if wd and Path(wd).exists():
                safe_open(Path(wd))

    def _scripts_context_menu(self, pos) -> None:
        it = self.scripts_list.itemAt(pos)
        if not it:
            return
        script = (it.data(Qt.UserRole) or "").strip()
        if not script:
            return

        menu = QMenu(self)
        a_run = menu.addAction("Запустить")
        a_copy_path = menu.addAction("Копировать путь")
        a_open_folder = menu.addAction("Открыть папку")
        menu.addSeparator()
        a_open_in_editor = menu.addAction("Открыть в редакторе")
        a_open_in_mini = menu.addAction("📝 Открыть в мини-редакторе")
        menu.addSeparator()
        a_git_pull = menu.addAction("↓ Загрузить обновление с GitHub")
        a_git_push = menu.addAction("↑ Отправить обновление на GitHub")
        a_git_settings = menu.addAction("⚙ Настроить GitHub")
        menu.addSeparator()
        a_toggle_fav = menu.addAction("В избранное / убрать из избранного")
        a_toggle_autostart = menu.addAction("В автозапуск / убрать из автозапуска")
        a_manage_tags = menu.addAction("🏷 Управление тегами...")
        a_set_hotkey = menu.addAction("⌨ Назначить горячую клавишу...")

        # Watchdog
        is_wd = self._is_watchdog_enabled(script)
        a_toggle_watchdog = menu.addAction(f"🔄 Watchdog: {'выключить' if is_wd else 'включить'}")

        menu.addSeparator()
        a_make_shortcut = menu.addAction("Создать/обновить ярлык")
        a_open_shortcut = menu.addAction("Открыть ярлык")
        menu.addSeparator()
        a_pick_icon = menu.addAction("Выбрать иконку...")
        a_clear_icon = menu.addAction("Сбросить иконку")

        act = menu.exec(self.scripts_list.mapToGlobal(pos))

        if act == a_run:
            self._set_current_script(script)
            self.run_script()
        elif act == a_toggle_autostart:
            self._toggle_autostart_for_script(script)
            self._apply_filters()
        elif act == a_copy_path:
            QApplication.clipboard().setText(script)
            self.statusBar().showMessage("Путь скопирован", 2000)
        elif act == a_open_folder:
            p = Path(script)
            if p.exists():
                safe_open(p.parent)
        elif act == a_open_in_editor:
            p = Path(script)
            if p.exists():
                ok, msg = self._open_in_editor(p)
                if not ok:
                    QMessageBox.information(self, "Редактор", msg)
        elif act == a_open_in_mini:
            self._editor_load_file(script)
        elif act == a_git_pull:
            self._set_current_script(script)
            self._github_start("pull")
        elif act == a_git_push:
            self._set_current_script(script)
            self._github_start("push")
        elif act == a_git_settings:
            self._set_current_script(script)
            self._github_configure_current()
        elif act == a_toggle_fav:
            self._set_current_script(script)
            self._toggle_favorite()
        elif act == a_manage_tags:
            self._manage_tags_for_script(script)
        elif act == a_set_hotkey:
            self._set_hotkey_for_script(script)
        elif act == a_toggle_watchdog:
            self._toggle_watchdog_for_script(script)
        elif act == a_make_shortcut:
            self._set_current_script(script)
            self._create_or_update_shortcut_for_current()
        elif act == a_open_shortcut:
            self._set_current_script(script)
            self._open_shortcut_for_current()
        elif act == a_pick_icon:
            self._set_current_script(script)
            self._pick_icon_for_current_script()
        elif act == a_clear_icon:
            self._set_current_script(script)
            self._clear_icon_for_current_script()

    def _self_update_start(self) -> None:
        manager = getattr(self, "_choice_shutdown", None)
        if self._planned_shutdown_active or (manager is not None and manager.active):
            QMessageBox.information(self, "Обновление Choice", "Сначала отмени плановое завершение.")
            return
        if self._self_update_busy or self._github_busy or self._bulk_busy:
            QMessageBox.information(self, "Обновление Choice", "Дождись завершения текущей операции GitHub.")
            return
        token = choice_token_read()
        if not token:
            token, ok = QInputDialog.getText(
                self, "GitHub · доступ",
                "Токен GitHub с правом Contents: Read (для синхронизации скриптов — Read and write).\n"
                "Для публичного Choice поле можно оставить пустым. Токен будет защищён средствами Windows:", QLineEdit.Password)
            if not ok:
                return
            token = token.strip()
            if token and not choice_token_save(token):
                QMessageBox.warning(self, "GitHub", "Не удалось безопасно сохранить токен; потребуется повторный ввод.")
        self._self_update_busy = True
        self.action_choice_update.setEnabled(False)
        self.choice_update_button.setEnabled(False)
        self._set_choice_update_indicator("updating")
        self._github_progress_begin("Получаю Choice.pyw…")
        threading.Thread(target=self._self_update_worker, args=(token,), daemon=True).start()

    def _self_update_worker(self, token: str) -> None:
        try:
            root = app_folder()
            target = root / "Choice.pyw"
            if not target.is_file():
                raise FileNotFoundError("Choice.pyw не найден рядом с лаунчером")
            config = CHOICE_UPDATE_SOURCE
            self._self_update_signal.progress.emit(0, 0, "Подключение к GitHub: Choice.pyw")
            remote = github_api_script(config, token, fresh=True)
            self._self_update_signal.progress.emit(1, 3, "Загружен Choice.pyw")
            current = target.read_bytes()
            local_sha256 = hashlib.sha256(current).hexdigest()
            remote_sha256 = hashlib.sha256(remote["content"]).hexdigest()
            self._self_update_signal.progress.emit(1, 3, "Проверяю обязательные модули Choice…")
            extra_sources = choice_fetch_required_modules(config, token)
            changed_modules = choice_module_differences(root, extra_sources)
            if local_sha256 == remote_sha256 and not changed_modules:
                self._self_update_signal.finished.emit({"unchanged": True}, None)
                return
            compile(remote["content"].decode("utf-8-sig"), "Choice.pyw", "exec", dont_inherit=True)
            helper_cfg = dict(config, path="choice_self_update.py")
            self._self_update_signal.progress.emit(2, 3, "Получаю помощник обновления…")
            helper = github_api_script(helper_cfg, token, fresh=True)["content"]
            compile(helper.decode("utf-8-sig"), "choice_self_update.py", "exec", dont_inherit=True)
            staging = root / "Data" / "choice_update"
            staging.mkdir(parents=True, exist_ok=True)
            staged_choice = staging / "Choice.next.pyw"
            staged_helper = staging / "choice_self_update.py"
            staged_choice.write_bytes(remote["content"])
            staged_helper.write_bytes(helper)
            extra_dir = staging / "extras"
            extra_dir.mkdir(parents=True, exist_ok=True)
            for module_name, module_bytes in extra_sources.items():
                (extra_dir / module_name).write_bytes(module_bytes)
            self._self_update_signal.progress.emit(3, 3, "Проверка файлов завершена")
            self._self_update_signal.finished.emit({
                "unchanged": False, "target": str(target),
                "staged": str(staged_choice), "helper": str(staged_helper),
                "extras_dir": str(extra_dir), "changed_modules": changed_modules}, None)
        except Exception as exc:
            self._self_update_signal.finished.emit(None, str(exc))

    def _self_update_finished(self, result, problem) -> None:
        self._github_progress_end()
        self._self_update_busy = False
        self.action_choice_update.setEnabled(True)
        self.choice_update_button.setEnabled(True)
        if problem:
            self._set_choice_update_indicator("error", str(problem))
            if any(word in str(problem).lower() for word in ("не найден", "нет доступа")):
                choice_token_clear()
            self._append_error("! Обновление Choice: " + problem)
            QMessageBox.warning(self, "Обновление Choice", problem)
            return
        if result.get("unchanged"):
            self._set_choice_update_indicator("current")
            self.statusBar().showMessage("Choice уже актуален", 5000)
            QMessageBox.information(self, "Обновление Choice", "Установлена последняя версия Choice.")
            return
        staged_file = Path(result["staged"])
        local_file = Path(result["target"])
        if not staged_file.is_file() or not local_file.is_file():
            self._set_choice_update_indicator("error", "Файлы обновления отсутствуют")
            QMessageBox.warning(self, "Обновление Choice",
                "Файл обновления или текущий Choice.pyw отсутствует. Установка отменена.")
            return
        try:
            staged_extras = Path(result["extras_dir"])
            changed_modules = choice_module_differences(
                app_folder(),
                {name: (staged_extras / name).read_bytes()
                 for name in CHOICE_REQUIRED_MODULES})
        except (OSError, ValueError, KeyError) as exc:
            self._set_choice_update_indicator("error", str(exc))
            QMessageBox.warning(self, "Обновление Choice",
                "Не удалось проверить обязательные модули: " + str(exc))
            return
        if (hashlib.sha256(staged_file.read_bytes()).digest()
                == hashlib.sha256(local_file.read_bytes()).digest()
                and not changed_modules):
            self._set_choice_update_indicator("current")
            QMessageBox.information(self, "Обновление Choice",
                "Установлена последняя версия Choice. Замена не требуется.")
            return
        self._set_choice_update_indicator("available")
        answer = QMessageBox.question(
            self, "Обновление Choice",
            "Обнаружены обновления или отсутствующие модули Choice.\n\n"
            "Запущенные через Choice программы будут завершены и запущены вновь "
            "по настройкам автозапуска.\n"
            "Основной файл резервируется при замене; дополнительные модули откатываются при сбое.\n\n"
            "Установить обновление и перезапустить Choice?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if answer != QMessageBox.Yes:
            return
        root = app_folder()
        runner = choice_update_runner(root)
        if runner is None:
            QMessageBox.warning(self, "Обновление Choice",
                "Не найден Python для перезапуска: нет ни Runtime/pythonw.exe, "
                "ни интерпретатора, которым запущен Choice.")
            return
        if not self._editor_confirm_discard():
            return
        shutdown_manager = getattr(self, "_choice_shutdown", None)
        if self._planned_shutdown_active or (shutdown_manager is not None and shutdown_manager.active):
            QMessageBox.information(self, "Обновление Choice", "Сначала отмени плановое завершение.")
            return
        cmd = [str(runner), result["helper"], "--target", result["target"],
               "--staged", result["staged"], "--pid", str(os.getpid()),
               "--runner", str(runner), "--extras-dir", result["extras_dir"]]
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(cmd, cwd=str(root), creationflags=flags,
                             close_fds=True)
        except OSError as exc:
            QMessageBox.warning(self, "Обновление Choice",
                                "Не удалось запустить помощник обновления: " + str(exc))
            return
        self.settings.resume_after_update = [
            info.get("script", "") for rid, info in self.proc_info.items()
            if rid in self.processes and self.processes[rid].state() != QProcess.NotRunning
            and info.get("script")
        ]
        self._save_settings()
        self._append_output("> Choice: обновление подготовлено, закрываю лаунчер")
        self._tray_quit(editor_confirmed=True)

    def _bulk_update_start(self) -> None:
        if self._planned_shutdown_active:
            QMessageBox.information(self, "Обновления", "Сначала отмени плановое завершение.")
            return
        if self._bulk_busy or self._github_busy or self._self_update_busy:
            QMessageBox.information(self, "Обновления", "Дождись завершения текущей операции.")
            return
        paths = list(dict.fromkeys(
            list(self.settings.home_cards or []) +
            list((self.settings.github_scripts or {}).keys()) +
            [str(path) for path in self.all_scripts]))
        targets = []
        for script in paths:
            if not isinstance(script, str) or not Path(script).is_file():
                continue
            config = (self.settings.github_scripts or {}).get(script) or choice_known_github_source(script)
            if not config:
                continue
            try:
                config = github_validate_config(config)
            except ValueError:
                continue
            targets.append((script, config))
        if not targets:
            QMessageBox.information(self, "Обновления",
                "Нет приложений с привязкой к GitHub. Добавь карточку или настрой GitHub для скрипта.")
            return
        if len(targets) > 32:
            QMessageBox.warning(self, "Обновления", "Слишком много приложений для одной проверки (максимум 32).")
            return
        self._bulk_busy = True
        self.action_github_all.setEnabled(False)
        self.cards_home.update_all_button.setEnabled(False)
        self._github_progress_begin("Проверяю версии приложений…")
        threading.Thread(target=self._bulk_update_worker,
                         args=(targets, self._github_token or choice_token_read()),
                         daemon=True).start()

    def _bulk_update_worker(self, targets, token) -> None:
        updates = []
        errors = []
        current = []
        try:
            for index, (script, config) in enumerate(targets, 1):
                label = Path(script).name
                self._bulk_signal.progress.emit(index - 1, len(targets),
                                               "Проверяю SHA: " + label)
                try:
                    files = choice_bulk_prepare_update(script, config, token)
                    if files is None:
                        current.append(label)
                    else:
                        updates.append((script, files))
                except Exception as exc:
                    errors.append(label + ": " + str(exc))
            self._bulk_signal.progress.emit(len(targets), len(targets), "Проверка завершена")
            self._bulk_signal.finished.emit(
                {"updates": updates, "current": current, "errors": errors}, None)
        except Exception as exc:
            self._bulk_signal.finished.emit(None, str(exc))

    def _bulk_finish_ui(self) -> None:
        self._bulk_busy = False
        self._bulk_pending_update = None
        self.action_github_all.setEnabled(True)
        self.cards_home.update_all_button.setEnabled(True)
        self._github_progress_end()

    def _bulk_update_finished(self, result, problem) -> None:
        self._github_progress_end()
        if problem:
            self._bulk_finish_ui()
            QMessageBox.warning(self, "Обновления", str(problem))
            return
        updates = result["updates"]
        errors = result["errors"]
        current = result["current"]
        notes_blocked = [script for script, _ in updates
                         if Path(script).name.casefold() == "notes_app.py"
                         and (self._is_same_script_running(script) or choice_notes_running())]
        blocked_editor = set(notes_blocked)
        if self._editor_file_path and self.code_editor.document().isModified():
            blocked_editor.update(script for script, _ in updates
                                  if script == self._editor_file_path)
        ready = [(script, files) for script, files in updates
                 if script not in blocked_editor]
        running = [script for script, _ in ready if self._is_same_script_running(script)]
        info = (f"Проверено скриптов: {len(updates) + len(current) + len(errors)}\n"
                f"Актуальны (без скачивания кода): {len(current)}\n"
                f"Найдены обновления: {len(updates)}\n"
                f"Можно обновить: {len(ready)}")
        if blocked_editor:
            info += "\n\nПропущены: приложение работает или есть несохранённый редактор: " + ", ".join(
                Path(path).name for path in sorted(blocked_editor))
        if errors:
            info += "\n\nОшибки проверки:\n" + "\n".join(errors[:8])
        if not ready:
            self._github_show_result("Обновления не требуются или недоступны", "info")
            self._bulk_finish_ui()
            QMessageBox.information(self, "Обновить все скрипты с GitHub", info)
            return
        if running:
            info += ("\n\nРаботающие приложения будут остановлены перед заменой файлов "
                     "и запущены снова после завершения обновления. "
                     "Несохранённые данные в них могут быть потеряны.")
        info += "\n\nУстановить найденные обновления?"
        if QMessageBox.question(
                self, "Обновить все скрипты с GitHub", info,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) != QMessageBox.Yes:
            self._bulk_finish_ui()
            return

        if running:
            ids = list(dict.fromkeys(rid for script in running
                                     for rid in self._run_ids_for_script(script)))
            self._bulk_pending_update = (ready, running, current, errors)
            self._bulk_wait_checks = 0
            self._github_progress_begin("Останавливаю обновляемые приложения…")
            self._stop_run_ids(ids)
            QTimer.singleShot(400, self._bulk_install_pending)
        else:
            self._bulk_apply_updates(ready, [], current, errors)

    def _bulk_install_pending(self) -> None:
        pending = self._bulk_pending_update
        if pending is None:
            return
        ready, running, current, errors = pending
        if self._allow_quit:
            self._bulk_finish_ui()
            return
        self._bulk_wait_checks += 1
        if any(self._is_same_script_running(script) for script in running) and self._bulk_wait_checks < 40:
            QTimer.singleShot(400, self._bulk_install_pending)
            return
        self._bulk_pending_update = None
        self._bulk_apply_updates(ready, running, current, errors)

    def _bulk_apply_updates(self, ready, restart, current, check_errors) -> None:
        succeeded, failed = [], []
        self._github_progress_begin("Устанавливаю обновления скриптов…")
        try:
            for index, (script, files) in enumerate(ready, 1):
                label = Path(script).name
                self._github_progress_update(index - 1, len(ready),
                                             "Обновляю " + label)
                if self._is_same_script_running(script):
                    failed.append(label + ": процесс не завершился, файлы не заменены")
                    continue
                try:
                    if (self._editor_file_path == script
                            and self.code_editor.document().isModified()):
                        raise RuntimeError("Редактор содержит несохранённые изменения")
                    if Path(script).name.casefold() == "notes_app.py":
                        if choice_notes_running():
                            raise RuntimeError("Закрой NP Notes через трей до обновления")
                        notes_backup = choice_notes_make_backup(script)
                        self._append_output("> NP Notes: резервная копия: " + str(notes_backup))
                    _backup, count = choice_install_github_bundle(script, files)
                    if count:
                        succeeded.append(label)
                    if self._editor_file_path == script:
                        self._editor_load_file(script)
                except Exception as exc:
                    failed.append(label + ": " + str(exc))
            for script in restart:
                if self._is_same_script_running(script) or self._allow_quit:
                    continue
                try:
                    self._start_script_direct(script, clear_output=False)
                except Exception as exc:
                    failed.append(Path(script).name + ": не удалось перезапустить: " + str(exc))
        finally:
            self._bulk_finish_ui()

        self._github_show_result(
            f"Обновлено: {len(succeeded)}; актуально: {len(current)}; ошибок: {len(failed)}",
            "error" if failed or check_errors else "success")
        self._check_card_github_statuses(force=True)
        message = (f"Обновлено: {len(succeeded)}\n"
                   f"Уже актуальны (без загрузки): {len(current)}\n"
                   f"Ошибок установки: {len(failed)}")
        if succeeded:
            message += "\n\nНовые версии:\n" + "\n".join(succeeded)
        if restart:
            message += "\n\nЗапущенные перед обновлением приложения перезапущены, если завершились."
        if check_errors:
            message += "\n\nОшибки GitHub:\n" + "\n".join(check_errors[:8])
        if failed:
            message += "\n\nНе удалось обновить:\n" + "\n".join(failed)
        self._append_output("> GitHub: " + message.replace("\n", "; "))
        QMessageBox.information(self, "Обновить все скрипты с GitHub", message)

    def _github_configure_current(self) -> bool:
        script = self._current_script_path()
        if not script or not Path(script).is_file():
            QMessageBox.information(self, "GitHub", "Сначала выбери существующий скрипт.")
            return False
        saved = (self.settings.github_scripts or {}).get(script, {})
        dialog = ChoiceGitHubSettingsDialog(self, script, saved)
        if dialog.exec() != QDialog.Accepted:
            return False
        try:
            values = dialog.values()
        except ValueError as exc:
            QMessageBox.warning(self, "GitHub", str(exc))
            return False
        self.settings.github_scripts = self.settings.github_scripts or {}
        self.settings.github_scripts[script] = values
        self._save_settings()
        self._check_card_github_statuses(force=True)
        self._append_output("> GitHub: настройки сохранены для " + Path(script).name)
        return True

    def _github_start(self, operation: str) -> None:
        if self._planned_shutdown_active:
            QMessageBox.information(self, "GitHub", "Сначала отмени плановое завершение.")
            return
        if self._github_busy or self._self_update_busy or self._bulk_busy:
            QMessageBox.information(self, "GitHub", "Предыдущее действие ещё выполняется.")
            return
        script = self._current_script_path()
        if not script or not Path(script).is_file() or Path(script).suffix.lower() not in (".py", ".pyw"):
            QMessageBox.warning(self, "GitHub", "Выбери существующий скрипт .py или .pyw.")
            return
        if (self._editor_file_path == script and
                self.code_editor.toPlainText() != Path(script).read_text(encoding="utf-8", errors="replace")):
            QMessageBox.warning(self, "GitHub", "Во встроенном редакторе есть несохранённые изменения. Сначала нажми «Сохранить».")
            return
        config = (self.settings.github_scripts or {}).get(script)
        if not config:
            config = choice_known_github_source(script)
            self.settings.github_scripts = self.settings.github_scripts or {}
            self.settings.github_scripts[script] = config
            self._save_settings()
        if not config:
            if not self._github_configure_current():
                return
            config = (self.settings.github_scripts or {}).get(script)
        try:
            config = github_validate_config(config)
        except ValueError as exc:
            QMessageBox.warning(self, "GitHub", str(exc))
            return
        if not self._github_token:
            self._github_token = choice_token_read()
        if not self._github_token:
            token, ok = QInputDialog.getText(
                self, "GitHub · доступ", "Fine-grained токен GitHub (Contents: Read and write).\n"
                "Для скачивания публичного файла можно оставить поле пустым.\n"
                "Токен будет сохранён и защищён средствами Windows:", QLineEdit.Password)
            if not ok:
                return
            self._github_token = token.strip()
            if self._github_token and not choice_token_save(self._github_token):
                QMessageBox.warning(self, "GitHub", "Не удалось безопасно сохранить токен; потребуется повторный ввод.")
        if operation == "push" and choice_bundle_root(config, script):
            QMessageBox.warning(self, "GitHub · NP Notes",
                "Отправка одного notes_app.py запрещена: NP Notes состоит из пакета. "
                "Публикуй полный релиз через GitHub pull request.")
            return
        if operation == "push" and not self._github_token:
            QMessageBox.warning(self, "GitHub", "Для отправки нужен токен GitHub с правом Contents: Read and write.")
            return
        if operation == "push":
            if QMessageBox.question(self, "Отправка на GitHub",
                    "ОТПРАВИТЬ локальный скрипт на GitHub? Это НЕ загрузка обновления.\n\n"
                    + Path(script).name + " → " + config["owner"] + "/" + config["repo"]
                    + "/" + config["path"] + " (" + config["branch"] + ")\n\n"
                    "ВНИМАНИЕ: существующая версия GitHub будет заменена.\n"
                    "Для получения исправлений используй «Загрузить скрипт с GitHub».",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            if QMessageBox.warning(
                    self, "Последнее подтверждение отправки",
                    "Точно отправить файл на GitHub?\n\n"
                    + Path(script).name + " → " + config["owner"] + "/" + config["repo"]
                    + "/" + config["path"] + " (" + config["branch"] + ")\n\n"
                    "После отправки версия на GitHub может быть перезаписана.\n"
                    "Если ты хотел скачать обновление, нажми «Нет».",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No) != QMessageBox.Yes:
                return
        self._github_busy = True
        self._github_show_result("Проверяю " + Path(script).name + "…", "info")
        self._github_progress_begin("Соединяюсь с GitHub…")
        self.action_github_pull.setEnabled(False)
        self.action_github_push.setEnabled(False)
        self.statusBar().showMessage("GitHub: соединение…")
        self._append_output("> GitHub: " + ("скачивание " if operation == "pull" else "отправка ") + Path(script).name)
        threading.Thread(target=self._github_worker,
                         args=(operation, script, config, self._github_token), daemon=True).start()

    def _github_worker(self, operation, script, config, token):
        try:
            local_path = Path(script)
            if operation == "pull" and choice_bundle_root(config, script):
                bundle, stats = choice_notes_release_prepare(
                    script, config, token,
                    progress=lambda done, total, label: self._github_signal.progress.emit(done, total, label))
                unchanged = all(
                    (local_path.parent / relative).is_file()
                    and (local_path.parent / relative).read_bytes() == content
                    for relative, content in bundle.items())
                self._github_signal.finished.emit({
                    "operation": "pull", "script": script, "remote": config,
                    "data": bundle[local_path.name], "bundle": bundle,
                    "unchanged": unchanged, "stats": stats}, None)
                return
            self._github_signal.progress.emit(0, 0, "Получаю " + config["path"] + "…")
            remote = github_api_script(config, token)
            self._github_signal.progress.emit(1, 1, "Загружен " + Path(config["path"]).name)
            if operation == "pull":
                payload = remote["content"]
                compile(payload.decode("utf-8-sig"), script, "exec", dont_inherit=True)
                bundle = choice_fetch_github_bundle(
                    config, token, script, payload,
                    progress=lambda done, total, label: self._github_signal.progress.emit(done, total, label))
                if bundle:
                    unchanged = all(
                        (local_path.parent / relative).is_file()
                        and (local_path.parent / relative).read_bytes() == content
                        for relative, content in bundle.items())
                else:
                    unchanged = hashlib.sha256(local_path.read_bytes()).digest() == hashlib.sha256(payload).digest()
                self._github_signal.finished.emit({
                    "operation": "pull", "script": script, "remote": config,
                    "data": payload, "bundle": bundle, "unchanged": unchanged}, None)
                return
            content = local_path.read_bytes()
            if len(content) > 8_000_000:
                raise ValueError("Скрипт превышает лимит 8 МБ")
            compile(content.decode("utf-8-sig"), script, "exec", dont_inherit=True)
            if hashlib.sha256(remote["content"]).digest() == hashlib.sha256(content).digest():
                self._github_signal.finished.emit({"operation": "push", "unchanged": True,
                                                  "script": script}, None)
                return
            self._github_signal.progress.emit(0, 0, "Отправляю " + Path(script).name + "…")
            result = github_api_script(config, token, updated=content, old_sha=remote["sha"])
            self._github_signal.progress.emit(1, 1, "Файл отправлен на GitHub")
            self._github_signal.finished.emit({"operation": "push", "script": script,
                                              "commit": result["commit"]}, None)
        except Exception as exc:
            self._github_signal.finished.emit(None, str(exc))

    def _github_finished(self, result, problem) -> None:
        self._github_progress_end()
        self._github_busy = False
        self.action_github_pull.setEnabled(True)
        self.action_github_push.setEnabled(True)
        self._update_toolbar_selection()
        if problem:
            if "нет доступа" in str(problem).lower():
                # Сохранённый токен отозван или без прав — спросим новый в следующий раз.
                self._github_token = ""
                choice_token_clear()
            self._append_error("! GitHub: " + problem)
            self._github_show_result("Ошибка проверки или загрузки: " + str(problem), "error")
            QMessageBox.warning(self, "GitHub · ошибка", problem)
            self.statusBar().showMessage("GitHub: ошибка", 5000)
            return
        script = result["script"]
        if result.get("unchanged", False):
            stats = result.get("stats") or {}
            if stats.get("checked"):
                checked = stats["checked"]
                downloaded = stats.get("downloaded", 0)
                message = (f"{Path(script).name}: проверено {checked} файлов, "
                           f"скачано {downloaded}, обновлено 0. "
                           "Установлена актуальная версия.")
                dialog = (f"{Path(script).name}\n\nПроверено файлов: {checked}\n"
                          f"Скачано файлов: {downloaded}\nОбновлено файлов: 0\n\n"
                          "Обновление не требуется: все файлы совпадают с GitHub.")
            else:
                message = f"{Path(script).name}: изменений нет, версия актуальна."
                dialog = f"{Path(script).name}\n\nОбновление не требуется: файл актуален."
            self._append_output("> GitHub: " + message)
            self._github_show_result(message)
            self._check_card_github_statuses(force=True)
            self.statusBar().showMessage("GitHub: " + message, 7000)
            QMessageBox.information(self, "GitHub · Проверка завершена", dialog)
            return
        if result["operation"] == "pull":
            bundle = result.get("bundle")
            if bundle:
                changed_count = sum(
                    not (Path(script).parent / relative).is_file()
                    or (Path(script).parent / relative).read_bytes() != content
                    for relative, content in bundle.items())
                question = ("Обновить приложение целиком из GitHub?\n\n"
                            + Path(script).name + " и пакет noteapp\n"
                            + "Всего файлов: " + str(len(bundle)) + "\n"
                            + "Будут заменены или добавлены: " + str(changed_count)
                            + "\n\nЕсли приложение работает, Choice остановит его и снова запустит после обновления.\n"
                            + "Сохрани изменения в приложении до подтверждения.\n"
                            + "Choice проверит файлы, сделает резервную копию и при ошибке выполнит откат.\n"
                            + "Личные заметки и настройки не удаляются.")
            else:
                question = ("Заменить локальный файл версией из GitHub?\n\n" + script
                            + "\n\nЕсли скрипт запущен, Choice остановит его и снова запустит после обновления.\n"
                            + "Сохрани несохранённые данные до подтверждения.\n"
                            "Перед заменой Choice создаст резервную копию.")
            if QMessageBox.question(self, "Обновление с GitHub", question,
                                    QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.Yes) != QMessageBox.Yes:
                self._github_show_result(
                    Path(script).name + ": обновление отменено; локальные файлы не изменены.",
                    "info")
                return
            if (self._editor_file_path == script and self.code_editor.document().isModified()):
                self._github_show_result("Редактор содержит несохранённые изменения; обновление отменено.", "info")
                QMessageBox.information(self, "GitHub", "Сохрани изменения в редакторе и повтори обновление.")
                return
            if (Path(script).name.casefold() == "notes_app.py" and
                    (self._is_same_script_running(script) or choice_notes_running())):
                self._github_show_result("Закрой NP Notes через трей до обновления.", "info")
                QMessageBox.information(self, "GitHub · NP Notes",
                                        "Закрой NP Notes через трей. Файлы не изменены.")
                return
            if self._is_same_script_running(script):
                ids = self._run_ids_for_script(script)
                if not ids:
                    self._github_show_result(
                        Path(script).name + ": процесс не найден для остановки.", "error")
                    QMessageBox.warning(self, "GitHub",
                                        "Choice не смог определить процесс для безопасного обновления.")
                    return
                self._github_busy = True
                self._github_pending_update = result
                self._github_stop_wait_checks = 0
                self.action_github_pull.setEnabled(False)
                self.action_github_push.setEnabled(False)
                self._github_progress_begin("Останавливаю " + Path(script).name + "…")
                self._append_output("> GitHub: автоматически останавливаю " + Path(script).name)
                self._stop_run_ids(ids)
                # Даём завершиться и дочерним процессам после штатного таймера остановки.
                QTimer.singleShot(2800, self._github_install_pending)
                return
            self._github_install_ready(result)
            return
        else:
            commit = result.get("commit") or "не указан"
            self._append_output("> GitHub: отправлено. Коммит: " + commit)
            self._github_show_result(Path(script).name + ": отправлено в GitHub. Коммит: " + commit)
            self._check_card_github_statuses(force=True)
            QMessageBox.information(self, "GitHub", "Скрипт отправлен.\nКоммит: " + commit)
        self.statusBar().showMessage("GitHub: операция завершена", 5000)

    def _github_install_pending(self) -> None:
        """Ожидает завершения обновляемого процесса перед заменой файлов."""
        result = self._github_pending_update
        if result is None:
            return
        script = result["script"]
        if self._allow_quit:
            self._github_pending_update = None
            self._github_busy = False
            self._github_progress_end()
            return
        if self._is_same_script_running(script):
            self._github_stop_wait_checks += 1
            if self._github_stop_wait_checks < 40:
                QTimer.singleShot(400, self._github_install_pending)
                return
            self._github_pending_update = None
            self._github_busy = False
            self._github_progress_end()
            self._update_toolbar_selection()
            message = Path(script).name + ": процесс не завершился, файлы не заменены."
            self._github_show_result(message, "error")
            QMessageBox.warning(self, "GitHub · обновление отменено", message)
            return
        self._github_pending_update = None
        self._github_progress_end()
        try:
            self._github_install_ready(result, restart=True)
        finally:
            self._github_busy = False
            self._update_toolbar_selection()

    def _github_install_ready(self, result: dict, *, restart: bool = False) -> None:
        """Устанавливает загруженные файлы и восстанавливает прежний запуск."""
        script = result["script"]
        path = Path(script)
        bundle = result.get("bundle")
        if self._is_same_script_running(script):
            message = path.name + ": процесс не завершился, файлы не заменены."
            self._github_show_result(message, "error")
            QMessageBox.warning(self, "GitHub", message)
            return
        try:
            import tempfile
            try:
                if self._editor_file_path == script and self.code_editor.document().isModified():
                    raise RuntimeError("Редактор содержит несохранённые изменения; файл не заменён")
                if bundle:
                    if path.name.casefold() == "notes_app.py":
                        if choice_notes_running():
                            raise RuntimeError("Закрой NP Notes через трей до обновления")
                        notes_backup = choice_notes_make_backup(script)
                        self._append_output("> NP Notes: резервная копия: " + str(notes_backup))
                    backup, changed = choice_install_github_bundle(script, bundle)
                    self._append_output(
                        "> GitHub: пакет " + path.name + " обновлён; файлов: "
                        + str(changed) + "; копия: " + str(backup))
                    if self._editor_file_path == script:
                        self._editor_load_file(script)
                    self._update_script_preview()
                    stats = result.get("stats") or {}
                    checked = stats.get("checked", len(bundle))
                    downloaded = stats.get("downloaded", len(bundle))
                    self._github_show_result(
                        f"{path.name}: проверено {checked} файлов, скачано {downloaded}, "
                        f"обновлено {changed}. Обновление установлено.")
                    self._check_card_github_statuses(force=True)
                    if not restart:
                        QMessageBox.information(
                            self, "GitHub", "Приложение обновлено целиком.\n"
                            + "Проверено файлов: " + str(checked)
                            + "\nСкачано файлов: " + str(downloaded)
                            + "\nОбновлено файлов: " + str(changed)
                            + "\nРезервная копия: " + str(backup)
                            + "\n\nМожно запускать приложение.")
                    self.statusBar().showMessage("GitHub: пакет обновлён", 5000)
                    return
                backup_dir = path.parent / ".choice_backups"
                backup_dir.mkdir(parents=True, exist_ok=True)
                import datetime
                stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                backup = backup_dir / (path.name + "." + stamp + ".bak")
                shutil.copy2(path, backup)
                with tempfile.NamedTemporaryFile(mode="wb", dir=str(path.parent),
                                                 prefix=".choice_git_", suffix=".tmp",
                                                 delete=False) as out:
                    temp_path = Path(out.name)
                    out.write(result["data"])
                try:
                    os.replace(temp_path, path)
                finally:
                    temp_path.unlink(missing_ok=True)
                self._append_output("> GitHub: обновлён " + script + "; копия: " + str(backup))
                if self._editor_file_path == script:
                    self._editor_load_file(script)
                self._update_script_preview()
                self._github_show_result(path.name + ": файл обновлён из GitHub.")
                self._check_card_github_statuses(force=True)
                if not restart:
                    QMessageBox.information(self, "GitHub", "Скрипт обновлён.\nРезервная копия:\n" + str(backup))
            except Exception as exc:
                self._append_error("! GitHub: " + str(exc))
                self._github_show_result(
                    Path(script).name + ": ошибка установки — " + str(exc), "error")
                QMessageBox.warning(self, "GitHub", "Не удалось обновить файл: " + str(exc))
        finally:
            if restart and not self._allow_quit:
                try:
                    self._append_output("> GitHub: запускаю обратно " + path.name)
                    self._start_script_direct(script, clear_output=False)
                except Exception as exc:
                    self._append_error("! GitHub: не удалось перезапустить " + path.name + ": " + str(exc))
                    QMessageBox.warning(self, "GitHub",
                                        "Повторный запуск приложения не удался: " + str(exc))

    # ------------------------------------------------------------
    # Иконки скриптов
    # ------------------------------------------------------------
    def _pick_icon_for_current_script(self) -> None:
        script = (self._current_script_path() or "").strip()
        if not script:
            QMessageBox.information(self, "Иконка", "Скрипт не выбран.")
            return

        self.settings.per_script_icon = self.settings.per_script_icon or {}
        previous = (self.settings.per_script_icon.get(script, "") or "").strip()
        icon_cache_dir = app_folder() / DATA_DIRNAME / "choice_icons"
        start_dir = (
            str(Path(previous).parent)
            if previous and Path(previous).is_file()
            and Path(previous).parent != icon_cache_dir
            else str(Path(script).resolve().parent)
        )
        path, _ = QFileDialog.getOpenFileName(
            self, "Выбери иконку для скрипта", start_dir,
            "Изображения и иконки (*.ico *.png *.jpg *.jpeg *.bmp *.gif *.webp *.svg);;"
            "Иконки программ (*.exe *.dll);;Все файлы (*)",
        )
        if not path:
            return
        try:
            saved_icon = choice_save_custom_icon(script, path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Иконка", "Не удалось установить иконку:\n" + str(exc))
            return

        self.settings.per_script_icon[script] = str(saved_icon)
        try:
            self._save_settings()
            if ((Settings.load(config_file()).per_script_icon or {}).get(script) or "") != str(saved_icon):
                raise OSError("Настройки Choice не сохранили путь к иконке.")
        except Exception as exc:
            if previous:
                self.settings.per_script_icon[script] = previous
            else:
                self.settings.per_script_icon.pop(script, None)
            QMessageBox.warning(self, "Иконка", "Не удалось сохранить настройку:\n" + str(exc))
            return
        self._refresh_home_cards(force=True)
        self.statusBar().showMessage(f"Иконка установлена: {Path(path).name}", 4000)

    def _clear_icon_for_current_script(self) -> None:
        script = (self._current_script_path() or "").strip()
        if not script:
            QMessageBox.information(self, "Иконка", "Скрипт не выбран.")
            return
        mapping = self.settings.per_script_icon or {}
        if script not in mapping:
            self.statusBar().showMessage("Иконка для скрипта не задана", 2500)
            return
        previous = mapping.pop(script)
        self.settings.per_script_icon = mapping
        try:
            self._save_settings()
            if script in (Settings.load(config_file()).per_script_icon or {}):
                raise OSError("Не удалось сохранить сброс иконки.")
        except Exception as exc:
            mapping[script] = previous
            QMessageBox.warning(self, "Иконка", "Не удалось сбросить иконку:\n" + str(exc))
            return
        self._refresh_home_cards(force=True)
        self.statusBar().showMessage("Иконка для скрипта сброшена", 3000)

    def _icon_for_script(self, script: str) -> Optional[str]:
        script = (script or "").strip()
        if not script:
            return None
        raw = ((self.settings.per_script_icon or {}).get(script, "") or "").strip()
        if not raw:
            return None
        path = Path(raw)
        if not path.is_file():
            return None
        if path.suffix.casefold() == ".png":
            ico = path.with_suffix(".ico")
            if ico.is_file():
                return str(ico)
            try:
                return str(choice_windows_ico_for_png(path))
            except (ValueError, OSError):
                return None
        return str(path)

    # ------------------------------------------------------------
    # Превью / статус
    # ------------------------------------------------------------
    def _current_script_path(self) -> str:
        return (self.settings.last_script_path or "").strip()

    def _update_script_preview(self) -> None:
        script = self._current_script_path()
        if not script:
            self._set_status_no_script()
            return
        p = Path(script)
        exists = p.exists()
        size = "—"
        if exists:
            try:
                size = f"{p.stat().st_size} байт"
            except Exception:
                size = "—"

        tags = self._tags_for_script(script)
        tags_str = ", ".join(tags) if tags else "—"
        hk = ((self.settings.per_script_hotkey or {}).get(script, "") or "").strip()
        wd_enabled = "✅" if self._is_watchdog_enabled(script) else "—"

        info = (
            f"Файл: {p.name}\nПуть: "
            f"{p}\nСтатус: "
            f"{'найден' if exists else 'НЕ НАЙДЕН'}\nРазмер: "
            f"{size}\nТеги: "
            f"{tags_str}\nХоткей: "
            f"{hk or '—'}\nWatchdog: "
            f"{wd_enabled}"
        )
        self.script_info_label.setText(info)
        self.statusBar().showMessage("", 1)
        self._update_star_button()
        self.preview_button.setEnabled(True)
        self.run_button.setEnabled(not self._planned_shutdown_active)
        self.action_run.setEnabled(not self._planned_shutdown_active)
        self._update_toolbar_selection()

    def _set_status_no_script(self) -> None:
        self.preview_button.setEnabled(False)
        self.run_button.setEnabled(not self._planned_shutdown_active)
        self.action_run.setEnabled(not self._planned_shutdown_active)
        self._update_toolbar_selection()

    def _copy_preview(self) -> None:
        cmd = self._build_command_string()
        QApplication.clipboard().setText(cmd)
        self.statusBar().showMessage("Команда скопирована в буфер обмена", 3000)

    def _build_command_string(self) -> str:
        py = (self.python_field.text() or "").strip()
        script = (self._current_script_path() or "").strip()
        args = split_command_line(self.args_field.text())
        parts = [p for p in [py, script] + args if p]
        if running_on_windows():
            return subprocess.list2cmdline(parts)
        return " ".join(shlex.quote(p) for p in parts)

    def _validate_before_run(self) -> tuple[bool, str]:
        py = (self.python_field.text() or "").strip()
        script = (self._current_script_path() or "").strip()
        if not script:
            return False, "Не выбран скрипт для запуска."
        if not Path(script).exists():
            return False, f"Скрипт не найден: {script}"
        if not py:
            return False, "Не указан интерпретатор Python."
        if py.lower() in ("python", "python.exe"):
            if not shutil.which(py):
                return False, f"Python не найден в PATH: {py}"
        elif not Path(py).exists():
            return False, f"Интерпретатор Python не найден: {py}"
        workdir = (self.workdir_field.text() or "").strip()
        if workdir and not Path(workdir).exists():
            return False, f"Рабочая папка не найдена: {workdir}"
        if workdir and not Path(workdir).is_dir():
            return False, f"Рабочая папка не является директорией: {workdir}"
        return True, ""

    def _parse_env_editor(self) -> dict[str, str]:
        text = self.env_editor.toPlainText().strip()
        env = {}
        if not text:
            return env
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.lower().startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            if not k:
                continue
            if len(v) >= 2 and (v[0] == v[-1] == '"' or v[0] == v[-1] == "'"):
                v = v[1:-1]
            env[k] = v
        return env

    # ------------------------------------------------------------
    # Запуск / остановка
    # ------------------------------------------------------------
    def run_script(self) -> None:
        if self._allow_quit or self._planned_shutdown_active:
            self.statusBar().showMessage("Запуск заблокирован: Choice завершает работу.", 5000)
            return
        ok, msg = self._validate_before_run()
        if not ok:
            QMessageBox.warning(self, "Ошибка", msg)
            return

        py = (self.python_field.text() or "").strip()
        script = (self._current_script_path() or "").strip()

        if self._is_same_script_running(script):
            QMessageBox.information(self, "Запуск", "Этот скрипт уже запущен.")
            return
        py = program_for_script(script, py)

        args = split_command_line(self.args_field.text())
        workdir = (self.workdir_field.text() or "").strip()
        if not workdir:
            workdir = str(Path(script).resolve().parent)

        if self.clear_checkbox.isChecked():
            self._clear_output_texts()

        self._append_output(f"> {time.strftime('%Y-%m-%d %H:%M:%S')}")
        self._append_output(f"> Python: {py}")
        self._append_output(f"> Script: {script}")
        self._append_output(f"> Args: {args if args else '—'}")
        self._append_output(f"> Workdir: {workdir if workdir else '—'}")
        self._append_output("")

        self.proc_counter += 1
        rid = self.proc_counter

        p = QProcess(self)
        p.setProcessChannelMode(QProcess.SeparateChannels)
        p.setInputChannelMode(QProcess.ManagedInputChannel)
        if workdir:
            p.setWorkingDirectory(workdir)

        p.readyReadStandardOutput.connect(partial(self._on_stdout, rid))
        p.readyReadStandardError.connect(partial(self._on_stderr, rid))
        p.started.connect(partial(self._on_process_started, rid))
        p.finished.connect(partial(self._on_finished, rid))
        p.errorOccurred.connect(partial(self._on_error, rid))

        env = QProcessEnvironment.systemEnvironment()
        env.insert("LAUNCHER_ROOT", str(app_folder()))
        env.insert("CHOICE_PID", str(os.getpid()))  # скрипт может закрыться вместе с Choice
        health_key = uuid.uuid4().hex if supported_probe(script) else ""
        if health_key:
            env.insert("CHOICE_HEALTH_FILE", str(heartbeat_file(app_folder(), script)))
            env.insert("CHOICE_HEALTH_KEY", health_key)
        if is_portable_python(py):
            apply_portable_env(env)
        output_encoding = choice_prepare_process_output(env, self._parse_env_editor())
        p.setProcessEnvironment(env)

        self.processes[rid] = p
        self.proc_start_time[rid] = time.time()
        self.proc_info[rid] = {"script": script, "py": py, "args": args, "workdir": workdir,
                               "output_encoding": output_encoding, "health_key": health_key}
        health = self.settings.process_health or {}
        entry = health.setdefault(script, {})
        entry["starts"] = int(entry.get("starts", 0)) + 1
        self.settings.process_health = health

        item = QListWidgetItem(Path(script).name)
        item.setData(Qt.UserRole, rid)
        item.setToolTip(script)
        self.running_list.insertItem(0, item)
        self._renumber_running_items()

        p.start(py, ["-u", script] + args)

        self.settings.per_script_workdir = self.settings.per_script_workdir or {}
        self.settings.per_script_workdir[script] = workdir
        self.settings.recent_runs = self.settings.recent_runs or []
        self.settings.recent_runs.insert(0, {
            "script": script,
            "args": self.args_field.text(),
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "workdir": workdir,
            "py": py,
        })
        self.settings.recent_runs = self.settings.recent_runs[:30]

        self._update_stop_enabled()
        self.statusBar().showMessage("Запуск процесса…", 3000)
        self._save_settings()
        self._refresh_recent_list()

    def _set_running_ui(self, running: bool) -> None:
        self.run_button.setEnabled(not self._planned_shutdown_active)
        self.action_run.setEnabled(not self._planned_shutdown_active)
        self._update_stop_enabled()

    def stop_script(self) -> None:
        ids = self._selected_run_ids()
        if not ids:
            QMessageBox.information(
                self, "Остановить",
                "Выбери запущенную карточку или процесс в списке 'Запущенные процессы'.",
            )
            return
        self._stop_run_ids(ids)

    def _stop_run_ids(self, ids: list[int]) -> None:
        self._append_output("\n> Stop requested: " + ", ".join(f"#{i}" for i in ids))
        pids = {}
        families = {}
        for rid in ids:
            p = self.processes.get(rid)
            if not p or p.state() == QProcess.NotRunning:
                continue
            pid = p.processId()
            if pid:
                pids[rid] = pid
                families[rid] = self._own_family(pid)
            self._manually_stopped.add(rid)
            try:
                p.write(b"\x03")
            except Exception:
                pass
            p.terminate()
        QTimer.singleShot(2600, lambda: self._kill_still_running(ids, pids, families))
        self._update_stop_enabled()

    def _kill_still_running(self, ids: list[int], pids: dict[int, int] | None = None,
                            families: dict[int, list] | None = None) -> None:
        for rid in ids:
            p = self.processes.get(rid)
            if p and p.state() != QProcess.NotRunning:
                pid = (pids or {}).get(rid)
                if pid:
                    self._kill_process_tree(pid)
                p.kill()
        for family in (families or {}).values():
            self._kill_family(family)

    def _own_family(self, pid: int) -> list:
        """Потомки процесса, запущенные из папки лаунчера (воркер Punto, ffmpeg из Data).

        Чужие программы, открытые из скрипта (Word, браузер, Проводник), сюда
        не входят — закрытие Choice их не трогает. Список берётся заранее:
        после смерти родителя его потомков уже не найти.
        """
        if not HAS_PSUTIL or not pid:
            return []
        root = os.path.normcase(str(app_folder())) + os.sep
        out = []
        try:
            for child in psutil.Process(pid).children(recursive=True):
                try:
                    if os.path.normcase(child.exe() or "").startswith(root):
                        out.append(child)
                except (psutil.Error, OSError):
                    continue
        except (psutil.Error, OSError):
            pass
        return out

    @staticmethod
    def _kill_family(family: list) -> None:
        for child in family:
            try:
                if child.is_running():  # psutil сверяет время запуска — чужой PID не заденет
                    child.kill()
            except Exception:
                pass

    def _kill_process_tree(self, pid: int) -> None:
        """Убивает процесс и его потомков из папки лаунчера (нужно для скриптов с воркерами)."""
        if not pid:
            return
        if HAS_PSUTIL:
            family = self._own_family(pid)
            try:
                psutil.Process(pid).kill()
            except Exception:
                pass
            self._kill_family(family)
        elif running_on_windows():
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    capture_output=True, creationflags=0x08000000,  # CREATE_NO_WINDOW
                )
            except Exception:
                pass

    def _shutdown_processes(self) -> None:
        """Закрыть всё, что запущено из Choice, вместе с воркерами.

        Сначала всем сразу просьба закрыться, общее ожидание до 3 с (а не по 3 с
        на каждый процесс), затем принудительно.
        """
        running = []
        for rid, p in list(self.processes.items()):
            if not p:
                continue
            for sig in ("readyReadStandardOutput", "readyReadStandardError", "finished", "errorOccurred"):
                try:
                    getattr(p, sig).disconnect()
                except Exception:
                    pass
            try:
                if p.state() != QProcess.NotRunning:
                    pid = int(p.processId())
                    running.append((p, pid, self._own_family(pid)))
                    p.terminate()
            except Exception:
                pass

        deadline = time.time() + 3.0
        for p, pid, family in running:
            try:
                left = max(0, int((deadline - time.time()) * 1000))
                if not p.waitForFinished(left):
                    self._kill_process_tree(pid)
                    p.kill()
                    p.waitForFinished(1000)
            except Exception:
                pass
            self._kill_family(family)

        for p in list(self.processes.values()):
            try:
                p.deleteLater()
            except Exception:
                pass
        self.processes.clear()
        self.proc_start_time.clear()
        self.proc_info.clear()
        self._pending_restarts.clear()
        self._psutil_procs.clear()
        self._output_decoders.clear()
        self._stderr_line_buffers.clear()

    # ------------------------------------------------------------
    # Вывод процессов
    # ------------------------------------------------------------
    def _on_process_started(self, rid: int) -> None:
        p = self.processes.get(rid)
        if p is None:
            return
        pid = int(p.processId())
        self._update_run_item_title(rid, pid)
        if rid in self.proc_info:
            self.proc_info[rid]["pid"] = pid
        shutdown_manager = getattr(self, "_choice_shutdown", None)
        if shutdown_manager is not None and shutdown_manager.active:
            shutdown_manager.observe_process(rid)
        self._update_stop_enabled()
        self._refresh_home_cards()
        self.statusBar().showMessage("Процесс запущен: "
                                     + Path(self.proc_info.get(rid, {}).get("script", "")).name, 3000)

    def _decode_process_output(self, rid: int, channel: str, payload: bytes,
                               final: bool = False) -> str:
        key = (rid, channel)
        decoder = self._output_decoders.get(key)
        if decoder is None:
            encoding = self.proc_info.get(rid, {}).get("output_encoding", "utf-8")
            decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
            self._output_decoders[key] = decoder
        text = decoder.decode(payload, final=final)
        if final:
            self._output_decoders.pop(key, None)
        return text

    def _route_stderr_line(self, rid: int, line: str) -> None:
        prefix = self._proc_prefix(rid)
        message = f"{prefix} {line}" if line else prefix
        if choice_is_informational_stderr(line):
            self._append_output(message)
            return
        self._append_error(message)
        try:
            if self.output_tabs.count() >= 2:
                keywords = ("traceback", "error", "exception", "fatal", "критическ")
                if any(word in line.lower() for word in keywords):
                    self.output_tabs.setCurrentIndex(1)
        except Exception:
            pass

    def _show_process_output(self, rid: int, channel: str, text: str) -> None:
        if not text:
            return
        if channel == "stdout":
            prefix = self._proc_prefix(rid)
            for line in text.splitlines():
                self._append_output(f"{prefix} {line}" if line else prefix)
            return
        pending = self._stderr_line_buffers.get(rid, "") + text
        lines = pending.split("\n")
        self._stderr_line_buffers[rid] = lines.pop()
        for line in lines:
            self._route_stderr_line(rid, line.rstrip("\r"))
        if len(self._stderr_line_buffers[rid]) > 65536:
            self._route_stderr_line(rid, self._stderr_line_buffers.pop(rid))

    def _on_stdout(self, rid: int) -> None:
        p = self.processes.get(rid)
        if p is None:
            return
        text = self._decode_process_output(rid, "stdout", bytes(p.readAllStandardOutput()))
        self._show_process_output(rid, "stdout", text)

    def _on_stderr(self, rid: int) -> None:
        p = self.processes.get(rid)
        if p is None:
            return
        text = self._decode_process_output(rid, "stderr", bytes(p.readAllStandardError()))
        self._show_process_output(rid, "stderr", text)

    def _flush_process_output(self, rid: int) -> None:
        p = self.processes.get(rid)
        if p is not None:
            self._on_stdout(rid)
            self._on_stderr(rid)
        for channel in ("stdout", "stderr"):
            if (rid, channel) in self._output_decoders:
                rest = self._decode_process_output(rid, channel, b"", final=True)
                self._show_process_output(rid, channel, rest)
        pending = self._stderr_line_buffers.pop(rid, "")
        if pending:
            self._route_stderr_line(rid, pending.rstrip("\r"))

    def _on_finished(self, rid: int, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        self._flush_process_output(rid)
        was_stopped = rid in self._manually_stopped
        self._manually_stopped.discard(rid)

        if was_stopped:
            status = "Stopped"
        else:
            status = "NormalExit" if exit_status == QProcess.NormalExit else "CrashExit"

        dur = ""
        t0 = self.proc_start_time.get(rid)
        if t0 is not None:
            try:
                dur = f", duration={time.time() - t0:.2f}s"
            except Exception:
                dur = ""

        dn = self._display_no_for_rid(rid)
        script = (self.proc_info.get(rid, {}).get("script") or "").strip()
        script_name = Path(script).name if script else "process"
        if script:
            health = self.settings.process_health or {}
            entry = health.setdefault(script, {})
            entry["last_code"] = exit_code
            entry["last_exit"] = time.strftime("%Y-%m-%d %H:%M:%S")
            if not was_stopped and (exit_code != 0 or exit_status != QProcess.NormalExit):
                entry["crashes"] = int(entry.get("crashes", 0)) + 1
            self.settings.process_health = health
            self._save_debounce.start(350)
            self._refresh_home_cards()

        self._append_output(f"\n[#{dn}] Finished ({script_name}): exit_code={exit_code}, status={status}{dur}")
        self.statusBar().showMessage(f"Завершено #{dn} ({script_name}): {status}, code={exit_code}", 5000)

        # Уведомление в трей
        if was_stopped:
            self._tray_notify(
                f"Остановлено: {script_name}",
                "Процесс остановлен пользователем",
                QSystemTrayIcon.Information,
            )
        elif exit_code != 0 or exit_status != QProcess.NormalExit:
            self._tray_notify(
                f"Скрипт упал: {script_name}",
                f"Код выхода: {exit_code}, статус: {status}",
                QSystemTrayIcon.Critical,
            )
        else:
            elapsed = ""
            if t0:
                elapsed = f" ({fmt_duration(time.time() - t0)})"
            self._tray_notify(
                f"Завершено: {script_name}",
                f"Код: {exit_code}{elapsed}",
                QSystemTrayIcon.Information,
            )

        shutdown_manager = getattr(self, "_choice_shutdown", None)
        if shutdown_manager is not None:
            shutdown_manager.process_finished(rid)
        self._remove_run_item(rid)
        restart = self._pending_restarts.pop(rid, None)
        if restart and not self._allow_quit and not self._planned_shutdown_active:
            QTimer.singleShot(350, lambda path=restart: self._start_script_direct(
                path, clear_output=False))

        # Ограничение циклических падений: не более пяти за пять минут.
        if script and not was_stopped and not self._planned_shutdown_active and self._is_watchdog_enabled(script):
            if exit_code == 0 and exit_status == QProcess.NormalExit:
                self._watchdog_failures.pop(script, None)
            else:
                now = time.monotonic()
                history = [t for t in self._watchdog_failures.get(script, []) if now - t < 300]
                history.append(now)
                self._watchdog_failures[script] = history
                if len(history) >= 5:
                    self._append_error(
                        f"Watchdog: {script_name} завершался с ошибкой пять раз за пять минут; "
                        "автоперезапуск приостановлен.")
                    self._tray_notify("Watchdog: остановлен " + script_name,
                                      "Пять сбоев за пять минут", QSystemTrayIcon.Critical)
                else:
                    delay = min(60, 2 ** len(history))
                    self._append_output(
                        f"Watchdog: {script_name}, сбой {len(history)}/5, "
                        f"повтор через {delay} с")
                    QTimer.singleShot(delay * 1000,
                        lambda name=script: (
                            self._start_script_direct(name, clear_output=False)
                            if not self._allow_quit and not self._planned_shutdown_active and not self._is_same_script_running(name)
                            and self._is_watchdog_enabled(name) else None))

    def _on_error(self, rid: int, err: QProcess.ProcessError) -> None:
        dn = self._display_no_for_rid(rid)
        script = (self.proc_info.get(rid, {}).get("script") or "").strip()
        script_name = Path(script).name if script else "process"
        p = self.processes.get(rid)
        s = ""
        if p and p.state() != QProcess.NotRunning:
            try:
                s = p.errorString()
            except RuntimeError:
                s = ""
        self._append_error(f"\n[#{dn}] ProcessError ({script_name}): {err} {':: ' + s if s else ''}")
        try:
            self.statusBar().showMessage(f"Ошибка процесса #{dn} ({script_name}): {err}", 5000)
        except Exception:
            pass
        if err == QProcess.FailedToStart:
            self._remove_run_item(rid)
            self._renumber_running_items()

    def _append_output(self, text: str) -> None:
        if not text:
            return
        try:
            self.output_text.appendPlainText(text.rstrip("\n"))
        except RuntimeError:
            return
        # Ограничиваем размер лога
        if self.output_text.blockCount() > MAX_LOG_LINES:
            c = self.output_text.textCursor()
            c.movePosition(QTextCursor.Start)
            c.movePosition(QTextCursor.Down, QTextCursor.KeepAnchor,
                           self.output_text.blockCount() - MAX_LOG_LINES)
            c.removeSelectedText()
            c.deleteChar()
        if self.autoscroll_checkbox.isChecked():
            self._scroll_to_bottom(self.output_text)

    def _scroll_to_bottom(self, text_edit: QPlainTextEdit) -> None:
        try:
            scrollbar = text_edit.verticalScrollBar()
            if scrollbar:
                scrollbar.setValue(scrollbar.maximum())
        except Exception:
            return

    def _ensure_list_min_rows(self, lw: QListWidget, min_rows: int) -> None:
        if min_rows <= 0:
            return
        try:
            row_h = lw.sizeHintForRow(0)
        except Exception:
            row_h = -1
        if row_h is None or row_h <= 0:
            try:
                row_h = lw.fontMetrics().height() + 10
            except Exception:
                row_h = 24
        try:
            frame = lw.frameWidth() * 2
        except Exception:
            frame = 0
        try:
            margins = lw.contentsMargins()
            extra = margins.top() + margins.bottom()
        except Exception:
            extra = 0
        lw.setMinimumHeight(frame + extra + row_h * min_rows)

    def _append_error(self, text: str) -> None:
        if not text:
            return
        has_err_tab = False
        try:
            has_err_tab = self.output_tabs.count() >= 2
        except Exception:
            pass
        target = self.error_text if has_err_tab else None
        if target:
            try:
                target.appendPlainText(text.rstrip("\n"))
            except RuntimeError:
                return
            if self.autoscroll_checkbox.isChecked():
                self._scroll_to_bottom(target)
        else:
            try:
                self.output_text.appendPlainText(("STDERR: " + text).rstrip("\n"))
            except RuntimeError:
                return
            if self.autoscroll_checkbox.isChecked():
                self._scroll_to_bottom(self.output_text)

    def _clear_output_texts(self) -> None:
        self.output_text.clear()
        self.error_text.clear()

    def _clear_output_clicked(self) -> None:
        self._clear_output_texts()
        self.statusBar().showMessage("Вывод очищен", 2000)

    # ------------------------------------------------------------
    # Настройки
    # ------------------------------------------------------------
    def _save_settings(self) -> None:
        self.settings.python_executable = (self.python_field.text() or "").strip()
        self.settings.scripts_folder = (self.folder_field.text() or "").strip()
        self.settings.last_script_path = (self.settings.last_script_path or "").strip()
        self.settings.last_arguments = self.args_field.text()
        self.settings.last_workdir = (self.workdir_field.text() or "").strip()
        self.settings.scan_subfolders = self.scan_checkbox.isChecked()
        self.settings.clear_output_on_start = self.clear_checkbox.isChecked()
        self.settings.autoscroll_output = self.autoscroll_checkbox.isChecked()
        self.settings.env_text = self.env_editor.toPlainText()
        try:
            self.settings.save(config_file())
        except Exception:
            return

    def _save_autoscroll(self) -> None:
        self.settings.autoscroll_output = self.autoscroll_checkbox.isChecked()
        self._save_settings()

    def _restore_previous(self) -> None:
        last = (self.settings.last_script_path or "").strip()
        if last:
            self._set_current_script(last)
        self._refresh_recent_list()

    def _open_config_file(self) -> None:
        p = config_file()
        if not p.exists():
            try:
                self._save_settings()
            except Exception:
                pass
        safe_open(p)

    def _save_log(self) -> None:
        default_name = f"launcher_log_{time_stamp()}.txt"
        start_dir = str(app_folder())
        path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить лог",
            str(Path(start_dir) / default_name),
            "Text (*.txt)",
        )
        if not path:
            return
        try:
            text = self.output_text.toPlainText()
            text += "\n\n----- STDERR -----\n" + self.error_text.toPlainText()
            Path(path).write_text(text, encoding="utf-8")
            self.statusBar().showMessage(f"Лог сохранён: {path}", 5000)
        except Exception as e:
            QMessageBox.warning(self, "Ошибка", f"Не удалось сохранить лог: {e}")

    def _open_scripts_folder(self) -> None:
        p = Path((self.settings.last_script_path or "").strip())
        if p.exists():
            safe_open(p.parent)

    def _open_current_script(self) -> None:
        script = (self._current_script_path() or "").strip()
        if not script:
            QMessageBox.information(self, "Открыть", "Скрипт не выбран.")
            return
        p = Path(script)
        if not p.exists():
            QMessageBox.warning(self, "Открыть", f"Файл не найден: {script}")
            return
        safe_open(p)

    # ------------------------------------------------------------
    # Внешний редактор
    # ------------------------------------------------------------
    def _open_current_script_in_editor(self) -> None:
        script = (self._current_script_path() or "").strip()
        if not script:
            QMessageBox.information(self, "Редактор", "Скрипт не выбран.")
            return
        p = Path(script)
        if not p.exists():
            QMessageBox.warning(self, "Редактор", f"Файл не найден: {script}")
            return
        ok, msg = self._open_in_editor(p)
        if not ok:
            QMessageBox.information(self, "Редактор", msg)

    def _open_in_editor(self, path: Path) -> tuple[bool, str]:
        cmd = self._detect_editor_command()
        if cmd:
            try:
                argv = self._editor_argv_for_command(cmd)
                argv.append(str(path))
                subprocess.Popen(argv)
                return True, ""
            except Exception as e:
                opened = safe_open(path)
                if opened:
                    return False, f"Не удалось открыть в редакторе: {e}\nФайл открыт приложением по умолчанию."
                return False, f"Не удалось открыть в редакторе: {e}\nИ системное открытие тоже не сработало."

        opened = safe_open(path)
        if opened:
            return True, "Редактор не найден; файл открыт системным приложением по умолчанию."
        return False, "Редактор не найден и системное открытие не сработало."

    def _editor_argv_for_command(self, cmd: str | list) -> list[str]:
        if isinstance(cmd, str):
            tokens = split_command_line(cmd)
        else:
            tokens = [str(x) for x in list(cmd)]
        tokens = [t for t in tokens if (t or "").strip()]
        if not tokens:
            raise FileNotFoundError("Пустая команда редактора")
        exe = self._resolve_editor_exe(tokens)
        if exe is None:
            raise FileNotFoundError(f"Редактор не найден: {tokens[0]!r}")
        return [str(exe)] + tokens[1:]

    def _resolve_editor_exe(self, tokens: list[str]) -> Optional[Path]:
        first = tokens[0].strip().strip('"')
        p = Path(first)
        if "\\" in first or "/" in first or p.suffix.lower() == ".exe":
            if p.is_file():
                return p.resolve()
            # Путь с пробелами без кавычек: склеиваем токены
            if running_on_windows():
                acc = first
                for i in range(1, len(tokens)):
                    acc = acc + " " + tokens[i]
                    candidate = Path(acc.strip().strip('"'))
                    if candidate.is_file():
                        tokens[:] = [str(candidate)] + tokens[i + 1:]
                        return candidate.resolve()
            return None
        found = shutil.which(first)
        return Path(found).resolve() if found else None

    def _detect_editor_command(self) -> Optional[str | list]:
        cfg = (self.settings.editor_command or "").strip()
        if cfg:
            return cfg
        env_editor = (os.environ.get("LAUNCHER_EDITOR") or os.environ.get("EDITOR") or "").strip()
        if env_editor:
            return env_editor
        if shutil.which("code"):
            return ["code", "-g"]
        if running_on_windows():
            return ["notepad"]
        return None

    # ------------------------------------------------------------
    # Диагностика
    # ------------------------------------------------------------
    def _run_system_checks(self) -> None:
        py = (self.python_field.text() or "").strip()
        script = (self._current_script_path() or "").strip()
        if py.lower() not in ("python", "python.exe") and not Path(py).exists():
            QMessageBox.warning(self, "Диагностика", "Интерпретатор Python не найден. Укажи корректный путь.")
            return

        self._append_output("\n=== Диагностика ===")
        self._append_output(f"Python: {py}")
        if script:
            self._append_output(f"Script: {script}")

        if HAS_PSUTIL:
            self._append_output("psutil: установлен (мониторинг CPU/RAM доступен)")
        else:
            self._append_output("psutil: НЕ установлен (pip install psutil для мониторинга)")

        self._append_output("")

        def run_cmd(argv: list[str]) -> tuple[int, str]:
            try:
                result = subprocess.run(argv, capture_output=True, text=True)
                out = (result.stdout or "") + (result.stderr or "")
                return result.returncode, out.strip()
            except Exception as e:
                return 999, str(e)

        rc, out = run_cmd([py, "-V"])
        self._append_output(f"[python -V] rc={rc}")
        self._append_output(out or "—")
        for m in ("PySide6", "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets"):
            rc, out = run_cmd([py, "-c", f"import {m}; print('OK')"])
            self._append_output(f"[import {m}] rc={rc} -> {out or '—'}")
        if script:
            pth = Path(script)
            self._append_output(f"[script exists] {pth.exists()} :: {pth}")
            self._append_output(f"[script dir] {pth.parent}")
        self._append_output("=== конец диагностики ===\n")
        self.statusBar().showMessage("Диагностика выполнена", 4000)

    # ------------------------------------------------------------
    # История запусков
    # ------------------------------------------------------------
    def _clear_history(self) -> None:
        self.settings.recent_runs = []
        self._refresh_recent_list()
        self._save_settings()

    def _refresh_recent_list(self) -> None:
        self.recent_list.clear()
        for r in (self.settings.recent_runs or []):
            title = f"{r.get('time', '?')} — {Path(r.get('script', '')).name} {r.get('args', '')}".rstrip()
            it = QListWidgetItem(title)
            it.setData(Qt.UserRole, r)
            self.recent_list.addItem(it)

    def _apply_recent(self, item: QListWidgetItem) -> None:
        r = item.data(Qt.UserRole) or {}
        script = r.get("script", "")
        args = r.get("args", "")
        if script:
            self._set_current_script(script)
            self.args_field.setText(args)
            self._update_script_preview()

    # ------------------------------------------------------------
    # Ярлыки Windows (.lnk)
    # ------------------------------------------------------------
    def _default_shortcut_dir(self) -> Path:
        home = Path.home()
        desktop = home / "Desktop"
        if desktop.exists() and desktop.is_dir():
            return desktop
        return app_folder()

    def _powershell_escape_single_quotes(self, s: str) -> str:
        return (s or "").replace("'", "''")

    def _resolved_python_for_shortcut(self) -> str:
        py = (self.python_field.text() or "").strip()
        if not py:
            return "python.exe" if running_on_windows() else "python"
        if py.lower() in ("python", "python.exe"):
            found = shutil.which(py)
            return found or py
        return py

    def _shortcut_target_and_args(self, script: str) -> tuple[str, str, str]:
        py = self._resolved_python_for_shortcut()
        args = split_command_line(self.args_field.text())
        script_path = str(Path(script).resolve())
        argv = ["-u", script_path] + args
        args_str = (
            subprocess.list2cmdline(argv)
            if running_on_windows()
            else " ".join(shlex.quote(x) for x in argv)
        )
        workdir = (self.workdir_field.text() or "").strip()
        if not workdir:
            workdir = str(Path(script_path).parent)
        return py, args_str, workdir

    def _pick_shortcut_path(self, script: str) -> Optional[Path]:
        script_p = Path(script)
        default_dir = self._default_shortcut_dir()
        suggested = default_dir / f"{script_p.stem}.lnk"
        path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить ярлык", str(suggested), "Ярлык Windows (*.lnk)"
        )
        if not path:
            return None
        p = Path(path)
        if p.suffix.lower() != ".lnk":
            p = p.with_suffix(".lnk")
        return p

    def _create_windows_shortcut(
        self,
        shortcut_path: Path,
        target: str,
        arguments: str,
        workdir: str,
        icon_path: Optional[str],
    ) -> tuple[bool, str]:
        if not running_on_windows():
            return False, "Ярлыки .lnk поддерживаются только на Windows."

        sp = self._powershell_escape_single_quotes(str(shortcut_path))
        tp = self._powershell_escape_single_quotes(target)
        ap = self._powershell_escape_single_quotes(arguments)
        wd = self._powershell_escape_single_quotes(workdir)
        ico = self._powershell_escape_single_quotes(icon_path or "")

        ps_lines = [
            "$WshShell = New-Object -ComObject WScript.Shell",
            f"$Shortcut = $WshShell.CreateShortcut('{sp}')",
            f"$Shortcut.TargetPath = '{tp}'",
            f"$Shortcut.Arguments = '{ap}'",
            f"$Shortcut.WorkingDirectory = '{wd}'",
        ]
        if ico:
            ps_lines.append(f"$Shortcut.IconLocation = '{ico}'")
        ps_lines.append("$Shortcut.Save()")
        ps = "; ".join(ps_lines)

        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                capture_output=True, text=True,
            )
            out = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
            if result.returncode != 0:
                return False, out or f"powershell rc={result.returncode}"
            return True, ""
        except Exception as e:
            return False, str(e)

    def _create_or_update_shortcut_for_current(self) -> None:
        script = (self._current_script_path() or "").strip()
        if not script:
            QMessageBox.information(self, "Ярлык", "Скрипт не выбран.")
            return
        if not Path(script).exists():
            QMessageBox.warning(self, "Ярлык", f"Файл не найден: {script}")
            return
        if not running_on_windows():
            QMessageBox.information(self, "Ярлык", "Создание .lnk поддерживается только на Windows.")
            return

        self.settings.per_script_shortcut = self.settings.per_script_shortcut or {}
        saved = (self.settings.per_script_shortcut.get(script, "") or "").strip()

        shortcut_path = None
        if saved:
            sp = Path(saved)
            if sp.parent.exists():
                shortcut_path = sp
        if shortcut_path is None:
            shortcut_path = self._pick_shortcut_path(script)
            if shortcut_path is None:
                return

        target, arguments, workdir = self._shortcut_target_and_args(script)
        icon = self._icon_for_script(script) or find_python_icon()
        ok, err = self._create_windows_shortcut(shortcut_path, target, arguments, workdir, icon)

        if not ok:
            QMessageBox.warning(self, "Ярлык", f"Не удалось создать ярлык:\n\n{err}")
            return

        self.settings.per_script_shortcut[script] = str(shortcut_path)
        self._save_settings()
        self.statusBar().showMessage(f"Ярлык сохранён: {shortcut_path}", 5000)

    def _open_shortcut_for_current(self) -> None:
        script = (self._current_script_path() or "").strip()
        if not script:
            QMessageBox.information(self, "Ярлык", "Скрипт не выбран.")
            return
        p = Path((self.settings.per_script_shortcut or {}).get(script, "") or "")
        if not p.exists():
            QMessageBox.information(self, "Ярлык", "Для этого скрипта ярлык не задан или файл ярлыка не найден.")
            return
        safe_open(p)

    # ------------------------------------------------------------
    # Проверка требований (импорты) + pip
    # ------------------------------------------------------------
    def _check_requirements_for_current_script(self) -> None:
        script = (self._current_script_path() or "").strip()
        if not script:
            QMessageBox.information(self, "Требования", "Скрипт не выбран.")
            return
        p = Path(script)
        if not p.exists():
            QMessageBox.warning(self, "Требования", f"Файл не найден: {script}")
            return
        py = (self.python_field.text() or "").strip()
        if py.lower() not in ("python", "python.exe") and py and not Path(py).exists():
            QMessageBox.warning(self, "Требования", "Интерпретатор Python не найден. Укажи корректный путь.")
            return

        try:
            imports, rel_imports = self._extract_imports(p)
        except Exception as e:
            QMessageBox.warning(self, "Требования", f"Не удалось проанализировать импорты: {e}")
            return

        if not imports and not rel_imports:
            QMessageBox.information(self, "Требования", "Импорты не найдены (или файл пустой).")
            return

        self._append_output("\n=== Проверка требований (импорты) ===")
        self._append_output(f"Script: {p}")
        self._append_output(f"Python: {py}")

        if rel_imports:
            self._append_output("\n[Относительные импорты] (проверка пропущена — зависит от пакета/working dir)")
            for x in sorted(rel_imports):
                self._append_output(f"  - {x}")

        missing = []
        ok_list = []
        self._append_output("\n[Проверка импортов через выбранный Python]")
        for mod in sorted(imports):
            rc, out = self._run_python_import_check(py, mod)
            if rc == 0:
                ok_list.append(mod)
                self._append_output(f"  OK  - {mod}")
            else:
                missing.append(mod)
                self._append_output(f"  FAIL- {mod} :: {out or 'ImportError'}")

        self._append_output("\nИтог:")
        self._append_output(f"  OK: {len(ok_list)}")
        self._append_output(f"  FAIL: {len(missing)}")
        if missing:
            self._append_output("\nПодсказка:")
            self._append_output(f"  {py} -m pip install " + " ".join(missing))
            self._append_output("\nПохоже, отсутствуют:")
            for m in missing:
                self._append_output(f"  - {m}")
        self._append_output("=== конец проверки требований ===\n")

        if missing:
            pip_packages = []
            for m in missing:
                pkg = self._module_to_pip_package(m)
                if pkg and pkg not in pip_packages:
                    pip_packages.append(pkg)

            self._append_output("\nПредложение установки:")
            self._append_output(f"  {py} -m pip install " + " ".join(pip_packages))

            msg = (
                "Обнаружены отсутствующие импорты.\n\nУстановить зависимости через pip выбранным интерпретатором?\n\nPython: "
                f"{py}\n\nБудет выполнено:\n"
                f"{py} -m pip install " + " ".join(pip_packages)
            )
            ans = QMessageBox.question(
                self, "Требования", msg,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
            )
            if ans != QMessageBox.Yes:
                QMessageBox.information(self, "Требования", "Установка отменена. Детали см. во вкладке 'Вывод'.")
                return

            ok_pip, pip_info = self._pip_is_available(py)
            if not ok_pip:
                self._append_error("\nPIP недоступен для выбранного Python.")
                self._append_error(pip_info or "—")
                QMessageBox.warning(
                    self, "Требования",
                    "Не удалось запустить pip для выбранного Python.\n\n"
                    "Проверь, что pip установлен (python -m ensurepip), либо используй другой интерпретатор.\n"
                    "Детали см. во вкладке 'Ошибки/Вывод'.",
                )
                return

            self._append_output("\n=== Установка зависимостей (pip) ===")
            self._append_output(pip_info or "pip --version: —")
            rc, out = self._pip_install(py, pip_packages)
            self._append_output(f"\n[pip install] rc={rc}")
            self._append_output(out or "—")
            self._append_output("=== конец установки ===\n")

            still_missing = []
            self._append_output("\n[Повторная проверка импортов]")
            for mod in sorted(imports):
                rc2, out2 = self._run_python_import_check(py, mod)
                if rc2 == 0:
                    self._append_output(f"  OK  - {mod}")
                else:
                    still_missing.append(mod)
                    self._append_output(f"  FAIL- {mod} :: {out2 or 'ImportError'}")

            if still_missing:
                QMessageBox.warning(
                    self, "Требования",
                    "Часть импортов всё ещё не импортируется после установки.\nСм. вкладку 'Вывод' для деталей.",
                )
            else:
                QMessageBox.information(
                    self, "Требования",
                    "Зависимости установлены. Все найденные импорты успешно импортируются выбранным Python.",
                )
        else:
            QMessageBox.information(
                self, "Требования",
                "Все найденные импорты успешно импортируются выбранным Python.",
            )

    def _extract_imports(self, script_path: Path) -> tuple[set[str], set[str]]:
        src = script_path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(src, filename=str(script_path))
        imports = set()
        rel = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    name = (a.name or "").strip()
                    if not name:
                        continue
                    imports.add(name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if getattr(node, "level", 0) and node.level > 0:
                    mod = node.module or ""
                    rel.add("." * node.level + mod)
                    continue
                mod = (node.module or "").strip()
                if not mod:
                    continue
                imports.add(mod.split(".")[0])
        # Не считаем сам скрипт зависимостью
        try:
            imports.discard(script_path.stem)
        except Exception:
            pass
        std = self._stdlib_names()
        imports = {m for m in imports if m if m not in std}
        return imports, rel

    def _run_python_import_check(self, python_exe: str, module: str) -> tuple[int, str]:
        code = (
            "import importlib,sys; m=sys.argv[1]; importlib.import_module(m); print('OK')"
        )
        try:
            result = subprocess.run(
                [python_exe, "-c", code, module],
                capture_output=True, text=True,
            )
            out = ((result.stdout or "") + (result.stderr or "")).strip()
            return result.returncode, out
        except Exception as e:
            return 999, str(e)

    def _module_to_pip_package(self, module: str) -> str:
        module = (module or "").strip()
        if not module:
            return module
        known = {
            "PIL": "Pillow",
            "cv2": "opencv-python",
            "sklearn": "scikit-learn",
            "bs4": "beautifulsoup4",
            "yaml": "PyYAML",
            "Crypto": "pycryptodome",
            "lxml": "lxml",
            "numpy": "numpy",
            "pandas": "pandas",
            "requests": "requests",
            "flask": "Flask",
            "django": "Django",
            "PySide6": "PySide6",
            "PyQt6": "PyQt6",
            "psutil": "psutil",
        }
        return known.get(module, module)

    def _pip_is_available(self, python_exe: str) -> tuple[bool, str]:
        try:
            result = subprocess.run(
                [python_exe, "-m", "pip", "--version"],
                capture_output=True, text=True,
            )
            out = ((result.stdout or "") + (result.stderr or "")).strip()
            return result.returncode == 0, out
        except Exception as e:
            return False, str(e)

    def _pip_install(self, python_exe: str, packages: list[str]) -> tuple[int, str]:
        pkgs = [p for p in (packages or []) if (p or "").strip()]
        if not pkgs:
            return 0, "Nothing to install"
        try:
            result = subprocess.run(
                [python_exe, "-m", "pip", "install"] + pkgs,
                capture_output=True, text=True,
            )
            out = ((result.stdout or "") + (result.stderr or "")).strip()
            return result.returncode, out
        except Exception as e:
            return 999, str(e)


class RussianDialogButtons(QObject):
    LABELS = {
        QDialogButtonBox.StandardButton.Ok: "ОК",
        QDialogButtonBox.StandardButton.Cancel: "Отмена",
        QDialogButtonBox.StandardButton.Yes: "Да",
        QDialogButtonBox.StandardButton.No: "Нет",
        QDialogButtonBox.StandardButton.Apply: "Применить",
        QDialogButtonBox.StandardButton.Save: "Сохранить",
        QDialogButtonBox.StandardButton.Close: "Закрыть",
        QDialogButtonBox.StandardButton.Reset: "Сбросить",
        QDialogButtonBox.StandardButton.Discard: "Не сохранять",
        QDialogButtonBox.StandardButton.Retry: "Повторить",
        QDialogButtonBox.StandardButton.Ignore: "Игнорировать",
        QDialogButtonBox.StandardButton.Abort: "Прервать",
        QDialogButtonBox.StandardButton.Open: "Открыть",
    }

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Show, QEvent.Type.Polish) and isinstance(obj, QDialog):
            self.translate_dialog(obj)
            QTimer.singleShot(0, lambda dialog=obj: self.translate_dialog(dialog))
        return False

    @classmethod
    def translate_dialog(cls, dialog):
        try:
            if isinstance(dialog, QMessageBox):
                for button in dialog.buttons():
                    name = cls.LABELS.get(QDialogButtonBox.StandardButton(dialog.standardButton(button)))
                    if name:
                        button.setText(name)
            for group in dialog.findChildren(QDialogButtonBox):
                for button in group.buttons():
                    name = cls.LABELS.get(group.standardButton(button))
                    if name:
                        button.setText(name)
        except RuntimeError:
            pass


# ============================================================
# Точка входа
# ============================================================
def main() -> int:
    # Один экземпляр на сессию Windows
    _mutex = None
    if running_on_windows():
        try:
            _sess_id = 0
            try:
                _k32 = ctypes.windll.kernel32
                _pid = _k32.GetCurrentProcessId()
                _sid = ctypes.c_ulong(0)
                if _k32.ProcessIdToSessionId(ctypes.c_ulong(_pid), ctypes.byref(_sid)):
                    _sess_id = _sid.value
            except Exception:
                pass
            _mutex_name = f"Local\\choice_dev_single_instance_v1_sess{_sess_id}"
            _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, _mutex_name)
            if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
                ctypes.windll.kernel32.CloseHandle(_mutex)
                ctypes.windll.user32.MessageBoxW(
                    None,
                    "Приложение уже запущено.",
                    APP_TITLE,
                    48,
                )
                return 1
        except Exception:
            pass

    app = QApplication(sys.argv)
    app._russian_dialog_buttons = RussianDialogButtons(app)
    app.installEventFilter(app._russian_dialog_buttons)
    app.setQuitOnLastWindowClosed(False)
    try:
        app.setStyle("Fusion")
    except Exception:
        pass
    try:
        app.setFont(QFont("Segoe UI", 10))
    except Exception:
        pass
    try:
        if Settings.load(config_file()).ui_theme != "system":
            apply_np_theme(app)
    except Exception:
        pass

    window = FriendlyLauncher()
    try:
        ico = choice_app_icon()
        app.setWindowIcon(ico)
        window.setWindowIcon(ico)
    except Exception:
        pass

    # Есть автозапуск — стартуем свёрнутыми в трей
    scripts = [s for s in (window.settings.autostart_scripts or []) if (s or "").strip()]
    if not scripts or os.environ.get("CHOICE_SHOW_AFTER_UPDATE") == "1":
        window.show()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
