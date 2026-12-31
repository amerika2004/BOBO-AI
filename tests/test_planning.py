import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from jarvis import planning, task_execution
from jarvis.memory import MemoryStore


class PlanningTests(unittest.TestCase):
    def test_plan_runs_and_persists_results(self):
        with tempfile.TemporaryDirectory() as directory:
            store = MemoryStore(Path(directory) / "tasks.sqlite3", owner_id="one")
            client = Mock()
            client.structured_chat.side_effect = [{"goal": "Compare options", "objects": [],
                                                    "fields": [], "clarification": ""}, {"steps": [
                {"kind": "analyze", "instruction": "Compare"},
                {"kind": "write", "instruction": "Summarize"}]}]
            client.chat.side_effect = ["Comparison", "Summary"]
            reply, task_id = planning.complete_goal(store, client, Mock(), "Compare options")
            self.assertEqual(reply, "Summary")
            self.assertEqual(store.get_task(task_id).status, "completed")
            self.assertEqual([s["status"] for s in task_execution.get_steps(store, task_id)],
                             ["completed", "completed"])
            self.assertIn("Comparison", client.chat.call_args.args[0][1]["content"])

    def test_rejects_invalid_plan(self):
        with self.assertRaises(ValueError):
            planning.validate_plan({"steps": [{"kind": "unknown", "instruction": "x"}]})
