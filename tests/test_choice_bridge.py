import ast
import hashlib
import json
import os
import re
import tempfile
import time
import unittest
import uuid
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "Choice.pyw"
tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"), filename=str(SOURCE))
FUNCTIONS = {"control_dir", "heartbeat_file", "atomic_json", "health_status",
             "supported_probe", "app_aliases", "resolve_script", "send_request",
             "read_reply", "receive_requests"}
selected = [node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name in FUNCTIONS]
ns = {"Path":Path, "hashlib":hashlib, "json":json, "os":os, "re":re,
      "time":time, "uuid":uuid}
exec(compile(ast.Module(body=selected, type_ignores=[]), str(SOURCE), "exec"), ns)


class ChoiceBridgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.script = str(self.root / "punto_like_work_safe.py")

    def test_heartbeat_rejects_old_process(self):
        now = time.time()
        path = ns["heartbeat_file"](self.root, self.script)
        ns["atomic_json"](path, {"ts": now, "key": "old", "ok": True})
        self.assertEqual(ns["health_status"](path,key="new",started=now-2,now=now)[0],"ожидание")
        ns["atomic_json"](path, {"ts": now, "key": "new", "ok": True})
        self.assertEqual(ns["health_status"](path,key="new",started=now-2,now=now)[0],"исправен")
        self.assertEqual(ns["health_status"](path,key="new",started=now-2,now=now+15)[0],"ошибка")

    def test_command_dispatch_does_not_accept_outdated_requests(self):
        ident=ns["send_request"](self.root,"restart","Punto")
        seen=[]
        ns["receive_requests"](self.root,lambda action,target: seen.append((action,target)) or {"ok":True,"message":"ok"})
        self.assertEqual(seen,[("restart","Punto")])
        self.assertTrue(ns["read_reply"](self.root,ident)["ok"])
        self.assertIsNone(ns["read_reply"](self.root,ident))
        other=ns["send_request"](self.root,"stop","Punto")
        ns["atomic_json"](ns["control_dir"](self.root)/"inbox"/(other+".json"),
                         {"id":other,"action":"stop","target":"Punto","ts":time.time()-90})
        ns["receive_requests"](self.root,lambda action,target:seen.append(("BAD",target)))
        self.assertEqual(len(seen),1)
        self.assertFalse(ns["read_reply"](self.root,other)["ok"])

    def test_voice_target_resolves_only_known_scripts(self):
        app={"path":self.script,"name":"punto_like_work_safe"}
        self.assertEqual(ns["resolve_script"]("пунто",[app])[0],self.script)
        self.assertIsNone(ns["resolve_script"]("notepad.exe",[app])[0])

    def test_choice_self_updater_remains_single_file(self):
        source=SOURCE.read_text(encoding="utf-8-sig")
        for marker in ("def choice_export_bundle(", "def choice_import_bundle(",
                       "def _choice_service_tick(", "def _choice_local_command(",
                       'env.insert("CHOICE_HEALTH_FILE"', "def _self_update_start("):
            self.assertIn(marker,source)


if __name__ == "__main__":
    unittest.main()
