"""Tests for governed cognitive memory foundation."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jarvis.memory.cognitive import (
    CognitiveMemory,
    CognitiveMemoryError,
    PromotionEvidence,
)


class CognitiveMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "memory.sqlite3"
        self.memory = CognitiveMemory(self.path, owner_id="alice")

    def test_episode_is_owner_scoped_and_audited(self):
        self.memory.record_episode(
            "ep-1", event_type="tool.completed",
            payload={"tool": "search", "result": "ok"},
            provenance={"source": "runtime", "session": "s1"},
            occurred_at="2027-01-02T00:00:00Z", trust=0.8,
        )
        other = CognitiveMemory(self.path, owner_id="bob")
        self.assertEqual(other.list_candidates(), [])
        self.assertTrue(self.memory.verify_audit_chain())
        self.assertTrue(other.verify_audit_chain())

    def test_candidate_cannot_be_promoted_without_all_gates(self):
        self.memory.create_candidate(
            "c-1", kind="procedure", title="Safe retry",
            content="Retry only transient failures.", provenance={"episode_ids": ["ep-1"]},
        )
        with self.assertRaises(CognitiveMemoryError):
            self.memory.promote_candidate("c-1", PromotionEvidence(
                replay_passed=True, regression_passed=False,
                independent_review_passed=True, evidence_refs=("eval:1",),
                evaluator="critic-v1",
            ))
        self.assertEqual(self.memory.list_candidates()[0]["state"], "draft")

    def test_candidate_promotes_with_complete_evidence(self):
        self.memory.create_candidate(
            "c-2", kind="semantic_fact", title="Fact",
            content="Verified statement.", provenance={"source": "test"},
        )
        result = self.memory.promote_candidate("c-2", PromotionEvidence(
            replay_passed=True, regression_passed=True,
            independent_review_passed=True, evidence_refs=("replay:42", "suite:7"),
            evaluator="independent-critic-v1",
        ))
        self.assertEqual(result["state"], "promoted")
        self.assertEqual(self.memory.list_candidates("promoted")[0]["id"], "c-2")
        self.assertTrue(self.memory.verify_audit_chain())

    def test_owner_cannot_promote_another_owners_candidate(self):
        self.memory.create_candidate(
            "private", kind="preference", title="Private",
            content="Only Alice.", provenance={"source": "user"},
        )
        other = CognitiveMemory(self.path, owner_id="bob")
        with self.assertRaises(CognitiveMemoryError):
            other.promote_candidate("private", PromotionEvidence(
                True, True, True, ("eval:1",), "critic",
            ))

    def test_schema_initialization_is_idempotent(self):
        CognitiveMemory(self.path, owner_id="alice")
        with self.memory._connect() as db:
            versions = db.execute("SELECT version FROM cognitive_schema").fetchall()
        self.assertEqual([row[0] for row in versions], [1])


if __name__ == "__main__":
    unittest.main()
