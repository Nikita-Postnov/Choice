"""Помощник замены Choice.pyw после завершения работающего лаунчера."""
from __future__ import annotations
import argparse
import base64
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid

def validate_source(data: bytes) -> None:
    if not data or len(data) > 15_000_000:
        raise ValueError("Некорректный размер файла обновления")
    compile(data.decode("utf-8-sig"), "Choice.pyw", "exec", dont_inherit=True)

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

EXTRA_MODULES = ("choice_automations.py", "choice_maintenance.py", "choice_shutdown.py")
OPTIONAL_BOOTSTRAP_MODULES = frozenset({"choice_shutdown.py"})


def update_log(root: Path, message: str) -> None:
    """Сохраняет этапы самообновления: помощник запускается без консоли."""
    try:
        path = root / "Data" / "choice_update" / "self_update.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " + str(message)[:1000] + "\n")
    except OSError:
        pass


class _DpapiBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_ulong), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _read_saved_token() -> str:
    if os.name != "nt":
        return ""
    location = Path(os.environ.get("LOCALAPPDATA") or
                    (Path.home() / "AppData" / "Local")) / "Choice" / "github_token.dpapi"
    try:
        encrypted = location.read_bytes()
        from ctypes import wintypes
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        buffer = ctypes.create_string_buffer(encrypted, len(encrypted))
        blob_in = _DpapiBlob(len(encrypted), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
        blob_out = _DpapiBlob()
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DpapiBlob), ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DpapiBlob)]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        if not crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None,
                                          0x1, ctypes.byref(blob_out)):
            return ""
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData).decode("utf-8").strip()
        finally:
            kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))
    except (OSError, ValueError, UnicodeError, AttributeError):
        return ""


def fetch_optional_module(name: str) -> bytes | None:
    """Получает только разрешённый bootstrap-модуль из приватного Choice repo."""
    if name not in OPTIONAL_BOOTSTRAP_MODULES:
        raise ValueError("Недопустимый bootstrap-модуль")
    token = _read_saved_token()
    if not token:
        return None
    query = urllib.parse.urlencode({"ref": "main", "_choice_request": uuid.uuid4().hex})
    url = ("https://api.github.com/repos/Nikita-Postnov/Choice/contents/"
           + urllib.parse.quote(name, safe="") + "?" + query)
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + token,
        "User-Agent": "Choice-Self-Update",
        "X-GitHub-Api-Version": "2022-11-28",
        "Cache-Control": "no-cache, no-store, max-age=0",
        "Pragma": "no-cache",
    })
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.loads(response.read(10_000_000).decode("utf-8"))
    if not isinstance(payload, dict) or payload.get("type") != "file" or payload.get("encoding") != "base64":
        raise ValueError("GitHub не вернул обычный файл bootstrap-модуля")
    data = base64.b64decode(payload.get("content", ""), validate=False)
    if not data or len(data) > 8_000_000:
        raise ValueError("Некорректный размер bootstrap-модуля")
    blob_sha = hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()
    if blob_sha != payload.get("sha"):
        raise ValueError("Контрольная сумма bootstrap-модуля не совпадает")
    compile(data.decode("utf-8-sig"), name, "exec", dont_inherit=True)
    return data


def prepare_extras(extras_dir: Path | None, root: Path):
    if extras_dir is None:
        return []
    prepared = []
    for name in EXTRA_MODULES:
        source = extras_dir / name
        if source.is_symlink():
            raise ValueError("Символическая ссылка модуля обновления запрещена: " + name)
        if not source.is_file():
            if name not in OPTIONAL_BOOTSTRAP_MODULES:
                raise FileNotFoundError("Отсутствует модуль обновления: " + name)
            try:
                data = fetch_optional_module(name)
            except Exception as exc:
                update_log(root, "optional module fetch failed: " + name + ": " + str(exc))
                data = None
            if data is None:
                continue
        else:
            data = source.read_bytes()
        validate_source(data)
        dest = root / name
        if dest.is_symlink():
            raise ValueError("Символические ссылки модулей не поддерживаются")
        if dest.exists() and not dest.is_file():
            raise ValueError("Недопустимый путь обязательного модуля: " + name)
        previous = dest.read_bytes() if dest.is_file() else None
        if previous != data:
            prepared.append((dest, data, previous))
    return prepared


