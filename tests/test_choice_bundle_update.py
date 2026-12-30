"""Тесты полного обновления заметок из GitHub без доступа к сети."""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QMessageBox

ROOT=Path(__file__).resolve().parents[1]
loader=importlib.machinery.SourceFileLoader("choice_bundle_test",str(ROOT/"Choice.pyw"))
spec=importlib.util.spec_from_loader(loader.name,loader)
choice=importlib.util.module_from_spec(spec)
sys.modules[spec.name]=choice
loader.exec_module(choice)

CONFIG={"owner":"Nikita-Postnov","repo":"CODE","branch":"main","path":"Other_dev/notes_app.py"}


def sha(data):
    return hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()


class BundleFilesTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.main=self.root/"notes_app.py"
        self.main.write_text("print('old')\n",encoding="utf-8")

    def files(self):
        return {
            "notes_app.py":b"from noteapp.app import NotesApp\n",
            "noteapp/__init__.py":b"# package\n",
            "noteapp/app/__init__.py":b"class NotesApp: pass\n",
            "noteapp/app/tray.py":b"TRAY_VERSION=2\n",
            "noteapp/widgets/__init__.py":b"",
            "noteapp/widgets/dialogs.py":b"print('updated')\n",
        }

    def test_recognizes_only_configured_app(self):
        self.assertEqual(choice.choice_bundle_root(CONFIG,str(self.main)),"Other_dev/noteapp")
        self.assertIsNone(choice.choice_bundle_root({**CONFIG,"repo":"Nicholas"},str(self.main)))
        self.assertIsNone(choice.choice_bundle_root(CONFIG,str(self.root/"other.py")))

    def test_fetches_all_subdirectories_and_checks_every_file(self):
        files=self.files()
        listing={
            "Other_dev/noteapp":[
                {"type":"file","path":"Other_dev/noteapp/__init__.py","sha":sha(files["noteapp/__init__.py"]),"size":len(files["noteapp/__init__.py"])},
                {"type":"dir","path":"Other_dev/noteapp/app"},
                {"type":"dir","path":"Other_dev/noteapp/widgets"},
            ],
            "Other_dev/noteapp/app":[
                {"type":"file","path":"Other_dev/noteapp/app/"+name,"sha":sha(files["noteapp/app/"+name]),"size":len(files["noteapp/app/"+name])}
                for name in ("__init__.py","tray.py")
            ],
            "Other_dev/noteapp/widgets":[
                {"type":"file","path":"Other_dev/noteapp/widgets/"+name,"sha":sha(files["noteapp/widgets/"+name]),"size":len(files["noteapp/widgets/"+name])}
                for name in ("__init__.py","dialogs.py")
            ],
        }
        by_hash={sha(value):value for path,value in files.items() if path!="notes_app.py"}
        progress=[]
        with patch.object(choice,"choice_github_directory",side_effect=lambda *_a:listing[_a[-1]]),patch.object(
                choice,"choice_github_blob",side_effect=lambda _cfg,_token,key:by_hash[key]) as download:
            result=choice.choice_fetch_github_bundle(
                CONFIG,"",str(self.main),files["notes_app.py"],progress=lambda *values:progress.append(values))
        self.assertEqual(result,files)
        self.assertEqual(progress[-1][:2],(len(files),len(files)))
        self.assertTrue(any(item[:2]==(1,len(files)) for item in progress))
        self.assertEqual(len([x for x in progress if x[1]==len(files) and x[2].startswith("Загружен")]),len(files))
        self.assertTrue(any(item[1]==0 for item in progress))
        self.assertEqual(download.call_count,5)
        self.assertEqual(self.main.read_text(),"print('old')\n")
        self.assertFalse((self.root/"noteapp").exists())

    def incremental_listing(self, files):
        listing = {
            "Other_dev": [
                {"type": "file", "path": "Other_dev/notes_app.py",
                 "sha": sha(files["notes_app.py"]), "size": len(files["notes_app.py"])},
            ],
            "Other_dev/noteapp": [
                {"type": "file", "path": "Other_dev/noteapp/__init__.py",
                 "sha": sha(files["noteapp/__init__.py"]),
                 "size": len(files["noteapp/__init__.py"])},
                {"type": "dir", "path": "Other_dev/noteapp/app"},
                {"type": "dir", "path": "Other_dev/noteapp/widgets"},
            ],
            "Other_dev/noteapp/app": [
                {"type": "file", "path": "Other_dev/noteapp/app/" + name,
                 "sha": sha(files["noteapp/app/" + name]),
                 "size": len(files["noteapp/app/" + name])}
                for name in ("__init__.py", "tray.py")
            ],
            "Other_dev/noteapp/widgets": [
                {"type": "file", "path": "Other_dev/noteapp/widgets/" + name,
                 "sha": sha(files["noteapp/widgets/" + name]),
                 "size": len(files["noteapp/widgets/" + name])}
                for name in ("__init__.py", "dialogs.py")
            ],
        }
        return listing

    def populate_local_bundle(self, files):
        for label, payload in files.items():
            target = self.root / label
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)

    def test_incremental_current_bundle_skips_all_blob_downloads(self):
        files = self.files()
        self.populate_local_bundle(files)
        listing = self.incremental_listing(files)
        stats, progress = {}, []
        with patch.object(choice, "choice_github_directory",
                          side_effect=lambda *_args: listing[_args[-1]]) as directories, \
             patch.object(choice, "choice_github_blob",
                          side_effect=AssertionError("No blobs must be downloaded")) as blobs:
            result = choice.choice_fetch_github_bundle_incremental(
                CONFIG, "", str(self.main),
                progress=lambda *args: progress.append(args), stats=stats)
        self.assertEqual(result, files)
        self.assertEqual(stats, {"checked": len(files), "downloaded": 0})
        self.assertEqual(directories.call_count, 4)
        blobs.assert_not_called()
        self.assertIn("скачивание не требуется", progress[-1][2])
        self.assertFalse((self.root / ".choice_backups").exists())

    def test_incremental_downloads_only_modified_and_missing_files(self):
        files = self.files()
        self.populate_local_bundle(files)
        tray = self.root / "noteapp/app/tray.py"
        tray.write_bytes(b"TRAY_VERSION=1\n")
        dialog = self.root / "noteapp/widgets/dialogs.py"
        dialog.unlink()
        listing = self.incremental_listing(files)
        by_sha = {sha(payload): payload for payload in files.values()}
        stats, progress = {}, []
        with patch.object(choice, "choice_github_directory",
                          side_effect=lambda *_args: listing[_args[-1]]), \
             patch.object(choice, "choice_github_blob",
                          side_effect=lambda _cfg, _token, key: by_sha[key]) as blobs:
            result = choice.choice_fetch_github_bundle_incremental(
                CONFIG, "", str(self.main),
                progress=lambda *args: progress.append(args), stats=stats)
        self.assertEqual(result, files)
        self.assertEqual(stats, {"checked": len(files), "downloaded": 2})
        self.assertEqual(blobs.call_count, 2)
        self.assertEqual({call.args[2] for call in blobs.call_args_list},
                         {sha(files["noteapp/app/tray.py"]), sha(files["noteapp/widgets/dialogs.py"])})
        self.assertTrue(any(p[:2] == (2, 2) for p in progress))
        backup, changed = choice.choice_install_github_bundle(str(self.main), result)
        self.assertEqual(changed, 2)
        self.assertEqual(tray.read_bytes(), files["noteapp/app/tray.py"])
        self.assertEqual(dialog.read_bytes(), files["noteapp/widgets/dialogs.py"])
        manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(set(manifest["changed"]),
                         {"noteapp/app/tray.py", "noteapp/widgets/dialogs.py"})
        self.assertNotIn("notes_app.py", manifest["changed"])

    def test_incremental_downloads_changed_primary_only(self):
        files = self.files()
        self.populate_local_bundle(files)
        self.main.write_bytes(b"print('old main')\n")
        listing = self.incremental_listing(files)
        by_sha = {sha(payload): payload for payload in files.values()}
        stats = {}
        with patch.object(choice, "choice_github_directory",
                          side_effect=lambda *_args: listing[_args[-1]]), \
             patch.object(choice, "choice_github_blob",
                          side_effect=lambda _cfg, _token, key: by_sha[key]) as blobs:
            result = choice.choice_fetch_github_bundle_incremental(
                CONFIG, "", str(self.main), stats=stats)
        self.assertEqual(result, files)
        self.assertEqual(stats["downloaded"], 1)
        blobs.assert_called_once_with(CONFIG, "", sha(files["notes_app.py"]))

    def test_incremental_rejects_invalid_remote_sha_before_download(self):
        files = self.files()
        self.populate_local_bundle(files)
        listing = self.incremental_listing(files)
        listing["Other_dev/noteapp/app"][1]["sha"] = "invalid"
        with patch.object(choice, "choice_github_directory",
                          side_effect=lambda *_args: listing[_args[-1]]), \
             patch.object(choice, "choice_github_blob") as blobs:
            with self.assertRaises(ValueError):
                choice.choice_fetch_github_bundle_incremental(CONFIG, "", str(self.main))
        blobs.assert_not_called()

    def test_incremental_rejects_download_with_wrong_size(self):
        files = self.files()
        listing = self.incremental_listing(files)
        by_sha = {sha(payload): payload for payload in files.values()}
        with patch.object(choice, "choice_github_directory",
                          side_effect=lambda *_args: listing[_args[-1]]), \
             patch.object(choice, "choice_github_blob",
                          side_effect=lambda _cfg, _token, key:
                              b"bad" if key == sha(files["noteapp/app/tray.py"]) else by_sha[key]):
            with self.assertRaises(ValueError):
                choice.choice_fetch_github_bundle_incremental(CONFIG, "", str(self.main))
        self.assertEqual(self.main.read_text(), "print('old')\n")

    def test_github_directory_retries_transient_connection_failure(self):
        import io

        entries = [{"type": "file", "path": "Other_dev/noteapp/__init__.py",
                    "sha": "a" * 40, "size": 10}]
        good = json.dumps(entries).encode("utf-8")
        with patch.object(choice.urllib.request, "urlopen",
                          side_effect=[choice.urllib.error.URLError("connection reset"),
                                       io.BytesIO(good)]) as request, \
             patch.object(choice.time, "sleep") as pause:
            response = choice.choice_github_directory(CONFIG, "", "Other_dev/noteapp")
        self.assertEqual(response, entries)
        self.assertEqual(request.call_count, 2)
        pause.assert_called_once()

    def test_github_directory_failure_contains_original_network_reason(self):
        exc = choice.urllib.error.URLError("DNS lookup timed out")
        with patch.object(choice.urllib.request, "urlopen", side_effect=exc) as request, \
             patch.object(choice.time, "sleep") as pause:
            with self.assertRaisesRegex(ConnectionError, "DNS lookup timed out") as caught:
                choice.choice_github_directory(CONFIG, "", "Other_dev/noteapp")
        self.assertIn("каталог Other_dev/noteapp", str(caught.exception))
        self.assertIn("после 3 попыток", str(caught.exception))
        self.assertEqual(request.call_count, 3)
        self.assertEqual(pause.call_count, 2)

    def test_github_http_not_found_does_not_retry(self):
        exc = choice.urllib.error.HTTPError("https://api.github.com", 404, "missing", {}, None)
        with patch.object(choice.urllib.request, "urlopen", side_effect=exc) as request, \
             patch.object(choice.time, "sleep") as pause:
            with self.assertRaisesRegex(RuntimeError, "HTTP 404"):
                choice.choice_github_directory(CONFIG, "", "Other_dev/noteapp")
        request.assert_called_once()
        pause.assert_not_called()

    def test_github_502_retries_then_downloads_valid_blob(self):
        import io

        payload = b"print('hello')\n"
        sha = choice.choice_git_blob_sha(payload)
        result = json.dumps({"encoding": "base64",
                             "content": choice.base64.b64encode(payload).decode("ascii")}).encode("utf-8")
        exc = choice.urllib.error.HTTPError("https://api.github.com", 502, "bad gateway", {}, None)
        with patch.object(choice.urllib.request, "urlopen",
                          side_effect=[exc, io.BytesIO(result)]) as request, \
             patch.object(choice.time, "sleep"):
            self.assertEqual(choice.choice_github_blob(CONFIG, "", sha), payload)
        self.assertEqual(request.call_count, 2)

    def test_github_oversize_json_response_not_retried(self):
        import io

        with patch.object(choice.urllib.request, "urlopen",
                          return_value=io.BytesIO(b"x" * 15)) as request, \
             patch.object(choice.time, "sleep") as pause:
            with self.assertRaisesRegex(ValueError, "слишком большой ответ"):
                choice.choice_github_request_json("https://api.github.com", {}, 10, "тест")
        request.assert_called_once()
        pause.assert_not_called()

    def test_refuses_bad_remote_path(self):
        for path in ("noteapp/../Data/notes.db","noteapp/.choice_backups/p.py","noteapp/Data/config.py",
                     "noteapp/app/__pycache__/x.py","noteapp/a.py/../../x.py","noteapp/readme.exe"):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    choice.choice_bundle_relative_path(path)

    def test_creates_backup_and_preserves_private_data(self):
        current=self.root/"noteapp"/"app"/"tray.py"
        current.parent.mkdir(parents=True)
        current.write_text("TRAY_VERSION=1\n",encoding="utf-8")
        data=self.root/"Data"/"notes.json"
        data.parent.mkdir()
        data.write_text('{"note":"important"}',encoding="utf-8")
        files=self.files()
        backup,count=choice.choice_install_github_bundle(str(self.main),files)
        self.assertEqual(count,len(files))
        self.assertEqual(self.main.read_bytes(),files["notes_app.py"])
        self.assertEqual(current.read_bytes(),files["noteapp/app/tray.py"])
        self.assertEqual((backup/"notes_app.py").read_text(),"print('old')\n")
        self.assertEqual((backup/"noteapp/app/tray.py").read_text(),"TRAY_VERSION=1\n")
        manifest=json.loads((backup/"manifest.json").read_text(encoding="utf-8"))
        self.assertIn("noteapp/app/tray.py",manifest["existing"])
        self.assertNotIn("noteapp/widgets/dialogs.py",manifest["existing"])
        self.assertEqual(data.read_text(encoding="utf-8"),'{"note":"important"}')

    def test_unchanged_bundle_does_not_write_or_backup(self):
        files=self.files()
        choice.choice_install_github_bundle(str(self.main),files)
        before=list((self.root/".choice_backups").iterdir())
        backup,n=choice.choice_install_github_bundle(str(self.main),files)
        self.assertIsNone(backup)
        self.assertEqual(n,0)
        self.assertEqual(list((self.root/".choice_backups").iterdir()),before)

    def test_syntax_failure_changes_nothing(self):
        files=self.files()
        files["noteapp/app/tray.py"]=b"def broken(:"
        with self.assertRaises(SyntaxError):
            choice.choice_install_github_bundle(str(self.main),files)
        self.assertEqual(self.main.read_text(),"print('old')\n")
        self.assertFalse((self.root/"noteapp").exists())

    def test_failed_second_replace_rolls_back_all_previous_changes(self):
        original=self.root/"noteapp"/"app"/"__init__.py"
        original.parent.mkdir(parents=True)
        original.write_text("EXISTING=1\n",encoding="utf-8")
        calls=0
        def fail_second(source,destination):
            nonlocal calls
            calls+=1
            if calls==2:
                raise PermissionError("blocked by antivirus")
            os.replace(source,destination)
        with self.assertRaisesRegex(RuntimeError,"восстановлены"):
            choice.choice_install_github_bundle(str(self.main),self.files(),replace=fail_second)
        self.assertEqual(calls,2)
        self.assertEqual(self.main.read_text(),"print('old')\n")
        self.assertEqual(original.read_text(),"EXISTING=1\n")
        self.assertFalse((self.root/"noteapp/widgets").exists())

    def test_rejects_symlink_inside_package(self):
        if not hasattr(os,"symlink"):
            self.skipTest("no symlinks")
        folder=self.root/"noteapp"
        target=self.root/"outside"
        target.mkdir()
        try:
            folder.symlink_to(target,target_is_directory=True)
        except OSError:
            self.skipTest("creating symlink not permitted")
        with self.assertRaises(ValueError):
            choice.choice_install_github_bundle(str(self.main),self.files())
        self.assertFalse((target/"app").exists())


class ChoiceUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        config=root/"Data"/"launcher_config.json"
        config.parent.mkdir(parents=True)
        patcher=patch.object(choice,"config_file",return_value=config)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.window=choice.FriendlyLauncher()
        self.addCleanup(self.close_window)
        self.script=root/"notes_app.py"
        self.script.write_text("print('old')\n",encoding="utf-8")
        notes = root / "Data" / "Notes"
        notes.mkdir()
        (notes / "fixture.json").write_text("{}", encoding="utf-8")
        self.window._editor_file_path=""
        self.window._github_token=""

    def close_window(self):
        self.window._allow_quit=True
        self.window.close()

    def test_unconfigured_notes_gets_default_repository_mapping(self):
        with (patch.object(self.window,"_current_script_path",return_value=str(self.script)),
              patch.object(choice.threading,"Thread") as thread,
              patch.object(choice,"choice_token_read",return_value="token"),
              patch.object(choice.QInputDialog,"getText") as ask):
            self.window._github_start("pull")
        self.assertEqual(self.window.settings.github_scripts[str(self.script)],CONFIG)
        ask.assert_not_called()
        self.assertEqual(thread.call_args.kwargs["args"][2],CONFIG)

    def test_worker_reports_bundle_for_pull(self):
        self.window._github_busy=True
        output=[]
        self.window._github_signal.finished.connect(lambda value,error:output.append((value,error)))
        files={"notes_app.py":b"print('old')\n","noteapp/__init__.py":b""}
        with (patch.object(choice,"choice_notes_release_prepare",return_value=(files, {"checked": 2, "downloaded": 1})),
              patch.object(choice.QMessageBox, "question", return_value=QMessageBox.No)):
            self.window._github_worker("pull",str(self.script),CONFIG,"")
        self.assertEqual(output[0][0]["bundle"],files)
        self.assertFalse(output[0][0]["unchanged"])

    def test_confirmation_installs_entire_bundle(self):
        files={"notes_app.py":b"print('new')\n",
               "noteapp/__init__.py":b"",
               "noteapp/app/__init__.py":b""}
        result={"script":str(self.script),"operation":"pull","bundle":files,
                "unchanged":False,"data":files["notes_app.py"]}
        with (patch.object(choice.QMessageBox,"question",return_value=QMessageBox.Yes) as confirm,
              patch.object(choice.QMessageBox,"information"),
              patch.object(choice, "choice_notes_running", return_value=False),
              patch.object(self.window,"_is_same_script_running",return_value=False)):
            self.window._github_finished(result,None)
        self.assertEqual(self.script.read_bytes(),files["notes_app.py"])
        self.assertTrue((self.script.parent/"noteapp"/"app"/"__init__.py").is_file())
        self.assertIn("приложение целиком",confirm.call_args.args[2])


if __name__=="__main__":
    unittest.main()
