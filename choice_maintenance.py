from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QInputDialog, QLabel, QMessageBox,
    QPlainTextEdit, QVBoxLayout,
)

ALLOWED = {
    "Журналы": (("Logs", "Data/Logs"), (".log", ".log.1", ".log.2")),
    "Кэш": (("Cache", "Data/Cache", "__pycache__"), (".cache", ".pyc", ".pyo")),
    "Временные файлы": (("Temp", "Data/Temp"), (".tmp", ".temp", ".part")),
}


def candidates(root: Path, category: str, days: int, now=None):
    if category != "Все" and category not in ALLOWED:
        raise ValueError("Недопустимая категория")
    if type(days) is not int or days < 7:
        raise ValueError("Минимальный срок хранения — семь дней")
    root = Path(root).resolve(strict=True)
    cutoff = (time.time() if now is None else now) - days * 86400
    result = []
    for title, (folders, suffixes) in ALLOWED.items():
        if category not in ("Все", title):
            continue
        for name in folders:
            folder = root / name
            if not folder.is_dir() or folder.is_symlink():
                continue
            verified = folder.resolve(strict=True)
            if not verified.is_relative_to(root) or verified == root:
                continue
            for file in folder.iterdir():
                try:
                    if (file.is_symlink() or not file.is_file()
                            or not file.name.casefold().endswith(suffixes)
                            or file.resolve(strict=True).parent != verified):
                        continue
                    stat = file.stat()
                    if stat.st_mtime <= cutoff:
                        result.append((title, file, stat.st_size, stat.st_mtime_ns,
                                       stat.st_dev, stat.st_ino))
                except (OSError, ValueError):
                    continue
    return result


def remove_selected(root: Path, category: str, days: int, records):
    allowed = {str(row[1]): row for row in candidates(root, category, days)}
    deleted = skipped = 0
    for row in records:
        file = row[1]
        if allowed.get(str(file)) != row:
            skipped += 1
            continue
        try:
            if file.is_symlink() or not file.is_file():
                skipped += 1
                continue
            file.unlink()
            deleted += 1
        except OSError:
            skipped += 1
    return deleted, skipped


def open_cleanup(launcher):
    root = Path(__file__).resolve().parent
    category, ok = QInputDialog.getItem(launcher, "Безопасная очистка",
        "Категория:", ["Все", *ALLOWED], 0, False)
    if not ok:
        return
    period, ok = QInputDialog.getItem(launcher, "Безопасная очистка",
        "Минимальный возраст файлов:", ["7 дней", "14 дней", "30 дней"], 0, False)
    if not ok:
        return
    days = int(period.split()[0])
    records = candidates(root, category, days)
    if not records:
        QMessageBox.information(launcher, "Безопасная очистка",
            "Подходящих файлов нет. Данные не изменены.")
        return
    dialog = QDialog(launcher)
    dialog.setWindowTitle("Предварительный просмотр очистки")
    dialog.resize(720, 470)
    layout = QVBoxLayout(dialog)
    total = sum(row[2] for row in records)
    layout.addWidget(QLabel(
        f"Найдено {len(records)} файлов, {total / (1024 * 1024):.2f} МиБ.\n"
        "Сканируются только разрешённые служебные папки Choice, без вложенных каталогов."))
    preview = QPlainTextEdit(dialog)
    preview.setReadOnly(True)
    preview.setPlainText("\n".join(str(row[1]) for row in records))
    layout.addWidget(preview)
    controls = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, dialog)
    controls.button(QDialogButtonBox.Ok).setText("Перейти к подтверждению")
    controls.button(QDialogButtonBox.Cancel).setText("Отмена")
    controls.accepted.connect(dialog.accept)
    controls.rejected.connect(dialog.reject)
    layout.addWidget(controls)
    if dialog.exec() != QDialog.Accepted:
        return
    confirmed = QMessageBox.warning(launcher, "Последнее подтверждение",
        f"Точно удалить {len(records)} старых служебных файлов?\n\n"
        "Удаление необратимо. Исходники, настройки, Runtime и базы данных не затрагиваются.",
        QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
    if confirmed != QMessageBox.Yes:
        return
    deleted, skipped = remove_selected(root, category, days, records)
    launcher._append_output(f"> Безопасная очистка: удалено {deleted}; пропущено {skipped}")
    QMessageBox.information(launcher, "Безопасная очистка",
        f"Удалено: {deleted}. Пропущено: {skipped}.")
