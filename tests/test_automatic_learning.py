import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from jarvis import automatic_learning, learning
from jarvis.memory import MemoryStore
from jarvis.memory.cognitive import CognitiveMemory


class AutomaticLearningTests(unittest.TestCase):
    def test_duplicate_detection_does_not_promote(self):
        memory = SimpleNamespace(content="A scene loads in the background.")
        self.assertEqual(
            automatic_learning.assess_knowledge(memory.content, [memory]), "duplicate"
        )

    def test_background_consolidation_only_stages_drafts_and_episodes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path, owner_id="one")
            page = SimpleNamespace(
                title="Example", url="https://example.com",
                content="A scene loads in the background with asynchronous asset streaming.",
                retrieved_at="2026-01-01",
            )
            learning.propose_page_candidates(store, page)
            task = store.create_task("Example task", description="Check a completed workflow")
            store.update_task(task.id, status="completed")
            automatic_learning.run_cycle(path)
            automatic_learning.run_cycle(path)

            self.assertEqual(list(store.iter_memories()), [])
            cognitive = CognitiveMemory(path, owner_id="one")
            candidates = cognitive.list_candidates()
            episodes = cognitive.list_episodes()
            self.assertEqual(len(candidates), 1)
            self.assertEqual(candidates[0]["state"], "draft")
            self.assertEqual(len(episodes), 1)
            self.assertEqual(episodes[0]["event_type"], "task.completed")
            self.assertEqual(
                len(list(MemoryStore(path, owner_id="two").iter_memories())), 0
            )
            self.assertEqual(
                len(CognitiveMemory(path, owner_id="two").list_candidates()), 0
            )

    def test_deleted_conversation_keeps_host_record(self):
        with tempfile.TemporaryDirectory() as directory:
            store = MemoryStore(Path(directory) / "memory.sqlite3", owner_id="one")
            conversation = store.create_conversation()
            store.add_message(conversation, "user", "Hello")
            self.assertTrue(store.delete_conversation(conversation))
            self.assertEqual(store.get_messages(conversation), [])
            with store._session() as db:
                row = db.execute(
                    "SELECT content FROM conversation_records WHERE conversation_id=?",
                    (conversation,),
                ).fetchone()
            self.assertEqual(row[0], "Hello")


if __name__ == "__main__":
    unittest.main()
