import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


SOURCE = Path(__file__).resolve().parents[1] / "Choice.pyw"


def load_uptime_method(env):
    module = ast.parse(SOURCE.read_text(encoding="utf-8-sig"), filename=str(SOURCE))
    launcher = next(
        node for node in module.body
        if isinstance(node, ast.ClassDef) and node.name == "FriendlyLauncher"
    )
    method = next(
        node for node in launcher.body
        if isinstance(node, ast.FunctionDef) and node.name == "_update_running_uptimes"
    )
    isolated = ast.Module(body=[method], type_ignores=[])
    ast.fix_missing_locations(isolated)
    exec(compile(isolated, str(SOURCE), "exec"), env)
    return env["_update_running_uptimes"]


class FakeProcess:
    def __init__(self, state=1):
        self.current_state = state

    def state(self):
        return self.current_state

    def processId(self):
        return 111


class FakeItem:
    def __init__(self, rid=1):
        self.rid = rid
        self.value = ""
        self.writes = 0

    def data(self, role):
        return self.rid

    def text(self):
        return self.value

    def setText(self, value):
        self.value = value
        self.writes += 1


class FakePsutilProcess:
    def __init__(self, pid):
        self.pid = pid
        self.reads = 0

    def memory_info(self):
        self.reads += 1
        return SimpleNamespace(rss=128 * 1048576)

    def cpu_percent(self, interval=0):
        return 0.0


class ChoiceMonitoringTests(unittest.TestCase):
    def setUp(self):
        self.clock = SimpleNamespace(now=100.0)
        self.process = FakeProcess()
        self.item = FakeItem()
        self.psutil_process = FakePsutilProcess(111)
        self.psutil = SimpleNamespace(
            NoSuchProcess=type("NoSuchProcess", (Exception,), {}),
            AccessDenied=type("AccessDenied", (Exception,), {}),
            Process=Mock(return_value=self.psutil_process),
        )
        self.launcher = SimpleNamespace(
            running_list=SimpleNamespace(count=lambda: 1, item=lambda _: self.item),
            processes={1: self.process},
            proc_start_time={1: 30.0},
            proc_info={1: {"script": "Nicholas.py"}},
            _psutil_procs={},
            _proc_resource_cache={},
            _last_resource_sample=0.0,
            _home_running_signature=None,
            _refresh_home_cards=Mock(),
        )
        self.fn = load_uptime_method({
            "HAS_PSUTIL": True,
            "psutil": self.psutil,
            "QProcess": SimpleNamespace(NotRunning=0),
            "Qt": SimpleNamespace(UserRole=123),
            "Path": Path,
            "fmt_duration": lambda x: "01:10",
            "time": SimpleNamespace(monotonic=lambda: self.clock.now, time=lambda: 100.0),
        })

    def test_cpu_memory_are_sampled_every_three_seconds(self):
        self.fn(self.launcher)
        self.assertEqual(self.psutil_process.reads, 1)
        self.clock.now = 101.0
        self.fn(self.launcher)
        self.clock.now = 102.0
        self.fn(self.launcher)
        self.assertEqual(self.psutil_process.reads, 1)
        self.clock.now = 103.0
        self.fn(self.launcher)
        self.assertEqual(self.psutil_process.reads, 2)
        self.assertIn("RAM:128MB", self.item.value)

    def test_cards_only_refresh_on_running_set_change(self):
        self.fn(self.launcher)
        self.fn(self.launcher)
        self.launcher._refresh_home_cards.assert_called_once()
        self.process.current_state = 0
        self.fn(self.launcher)
        self.assertEqual(self.launcher._refresh_home_cards.call_count, 2)

    def test_no_duplicate_text_write_if_time_and_metrics_stable(self):
        self.fn(self.launcher)
        first_writes = self.item.writes
        self.clock.now = 101.0
        self.fn(self.launcher)
        self.assertEqual(self.item.writes, first_writes)


if __name__ == "__main__":
    unittest.main()
