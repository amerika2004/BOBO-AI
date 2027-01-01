import json
import unittest

from jarvis.task_contracts import (
    AgentContext,
    AgentResult,
    TaskArtifact,
    TaskEvidence,
    TaskPlan,
    TaskStep,
)


class TaskContractTests(unittest.TestCase):
    def test_task_evidence_round_trip_and_validation(self):
        evidence = TaskEvidence.from_dict({
            "schema_version": 1,
            "task_id": "task-1",
            "agent_id": "researcher",
            "kind": "url",
            "uri": "https://example.com/docs",
            "title": "Documentation",
            "content_hash": "a" * 64,
            "step_position": 0,
            "line_start": 2,
            "line_end": 8,
        })
        self.assertEqual(TaskEvidence.from_dict(evidence.to_dict()), evidence)
        for change in (
            {"content_hash": "invalid"},
            {"kind": "unknown"},
            {"step_position": True},
            {"line_start": 8, "line_end": 2},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                TaskEvidence.from_dict(evidence.to_dict() | change)

    def test_task_artifact_round_trip_and_validation(self):
        artifact = TaskArtifact.from_dict({
            "schema_version": 1,
            "task_id": "task-1",
            "agent_id": "writer",
            "kind": "agent_output",
            "uri": "file:///tmp/task-output.md",
            "content_hash": "b" * 64,
            "size_bytes": 42,
            "media_type": "text/markdown",
            "step_position": 1,
        })
        self.assertEqual(TaskArtifact.from_dict(artifact.to_dict()), artifact)
        for change in (
            {"content_hash": "invalid"},
            {"kind": "unknown"},
            {"size_bytes": True},
            {"size_bytes": 50 * 1024 * 1024 + 1},
            {"media_type": "text/markdown\\r\\nX-Evil: yes"},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                TaskArtifact.from_dict(artifact.to_dict() | change)

    def test_task_plan_json_round_trip(self):
        plan = TaskPlan.from_dict({
            "schema_version": 1,
            "goal": "Prepare a release",
            "steps": [
                {"kind": "analyze", "instruction": "Review changes"},
                {"kind": "write", "instruction": "Write release notes"},
            ],
        })
        self.assertEqual(TaskPlan.from_json(plan.to_json()), plan)
        self.assertEqual(len(plan.steps), 2)

    def test_task_plan_rejects_unknown_fields_and_versions(self):
        payload = {
            "schema_version": 1,
            "goal": "Prepare a release",
            "steps": [{"kind": "write", "instruction": "Draft"}],
            "unexpected": True,
        }
        with self.assertRaisesRegex(ValueError, "Invalid task plan structure"):
            TaskPlan.from_dict(payload)
        payload.pop("unexpected")
        payload["schema_version"] = True
        with self.assertRaisesRegex(ValueError, "Unsupported task plan schema version"):
            TaskPlan.from_dict(payload)

    def test_task_plan_rejects_invalid_step_and_goal(self):
        for payload in (
            {"schema_version": 1, "goal": "Goal", "steps": [
                {"kind": "execute", "instruction": "Run"}
            ]},
            {"schema_version": 1, "goal": " ", "steps": [
                {"kind": "write", "instruction": "Draft"}
            ]},
        ):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                TaskPlan.from_dict(payload)


    def test_task_plan_rejects_non_string_goal_with_type_error(self):
        with self.assertRaisesRegex(TypeError, "goal must be a string"):
            TaskPlan.from_dict({
                "schema_version": 1,
                "goal": None,
                "steps": [{"kind": "write", "instruction": "Draft"}],
            })

    def test_task_plan_rejects_non_object_step(self):
        with self.assertRaisesRegex(TypeError, "steps must be objects"):
            TaskPlan.from_dict({
                "schema_version": 1,
                "goal": "Invalid plan",
                "steps": [None],
            })

    def test_agent_result_rejects_invalid_step_position(self):
        payload = {
            "schema_version": 1,
            "task_id": "task-1",
            "agent_id": "writer",
            "status": "success",
            "summary": "Done",
            "step_position": True,
        }
        with self.assertRaisesRegex(ValueError, "step_position"):
            AgentResult.from_dict(payload)

    def test_task_step_json_round_trip_and_legacy_read(self):
        step = TaskStep.from_dict({"kind": "write", "instruction": "Draft"})
        self.assertEqual(TaskStep.from_json(step.to_json()), step)
        self.assertEqual(
            TaskStep.from_json('{"kind": "write", "instruction": "Draft"}'),
            step,
        )

    def test_task_step_rejects_unsupported_schema_version(self):
        stored = (
            '{"schema_version": 99, '
            '"step": {"kind": "write", "instruction": "Draft"}}'
        )
        with self.assertRaisesRegex(ValueError, "Unsupported plan schema version"):
            TaskStep.from_json(stored)

    def test_task_step_accepts_dependency_metadata_and_rejects_unknown_fields(self):
        step = TaskStep.from_dict({
            "kind": "write", "instruction": "Draft", "depends_on": [0]
        })
        self.assertEqual(step.depends_on, (0,))
        with self.assertRaisesRegex(ValueError, "Invalid task step structure"):
            TaskStep.from_dict({
                "kind": "write", "instruction": "Draft", "unexpected": True
            })

    def test_task_plan_validates_explicit_backward_dependencies(self):
        plan = TaskPlan.from_dict({
            "schema_version": 1,
            "goal": "Build a report",
            "steps": [
                {"kind": "research", "instruction": "Gather facts", "depends_on": []},
                {"kind": "analyze", "instruction": "Compare facts", "depends_on": [0]},
                {"kind": "write", "instruction": "Write report", "depends_on": [0, 1]},
            ],
        })
        self.assertEqual([step.depends_on for step in plan.steps], [(), (0,), (0, 1)])
        for invalid in ([1], [0, 0], [-1], [True], [0, 2]):
            payload = {
                "schema_version": 1,
                "goal": "Invalid graph",
                "steps": [
                    {"kind": "write", "instruction": "First", "depends_on": []},
                    {"kind": "write", "instruction": "Second", "depends_on": invalid},
                ],
            }
            with self.subTest(dependencies=invalid), self.assertRaises(ValueError):
                TaskPlan.from_dict(payload)

    def test_legacy_task_plan_keeps_sequential_dependency_semantics(self):
        plan = TaskPlan.from_dict({
            "schema_version": 1,
            "goal": "Legacy plan",
            "steps": [
                {"kind": "analyze", "instruction": "First"},
                {"kind": "write", "instruction": "Second"},
            ],
        })
        self.assertEqual(plan.steps[0].depends_on, ())
        self.assertEqual(plan.steps[1].depends_on, (0,))

    def test_agent_context_round_trip_and_dependency_ownership_validation(self):
        result = AgentResult.from_dict({
            "schema_version": 1,
            "task_id": "task-1",
            "step_position": 0,
            "agent_id": "researcher",
            "status": "success",
            "summary": "Found useful sources",
            "evidence": ["https://example.com"],
        })
        context = {
            "schema_version": 1,
            "task_id": "task-1",
            "goal": "Write a sourced report",
            "step_position": 1,
            "step": {
                "kind": "write",
                "instruction": "Write the report",
                "depends_on": [0],
            },
            "dependencies": [result.to_dict()],
        }
        parsed = AgentContext.from_dict(context)
        self.assertEqual(AgentContext.from_dict(parsed.to_dict()), parsed)
        context["dependencies"] = []
        with self.assertRaisesRegex(ValueError, "missing a dependency"):
            AgentContext.from_dict(context)
        context["dependencies"] = [dict(result.to_dict(), task_id="another-task")]
        with self.assertRaisesRegex(ValueError, "unrelated dependency"):
            AgentContext.from_dict(context)

    def test_agent_result_json_round_trip(self):
        result = AgentResult.from_dict({
            "schema_version": 1,
            "task_id": "task-1",
            "agent_id": "reviewer",
            "status": "success",
            "summary": "Review passed",
            "evidence": ["src/jarvis/planning.py@abc123"],
            "artifacts": [],
            "tests": ["python -m unittest"],
            "risks": [],
        })
        self.assertEqual(AgentResult.from_json(result.to_json()), result)
        self.assertEqual(json.loads(result.to_json())["status"], "success")

    def test_agent_result_rejects_unknown_status_and_unbounded_collections(self):
        payload = {
            "schema_version": 1,
            "task_id": "task-1",
            "agent_id": "coder",
            "status": "done",
            "summary": "Finished",
        }
        with self.assertRaisesRegex(ValueError, "Invalid agent result status"):
            AgentResult.from_dict(payload)
        payload["status"] = "success"
        payload["evidence"] = ["evidence"] * 21
        with self.assertRaisesRegex(ValueError, "evidence must contain at most"):
            AgentResult.from_dict(payload)
