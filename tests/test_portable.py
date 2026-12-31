import tempfile
import unittest
from pathlib import Path

from jarvis import community, task_execution
from jarvis.memory import MemoryStore
from jarvis.portable import export_data, import_data


class PortableTests(unittest.TestCase):
    def test_round_trip_and_repeat_import(self):
        with tempfile.TemporaryDirectory() as directory:
            source = MemoryStore(Path(directory) / "source.db", owner_id="one")
            dest = MemoryStore(Path(directory) / "dest.db", owner_id="two")
            memory = source.create_memory("project", "Example", "Details")
            source.set_memory_archived(memory.id, True)
            task = source.create_task("Task")
            task_execution.set_steps(source, task.id, ["step"])
            task_execution.run_next(source, task.id, lambda _: "result", lambda *_: True)
            community.save_preferences(source, {"theme": "light"})
            data = export_data(source)
            self.assertEqual(import_data(dest, data), {"memories": 1, "tasks": 1})
            self.assertEqual(import_data(dest, data), {"memories": 0, "tasks": 0})
            self.assertTrue(next(dest.iter_memories(include_archived=True)).archived_at)
            imported = next(dest.iter_tasks())
            self.assertEqual(task_execution.get_steps(dest, imported.id)[0]["status"], "completed")
            self.assertEqual(community.preferences(dest)["theme"], "light")
