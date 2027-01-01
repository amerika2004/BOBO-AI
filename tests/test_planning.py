import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlsplit
from urllib.request import url2pathname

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
            agent_results = task_execution.get_agent_results(store, task_id)
            self.assertEqual(
                [record["result"].agent_id for record in agent_results],
                ["analyst", "writer"],
            )
            self.assertEqual(
                [record["result"].summary for record in agent_results],
                ["Comparison", "Summary"],
            )
            self.assertTrue(all(record["result"].status == "success"
                                for record in agent_results))
            artifacts = task_execution.get_task_artifacts(store, task_id)
            self.assertEqual(len(artifacts), 2)
            self.assertTrue(all(record["artifact"].content_hash for record in artifacts))

    def test_legacy_persisted_plan_keeps_sequential_handoffs(self):
        with tempfile.TemporaryDirectory() as directory:
            store = MemoryStore(Path(directory) / "tasks.sqlite3", owner_id="one")
            task = store.create_task("Legacy sequential plan")
            plan = planning.TaskPlan.from_dict({
                "schema_version": 1,
                "goal": "Legacy sequential plan",
                "steps": [
                    {"kind": "write", "instruction": "First step", "depends_on": []},
                    {"kind": "write", "instruction": "Second step", "depends_on": [0]},
                ],
            })
            task_execution.set_plan(store, task.id, plan)
            legacy_payload = json.dumps({
                "schema_version": 1,
                "goal": "Legacy sequential plan",
                "steps": [
                    {"kind": "write", "instruction": "First step"},
                    {"kind": "write", "instruction": "Second step"},
                ],
            })
            with store._session() as db:
                db.execute(
                    "UPDATE task_plans SET payload=? WHERE task_id=?",
                    (legacy_payload, task.id),
                )
                for position, instruction in enumerate(("First step", "Second step")):
                    db.execute(
                        "UPDATE task_steps SET instruction=? WHERE task_id=? AND position=?",
                        (
                            json.dumps({
                                "schema_version": 1,
                                "step": {"kind": "write", "instruction": instruction},
                            }),
                            task.id,
                            position,
                        ),
                    )
            client = Mock()
            client.chat.side_effect = ["LEGACY_FIRST", "LEGACY_SECOND"]
            planning.execute_plan(store, task.id, client, Mock())
            second_context = client.chat.call_args_list[1].args[0][1]["content"]
            self.assertIn("LEGACY_FIRST", second_context)
            self.assertEqual(json.loads(second_context)["step"]["depends_on"], [0])

    def test_agent_receives_only_declared_verified_dependencies(self):
        with tempfile.TemporaryDirectory() as directory:
            store = MemoryStore(Path(directory) / "tasks.sqlite3", owner_id="one")
            task = store.create_task("Selective context")
            plan = planning.TaskPlan.from_dict({
                "schema_version": 1,
                "goal": "Produce a final result",
                "steps": [
                    {"kind": "write", "instruction": "First independent result", "depends_on": []},
                    {"kind": "write", "instruction": "Second independent result", "depends_on": []},
                    {"kind": "write", "instruction": "Combine only first result", "depends_on": [0]},
                ],
            })
            task_execution.set_plan(store, task.id, plan)
            client = Mock()
            client.chat.side_effect = ["FIRST_RESULT", "SECOND_RESULT", "FINAL_RESULT"]
            planning.execute_plan(store, task.id, client, Mock())
            third_context = client.chat.call_args_list[2].args[0][1]["content"]
            self.assertIn("FIRST_RESULT", third_context)
            self.assertNotIn("SECOND_RESULT", third_context)
            self.assertEqual(
                json.loads(third_context)["step"]["depends_on"],
                [0],
            )

    def test_research_step_persists_source_urls_as_agent_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            store = MemoryStore(Path(directory) / "tasks.sqlite3", owner_id="one")
            task = store.create_task("Research topic")
            task_execution.set_plan(
                store,
                task.id,
                planning.TaskPlan.from_dict({
                    "schema_version": 1,
                    "goal": "Research topic",
                    "steps": [{"kind": "research", "instruction": "Find sources"}],
                }),
            )
            page = Mock(title="Source A", url="https://example.com/source", content="Evidence")
            researcher = Mock()
            researcher.research.return_value = ("", [page])
            with (
                patch("jarvis.planning.research_analysis.analyze", return_value=[]),
                patch("jarvis.planning.learning.propose_page_candidates"),
            ):
                steps = planning.execute_plan(store, task.id, Mock(), researcher)
            self.assertEqual(steps[0]["status"], "completed")
            records = task_execution.get_agent_results(store, task.id, "researcher")
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["result"].evidence, ("https://example.com/source",))
            self.assertIn("Source A", records[0]["result"].summary)
            evidence = task_execution.get_task_evidence(store, task.id)
            self.assertEqual(len(evidence), 1)
            self.assertEqual(evidence[0]["evidence"].uri, "https://example.com/source")
            self.assertEqual(
                evidence[0]["evidence"].content_hash,
                hashlib.sha256(b"Evidence").hexdigest(),
            )
            artifacts = task_execution.get_task_artifacts(store, task.id)
            self.assertEqual(len(artifacts), 1)
            artifact_path = Path(url2pathname(urlsplit(artifacts[0]["artifact"].uri).path))
            self.assertIn("Source A", artifact_path.read_text(encoding="utf-8"))
            self.assertIn("Evidence", artifact_path.read_text(encoding="utf-8"))

    def test_plan_steps_are_persisted_with_schema_version(self):
        with tempfile.TemporaryDirectory() as directory:
            store = MemoryStore(Path(directory) / "tasks.sqlite3", owner_id="one")
            client = Mock()
            client.structured_chat.return_value = {
                "steps": [{"kind": "write", "instruction": "Draft"}]
            }
            task = planning.create_plan(store, client, "Create a draft")
            stored = task_execution.get_steps(store, task.id)[0]["instruction"]
            self.assertEqual(
                planning.deserialize_step(stored),
                {"kind": "write", "instruction": "Draft", "depends_on": []},
            )
            self.assertIn('"schema_version": 1', stored)
            plan = task_execution.get_plan(store, task.id)
            self.assertEqual(plan.goal, "Create a draft")
            self.assertEqual(plan.steps[0].instruction, "Draft")

    def test_legacy_plan_step_remains_readable(self):
        legacy = '{"kind": "analyze", "instruction": "Compare"}'
        self.assertEqual(
            planning.deserialize_step(legacy),
            {"kind": "analyze", "instruction": "Compare", "depends_on": []},
        )

    def test_rejects_unsupported_plan_schema_version(self):
        stored = '{"schema_version": 99, "step": {"kind": "write", "instruction": "Draft"}}'
        with self.assertRaisesRegex(ValueError, "Unsupported plan schema version"):
            planning.deserialize_step(stored)

    def test_boolean_schema_version_is_rejected(self):
        stored = '{"schema_version": true, "step": {"kind": "write", "instruction": "Draft"}}'
        with self.assertRaisesRegex(ValueError, "Unsupported plan schema version"):
            planning.deserialize_step(stored)

    def test_malformed_step_types_raise_value_error(self):
        for plan in (
            None,
            {"steps": [{"kind": [], "instruction": "x"}]},
            {"steps": [{"kind": "write", "instruction": []}]},
        ):
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                planning.validate_plan(plan)

    def test_requested_goal_ignores_non_string_input(self):
        self.assertIsNone(planning.requested_goal(None))

    def test_rejects_invalid_plan(self):
        with self.assertRaises(ValueError):
            planning.validate_plan({"steps": [{"kind": "unknown", "instruction": "x"}]})
