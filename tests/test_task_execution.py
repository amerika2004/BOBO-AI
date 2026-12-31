import tempfile
import unittest
from pathlib import Path

from jarvis import task_execution as execution
from jarvis.memory import MemoryStore


class TaskExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "tasks.sqlite3"
        self.store = MemoryStore(self.path, owner_id="one")
        self.task = self.store.create_task("Example")
        execution.set_steps(self.store, self.task.id, ["first", "second"])

    def tearDown(self):
        self.temp.cleanup()

    def test_resume_skips_completed_steps(self):
        calls = []
        def execute(step):
            calls.append(step)
            return step.upper()
        verify = lambda step, result: result == step.upper()
        self.assertTrue(execution.run_next(self.store, self.task.id, execute, verify))
        reopened = MemoryStore(self.path, owner_id="one")
        self.assertTrue(execution.run_next(reopened, self.task.id, execute, verify))
        self.assertFalse(execution.run_next(reopened, self.task.id, execute, verify))
        self.assertEqual(calls, ["first", "second"])

    def test_failure_requires_resolution(self):
        with self.assertRaises(ValueError):
            execution.run_next(self.store, self.task.id, lambda step: 1, lambda *_: False)
        with self.assertRaises(ValueError):
            execution.run_next(self.store, self.task.id, lambda step: 1, lambda *_: True)
        execution.resolve_step(self.store, self.task.id, 0, completed=False)
        self.assertEqual(execution.get_steps(self.store, self.task.id)[0]["status"], "pending")
