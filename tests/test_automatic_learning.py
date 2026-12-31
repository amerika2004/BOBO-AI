import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from jarvis import automatic_learning, learning
from jarvis.memory import MemoryStore


class AutomaticLearningTests(unittest.TestCase):
    def test_duplicate_and_possible_conflict(self):
        memory = SimpleNamespace(content="Сцена загружается в фоновом режиме.")
        self.assertEqual(automatic_learning.assess_knowledge(memory.content, [memory]), "duplicate")
        self.assertEqual(automatic_learning.assess_knowledge(
            "Сцена не загружается в фоновом режиме.", [memory]), "possible_conflict")

    def test_consolidates_once_without_manual_review(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path, owner_id="one")
            page = SimpleNamespace(title="Example", url="https://example.com",
                                   content="A scene loads in the background.",
                                   retrieved_at="2026-01-01")
            learning.propose_page_candidates(store, page)
            task = store.create_task("Example task")
            store.update_task(task.id, status="completed")
            automatic_learning.run_cycle(path)
            automatic_learning.run_cycle(path)
            self.assertEqual(len(list(store.iter_memories())), 2)
            self.assertEqual(list(MemoryStore(path, owner_id="two").iter_memories()), [])

    def test_deleted_conversation_keeps_host_record(self):
        with tempfile.TemporaryDirectory() as directory:
            store = MemoryStore(Path(directory) / "memory.sqlite3", owner_id="one")
            conversation = store.create_conversation()
            store.add_message(conversation, "user", "Hello")
            self.assertTrue(store.delete_conversation(conversation))
            self.assertEqual(store.get_messages(conversation), [])
            with store._session() as db:
                row = db.execute("SELECT content FROM conversation_records WHERE conversation_id=?",
                                 (conversation,)).fetchone()
            self.assertEqual(row[0], "Hello")
