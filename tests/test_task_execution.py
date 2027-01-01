import hashlib
import json
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.request import url2pathname

from jarvis import task_execution as execution
from jarvis.memory import MemoryStore
from jarvis.task_contracts import AgentResult, TaskArtifact, TaskEvidence, TaskPlan, TaskStep


class TaskExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "tasks.sqlite3"
        self.store = MemoryStore(self.path, owner_id="one")
        self.task = self.store.create_task("Example")
        execution.set_steps(self.store, self.task.id, ["first", "second"])

    def tearDown(self):
        self.temp.cleanup()

    def test_engineering_gate_requires_a_complete_diff_snapshot(self):
        self.assertTrue(execution._engineering_checks_failed([]))
        self.assertTrue(execution._engineering_checks_failed([{
            "tool": "git_diff", "status": "completed",
            "result": {"diff": "", "truncated": True},
        }]))
        self.assertFalse(execution._engineering_checks_failed([{
            "tool": "git_diff", "status": "completed",
            "result": {"diff": "", "truncated": False},
        }]))

    def test_set_plan_persists_envelope_and_ordered_steps(self):
        task = self.store.create_task("Persist a plan")
        plan = TaskPlan.from_dict({
            "schema_version": 1,
            "goal": "Prepare a release",
            "steps": [
                {"kind": "analyze", "instruction": "Review changes"},
                {"kind": "write", "instruction": "Write release notes"},
            ],
        })

        persisted = execution.set_plan(self.store, task.id, plan)
        self.assertEqual(persisted, plan)
        self.assertEqual(execution.get_plan(self.store, task.id), plan)
        steps = execution.get_steps(self.store, task.id)
        self.assertEqual([step["position"] for step in steps], [0, 1])
        self.assertEqual(
            [TaskStep.from_json(step["instruction"]).kind for step in steps],
            ["analyze", "write"],
        )

        reopened = MemoryStore(self.path, owner_id="one")
        self.assertEqual(execution.get_plan(reopened, task.id), plan)

    def test_set_plan_rolls_back_envelope_when_step_insert_fails(self):
        task = self.store.create_task("Atomic plan")
        with self.store._session() as db:
            db.execute(
                "CREATE TRIGGER reject_task_step BEFORE INSERT ON task_steps "
                "WHEN NEW.instruction LIKE '%REJECT%' "
                "BEGIN SELECT RAISE(ABORT, 'simulated step insert failure'); END"
            )
        plan = TaskPlan.from_dict({
            "schema_version": 1,
            "goal": "Prepare a release",
            "steps": [{"kind": "write", "instruction": "REJECT this step"}],
        })

        with self.assertRaises(sqlite3.IntegrityError):
            execution.set_plan(self.store, task.id, plan)
        self.assertIsNone(execution.get_plan(self.store, task.id))
        self.assertEqual(execution.get_steps(self.store, task.id), [])

    def test_get_plan_rejects_mismatched_storage_version(self):
        task = self.store.create_task("Version mismatch")
        plan = TaskPlan.from_dict({
            "schema_version": 1,
            "goal": "Prepare a release",
            "steps": [{"kind": "write", "instruction": "Draft"}],
        })
        execution.set_plan(self.store, task.id, plan)
        with self.store._session() as db:
            db.execute(
                "UPDATE task_plans SET schema_version=2 WHERE task_id=?",
                (task.id,),
            )
        with self.assertRaisesRegex(ValueError, "does not match its envelope"):
            execution.get_plan(self.store, task.id)

    def test_legacy_step_only_task_has_no_plan_envelope(self):
        self.assertIsNone(execution.get_plan(self.store, self.task.id))

    def test_set_plan_rejects_existing_steps_without_partial_plan(self):
        task = self.store.create_task("Legacy task")
        execution.set_steps(self.store, task.id, ["legacy instruction"])
        plan = TaskPlan.from_dict({
            "schema_version": 1,
            "goal": "Prepare a release",
            "steps": [{"kind": "write", "instruction": "Draft"}],
        })

        with self.assertRaisesRegex(ValueError, "already has a plan or steps"):
            execution.set_plan(self.store, task.id, plan)
        self.assertIsNone(execution.get_plan(self.store, task.id))
        self.assertEqual(
            execution.get_steps(self.store, task.id)[0]["instruction"],
            "legacy instruction",
        )

    def test_agent_result_persistence_round_trip_and_idempotency(self):
        task = self.store.create_task("Agent review")
        result = AgentResult.from_dict({
            "schema_version": 1,
            "task_id": task.id,
            "agent_id": "reviewer",
            "status": "success",
            "summary": "Review passed",
            "evidence": ["src/jarvis/planning.py@abc123"],
            "artifacts": ["docs/review.md"],
            "tests": ["ruff", "unittest"],
            "risks": [],
        })

        first = execution.record_agent_result(self.store, result)
        repeated = execution.record_agent_result(self.store, result)
        self.assertEqual(first["id"], repeated["id"])
        self.assertEqual(first["result"], result)
        records = execution.get_agent_results(self.store, task.id)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["result"], result)

        reopened = MemoryStore(self.path, owner_id="one")
        self.assertEqual(
            execution.get_agent_results(reopened, task.id)[0]["result"],
            result,
        )

    def test_task_evidence_is_idempotent_persistent_and_owner_scoped(self):
        evidence = TaskEvidence.from_dict({
            "schema_version": 1,
            "task_id": self.task.id,
            "agent_id": "researcher",
            "kind": "url",
            "uri": "https://example.com/reference",
            "title": "Reference",
            "content_hash": "a" * 64,
            "step_position": 0,
        })
        first = execution.record_task_evidence(self.store, evidence)
        repeated = execution.record_task_evidence(self.store, evidence)
        self.assertEqual(first["id"], repeated["id"])
        self.assertEqual(len(execution.get_task_evidence(self.store, self.task.id)), 1)
        reopened = MemoryStore(self.path, owner_id="one")
        self.assertEqual(execution.get_task_evidence(reopened, self.task.id)[0]["evidence"], evidence)
        other = MemoryStore(self.path, owner_id="two")
        with self.assertRaisesRegex(ValueError, "Task not found"):
            execution.get_task_evidence(other, self.task.id)

    def test_task_evidence_detects_payload_hash_corruption(self):
        evidence = TaskEvidence.from_dict({
            "schema_version": 1,
            "task_id": self.task.id,
            "agent_id": "researcher",
            "kind": "note",
            "uri": "research-note:1",
        })
        execution.record_task_evidence(self.store, evidence)
        with self.store._session() as db:
            db.execute("UPDATE task_evidence SET payload_hash='invalid' WHERE task_id=?", (self.task.id,))
        with self.assertRaisesRegex(ValueError, "evidence payload hash does not match"):
            execution.get_task_evidence(self.store, self.task.id)

    def test_task_artifact_is_content_addressed_and_integrity_checked(self):
        artifact = execution.prepare_task_artifact(
            self.store, self.task.id, "writer", 0, "# Verified output",
        )
        first = execution.record_task_artifact(self.store, artifact)
        repeated = execution.record_task_artifact(self.store, artifact)
        self.assertEqual(first["id"], repeated["id"])
        self.assertEqual(artifact.size_bytes, len(b"# Verified output"))
        self.assertEqual(len(execution.get_task_artifacts(self.store, self.task.id)), 1)
        reopened = MemoryStore(self.path, owner_id="one")
        self.assertEqual(execution.get_task_artifacts(reopened, self.task.id)[0]["artifact"], artifact)
        artifact_path = Path(url2pathname(urlsplit(artifact.uri).path))
        artifact_path.write_text("tampered", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "failed integrity verification"):
            execution.get_task_artifacts(self.store, self.task.id)

    def test_task_artifact_rejects_files_outside_managed_storage(self):
        payload = self.path.read_bytes()
        artifact = TaskArtifact.from_dict({
            "schema_version": 1,
            "task_id": self.task.id,
            "agent_id": "writer",
            "kind": "file",
            "uri": self.path.as_uri(),
            "content_hash": hashlib.sha256(payload).hexdigest(),
            "size_bytes": len(payload),
            "step_position": 0,
        })
        with self.assertRaises(ValueError):
            execution.record_task_artifact(self.store, artifact)
        self.assertEqual(execution.get_task_artifacts(self.store, self.task.id), [])

    def test_recursive_redaction_covers_nested_json_and_output_values(self):
        safe = execution.redact_sensitive_data({
            "stdout": '{"status":"failed","note":"API_KEY=nested-output-secret"}',
            "config": {"api_key": "nested-key-secret"},
        })
        serialized = json.dumps(safe, ensure_ascii=False)
        self.assertNotIn("nested-output-secret", serialized)
        self.assertNotIn("nested-key-secret", serialized)
        self.assertIn("[REDACTED]", serialized)

    def test_task_artifact_storage_redacts_credentials(self):
        artifact = execution.prepare_task_artifact(
            self.store, self.task.id, "writer", 0,
            "API_KEY=super-secret-value\nAuthorization: Bearer token-value\n"
            '{"api_key":"json-secret-value"}\nSafe output',
        )
        execution.record_task_artifact(self.store, artifact)
        artifact_path = Path(url2pathname(urlsplit(artifact.uri).path))
        content = artifact_path.read_text(encoding="utf-8")
        self.assertNotIn("super-secret-value", content)
        self.assertNotIn("token-value", content)
        self.assertNotIn("json-secret-value", content)
        self.assertIn("[REDACTED]", content)
        self.assertIn("Safe output", content)

    def test_task_artifact_storage_is_owner_scoped(self):
        other = MemoryStore(self.path, owner_id="two")
        other_task = other.create_task("Private artifact")
        execution.set_steps(other, other_task.id, ["write private artifact"])
        artifact = execution.prepare_task_artifact(other, other_task.id, "writer", 0, "Private")
        with self.assertRaisesRegex(ValueError, "Task not found"):
            execution.record_task_artifact(self.store, artifact)

    def test_provenance_agent_must_match_active_lease_owner(self):
        task = self.store.create_task("Lease-bound provenance")
        execution.set_steps(self.store, task.id, ["write evidence"])
        lease = execution.claim_task(self.store, task.id, "worker")
        evidence = TaskEvidence.from_dict({
            "schema_version": 1, "task_id": task.id, "agent_id": "other-agent",
            "kind": "note", "uri": "test://evidence", "step_position": 0,
        })
        with self.assertRaisesRegex(ValueError, "Evidence agent_id"):
            execution.record_task_evidence(
                self.store, evidence, agent_id="worker", lease_token=lease["lease_token"]
            )
        artifact = execution.prepare_task_artifact(
            self.store, task.id, "other-agent", 0, "mismatched provenance",
        )
        try:
            with self.assertRaisesRegex(ValueError, "Artifact agent_id"):
                execution.record_task_artifact(
                    self.store, artifact, agent_id="worker", lease_token=lease["lease_token"]
                )
        finally:
            execution.discard_unreferenced_task_artifact(self.store, artifact)

    def test_run_next_commits_agent_result_evidence_and_artifact_together(self):
        task = self.store.create_task("Atomic provenance")
        execution.set_steps(self.store, task.id, ["write a summary"])
        result = AgentResult.from_dict({
            "schema_version": 1, "task_id": task.id, "agent_id": "writer",
            "status": "success", "summary": "Summary complete",
        })
        evidence = TaskEvidence.from_dict({
            "schema_version": 1, "task_id": task.id, "agent_id": "writer",
            "kind": "note", "uri": "test://acceptance", "step_position": 0,
        })
        artifact = execution.prepare_task_artifact(self.store, task.id, "writer", 0, "Summary")
        with self.store._session() as db:
            db.execute(
                "CREATE TRIGGER reject_task_artifact BEFORE INSERT ON task_artifacts "
                "BEGIN SELECT RAISE(ABORT, 'simulated artifact persistence failure'); END"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            execution.run_next(
                self.store, task.id,
                lambda instruction: {"text": "Summary"},
                lambda instruction, output: True,
                agent_result_factory=lambda instruction, output: result,
                evidence_factory=lambda instruction, output: [evidence],
                artifact_factory=lambda instruction, output: [artifact],
            )
        self.assertEqual(execution.get_steps(self.store, task.id)[0]["status"], "blocked")
        self.assertEqual(execution.get_agent_results(self.store, task.id), [])
        self.assertEqual(execution.get_task_evidence(self.store, task.id), [])
        with self.store._session() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM task_artifacts").fetchone()[0], 0)
        artifact_path = Path(url2pathname(urlsplit(artifact.uri).path))
        self.assertFalse(artifact_path.exists())

    def test_engineering_finish_persists_test_report_and_git_diff_artifacts(self):
        task, _ = execution.begin_engineering_task(
            self.store, "conversation-artifacts", "Implement a small feature", project="BoboAI",
        )
        lease = execution.get_task_lease(self.store, task.id)
        events = [
            {
                "tool": "run_project_check",
                "status": "completed",
                "result": {
                    "check": "ruff", "status": "failed",
                    "command": "python -m ruff check src tests",
                    "path": "D:/myLLM", "return_code": 1, "duration_ms": 321,
                    "timeout_seconds": 180, "stdout": "Found 1 error",
                    "stderr": "F401 unused import",
                },
            },
            {
                "tool": "git_diff",
                "status": "completed",
                "result": {
                    "repository": "D:/myLLM",
                    "diff": "diff --git a/example.py b/example.py\n--- a/example.py\n+++ b/example.py\n@@ -0,0 +1 @@\n+value = 1\n",
                    "truncated": False,
                    "head_sha": "a" * 40,
                    "file_hashes": {"example.py": "c" * 64},
                },
            },
            {
                "tool": "independent_review",
                "status": "completed",
                "result": {
                    "status": "passed", "decision": "approve",
                    "summary": "No blocking issues.", "findings": [],
                },
            },
        ]
        execution.finish_engineering_task(
            self.store, task.id, "Checks found one issue.", events,
            agent_id=lease["agent_id"], lease_token=lease["lease_token"],
        )
        artifacts = execution.get_task_artifacts(self.store, task.id)
        self.assertEqual({item["artifact"].kind for item in artifacts}, {"test_report", "diff", "review_report"})
        contents = []
        for item in artifacts:
            path = Path(url2pathname(urlsplit(item["artifact"].uri).path))
            contents.append(path.read_text(encoding="utf-8"))
        report = next(content for content in contents if "Project check" in content)
        diff = next(content for content in contents if "Git diff" in content)
        self.assertIn("python -m ruff check src tests", report)
        self.assertIn("321 ms", report)
        self.assertIn("Found 1 error", report)
        self.assertIn("+value = 1", diff)
        evidence = execution.get_task_evidence(self.store, task.id)
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]["evidence"].uri, "repo://example.py")
        self.assertEqual(evidence[0]["evidence"].content_hash, "c" * 64)
        self.assertEqual(evidence[0]["evidence"].source_revision, "a" * 40)
        self.assertEqual(self.store.get_task(task.id).status, "blocked")
        self.assertIsNone(execution.get_task_lease(self.store, task.id))

    def test_agent_result_history_can_be_filtered_by_agent(self):
        task = self.store.create_task("Multiple agents")
        for agent_id in ("researcher", "reviewer"):
            execution.record_agent_result(
                self.store,
                AgentResult.from_dict({
                    "schema_version": 1,
                    "task_id": task.id,
                    "agent_id": agent_id,
                    "status": "success",
                    "summary": f"{agent_id} completed",
                }),
            )

        execution.record_agent_result(
            self.store,
            AgentResult.from_dict({
                "schema_version": 1,
                "task_id": task.id,
                "agent_id": "researcher",
                "status": "success",
                "summary": "researcher follow-up",
            }),
        )
        self.assertEqual(len(execution.get_agent_results(self.store, task.id)), 3)
        filtered = execution.get_agent_results(self.store, task.id, "researcher")
        self.assertEqual(len(filtered), 2)
        self.assertEqual(
            [record["result"].summary for record in filtered],
            ["researcher completed", "researcher follow-up"],
        )

    def test_agent_result_storage_rejects_unknown_and_unowned_tasks(self):
        unknown = AgentResult.from_dict({
            "schema_version": 1,
            "task_id": "missing-task",
            "agent_id": "reviewer",
            "status": "failed",
            "summary": "No task",
        })
        with self.assertRaisesRegex(ValueError, "Task not found"):
            execution.record_agent_result(self.store, unknown)

        other_store = MemoryStore(self.path, owner_id="two")
        other_task = other_store.create_task("Other profile")
        result = AgentResult.from_dict({
            "schema_version": 1,
            "task_id": other_task.id,
            "agent_id": "reviewer",
            "status": "success",
            "summary": "Private result",
        })
        with self.assertRaisesRegex(ValueError, "Task not found"):
            execution.record_agent_result(self.store, result)
        with self.assertRaisesRegex(ValueError, "Task not found"):
            execution.get_agent_results(self.store, other_task.id)

    def test_agent_result_storage_detects_payload_hash_corruption(self):
        task = self.store.create_task("Corrupted result")
        result = AgentResult.from_dict({
            "schema_version": 1,
            "task_id": task.id,
            "agent_id": "reviewer",
            "status": "success",
            "summary": "Review passed",
        })
        execution.record_agent_result(self.store, result)
        with self.store._session() as db:
            db.execute(
                "UPDATE agent_results SET payload_hash='invalid' WHERE task_id=?",
                (task.id,),
            )
        with self.assertRaisesRegex(ValueError, "hash does not match"):
            execution.get_agent_results(self.store, task.id)

    def test_agent_result_and_step_completion_are_atomic(self):
        task = self.store.create_task("Atomic agent result")
        execution.set_steps(self.store, task.id, ["write a summary"])
        result = AgentResult.from_dict({
            "schema_version": 1,
            "task_id": task.id,
            "agent_id": "writer",
            "status": "success",
            "summary": "Summary complete",
        })
        with self.store._session() as db:
            db.execute(
                "CREATE TRIGGER reject_agent_result BEFORE INSERT ON agent_results "
                "BEGIN SELECT RAISE(ABORT, 'simulated result persistence failure'); END"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            execution.run_next(
                self.store,
                task.id,
                lambda instruction: {"text": "Summary complete"},
                lambda instruction, output: True,
                agent_result_factory=lambda instruction, output: result,
            )
        self.assertEqual(execution.get_steps(self.store, task.id)[0]["status"], "blocked")
        self.assertEqual(execution.get_agent_results(self.store, task.id), [])

    def test_agent_result_is_not_created_when_step_verification_fails(self):
        task = self.store.create_task("Unverified agent result")
        execution.set_steps(self.store, task.id, ["write a summary"])
        result = AgentResult.from_dict({
            "schema_version": 1,
            "task_id": task.id,
            "agent_id": "writer",
            "status": "success",
            "summary": "Unverified",
        })
        with self.assertRaisesRegex(ValueError, "Step verification failed"):
            execution.run_next(
                self.store,
                task.id,
                lambda instruction: {"text": ""},
                lambda instruction, output: False,
                agent_result_factory=lambda instruction, output: result,
            )
        self.assertEqual(execution.get_agent_results(self.store, task.id), [])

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

    def test_running_step_cannot_be_resolved_while_executor_is_active(self):
        entered = Event()
        release = Event()
        def execute(step):
            entered.set()
            if not release.wait(2):
                raise TimeoutError("Test executor was not released")
            return step.upper()

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(
                execution.run_next,
                self.store,
                self.task.id,
                execute,
                lambda step, result: result == step.upper(),
            )
            self.assertTrue(entered.wait(2))
            try:
                with self.assertRaises(ValueError):
                    execution.resolve_step(self.store, self.task.id, 0, completed=False)
            finally:
                release.set()
            self.assertTrue(future.result(timeout=2))
        self.assertEqual(execution.get_steps(self.store, self.task.id)[0]["status"], "completed")

    def test_engineering_task_lifecycle_persists_completion(self):
        task, recovered = execution.begin_engineering_task(
            self.store, "conversation-one", "Исправить обработчик", "BoboAI"
        )
        self.assertEqual(recovered, [])
        lease = execution.get_task_lease(self.store, task.id)
        self.assertEqual(self.store.get_task(task.id).status, "running")
        self.assertEqual(execution.get_steps(self.store, task.id)[0]["status"], "running")

        steps = execution.finish_engineering_task(
            self.store, task.id, "Готово", [
                {
                    "tool": "git_diff", "status": "completed",
                    "result": {"diff": "", "truncated": False},
                },
                {
                    "tool": "run_project_check", "status": "completed",
                    "result": {
                        "check": "ruff", "status": "passed", "return_code": 0,
                        "command": "python -m ruff check src tests",
                        "path": "D:/myLLM", "duration_ms": 123,
                        "timeout_seconds": 180, "stdout": "All checks passed",
                        "stderr": "",
                    },
                },
            ],
            agent_id=lease["agent_id"], lease_token=lease["lease_token"],
        )
        self.assertEqual(steps[0]["status"], "completed")
        self.assertEqual(self.store.get_task(task.id).status, "completed")
        self.assertIn('"reply": "Готово"', steps[0]["result"])

    def test_interrupted_engineering_task_is_blocked_and_recovery_is_scoped(self):
        with patch.object(execution, "_PROCESS_INSTANCE", "previous-process"):
            first, _ = execution.begin_engineering_task(
                self.store, "conversation-one", "Изменить API"
            )
        with self.store._session() as db:
            db.execute(
                "UPDATE task_leases SET expires_at=0 WHERE task_id=?",
                (first.id,),
            )
        other, _ = execution.begin_engineering_task(
            self.store, "conversation-two", "Другая задача"
        )

        reopened = MemoryStore(self.path, owner_id="one")
        resumed, recovered = execution.begin_engineering_task(
            reopened, "conversation-one", "Продолжить изменение API"
        )
        self.assertEqual(self.store.get_task(first.id).status, "blocked")
        self.assertEqual(execution.get_steps(self.store, first.id)[0]["status"], "blocked")
        self.assertEqual([item["id"] for item in recovered], [first.id])
        self.assertEqual(self.store.get_task(other.id).status, "running")
        self.assertEqual(self.store.get_task(resumed.id).status, "running")
        context = execution.engineering_recovery_context(recovered)
        self.assertIn(first.id, context)
        self.assertIn("не повторяй побочные действия вслепую", context)

    def test_engineering_task_from_another_process_keeps_active_lease(self):
        with patch.object(execution, "_PROCESS_INSTANCE", "process-one"):
            first, _ = execution.begin_engineering_task(
                self.store, "shared-conversation", "First active coding task"
            )
        with patch.object(execution, "_PROCESS_INSTANCE", "process-two"):
            second, recovered = execution.begin_engineering_task(
                self.store, "shared-conversation", "Second coding task"
            )
        self.assertEqual(recovered, [])
        self.assertEqual(self.store.get_task(first.id).status, "running")
        self.assertIsNotNone(execution.get_task_lease(self.store, first.id))
        self.assertEqual(self.store.get_task(second.id).status, "running")

    def test_engineering_finish_rejects_expired_lease_without_completing(self):
        task, _ = execution.begin_engineering_task(
            self.store, "expired-engineering", "Long coding task"
        )
        lease = execution.get_task_lease(self.store, task.id)
        with self.store._session() as db:
            db.execute(
                "UPDATE task_leases SET expires_at=0 WHERE task_id=?",
                (task.id,),
            )
        with self.assertRaisesRegex(ValueError, "expired"):
            execution.finish_engineering_task(
                self.store, task.id, "Should not commit", [],
                agent_id=lease["agent_id"], lease_token=lease["lease_token"],
            )
        self.assertEqual(self.store.get_task(task.id).status, "running")
        self.assertEqual(execution.get_steps(self.store, task.id)[0]["status"], "running")
        execution.recover_expired_leases(self.store, now=1)
        self.assertEqual(self.store.get_task(task.id).status, "blocked")

    def test_streaming_progress_is_checkpointed_before_task_completion(self):
        task, _ = execution.begin_engineering_task(
            self.store, "conversation-one", "Выполнить несколько инструментов"
        )
        lease = execution.get_task_lease(self.store, task.id)
        event = {
            "tool": "read_text_file",
            "status": "completed",
            "execution": "direct",
            "result": {"API_KEY": "checkpoint-secret", "content": "x" * 5000},
        }
        steps = execution.record_engineering_progress(
            self.store, task.id, "Промежуточный ответ", [event],
            agent_id=lease["agent_id"], lease_token=lease["lease_token"],
        )
        saved = json.loads(steps[0]["result"])
        self.assertEqual(steps[0]["status"], "running")
        self.assertEqual(saved["reply"], "Промежуточный ответ")
        self.assertEqual(saved["tool_events"][0]["tool"], "read_text_file")
        self.assertLessEqual(len(saved["tool_events"][0]["result_summary"]), 600)
        self.assertNotIn("checkpoint-secret", saved["tool_events"][0]["result_summary"])
        self.assertIn("[REDACTED]", saved["tool_events"][0]["result_summary"])

        reopened = MemoryStore(self.path, owner_id="one")
        recovered_steps = execution.get_steps(reopened, task.id)
        self.assertEqual(json.loads(recovered_steps[0]["result"]), saved)

    def test_progress_checkpoint_rejects_non_running_task(self):
        task, _ = execution.begin_engineering_task(
            self.store, "conversation-one", "Завершить задачу"
        )
        lease = execution.get_task_lease(self.store, task.id)
        execution.finish_engineering_task(
            self.store, task.id, "Готово", [],
            agent_id=lease["agent_id"], lease_token=lease["lease_token"],
        )
        with self.assertRaises(ValueError):
            execution.record_engineering_progress(self.store, task.id, "", [])

    def test_engineering_task_blocks_when_diff_has_no_check_or_reviewer(self):
        task, _ = execution.begin_engineering_task(
            self.store, "conversation-unverified-diff", "Изменить код"
        )
        lease = execution.get_task_lease(self.store, task.id)
        events = [{
            "tool": "git_diff", "status": "completed",
            "result": {
                "repository": "D:/myLLM",
                "diff": "diff --git a/example.py b/example.py\n--- a/example.py\n+++ b/example.py\n+value = 1\n",
                "truncated": False,
            },
        }]
        steps = execution.finish_engineering_task(
            self.store, task.id, "Изменения готовы.", events,
            agent_id=lease["agent_id"], lease_token=lease["lease_token"],
        )
        self.assertEqual(steps[0]["status"], "blocked")
        self.assertEqual(self.store.get_task(task.id).status, "blocked")

    def test_engineering_task_blocks_when_independent_review_fails(self):
        task, _ = execution.begin_engineering_task(
            self.store, "conversation-review-failed", "Изменить код"
        )
        lease = execution.get_task_lease(self.store, task.id)
        events = [
            {
                "tool": "run_project_check", "status": "completed",
                "result": {
                    "check": "ruff", "status": "passed", "return_code": 0,
                    "command": "python -m ruff check src tests", "stdout": "", "stderr": "",
                },
            },
            {
                "tool": "independent_review", "status": "failed",
                "result": {"status": "blocked", "decision": "block", "summary": "Major issue found."},
            },
        ]
        steps = execution.finish_engineering_task(
            self.store, task.id, "Changes prepared.", events,
            agent_id=lease["agent_id"], lease_token=lease["lease_token"],
        )
        self.assertEqual(steps[0]["status"], "blocked")
        self.assertEqual(self.store.get_task(task.id).status, "blocked")

    def test_engineering_task_blocks_when_check_result_is_missing(self):
        task, _ = execution.begin_engineering_task(
            self.store, "conversation-missing-check", "Проверить задачу"
        )
        lease = execution.get_task_lease(self.store, task.id)
        steps = execution.finish_engineering_task(
            self.store, task.id, "Проверка завершилась без результата.",
            [{"tool": "run_project_check", "status": "completed"}],
            agent_id=lease["agent_id"], lease_token=lease["lease_token"],
        )
        self.assertEqual(steps[0]["status"], "blocked")
        self.assertEqual(self.store.get_task(task.id).status, "blocked")

    def test_failed_engineering_task_requires_review(self):
        task, _ = execution.begin_engineering_task(
            self.store, "conversation-one", "Починить тест"
        )
        lease = execution.get_task_lease(self.store, task.id)
        steps = execution.finish_engineering_task(
            self.store, task.id, "Модель недоступна", [], failed=True,
            agent_id=lease["agent_id"], lease_token=lease["lease_token"],
        )
        self.assertEqual(steps[0]["status"], "blocked")
        self.assertEqual(self.store.get_task(task.id).status, "blocked")

    def test_persisted_tool_summaries_remain_valid_json_when_large(self):
        task, _ = execution.begin_engineering_task(
            self.store, "conversation-one", "Собрать большой результат"
        )
        lease = execution.get_task_lease(self.store, task.id)
        steps = execution.finish_engineering_task(
            self.store, task.id, "Результат", [
                {"tool": "read_text_file", "status": "completed", "result": {"content": "x" * 5000}}
            ],
            agent_id=lease["agent_id"], lease_token=lease["lease_token"],
        )
        saved = json.loads(steps[0]["result"])
        self.assertEqual(saved["reply"], "Результат")
        self.assertLessEqual(len(saved["tool_events"][0]["result_summary"]), 600)

    def test_active_same_process_task_is_not_misclassified_as_interrupted(self):
        first, _ = execution.begin_engineering_task(
            self.store, "conversation-one", "Первая параллельная задача"
        )
        second, recovered = execution.begin_engineering_task(
            self.store, "conversation-one", "Вторая параллельная задача"
        )
        self.assertEqual(recovered, [])
        self.assertEqual(self.store.get_task(first.id).status, "running")
        self.assertEqual(self.store.get_task(second.id).status, "running")



    def test_atomic_task_claim_allows_only_one_active_agent(self):
        task = self.store.create_task("Claim once")
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [
                pool.submit(execution.claim_task, self.store, task.id, f"agent-{index}")
                for index in range(8)
            ]
        successes = []
        failures = []
        for future in futures:
            try:
                successes.append(future.result())
            except ValueError as exc:
                failures.append(str(exc))
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(failures), 7)
        self.assertEqual(execution.get_task_lease(self.store, task.id)["agent_id"],
                         successes[0]["agent_id"])

    def test_task_lease_is_scoped_to_owner_and_agent_token(self):
        task = self.store.create_task("Owned lease")
        lease = execution.claim_task(self.store, task.id, "worker-a", now=100)
        other = MemoryStore(self.path, owner_id="two")
        self.assertIsNone(execution.get_task_lease(other, task.id, now=101))
        with self.assertRaisesRegex(ValueError, "no longer owned"):
            execution.heartbeat_task(
                self.store, task.id, "worker-b", lease["lease_token"], now=101
            )
        with self.assertRaisesRegex(ValueError, "no longer owned"):
            execution.heartbeat_task(
                self.store, task.id, "worker-a", "wrong-token", now=101
            )

    def test_heartbeat_extends_only_unexpired_lease(self):
        task = self.store.create_task("Heartbeat")
        lease = execution.claim_task(self.store, task.id, "worker", lease_seconds=10, now=100)
        renewed = execution.heartbeat_task(
            self.store, task.id, "worker", lease["lease_token"],
            lease_seconds=20, now=105,
        )
        self.assertEqual(renewed["expires_at"], 125)
        with self.assertRaisesRegex(ValueError, "expired"):
            execution.heartbeat_task(
                self.store, task.id, "worker", lease["lease_token"], now=126
            )

    def test_task_lease_heartbeat_keeper_renews_during_long_work(self):
        task = self.store.create_task("Heartbeat keeper")
        lease = execution.claim_task(self.store, task.id, "worker", lease_seconds=1)
        with execution.TaskLeaseHeartbeat(
            self.store, task.id, "worker", lease["lease_token"], lease_seconds=1
        ):
            time.sleep(0.7)
        renewed = execution.get_task_lease(self.store, task.id)
        self.assertGreater(renewed["heartbeat_at"], lease["heartbeat_at"])
        self.assertGreater(renewed["expires_at"], lease["expires_at"])

    def test_expired_lease_recovery_blocks_task_and_running_steps(self):
        task = self.store.create_task("Crash recovery")
        execution.set_steps(self.store, task.id, ["work item"])
        lease = execution.claim_task(self.store, task.id, "worker", now=100)
        with self.store._session() as db:
            db.execute(
                "UPDATE task_steps SET status='running' WHERE task_id=? AND position=0",
                (task.id,),
            )
        recovered = execution.recover_expired_leases(self.store, now=161)
        self.assertEqual([item["task_id"] for item in recovered], [task.id])
        self.assertEqual(self.store.get_task(task.id).status, "blocked")
        self.assertEqual(execution.get_steps(self.store, task.id)[0]["status"], "blocked")
        self.assertIsNone(execution.get_task_lease(self.store, task.id, now=161))
        self.assertEqual(execution.recover_expired_leases(self.store, now=200), [])
        with self.assertRaisesRegex(ValueError, "not eligible"):
            execution.claim_task(self.store, task.id, "new-worker", now=200)
        execution.resolve_step(self.store, task.id, 0, completed=False)
        self.assertEqual(self.store.get_task(task.id).status, "pending")
        renewed = execution.claim_task(self.store, task.id, "new-worker", now=200)
        self.assertEqual(renewed["agent_id"], "new-worker")
        self.assertIsNotNone(lease)

    def test_expired_lease_is_recovered_before_a_new_claim(self):
        task = self.store.create_task("No lease stealing")
        execution.claim_task(self.store, task.id, "worker-a", now=100)
        with self.assertRaisesRegex(ValueError, "requires review"):
            execution.claim_task(self.store, task.id, "worker-b", now=161)
        self.assertEqual(self.store.get_task(task.id).status, "blocked")
        self.assertIsNone(execution.get_task_lease(self.store, task.id, now=161))

    def test_stale_lease_cannot_run_or_complete_a_step(self):
        task = self.store.create_task("Fenced execution")
        execution.set_steps(self.store, task.id, ["work item"])
        lease = execution.claim_task(self.store, task.id, "worker", lease_seconds=1, now=100)
        with (
            patch.object(execution.time, "time", return_value=102),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            execution.run_next(
                self.store, task.id, lambda step: "done", lambda *_: True,
                agent_id="worker", lease_token=lease["lease_token"],
            )
        self.assertEqual(execution.get_steps(self.store, task.id)[0]["status"], "pending")

    def test_lease_expiring_during_execution_prevents_stale_completion(self):
        task = self.store.create_task("Lease expiry during work")
        execution.set_steps(self.store, task.id, ["work item"])
        lease = execution.claim_task(self.store, task.id, "worker", lease_seconds=10, now=100)
        clock = [105]
        def execute(step):
            clock[0] = 111
            return "side effect may have happened"
        with (
            patch.object(execution.time, "time", side_effect=lambda: clock[0]),
            self.assertRaisesRegex(ValueError, "expired"),
        ):
            execution.run_next(
                self.store, task.id, execute, lambda *_: True,
                agent_id="worker", lease_token=lease["lease_token"],
            )
        self.assertEqual(execution.get_steps(self.store, task.id)[0]["status"], "running")
        self.assertEqual(self.store.get_task(task.id).status, "running")
        self.assertEqual(
            execution.recover_expired_leases(self.store, now=111)[0]["task_id"], task.id
        )
        self.assertEqual(execution.get_steps(self.store, task.id)[0]["status"], "blocked")
        self.assertEqual(self.store.get_task(task.id).status, "blocked")

    def test_release_requires_current_fencing_token(self):
        task = self.store.create_task("Release lease")
        lease = execution.claim_task(self.store, task.id, "worker", now=100)
        self.assertFalse(
            execution.release_task(self.store, task.id, "worker", "stale", now=101)
        )
        self.assertIsNotNone(execution.get_task_lease(self.store, task.id, now=101))
        self.assertTrue(
            execution.release_task(
                self.store, task.id, "worker", lease["lease_token"], status="blocked", now=101
            )
        )
        self.assertEqual(self.store.get_task(task.id).status, "blocked")
        self.assertIsNone(execution.get_task_lease(self.store, task.id, now=101))


    def test_unleased_legacy_running_task_is_blocked_not_claimed(self):
        task = self.store.create_task("Legacy active task")
        execution.set_steps(self.store, task.id, ["legacy work"])
        self.store.update_task(task.id, status="running")
        with self.store._session() as db:
            db.execute(
                "UPDATE task_steps SET status='running' WHERE task_id=? AND position=0",
                (task.id,),
            )
        with self.assertRaisesRegex(ValueError, "missing task lease"):
            execution.claim_task(self.store, task.id, "new-agent", now=100)
        self.assertEqual(self.store.get_task(task.id).status, "blocked")
        self.assertEqual(execution.get_steps(self.store, task.id)[0]["status"], "blocked")
        self.assertIsNone(execution.get_task_lease(self.store, task.id, now=100))

    def test_release_cannot_mark_task_completed_with_unfinished_steps(self):
        task = self.store.create_task("No false completion")
        execution.set_steps(self.store, task.id, ["work item"])
        lease = execution.claim_task(self.store, task.id, "worker", now=100)
        with self.assertRaisesRegex(ValueError, "unfinished steps"):
            execution.release_task(
                self.store, task.id, "worker", lease["lease_token"],
                status="completed", now=101,
            )
        self.assertEqual(self.store.get_task(task.id).status, "running")
        self.assertIsNotNone(execution.get_task_lease(self.store, task.id, now=101))
