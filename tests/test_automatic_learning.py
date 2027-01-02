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
                "one", "memory", f"{memory.id}:{memory.updated_at}"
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

    def test_legacy_memory_edit_supersedes_old_candidate_and_stages_new_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path, owner_id="one")
            memory = store.create_memory(
                "long_term", "Preference", "Old value", confidence=1.0,
            )
            automatic_learning.consolidate(store)
            cognitive = CognitiveMemory(path, owner_id="one")
            old_candidate = cognitive.list_candidates()[0]

            updated = store.update_memory(memory.id, content="New value")
            self.assertIsNotNone(updated)
            self.assertGreater(updated.updated_at, memory.updated_at)
            self.assertEqual(cognitive.get_candidate(old_candidate["id"])["state"], "superseded")

            automatic_learning.consolidate(store)
            candidates = cognitive.list_candidates()
            new_candidate = next(
                item for item in candidates
                if item["state"] == "draft" and item["content"] == "New value"
            )
            self.assertNotEqual(new_candidate["id"], old_candidate["id"])
            self.assertEqual(new_candidate["state"], "draft")
            self.assertEqual(
                json.loads(new_candidate["provenance_json"])["source_id"],
                str(memory.id),
            )

    def test_editing_promoted_legacy_memory_revokes_retrieval_and_evaluation(self):
        from jarvis.memory.evaluation import CandidatePromotionService, ReplayCase

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path, owner_id="one")
            memory = store.create_memory(
                "long_term", "Policy", "Old approved policy", confidence=1.0,
            )
            automatic_learning.consolidate(store)
            cognitive = CognitiveMemory(path, owner_id="one")
            candidate = cognitive.list_candidates()[0]

            class Reviewer:
                reviewer_id = "separate-reviewer-v1"

                def __call__(self, text, outcomes):
                    return {
                        "approved": True,
                        "rationale": "The source snapshot is internally consistent.",
                        "risks": [],
                    }

            service = CandidatePromotionService(
                cognitive,
                replay=lambda snapshot, value: snapshot + ":" + value,
                regression=lambda: True,
                reviewer=Reviewer(),
            )
            snapshot = cognitive.candidate_evaluation_text(candidate)
            result = service.promote(
                candidate["id"],
                [ReplayCase("source-revision", "input", snapshot + ":input")],
            )
            self.assertEqual(result.promotion["state"], "promoted")
            self.assertEqual(len(cognitive.retrieve_promoted("approved policy")), 1)

            store.update_memory(memory.id, content="New policy")

            self.assertEqual(
                cognitive.get_candidate(candidate["id"])["state"], "superseded",
            )
            self.assertEqual(cognitive.retrieve_promoted("approved policy"), [])
            with store._session() as db:
                artifacts = db.execute(
                    "SELECT COUNT(*) FROM cognitive_evaluations "
                    "WHERE owner_id=? AND candidate_id=?",
                    ("one", candidate["id"]),
                ).fetchone()[0]
            self.assertEqual(artifacts, 0)

    def test_legacy_memory_archive_and_restore_invalidate_each_source_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path, owner_id="one")
            memory = store.create_memory(
                "long_term", "Preference", "Remember this", confidence=1.0,
            )
            automatic_learning.consolidate(store)
            cognitive = CognitiveMemory(path, owner_id="one")
            first = cognitive.list_candidates()[0]

            self.assertTrue(store.set_memory_archived(memory.id, True))
            self.assertEqual(cognitive.get_candidate(first["id"])["state"], "superseded")
            automatic_learning.consolidate(store)
            self.assertEqual(
                [item for item in cognitive.list_candidates() if item["state"] == "draft"],
                [],
            )

            self.assertTrue(store.set_memory_archived(memory.id, False))
            automatic_learning.consolidate(store)
            drafts = [
                item for item in cognitive.list_candidates()
                if item["state"] == "draft"
            ]
            self.assertEqual(len(drafts), 1)
            self.assertNotEqual(drafts[0]["id"], first["id"])
            self.assertEqual(drafts[0]["content"], "Remember this")

    def test_legacy_memory_invalidation_is_owner_scoped(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            first_store = MemoryStore(path, owner_id="one")
            second_store = MemoryStore(path, owner_id="two")
            first_memory = first_store.create_memory(
                "long_term", "Shared title", "Owner one",
            )
            second_memory = second_store.create_memory(
                "long_term", "Shared title", "Owner two",
            )
            automatic_learning.consolidate(first_store)
            automatic_learning.consolidate(second_store)
            first_cognitive = CognitiveMemory(path, owner_id="one")
            second_cognitive = CognitiveMemory(path, owner_id="two")
            first_candidate = first_cognitive.list_candidates()[0]
            second_candidate = second_cognitive.list_candidates()[0]

            first_store.update_memory(first_memory.id, content="Changed owner one")
            self.assertEqual(
                first_cognitive.get_candidate(first_candidate["id"])["state"],
                "superseded",
            )
            self.assertEqual(
                second_cognitive.get_candidate(second_candidate["id"])["state"],
                "draft",
            )
            self.assertEqual(second_memory.content, "Owner two")

    def test_editing_completed_task_invalidates_episodes_and_procedure_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path, owner_id="one")
            task = store.create_task("Original workflow", project="Project Alpha")
            task_execution.set_steps(store, task.id, ["Inspect inputs", "Verify output"])
            with store._session() as db:
                db.execute("UPDATE task_steps SET status='completed' WHERE task_id=?", (task.id,))
            store.update_task(task.id, status="completed")
            automatic_learning.consolidate(store)
            cognitive = CognitiveMemory(path, owner_id="one")
            old_episode_ids = {item["id"] for item in cognitive.list_episodes()}
            old_procedure = next(
                item for item in cognitive.list_candidates() if item["kind"] == "procedure"
            )

            store.update_task(task.id, title="Revised workflow")

            self.assertEqual(
                cognitive.list_episodes(),
                [],
            )
            self.assertEqual(
                cognitive.get_candidate(old_procedure["id"])["state"],
                "superseded",
            )
            automatic_learning.consolidate(store)
            new_procedure = next(
                item for item in cognitive.list_candidates()
                if item["kind"] == "procedure" and item["state"] == "draft"
            )
            self.assertNotEqual(new_procedure["id"], old_procedure["id"])
            self.assertTrue(old_episode_ids)

    def test_deleting_completed_task_removes_derived_episodes_and_supersedes_draft(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path, owner_id="one")
            task = store.create_task("Temporary workflow")
            task_execution.set_steps(store, task.id, ["Read input", "Validate result"])
            with store._session() as db:
                db.execute("UPDATE task_steps SET status='completed' WHERE task_id=?", (task.id,))
            store.update_task(task.id, status="completed")
            automatic_learning.consolidate(store)
            cognitive = CognitiveMemory(path, owner_id="one")
            procedure = next(
                item for item in cognitive.list_candidates() if item["kind"] == "procedure"
            )

            self.assertTrue(store.delete_task(task.id))

            self.assertEqual(cognitive.list_episodes(), [])
            self.assertEqual(cognitive.get_candidate(procedure["id"])["state"], "superseded")
            automatic_learning.consolidate(store)
            self.assertEqual(
                [item for item in cognitive.list_candidates()
                 if item["kind"] == "procedure" and item["state"] == "draft"],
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
