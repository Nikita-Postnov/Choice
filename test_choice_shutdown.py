import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import QProcess

from choice_shutdown import ChoiceShutdownManager


class FakeProcess:
    def __init__(self, state=QProcess.Running, pid=123):
        self.current_state = state
        self.pid = pid
        self.writes = []
        self.terminated = False
        self.killed = False

    def state(self):
        return self.current_state

    def processId(self):
        return self.pid

    def write(self, data):
        self.writes.append(data)

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True
        self.current_state = QProcess.NotRunning


class FakeLauncher:
    def __init__(self, processes):
        self.processes = processes
        self.proc_info = {
            rid: {"script": f"C:/Choice/{rid}.py"} for rid in processes
        }
        self._manually_stopped = set()
        self._pending_restarts = {}
        self._allow_quit = False
        self._own_family = Mock(return_value=[])
        self._kill_family = Mock()


def manager_for(launcher):
    manager = ChoiceShutdownManager.__new__(ChoiceShutdownManager)
    manager.launcher = launcher
    manager.plan = None
    manager.phase = "idle"
    manager.timer = SimpleNamespace(stop=Mock())
    manager.dialog = None
    manager.countdown_label = None
    manager.warning_deadline = 0
    manager.stop_deadline = 0
    manager.terminate_deadline = 0
    manager.pending = []
    manager.observed_families = {}
    manager.observed_names = {}
    manager.cancel_button = None
    manager.saved_timers = {}
    manager.force_used = False
    return manager


class ChoiceShutdownTests(unittest.TestCase):
    def test_time_interval_trigger(self):
        launcher = FakeLauncher({})
        manager = manager_for(launcher)
        manager.plan = {"trigger": "after", "deadline": time.monotonic() - 1}
        self.assertTrue(manager._condition_met())

    def test_clock_time_trigger(self):
        launcher = FakeLauncher({})
        manager = manager_for(launcher)
        manager.plan = {"trigger": "at", "timestamp": time.time() - 1}
        self.assertTrue(manager._condition_met())

    def test_selected_script_trigger_waits_for_that_run_id(self):
        process = FakeProcess()
        launcher = FakeLauncher({7: process})
        manager = manager_for(launcher)
        manager.plan = {"trigger": "script", "run_id": 7}
        self.assertFalse(manager._condition_met())
        process.current_state = QProcess.NotRunning
        self.assertTrue(manager._condition_met())

    def test_all_scripts_trigger_requires_every_managed_process_to_stop(self):
        process = FakeProcess()
        launcher = FakeLauncher({7: process})
        manager = manager_for(launcher)
        manager.plan = {"trigger": "all"}
        self.assertFalse(manager._condition_met())
        process.current_state = QProcess.NotRunning
        self.assertTrue(manager._condition_met())

    def test_shutdown_requests_graceful_stop_without_automatic_kill(self):
        process = FakeProcess()
        launcher = FakeLauncher({7: process})
        manager = manager_for(launcher)
        manager.plan = {"grace_seconds": 30}
        manager.phase = "warning"
        manager._begin_stopping()
        self.assertEqual(process.writes, [b"\x03"])
        self.assertFalse(process.terminated)
        self.assertFalse(process.killed)
        self.assertIn(7, launcher._manually_stopped)
        self.assertEqual(manager.phase, "stopping")

    def test_os_terminate_is_sent_only_after_initial_graceful_window(self):
        process = FakeProcess()
        manager = manager_for(FakeLauncher({7: process}))
        manager.pending = [{
            "rid": 7, "process": process, "pid": 123,
            "family": [], "name": "7.py", "terminate_sent": False,
        }]
        manager.phase = "stopping"
        manager.terminate_deadline = time.monotonic() - 1
        manager.stop_deadline = time.monotonic() + 20
        manager.countdown_label = None
        manager._poll_stopping()
        self.assertTrue(process.terminated)
        self.assertFalse(process.killed)

    def test_process_timeout_does_not_force_kill_automatically(self):
        process = FakeProcess()
        launcher = FakeLauncher({7: process})
        manager = manager_for(launcher)
        manager.pending = [{
            "rid": 7, "process": process, "pid": 123,
            "family": [], "name": "7.py",
        }]
        manager.phase = "stopping"
        manager.stop_deadline = time.monotonic() - 1
        manager._show_blocked_dialog = Mock()
        manager._poll_stopping()
        manager._show_blocked_dialog.assert_called_once()
        self.assertFalse(process.killed)

    def test_orphaned_worker_is_retained_after_parent_script_exits(self):
        class Child:
            pid = 456

            def is_running(self):
                return True

        process = FakeProcess()
        launcher = FakeLauncher({7: process})
        launcher._own_family.return_value = [Child()]
        manager = manager_for(launcher)
        manager.observe_process(7)
        launcher.processes.clear()
        launcher.proc_info.clear()
        manager.plan = {"grace_seconds": 30}
        manager.phase = "warning"
        manager._begin_stopping()
        self.assertEqual(len(manager.pending), 1)
        self.assertIsNone(manager.pending[0]["process"])
        self.assertTrue(manager._pending_alive())

    def test_finished_process_uses_saved_pid_for_worker_lookup(self):
        class Child:
            pid = 789

            def is_running(self):
                return True

        process = FakeProcess(pid=0)
        launcher = FakeLauncher({7: process})
        launcher.proc_info[7]["pid"] = 321
        launcher._own_family.return_value = [Child()]
        manager = manager_for(launcher)
        manager.observe_process(7)
        launcher._own_family.assert_called_with(321)
        self.assertIn(789, manager.observed_families[7])

    def test_child_worker_is_counted_until_it_exits(self):
        class Child:
            def is_running(self):
                return True
        process = FakeProcess(state=QProcess.NotRunning)
        launcher = FakeLauncher({})
        manager = manager_for(launcher)
        manager.pending = [{
            "rid": 7, "process": process, "pid": 123,
            "family": [Child()], "name": "7.py",
        }]
        self.assertTrue(manager._pending_alive())


if __name__ == "__main__":
    unittest.main()