def install_extras(prepared):
    installed = []
    for target, data, old in prepared:
        temporary = target.with_name(target.name + ".next.tmp")
        try:
            temporary.write_bytes(data)
            os.replace(temporary, target)
            installed.append((target, old))
        finally:
            temporary.unlink(missing_ok=True)
    return installed


def rollback_extras(installed):
    for target, old in reversed(installed):
        if old is None:
            target.unlink(missing_ok=True)
        else:
            temp = target.with_name(target.name + ".rollback.tmp")
            temp.write_bytes(old)
            os.replace(temp, target)


def launch_choice(root: Path, target: Path, runner: Path):
    environment = os.environ.copy()
    environment["CHOICE_SHOW_AFTER_UPDATE"] = "1"
    return subprocess.Popen([str(runner), str(target)],
                            cwd=str(root), close_fds=True, env=environment)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--staged", type=Path, required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--runner", type=Path, required=True)
    parser.add_argument("--extras-dir", type=Path)
    args = parser.parse_args()
    root = args.target.expanduser().resolve(strict=False).parent
    update_log(root, "helper started; target=" + str(args.target) + "; pid=" + str(args.pid))
    try:
        prepared = prepare_extras(args.extras_dir, root)
        validate_source(args.staged.read_bytes())
        if not args.target.is_file():
            raise FileNotFoundError("Текущий Choice.pyw отсутствует")
        if not args.runner.is_file():
            raise FileNotFoundError("Python для повторного запуска не найден")
        if args.extras_dir is not None:
            prepared_names = {target.name for target, _, _ in prepared}
            for name in OPTIONAL_BOOTSTRAP_MODULES:
                if name not in prepared_names and not (root / name).is_file():
                    update_log(root, "deferred optional module from legacy updater: " + name)
    except (OSError, ValueError, SyntaxError) as exc:
        update_log(root, "preflight failed: " + str(exc))
        print("Проверка обновления не пройдена: " + str(exc), file=sys.stderr)
        if args.target.is_file() and args.runner.is_file():
            if wait_for_exit(args.pid):
                try:
                    process = launch_choice(root, args.target, args.runner)
                    update_log(root, "original Choice relaunched after preflight failure; pid=" + str(process.pid))
                except OSError as launch_error:
                    update_log(root, "original Choice relaunch failed: " + str(launch_error))
            else:
                update_log(root, "original Choice still running after preflight failure; duplicate launch skipped")
        return 3
    update_log(root, "preflight passed; prepared modules=" + ",".join(p.name for p, _, _ in prepared))
    if not wait_for_exit(args.pid):
        update_log(root, "old Choice process did not exit before timeout; update cancelled")
        print("Choice не завершился: обновление отменено", file=sys.stderr)
        return 2
    update_log(root, "old Choice process exited")
    backup = None
    installed = []
    try:
        if args.target.read_bytes() != args.staged.read_bytes():
            backup = replace_with_backup(args.target, args.staged)
            update_log(root, "Choice.pyw replaced; backup=" + str(backup))
        for target, data, old in prepared:
            temporary = target.with_name(target.name + ".next.tmp")
            try:
                temporary.write_bytes(data)
                os.replace(temporary, target)
                installed.append((target, old))
                update_log(root, "module installed: " + target.name)
            finally:
                temporary.unlink(missing_ok=True)
        process = launch_choice(root, args.target, args.runner)
        update_log(root, "relaunch requested; pid=" + str(process.pid))
        return 0
    except Exception as exc:
        update_log(root, "installation failed: " + str(exc))
        print("Не удалось установить обновление: " + str(exc), file=sys.stderr)
        try:
            rollback_extras(installed)
            if backup is not None:
                shutil.copy2(backup, args.target)
            update_log(root, "rollback completed")
        except OSError as restore_error:
            update_log(root, "rollback failed: " + str(restore_error))
            print("Ошибка отката: " + str(restore_error), file=sys.stderr)
        try:
            process = launch_choice(root, args.target, args.runner)
            update_log(root, "fallback relaunch requested; pid=" + str(process.pid))
        except OSError as launch_error:
            update_log(root, "fallback relaunch failed: " + str(launch_error))
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
