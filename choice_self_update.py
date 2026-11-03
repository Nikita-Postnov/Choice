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
    args = parser.parse_args()
    if not wait_for_exit(args.pid):
        print("Choice не завершился: обновление отменено", file=sys.stderr)
        return 2
    backup = replace_with_backup(args.target, args.staged)
    try:
        environment = os.environ.copy()
        environment["CHOICE_SHOW_AFTER_UPDATE"] = "1"
        subprocess.Popen([str(args.runner), str(args.target)],
                         cwd=str(args.target.parent), close_fds=True, env=environment)
    except OSError:
        shutil.copy2(backup, args.target)
        raise
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
