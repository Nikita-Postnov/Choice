"""Regression tests for sources and execution of Choice automation targets.

Tests only the controller's pure methods: the Windows GUI and PySide6 are not
required for testing script collection and command routing.
"""
import ast
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest


MODULE_PATH = Path(__file__).resolve().parents[1] / "choice_automations.py"
METHODS = ("targets", "script_path", "stored_path", "execute")


class CaptureTimer:
    calls = []

    @classmethod
    def singleShot(cls, milliseconds, action):
        cls.calls.append((milliseconds, action))


def manager_methods():
    tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8-sig"))
    klass = next(
        item for item in tree.body
        if isinstance(item, ast.ClassDef) and item.name == "ChoiceAutomationManager"
    )
    methods = [item for item in klass.body
               if isinstance(item, ast.FunctionDef) and item.name in METHODS]
    if len(methods) != len(METHODS):
        raise AssertionError("Automation manager methods changed")
    module = ast.Module(body=[
        ast.ClassDef(name="TestableManager", bases=[], keywords=[],
                     body=methods, decorator_list=[])
    ], type_ignores=[])
    namespace = {"Path": Path, "QTimer": CaptureTimer}
    exec(compile(ast.fix_missing_locations(module), str(MODULE_PATH), "exec"),
         namespace)
    return namespace["TestableManager"]


class AutomationTargetTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root / "Data").mkdir()
        self.scripts = self.root / "Scripts"
        self.scripts.mkdir()
        self.launcher = SimpleNamespace(
            all_scripts=[], settings=SimpleNamespace(
                home_cards=[], favorites=[], autostart_scripts=[],
                github_scripts={}))
        self.started = []
        self.stopped = []
        self.errors = []
        self.launcher._start_script_direct = lambda script, clear_output=False: (
            self.started.append((script, clear_output)))
        self.launcher._run_ids_for_script = lambda script: [17]
        self.launcher._stop_run_ids = self.stopped.append
        self.launcher._append_error = self.errors.append
        manager = manager_methods()
        self.manager = manager()
        self.manager.path = self.root / "Data" / "choice_automations.json"
        self.manager.launcher = self.launcher
        CaptureTimer.calls.clear()

    def script(self, name):
        path = self.scripts / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("pass\n", encoding="utf-8")
        return str(path.resolve())

    def test_all_visible_scripts_without_home_cards(self):
        first = self.script("one.py")
        second = self.script("two.pyw")
        self.launcher.all_scripts = [Path(first), Path(second)]
        self.assertEqual(set(self.manager.targets()), {first, second})

    def test_includes_registered_outside_scan_and_no_duplicates(self):
        scanned = self.script("scan.py")
        card = self.script("card.py")
        favorite = self.script("favorite.pyw")
        autostart = self.script("autostart.py")
        github = self.script("github.py")
        self.launcher.all_scripts = [Path(scanned), Path(card)]
        self.launcher.settings.home_cards = [card]
        self.launcher.settings.favorites = [favorite, scanned]
        self.launcher.settings.autostart_scripts = [autostart]
        self.launcher.settings.github_scripts = {github: {"repo": "Choice"}}
        self.assertEqual(set(self.manager.targets()),
                         {scanned, card, favorite, autostart, github})

    def test_internal_scripts_missing_and_invalid_files_excluded(self):
        internal = [
            "Choice.pyw", "choice_automations.py",
            "choice_maintenance.py", "choice_self_update.py"
        ]
        for name in internal:
            (self.root / name).write_text("pass\n", encoding="utf-8")
        valid = self.script("enabled.PYW")
        invalid = self.script("readme.txt")
        values = [*(self.root / name for name in internal),
                  Path(valid), invalid, self.scripts / "missing.py", None]
        self.launcher.all_scripts = values
        self.assertEqual(self.manager.targets(), {valid: "enabled.PYW"})

    def test_symlink_excluded(self):
        destination = self.script("actual.py")
        link = self.scripts / "link.py"
        try:
            link.symlink_to(Path(destination))
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks are restricted")
        self.launcher.all_scripts = [link]
        self.assertEqual(self.manager.targets(), {})

    def test_execute_works_for_non_card_script(self):
        target = self.script("unlisted.py")
        self.launcher.all_scripts = [Path(target)]
        self.assertEqual(self.launcher.settings.home_cards, [])
        rule = {"steps": [
            {"action": "start", "script": self.manager.stored_path(target)},
            {"action": "stop", "script": self.manager.stored_path(target)},
        ]}
        self.manager.execute(rule)
        self.assertEqual([ms for ms, _ in CaptureTimer.calls], [0, 500])
        for _, fn in CaptureTimer.calls:
            fn()
        self.assertEqual(self.started, [(target, False)])
        self.assertEqual(self.stopped, [[17]])
        self.assertFalse(self.errors)

    def test_missing_script_remains_blocked(self):
        self.manager.execute({"steps": [
            {"action": "start", "script": "Scripts/missing.py"},
        ]})
        self.assertFalse(CaptureTimer.calls)
        self.assertEqual(len(self.errors), 1)
        self.assertIn("Choice", self.errors[0])


if __name__ == "__main__":
    unittest.main()
