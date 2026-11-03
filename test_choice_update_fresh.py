import ast
import base64
import hashlib
import io
import json
import re
import unittest
import urllib.parse
import urllib.request
import urllib.error
import uuid
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().with_name("Choice.pyw")


def isolated_fetch():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
    selected = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == "github_api_script")
    namespace = {
        "github_validate_config": lambda value: value,
        "urllib": urllib, "uuid": uuid, "hashlib": hashlib,
        "base64": base64, "json": json,
    }
    exec(compile(ast.Module(body=[selected], type_ignores=[]), str(SOURCE), "exec"), namespace)
    return namespace["github_api_script"]


class FakeResponse:
    def __init__(self, content):
        self.content = content

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size):
        return self.content


class ChoiceUpdateFreshTests(unittest.TestCase):
    def setUp(self):
        self.fetch = isolated_fetch()
        self.config = {
            "owner": "Nikita-Postnov", "repo": "Choice",
            "branch": "main", "path": "Choice.pyw",
        }
        self.raw = b"print('test')"
        self.sha = hashlib.sha1(
            b"blob " + str(len(self.raw)).encode("ascii") + bytes([0]) + self.raw
        ).hexdigest()
        self.response = json.dumps({
            "type": "file", "encoding": "base64",
            "content": base64.b64encode(self.raw).decode("ascii"),
            "sha": self.sha,
        }).encode("utf-8")

    def test_fresh_read_uses_cache_busting_and_no_cache_headers(self):
        seen = []
        def open_url(request, timeout):
            seen.append(request)
            return FakeResponse(self.response)
        with patch.object(urllib.request, "urlopen", side_effect=open_url):
            result = self.fetch(self.config, "", fresh=True)
        self.assertEqual(result["content"], self.raw)
        self.assertEqual(result["sha"], self.sha)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(seen[0].full_url).query)
        self.assertEqual(query["ref"], ["main"])
        self.assertEqual(len(query["_choice_request"][0]), 32)
        self.assertIn("no-cache", seen[0].get_header("Cache-control").lower())

    def test_standard_read_does_not_change_parameters(self):
        requests = []
        def open_url(request, timeout):
            requests.append(request)
            return FakeResponse(self.response)
        with patch.object(urllib.request, "urlopen", side_effect=open_url):
            self.fetch(self.config, "")
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(requests[0].full_url).query)
        self.assertEqual(query, {"ref": ["main"]})

    def test_update_code_contains_staged_hash_safeguard(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
        cls = next(node for node in tree.body
                   if isinstance(node, ast.ClassDef) and node.name == "FriendlyLauncher")
        check = next(node for node in cls.body
                     if isinstance(node, ast.FunctionDef) and node.name == "_self_update_finished")
        code = ast.get_source_segment(SOURCE.read_text(encoding="utf-8-sig"), check)
        self.assertIn("staged_file.read_bytes()", code)
        self.assertIn("local_file.read_bytes()", code)
        self.assertIn('self._set_choice_update_indicator("current")', code)


if __name__ == "__main__":
    unittest.main()
