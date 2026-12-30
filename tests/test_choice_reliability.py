"""Regression tests for failed, delayed and excluded updates/automations."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('choice_reliability_test', str(ROOT / 'Choice.pyw'))
spec = importlib.util.spec_from_loader(loader.name, loader)
choice = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = choice
loader.exec_module(choice)
from choice_automations import ChoiceAutomationManager
from choice_self_update import validate_source


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.script = self.root / 'example.py'
        self.script.write_bytes(b'print(1)\n')
        self.app = Mock()
        self.app._allow_quit = False
        self.app._editor_file_path = str(self.script)
        self.app.code_editor.document().isModified.return_value = True
        self.app._is_same_script_running.return_value = True
        self.app._run_ids_for_script.return_value = [7]
        self.result = {'operation': 'pull', 'script': str(self.script),
                       'data': b'print(2)\n', 'bundle': None, 'unchanged': False}

    def test_self_update_rejects_uncompilable_ast(self):
        for source in (b'return 1\n', b'break\n', b'continue\n', b'await f()\n'):
            with self.subTest(source=source), self.assertRaises(SyntaxError):
                validate_source(source)

    def test_required_module_rejects_uncompilable_ast(self):
        with patch.object(choice, 'github_api_script', return_value={'content': b'return 1\n'}):
            with self.assertRaises(SyntaxError):
                choice.choice_fetch_required_modules(choice.CHOICE_UPDATE_SOURCE, '')

    def test_bulk_does_not_stop_excluded_notes_or_dirty_editor(self):
        notes = str(self.root / 'notes_app.py')
        other = str(self.root / 'other.py')
        self.app._run_ids_for_script.side_effect = lambda path: [7] if path == other else [99]
        result = {'updates': [(path, {Path(path).name: b'pass\n'})
                              for path in (notes, str(self.script), other)],
                  'errors': [], 'current': []}
        with patch.object(choice, 'choice_notes_running', return_value=True), \
             patch.object(choice.QMessageBox, 'question', return_value=choice.QMessageBox.Yes), \
             patch.object(choice.QTimer, 'singleShot'):
            choice.FriendlyLauncher._bulk_update_finished(self.app, result, None)
        self.app._stop_run_ids.assert_called_once_with([7])
        self.assertEqual(self.app._bulk_pending_update[0], [(other, {'other.py': b'pass\n'})])
        self.assertEqual(self.app._bulk_pending_update[1], [other])

    def test_bulk_rechecks_dirty_editor_after_waiting_for_stop(self):
        self.app._is_same_script_running.return_value = False
        with patch.object(choice.QMessageBox, 'information'), \
             patch.object(choice, 'choice_install_github_bundle') as install:
            choice.FriendlyLauncher._bulk_apply_updates(
                self.app, [(str(self.script), {self.script.name: b'print(2)\n'})],
                [str(self.script)], [], [])
        install.assert_not_called()
        self.app._start_script_direct.assert_called_once_with(str(self.script), clear_output=False)
        self.assertEqual(self.script.read_bytes(), b'print(1)\n')

    def test_single_does_not_stop_after_editor_becomes_dirty(self):
        with patch.object(choice.QMessageBox, 'question', return_value=choice.QMessageBox.Yes), \
             patch.object(choice.QMessageBox, 'information'), \
             patch.object(choice.QTimer, 'singleShot'):
            choice.FriendlyLauncher._github_finished(self.app, self.result, None)
        self.app._stop_run_ids.assert_not_called()
        self.app._github_install_ready.assert_not_called()

    def test_single_install_rechecks_dirty_editor_and_restarts_old_version(self):
        self.app._is_same_script_running.return_value = False
        with patch.object(choice.QMessageBox, 'warning'):
            choice.FriendlyLauncher._github_install_ready(self.app, self.result, restart=True)
        self.assertEqual(self.script.read_bytes(), b'print(1)\n')
        self.app._start_script_direct.assert_called_once_with(str(self.script), clear_output=False)

    def make_manager(self):
        manager = ChoiceAutomationManager.__new__(ChoiceAutomationManager)
        manager.path = self.root / 'Data' / 'choice_automations.json'
        manager.launcher = Mock()
        manager.launcher.all_scripts = [self.script]
        manager.launcher.settings = SimpleNamespace(home_cards=[])
        manager.last_run = {}
        return manager

    def test_automation_excludes_shutdown_helper_and_update_backup(self):
        manager = self.make_manager()
        paths = [self.root / 'choice_shutdown.py',
                 self.root / 'Data' / 'choice_update' / 'Choice.next.pyw',
                 self.root / '.choice_backups' / 'bundle' / 'example.py']
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'pass\n')
        manager.launcher.all_scripts.extend(paths)
        self.assertEqual(set(manager.targets()), {str(self.script.resolve())})

    def test_automation_rechecks_target_before_delayed_action(self):
        manager = self.make_manager()
        with patch('choice_automations.QTimer.singleShot') as schedule:
            manager.execute({'steps': [{'script': str(self.script), 'action': 'start'}]})
        manager.launcher.all_scripts.clear()
        schedule.call_args.args[1]()
        manager.launcher._start_script_direct.assert_not_called()

    def test_automation_invalid_path_does_not_interrupt_other_steps(self):
        manager = self.make_manager()
        with patch('choice_automations.QTimer.singleShot') as schedule:
            manager.execute({'steps': [{'script': '\x00', 'action': 'start'},
                                       {'script': str(self.script), 'action': 'start'}]})
        schedule.assert_called_once()
        schedule.call_args.args[1]()
        manager.launcher._start_script_direct.assert_called_once()

    def test_malformed_enabled_value_does_not_run_on_startup(self):
        manager = self.make_manager()
        manager.rules = [{'enabled': 'false', 'trigger': 'startup',
                          'steps': [{'script': str(self.script), 'action': 'start'}]}]
        with patch('choice_automations.QTimer.singleShot') as schedule:
            manager.startup()
        schedule.assert_not_called()


if __name__ == '__main__':
    unittest.main()
