"""Помощник замены Choice.pyw после завершения работающего лаунчера."""
from __future__ import annotations
import argparse
import ast
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

def validate_source(data: bytes) -> None:
    if not data or len(data) > 15_000_000:
        raise ValueError("Некорректный размер файла обновления")
    ast.parse(data.decode("utf-8-sig"), filename="Choice.pyw")

def wait_for_exit(pid: int, timeout: float = 30.0) -> bool:
    if pid <= 0 or pid == os.getpid():
        return False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if os.name == "nt":
            handle = ctypes.windll.kernel32.OpenProcess(0x00100000, False, pid)
            if not handle:
                return True
            result = ctypes.windll.kernel32.WaitForSingleObject(handle, 100)
            ctypes.windll.kernel32.CloseHandle(handle)
            if result == 0:
                return True
        else:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            time.sleep(0.1)
    return False

def replace_with_backup(target: Path, staged: Path) -> Path:
    target = target.resolve(strict=True)
    staged = staged.resolve(strict=True)
    if target.name.lower() != "choice.pyw" or target == staged:
        raise ValueError("Допустимо обновлять только Choice.pyw")
    validate_source(staged.read_bytes())
    backup = target.with_name("Choice.pyw.before_update.bak")
    temporary = target.with_name("Choice.pyw.next.tmp")
    shutil.copy2(target, backup)
    try:
        shutil.copy2(staged, temporary)
        validate_source(temporary.read_bytes())
        os.replace(temporary, target)
    except Exception:
        shutil.copy2(backup, target)
        raise
    finally:
        temporary.unlink(missing_ok=True)
    return backup

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--staged", type=Path, required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--runner", type=Path, required=True)
    parser.add_argument("--extras-dir", type=Path)
    args = parser.parse_args()
    if args.extras_dir is None:
        args.extras_dir = args.staged.parent / "extras"
    if not wait_for_exit(args.pid):
        print("Choice не завершился: обновление отменено", file=sys.stderr)
        return 2
    backup = replace_with_backup(args.target, args.staged)
    extras = ("choice_automations.py", "choice_maintenance.py")
    backups = []
    try:
        if args.extras_dir:
            for name in extras:
                staged = args.extras_dir / name
                content = staged.read_bytes()
                validate_source(content)
                target = args.target.parent / name
                if target.is_symlink():
                    raise ValueError("Нельзя заменять символическую ссылку модуля")
                previous = target.read_bytes() if target.exists() else None
                backups.append((target, previous))
                temp = target.with_suffix(".next.tmp")
                try:
                    temp.write_bytes(content)
                    temp.replace(target)
                finally:
                    temp.unlink(missing_ok=True)
        subprocess.Popen([str(args.runner), str(args.target)], cwd=str(args.target.parent), close_fds=True)
    except Exception:
        shutil.copy2(backup, args.target)
        for target, previous in reversed(backups):
            if previous is None:
                target.unlink(missing_ok=True)
            else:
                target.write_bytes(previous)
        raise
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
