import json
import unittest

from jarvis.task_contracts import AgentResult, TaskPlan, TaskStep


class TaskContractTests(unittest.TestCase):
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
        with self.assertRaisesRegex(ValueError, "Unsupported task step schema version"):
            TaskStep.from_json(stored)

    def test_task_step_rejects_extra_fields(self):
        with self.assertRaisesRegex(ValueError, "Invalid task step structure"):
            TaskStep.from_dict({
                "kind": "write", "instruction": "Draft", "depends_on": []
            })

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
