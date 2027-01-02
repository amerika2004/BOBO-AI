import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from jarvis import automatic_learning, learning, task_execution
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
            conversation = store.create_conversation()
            store.log_tool_action(
                "search", "completed", ["query"], "sensitive result summary",
                conversation_id=conversation,
            )
            task = store.create_task(
                "Example task", description="Check a completed workflow",
                project="Project Alpha",
            )
            task_execution.set_steps(store, task.id, ["Inspect inputs", "Verify output"])
            with store._session() as db:
                db.execute(
                    "UPDATE task_steps SET status='completed' WHERE task_id=?",
                    (task.id,),
                )
            store.update_task(task.id, status="completed")
            automatic_learning.run_cycle(path)
            automatic_learning.run_cycle(path)

            self.assertEqual(list(store.iter_memories()), [])
            cognitive = CognitiveMemory(path, owner_id="one")
            candidates = cognitive.list_candidates()
            episodes = cognitive.list_episodes()
            self.assertEqual(len(candidates), 2)
            self.assertTrue(all(item["state"] == "draft" for item in candidates))
            procedure = next(item for item in candidates if item["kind"] == "procedure")
            self.assertEqual(procedure["project"], "Project Alpha")
            self.assertEqual(
                procedure["content"],
                "1. Inspect inputs\n2. Verify output",
            )
            self.assertEqual(len(episodes), 4)
            tool_episode = next(
                item for item in episodes if item["event_type"] == "tool.completed"
            )
            tool_payload = json.loads(tool_episode["payload_json"])
            self.assertEqual(tool_payload["tool_name"], "search")
            self.assertIn("summary_hash", tool_payload)
            self.assertNotIn("sensitive result summary", tool_episode["payload_json"])
            task_episode = next(
                item for item in episodes if item["event_type"] == "task.completed"
            )
            step_episodes = [
                item for item in episodes if item["event_type"] == "task.step.completed"
            ]
            self.assertEqual(len(step_episodes), 2)
            self.assertEqual(
                json.loads(task_episode["payload_json"])["project"], "Project Alpha"
            )
            positions = {
                json.loads(item["payload_json"])["step_position"]: item["id"]
                for item in step_episodes
            }
            links = cognitive.list_episode_links(positions[0])
            self.assertEqual(
                [(item["source_id"], item["target_id"], item["relation"]) for item in links],
                [
                    (positions[0], positions[1], "followed_by"),
                ],
            )
            completion_links = cognitive.list_episode_links(task_episode["id"])
            self.assertEqual(
                [(item["source_id"], item["target_id"]) for item in completion_links],
                [(positions[1], task_episode["id"])],
            )
            self.assertEqual(
                len(list(MemoryStore(path, owner_id="two").iter_memories())), 0
            )
            self.assertEqual(
                len(CognitiveMemory(path, owner_id="two").list_candidates()), 0
            )

    def test_explicit_long_term_memories_are_staged_as_owner_scoped_drafts(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path, owner_id="one")
            memory = store.create_memory(
                "long_term",
                "Test phrase",
                "NEBULA-742",
                source="explicit user instruction",
                confidence=1.0,
            )

            automatic_learning.run_cycle(path)
            automatic_learning.run_cycle(path)

            cognitive = CognitiveMemory(path, owner_id="one")
            candidates = cognitive.list_candidates()
            self.assertEqual(len(candidates), 1)
            candidate = candidates[0]
            self.assertEqual(candidate["id"], automatic_learning._stable_id(
                "one", "memory", memory.id
            ))
            self.assertEqual(candidate["kind"], "semantic_fact")
            self.assertEqual(candidate["title"], "Test phrase")
            self.assertEqual(candidate["content"], "NEBULA-742")
            self.assertEqual(candidate["state"], "draft")
            self.assertEqual(candidate["confidence"], 1.0)
            provenance = json.loads(candidate["provenance_json"])
            self.assertEqual(provenance["source_type"], "legacy_memory")
            self.assertEqual(provenance["source_id"], str(memory.id))
            self.assertEqual(provenance["memory_kind"], "long_term")
            self.assertEqual(
                CognitiveMemory(path, owner_id="two").list_candidates(), []
            )

    def test_forgotten_explicit_memory_candidate_is_not_recreated(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path, owner_id="one")
            store.create_memory(
                "long_term", "Private fact", "Private content",
                source="explicit user instruction",
            )
            automatic_learning.run_cycle(path)
            cognitive = CognitiveMemory(path, owner_id="one")
            candidate = cognitive.list_candidates()[0]

            cognitive.forget_candidate(
                candidate["id"], reason="User requested deletion"
            )
            automatic_learning.run_cycle(path)

            self.assertIsNone(cognitive.get_candidate(candidate["id"]))
            self.assertEqual(cognitive.list_candidates(), [])

    def test_forgotten_procedure_draft_is_not_recreated_by_consolidation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path, owner_id="one")
            task = store.create_task("Private workflow", project="Project Alpha")
            task_execution.set_steps(
                store, task.id, ["Read private input", "Validate result"]
            )
            with store._session() as db:
                db.execute(
                    "UPDATE task_steps SET status='completed' WHERE task_id=?",
                    (task.id,),
                )
            store.update_task(task.id, status="completed")
            automatic_learning.run_cycle(path)

            cognitive = CognitiveMemory(path, owner_id="one")
            procedure = next(
                item for item in cognitive.list_candidates()
                if item["kind"] == "procedure"
            )
            self.assertEqual(
                json.loads(procedure["provenance_json"])["source_type"],
                "task_procedure",
            )
            cognitive.forget_candidate(procedure["id"], reason="User requested deletion")
            automatic_learning.run_cycle(path)
            self.assertIsNone(cognitive.get_candidate(procedure["id"]))
            self.assertEqual(
                [item for item in cognitive.list_candidates() if item["kind"] == "procedure"],
                [],
            )

    def test_single_step_task_does_not_create_procedure_candidate(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path, owner_id="one")
            task = store.create_task("Single action")
            task_execution.set_steps(store, task.id, ["Perform one action"])
            with store._session() as db:
                db.execute(
                    "UPDATE task_steps SET status='completed' WHERE task_id=?",
                    (task.id,),
                )
            store.update_task(task.id, status="completed")
            automatic_learning.run_cycle(path)

            candidates = CognitiveMemory(path, owner_id="one").list_candidates()
            self.assertEqual(
                [item for item in candidates if item["kind"] == "procedure"],
                [],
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
