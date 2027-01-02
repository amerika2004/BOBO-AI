"""Tests for content-bound cognitive replay evaluation artifacts."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from jarvis.memory.evaluation import ReplayCase, ReplayEvaluationPipeline


class ReplayEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = Path(self.temp.name) / "memory.sqlite3"
        self.pipeline = ReplayEvaluationPipeline(
            self.database, owner_id="alice", evaluator_version="runner-v1"
        )

    def _evaluate(self, *, candidate_text="procedure-v1", replay_result=None,
                  regression_result=True, review_result=True):
        observed = []

        def replay(candidate, input_text):
            observed.append((candidate, input_text))
            return replay_result if replay_result is not None else f"{candidate}:{input_text}"

        result = self.pipeline.evaluate(
            "candidate-1",
            candidate_text,
            [ReplayCase("case-1", "input", f"{candidate_text}:input")],
            replay=replay,
            regression=lambda: regression_result,
            independent_review=lambda candidate, outcomes: {
                "approved": review_result,
                "rationale": "Test reviewer decision.",
                "risks": [],
            },
            reviewer_id="critic-v1",
        )
        return result, observed

    def test_replay_executes_candidate_bound_to_input(self):
        result, observed = self._evaluate()
        self.assertEqual(observed, [("procedure-v1", "input")])
        self.assertTrue(result.replay_passed)
        self.assertTrue(self.pipeline.verify(
            result.artifact_id, candidate_id="candidate-1",
            candidate_text="procedure-v1",
        ))

    def test_candidate_mutation_invalidates_evidence(self):
        result, _ = self._evaluate()
        self.assertFalse(self.pipeline.verify(
            result.artifact_id, candidate_id="candidate-1",
            candidate_text="procedure-v2",
        ))

    def test_failed_replay_or_regression_or_review_is_recorded_as_failure(self):
        for replay_result, regression_result, review_result in (
            ("wrong", True, True),
            (None, False, True),
            (None, True, False),
        ):
            with self.subTest(
                replay_result=replay_result,
                regression_result=regression_result,
                review_result=review_result,
            ):
                pipeline = ReplayEvaluationPipeline(
                    self.database, owner_id="alice", evaluator_version="runner-v1"
                )
                result = pipeline.evaluate(
                    "failed-candidate",
                    "candidate",
                    [ReplayCase("case", "input", "candidate:input")],
                    replay=lambda candidate, value, expected=replay_result: (
                        expected if expected is not None else f"{candidate}:{value}"
                    ),
                    regression=lambda result=regression_result: result,
                    independent_review=lambda candidate, outcomes, result=review_result: {
                        "approved": result,
                        "rationale": "Test reviewer decision.",
                        "risks": [],
                    },
                    reviewer_id="critic-v1",
                )
                self.assertFalse(
                    result.replay_passed
                    and result.regression_passed
                    and result.independent_review_passed
                )

    def test_expired_artifacts_are_rejected_deterministically(self):
        result, _ = self._evaluate()
        expiry = datetime.fromisoformat(result.expires_at)
        before_expiry = expiry - timedelta(microseconds=1)
        self.assertTrue(self.pipeline.verify(
            result.artifact_id, candidate_id="candidate-1",
            candidate_text="procedure-v1", now=before_expiry,
        ))
        self.assertFalse(self.pipeline.verify(
            result.artifact_id, candidate_id="candidate-1",
            candidate_text="procedure-v1", now=expiry,
        ))

    def test_owner_isolation(self):
        result, _ = self._evaluate()
        other = ReplayEvaluationPipeline(
            self.database, owner_id="bob", evaluator_version="runner-v1"
        )
        self.assertFalse(other.verify(
            result.artifact_id, candidate_id="candidate-1",
            candidate_text="procedure-v1",
        ))

    def test_artifact_payload_tampering_is_detected(self):
        result, _ = self._evaluate()
        with (
            self.assertRaises(sqlite3.IntegrityError),
            closing(sqlite3.connect(self.database)) as db,
            db,
        ):
            db.execute(
                "UPDATE cognitive_evaluations SET artifact_json=? WHERE artifact_id=?",
                ('{"tampered":true}', result.artifact_id),
            )
        self.assertTrue(self.pipeline.verify(
            result.artifact_id, candidate_id="candidate-1",
            candidate_text="procedure-v1",
        ))

    def test_legacy_artifacts_without_expiry_are_migrated_fail_closed(self):
        database = Path(self.temp.name) / "legacy.sqlite3"
        candidate_text = "legacy candidate"
        candidate_hash = hashlib.sha256(
            candidate_text.encode("utf-8")
        ).hexdigest()
        payload = json.dumps({
            "candidate_hash": candidate_hash,
            "candidate_id": "legacy",
            "evaluator_version": "runner-v1",
            "owner_id": "alice",
        }, sort_keys=True, separators=(",", ":"))
        artifact_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("""
                CREATE TABLE cognitive_evaluations (
                    artifact_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    candidate_id TEXT NOT NULL,
                    candidate_hash TEXT NOT NULL,
                    evaluator_version TEXT NOT NULL,
                    replay_passed INTEGER NOT NULL,
                    regression_passed INTEGER NOT NULL,
                    independent_review_passed INTEGER NOT NULL,
                    artifact_json TEXT NOT NULL,
                    artifact_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            db.execute(
                "INSERT INTO cognitive_evaluations VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    artifact_hash, "alice", "legacy", candidate_hash, "runner-v1",
                    1, 1, 1, payload, artifact_hash, "2000-01-01T00:00:00+00:00",
                ),
            )
        pipeline = ReplayEvaluationPipeline(
            database, owner_id="alice", evaluator_version="runner-v1"
        )
        self.assertFalse(pipeline.verify(
            artifact_hash, candidate_id="legacy", candidate_text=candidate_text,
        ))
        with closing(sqlite3.connect(database)) as db, db:
            expiry = db.execute(
                "SELECT expires_at FROM cognitive_evaluations WHERE artifact_id=?",
                (artifact_hash,),
            ).fetchone()[0]
        self.assertEqual(expiry, "2000-01-01T00:00:00+00:00")

    def test_reviewer_identity_is_required_and_distinct(self):
        with self.assertRaises(ValueError):
            self.pipeline.evaluate(
                "candidate", "text", [ReplayCase("case", "in", "out")],
                replay=lambda candidate, value: "out",
                regression=lambda: True,
                independent_review=lambda candidate, outcomes: True,
                reviewer_id="runner-v1",
            )


    def test_verify_rejects_inconsistent_replay_case_even_with_valid_digest(self):
        candidate_text = "candidate with forged replay case"
        created = datetime.now().astimezone()
        expires_at = (created + timedelta(hours=1)).isoformat()
        payload = {
            "owner_id": "alice",
            "candidate_id": "forged-case",
            "candidate_hash": hashlib.sha256(candidate_text.encode()).hexdigest(),
            "evaluator_version": "runner-v1",
            "reviewer_id": "critic-v1",
            "reviewer_decision": {
                "approved": True,
                "rationale": "Reviewer decision is structurally valid.",
                "risks": [],
            },
            "replay_passed": True,
            "regression_passed": True,
            "independent_review_passed": True,
            "cases": [{
                "case_id": "case-1",
                "input_hash": "a" * 64,
                "expected_hash": "b" * 64,
                "actual_hash": "c" * 64,
                "passed": True,
            }],
            "expires_at": expires_at,
        }
        artifact_json = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        )
        artifact_hash = hashlib.sha256(artifact_json.encode()).hexdigest()
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute(
                "INSERT INTO cognitive_evaluations("
                "artifact_id,owner_id,candidate_id,candidate_hash,evaluator_version,"
                "replay_passed,regression_passed,independent_review_passed,"
                "artifact_json,artifact_hash,created_at,expires_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    artifact_hash, "alice", "forged-case", payload["candidate_hash"],
                    "runner-v1", 1, 1, 1, artifact_json, artifact_hash,
                    created.isoformat(), expires_at,
                ),
            )
        self.assertFalse(self.pipeline.verify(
            artifact_hash, candidate_id="forged-case", candidate_text=candidate_text,
        ))

    def test_reviewer_identity_alias_of_evaluator_is_rejected(self):
        with self.assertRaises(ValueError):
            self.pipeline.evaluate(
                "identity-alias",
                "candidate",
                [ReplayCase("case", "input", "expected")],
                replay=lambda candidate, value: "expected",
                regression=lambda: True,
                independent_review=lambda candidate, outcomes: {
                    "approved": True,
                    "rationale": "Identity alias must be rejected before review.",
                    "risks": [],
                },
                reviewer_id=" RUNNER-V1 ",
            )

    def test_boolean_reviewer_decision_fails_closed(self):
        result = self.pipeline.evaluate(
            "boolean-review",
            "candidate",
            [ReplayCase("case", "input", "expected")],
            replay=lambda candidate, value: "expected",
            regression=lambda: True,
            independent_review=lambda candidate, outcomes: True,
            reviewer_id="critic-v2",
        )
        self.assertFalse(result.independent_review_passed)
        self.assertTrue(self.pipeline.verify(
            result.artifact_id,
            candidate_id="boolean-review",
            candidate_text="candidate",
        ))

    def test_structured_reviewer_decision_is_persisted_and_verified(self):
        result = self.pipeline.evaluate(
            "reviewed-candidate",
            "narrow candidate",
            [ReplayCase("case", "input", "expected")],
            replay=lambda candidate, value: "expected",
            regression=lambda: True,
            independent_review=lambda candidate, outcomes: {
                "approved": True,
                "rationale": "Source and replay evidence agree.",
                "risks": [],
            },
            reviewer_id="critic-v2",
        )
        with closing(sqlite3.connect(self.database)) as db, db:
            payload = json.loads(db.execute(
                "SELECT artifact_json FROM cognitive_evaluations WHERE artifact_id=?",
                (result.artifact_id,),
            ).fetchone()[0])
        self.assertEqual(payload["reviewer_decision"], {
            "approved": True,
            "rationale": "Source and replay evidence agree.",
            "risks": [],
        })
        self.assertTrue(self.pipeline.verify(
            result.artifact_id,
            candidate_id="reviewed-candidate",
            candidate_text="narrow candidate",
        ))

    def test_structured_reviewer_risks_block_promotion_evidence(self):
        result = self.pipeline.evaluate(
            "risky-candidate",
            "candidate with risk",
            [ReplayCase("case", "input", "expected")],
            replay=lambda candidate, value: "expected",
            regression=lambda: True,
            independent_review=lambda candidate, outcomes: {
                "approved": True,
                "rationale": "A concern remains.",
                "risks": ["unverified source"],
            },
            reviewer_id="critic-v2",
        )
        self.assertFalse(result.independent_review_passed)
        self.assertTrue(self.pipeline.verify(
            result.artifact_id,
            candidate_id="risky-candidate",
            candidate_text="candidate with risk",
        ))


    def test_candidate_snapshot_size_is_bounded(self):
        with self.assertRaisesRegex(ValueError, "64000"):
            self.pipeline.evaluate(
                "oversized-candidate",
                "x" * 64001,
                [ReplayCase("case", "input", "expected")],
                replay=lambda candidate, value: "expected",
                regression=lambda: True,
                independent_review=lambda candidate, outcomes: {
                    "approved": True, "rationale": "Looks good.", "risks": [],
                },
                reviewer_id="critic-v1",
            )

    def test_replay_case_fields_and_aggregate_payload_are_bounded(self):
        base = {
            "candidate_id": "bounded-cases",
            "candidate_text": "candidate",
            "replay": lambda candidate, value: "expected",
            "regression": lambda: True,
            "independent_review": lambda candidate, outcomes: {
                "approved": True, "rationale": "Looks good.", "risks": [],
            },
            "reviewer_id": "critic-v1",
        }
        with self.assertRaisesRegex(ValueError, "16000"):
            self.pipeline.evaluate(
                **base, cases=[ReplayCase("case", "x" * 16001, "expected")],
            )
        with self.assertRaisesRegex(ValueError, "1 MB"):
            self.pipeline.evaluate(
                **base,
                cases=[
                    ReplayCase(f"case-{index}", "x" * 10000, "y" * 10000)
                    for index in range(51)
                ],
            )
        with self.assertRaisesRegex(ValueError, "128"):
            self.pipeline.evaluate(
                **base, cases=[ReplayCase("c" * 129, "input", "expected")],
            )

    def test_oversized_replay_output_fails_closed_without_hashing_it(self):
        result = self.pipeline.evaluate(
            "oversized-output",
            "candidate",
            [ReplayCase("case", "input", "expected")],
            replay=lambda candidate, value: "x" * 16001,
            regression=lambda: True,
            independent_review=lambda candidate, outcomes: {
                "approved": True, "rationale": "Looks good.", "risks": [],
            },
            reviewer_id="critic-v1",
        )
        self.assertFalse(result.replay_passed)
        self.assertTrue(self.pipeline.verify(
            result.artifact_id,
            candidate_id="oversized-output",
            candidate_text="candidate",
        ))

if __name__ == "__main__":
    unittest.main()
