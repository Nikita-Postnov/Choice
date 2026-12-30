import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from choice_automations import ChoiceAutomationManager


class FakeLauncher:
    def __init__(self, cards):
        self.settings = SimpleNamespace(home_cards=cards)
        self.started = []
        self.stopped = []
        self.errors = []

    def _append_error(self, message):
        self.errors.append(message)

    def _start_script_direct(self, path, clear_output=False):
        self.started.append(path)

    def _run_ids_for_script(self, path):
        return [10]

    def _stop_run_ids(self, ids):
        self.stopped.append(ids)


class AutomationSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.script = self.root / "notes_app.py"
        self.script.write_text("pass\n", encoding="utf-8")
        self.other = self.root / "unlisted.py"
        self.other.write_text("pass\n", encoding="utf-8")
        self.launcher = FakeLauncher([str(self.script)])
        self.manager = ChoiceAutomationManager.__new__(ChoiceAutomationManager)
        self.manager.launcher = self.launcher
        self.manager.path = self.root / "Data" / "choice_automations.json"
        self.manager.rules = []
        self.manager.last_run = {}

    def test_unlisted_script_cannot_run(self):
        with patch("choice_automations.QTimer.singleShot") as schedule:
            self.manager.execute({"steps": [{"action": "start", "script": str(self.other)}]})
        schedule.assert_not_called()
        self.assertTrue(self.launcher.errors)

    def test_allowed_script_can_be_started(self):
        with patch("choice_automations.QTimer.singleShot") as schedule:
            self.manager.execute({"steps": [{"action": "start", "script": str(self.script)}]})
        schedule.assert_called_once()
        schedule.call_args.args[1]()
        self.assertEqual(self.launcher.started, [str(self.script)])

    def test_new_scripts_remain_disabled_until_user_enables(self):
        self.manager.rules = [{
            "id": "abc", "name": "Тест", "enabled": False,
            "trigger": "startup", "minutes": 0,
            "steps": [{"action": "start", "script": str(self.script)}],
        }]
        with patch("choice_automations.QTimer.singleShot") as schedule:
            self.manager.startup()
        schedule.assert_not_called()

    def test_corrupt_configuration_is_ignored(self):
        self.manager.path.parent.mkdir(parents=True)
        self.manager.path.write_text("{not JSON", encoding="utf-8")
        self.assertEqual(self.manager.load(), [])

    def test_portable_script_path_roundtrip(self):
        relative = self.manager.stored_path(str(self.script))
        self.assertFalse(Path(relative).is_absolute())
        self.assertEqual(self.manager.script_path(relative), str(self.script.resolve()))


if __name__ == "__main__":
    unittest.main()
