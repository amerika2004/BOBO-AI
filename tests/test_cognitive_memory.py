"""Tests for governed cognitive memory foundation."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from jarvis.memory import MemoryStore, suggestions
from jarvis.memory.cognitive import CognitiveMemory, CognitiveMemoryError
from jarvis.memory.evaluation import ReplayCase, ReplayEvaluationPipeline
from jarvis.memory.semantic import index_cognitive_candidates


class CognitiveMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "memory.sqlite3"
        self.memory = CognitiveMemory(self.path, owner_id="alice")

    def test_uninitialized_read_store_does_not_create_database_or_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "not-created.sqlite3"
            memory = CognitiveMemory(path, owner_id="alice", initialize=False)
            self.assertEqual(memory.list_candidates(), [])
            self.assertEqual(memory.list_episodes(), [])
            self.assertEqual(memory.retrieve_promoted("deployment policy"), [])
            self.assertEqual(memory.list_episode_links("missing"), [])
            self.assertEqual(memory.list_candidate_links("missing"), [])
            self.assertFalse(path.exists())

    def test_candidate_promotion_service_runs_all_gates_and_promotes_exact_draft(self):
        from jarvis.memory.evaluation import CandidatePromotionService

        self.memory.create_candidate(
            "service-candidate", kind="semantic_fact", title="Deployment policy",
            content="Use a tested deployment procedure.", provenance={"source": "test"},
        )

        class Reviewer:
            reviewer_id = "independent-reviewer-v1"

            def __call__(self, text, outcomes):
                return {
                    "approved": True,
                    "rationale": "Evidence is narrow and internally consistent.",
                    "risks": [],
                }

        service = CandidatePromotionService(
            self.memory,
            replay=lambda candidate, value: candidate + ":" + value,
            regression=lambda: True,
            reviewer=Reviewer(),
        )
        result = service.promote(
            "service-candidate",
            [ReplayCase("case-1", "input", self.memory.candidate_evaluation_text(
                self.memory.get_candidate("service-candidate")
            ) + ":input")],
        )
        self.assertEqual(result.promotion, {"id": "service-candidate", "state": "promoted"})
        self.assertTrue(result.evaluation.replay_passed)
        self.assertTrue(result.evaluation.regression_passed)
        self.assertTrue(result.evaluation.independent_review_passed)

    def test_candidate_promotion_service_fails_closed_when_regression_fails(self):
        from jarvis.memory.evaluation import CandidatePromotionRejected, CandidatePromotionService

        self.memory.create_candidate(
            "service-regression-fail", kind="semantic_fact", title="Unsafe change",
            content="A candidate that must not be promoted.", provenance={"source": "test"},
        )

        class Reviewer:
            reviewer_id = "independent-reviewer-v1"

            def __call__(self, text, outcomes):
                return {"approved": True, "rationale": "Looks acceptable.", "risks": []}

        candidate = self.memory.get_candidate("service-regression-fail")
        snapshot = self.memory.candidate_evaluation_text(candidate)
        service = CandidatePromotionService(
            self.memory,
            replay=lambda text, value: text + value,
            regression=lambda: False,
            reviewer=Reviewer(),
        )
        with self.assertRaises(CandidatePromotionRejected) as raised:
            service.promote(
                "service-regression-fail",
                [ReplayCase("case-1", "input", snapshot + "input")],
            )
        self.assertFalse(raised.exception.result.regression_passed)
        self.assertEqual(
            self.memory.get_candidate("service-regression-fail")["state"], "draft"
        )

    def test_candidate_promotion_service_rejects_missing_or_alias_reviewer(self):
        from jarvis.memory.evaluation import CandidatePromotionService

        with self.assertRaises(ValueError):
            CandidatePromotionService(
                self.memory, replay=lambda text, value: value,
                regression=lambda: True, reviewer=lambda text, outcomes: True,
            )

        class Reviewer:
            reviewer_id = "trusted-replay-v1"

            def __call__(self, text, outcomes):
                return {"approved": True, "rationale": "OK", "risks": []}

        with self.assertRaises(ValueError):
            CandidatePromotionService(
                self.memory, replay=lambda text, value: value,
                regression=lambda: True, reviewer=Reviewer(),
            )

    def _artifact(self, memory, candidate_id, *, regression=True, review=True):
        candidate = next(
            item for item in memory.list_candidates() if item["id"] == candidate_id
        )
        pipeline = ReplayEvaluationPipeline(
            memory.path, owner_id=memory.owner_id, evaluator_version="test-runner-v1"
        )
        result = pipeline.evaluate(
            candidate_id,
            memory.candidate_evaluation_text(candidate),
            [ReplayCase(
                "fixture-1", "input",
                memory.candidate_evaluation_text(candidate) + ":input",
            )],
            replay=lambda text, value: text + ":" + value,
            regression=lambda: regression,
            independent_review=lambda text, outcomes: {
                "approved": review,
                "rationale": "Test reviewer decision.",
                "risks": [],
            },
            reviewer_id="independent-test-critic-v1",
        )
        return result.artifact_id

    def _promote(self, candidate_id):
        artifact_id = self._artifact(self.memory, candidate_id)
        return self.memory.promote_candidate(candidate_id, artifact_id)

    def test_audit_verification_fails_closed_on_malformed_json(self):
        self.memory.record_episode(
            "audit-corruption", event_type="task.completed", payload={},
            provenance={"source": "test"},
            occurred_at="2027-01-02T00:00:00Z",
        )
        with self.memory._session() as db:
            db.execute(
                "UPDATE cognitive_audit SET details_json=? WHERE owner_id=?",
                ("{malformed", "alice"),
            )
        self.assertFalse(self.memory.verify_audit_chain())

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

    def test_episode_forget_deletes_links_and_audits_reason_digest(self):
        for episode_id in ("forget-source", "forget-target"):
            self.memory.record_episode(
                episode_id, event_type="task.completed", payload={},
                provenance={"source": "test"},
                occurred_at="2027-01-02T00:00:00Z",
            )
        self.memory.link_episodes(
            "forget-source", "forget-target", relation="followed_by",
        )
        result = self.memory.forget_episode(
            "forget-source", reason="User requested deletion",
        )
        self.assertEqual(
            result, {
                "deleted": True, "links_deleted": 1,
                "tombstones_created": 1, "source_records_deleted": 0,
            }
        )
        self.assertEqual(
            [item["id"] for item in self.memory.list_episodes()],
            ["forget-target"],
        )
        self.assertEqual(self.memory.list_episode_links("forget-target"), [])
        self.assertTrue(self.memory.verify_audit_chain())

    def test_episode_forget_deletes_tool_action_source(self):
        store = MemoryStore(self.path, owner_id="alice")
        action_id = store.log_tool_action(
            "search", "completed", ["query"], "private search summary",
        )
        self.memory.record_episode(
            "tool-source-episode", event_type="tool.completed", payload={},
            provenance={"source_type": "tool_action", "source_id": str(action_id)},
            occurred_at="2027-01-02T00:00:00Z",
        )
        result = self.memory.forget_episode(
            "tool-source-episode", reason="Forget source tool action",
        )
        self.assertEqual(result["source_records_deleted"], 1)
        self.assertEqual(store.list_tool_actions(), [])

    def test_forgotten_episode_source_cannot_be_recreated(self):
        provenance = {"source_type": "tool_action", "source_id": "action-42"}
        self.memory.record_episode(
            "tool-episode-42", event_type="tool.completed", payload={},
            provenance=provenance, occurred_at="2027-01-02T00:00:00Z",
        )
        self.memory.forget_episode(
            "tool-episode-42", reason="Forget tool event",
        )
        self.assertIsNone(self.memory.record_episode(
            "tool-episode-42", event_type="tool.completed", payload={},
            provenance=provenance, occurred_at="2027-01-02T00:00:00Z",
        ))
        self.assertIsNone(self.memory.record_episode(
            "new-episode-id", event_type="tool.completed", payload={},
            provenance=provenance, occurred_at="2027-01-02T00:00:00Z",
        ))

    def test_candidate_forget_blocks_when_other_records_depend_on_it(self):
        self.memory.create_candidate(
            "source-candidate", kind="semantic_fact", title="Source",
            content="Source knowledge.", provenance={"source": "test"},
        )
        self.memory.create_candidate(
            "dependent-candidate", kind="procedure", title="Derived procedure",
            content="Use source knowledge.",
            provenance={"derived_from_candidate": "source-candidate"},
        )
        with self.assertRaises(CognitiveMemoryError):
            self.memory.forget_candidate(
                "source-candidate", reason="Remove source candidate",
            )
        self.memory.forget_candidate(
            "dependent-candidate", reason="Remove dependent candidate",
        )
        result = self.memory.forget_candidate(
            "source-candidate", reason="Remove source candidate",
        )
        self.assertTrue(result["deleted"])

    def test_candidate_forget_deletes_legacy_memory_and_derived_vector(self):
        from jarvis.memory.semantic import _cache

        store = MemoryStore(self.path, owner_id="alice")
        memory = store.create_memory(
            "long_term", "Private test fact", "This source must be fully forgotten.",
        )
        _cache(store)
        with store._session() as db:
            db.execute(
                "INSERT INTO memory_vectors(memory_id,model,fingerprint,vector) "
                "VALUES (?,?,?,?)",
                (memory.id, "test-embedding", "fingerprint", "[0.1,0.2]"),
            )
        provenance = {
            "source_type": "legacy_memory",
            "source_id": str(memory.id),
            "memory_kind": "long_term",
        }
        self.memory.create_candidate(
            "legacy-memory-candidate", kind="semantic_fact",
            title=memory.title, content=memory.content, provenance=provenance,
        )
        result = self.memory.forget_candidate(
            "legacy-memory-candidate", reason="Forget legacy-backed fact",
        )
        self.assertEqual(result["source_records_deleted"], 1)
        self.assertIsNone(store.get_memory(memory.id))
        with store._session() as db:
            vector = db.execute(
                "SELECT 1 FROM memory_vectors WHERE memory_id=?",
                (memory.id,),
            ).fetchone()
        self.assertIsNone(vector)
        self.assertIsNone(self.memory.create_candidate(
            "legacy-memory-candidate-reimport", kind="semantic_fact",
            title=memory.title, content=memory.content, provenance=provenance,
        ))

    def test_legacy_memory_delete_removes_promoted_cognitive_copy(self):
        store = MemoryStore(self.path, owner_id="alice")
        memory = store.create_memory(
            "long_term", "Promoted source fact", "The source must not outlive deletion.",
        )
        candidate_id = "promoted-legacy-memory-copy"
        self.memory.create_candidate(
            candidate_id, kind="semantic_fact", title=memory.title,
            content=memory.content,
            provenance={
                "source_type": "legacy_memory",
                "source_id": str(memory.id),
                "memory_kind": "long_term",
            },
        )
        artifact_id = self._artifact(self.memory, candidate_id)
        self.memory.promote_candidate(candidate_id, artifact_id)
        pipeline = ReplayEvaluationPipeline(self.path, owner_id="alice")
        self.assertTrue(pipeline.verify(
            artifact_id,
            candidate_id=candidate_id,
            candidate_text=self.memory.candidate_evaluation_text(
                self.memory.get_candidate(candidate_id)
            ),
        ))
        self.assertTrue(store.delete_memory(memory.id))
        self.assertIsNone(store.get_memory(memory.id))
        self.assertIsNone(self.memory.get_candidate(candidate_id))
        self.assertFalse(pipeline.verify(
            artifact_id,
            candidate_id=candidate_id,
            candidate_text="previously promoted snapshot",
        ))

    def test_legacy_memory_delete_fails_closed_when_derived_candidate_has_dependents(self):
        store = MemoryStore(self.path, owner_id="alice")
        memory = store.create_memory(
            "long_term", "Referenced source fact", "Do not orphan dependent knowledge.",
        )
        self.memory.create_candidate(
            "referenced-legacy-memory-copy", kind="semantic_fact",
            title=memory.title, content=memory.content,
            provenance={
                "source_type": "legacy_memory",
                "source_id": str(memory.id),
            },
        )
        self.memory.create_candidate(
            "dependent-on-legacy-copy", kind="semantic_fact",
            title="Dependent knowledge", content="Derived from the source candidate.",
            provenance={"derived_from_candidate": "referenced-legacy-memory-copy"},
        )
        with self.assertRaisesRegex(CognitiveMemoryError, "dependent records"):
            store.delete_memory(memory.id)
        self.assertIsNotNone(store.get_memory(memory.id))
        self.assertIsNotNone(self.memory.get_candidate("referenced-legacy-memory-copy"))

    def test_default_profile_memory_delete_forgets_default_cognitive_copy(self):
        store = MemoryStore(self.path)
        memory = store.create_memory(
            "long_term", "Default source fact", "Default profile deletion must propagate.",
        )
        default_cognitive = CognitiveMemory(self.path, owner_id="default")
        candidate_id = "default-promoted-legacy-memory-copy"
        default_cognitive.create_candidate(
            candidate_id, kind="semantic_fact", title=memory.title,
            content=memory.content,
            provenance={
                "source_type": "legacy_memory",
                "source_id": str(memory.id),
            },
        )
        self.assertTrue(store.delete_memory(memory.id))
        self.assertIsNone(store.get_memory(memory.id))
        self.assertIsNone(default_cognitive.get_candidate(candidate_id))

    def test_legacy_memory_forget_is_owner_scoped(self):
        other_store = MemoryStore(self.path, owner_id="bob")
        other_memory = other_store.create_memory(
            "long_term", "Bob's fact", "Alice must not delete this source.",
        )
        self.memory.create_candidate(
            "cross-owner-memory-reference", kind="semantic_fact",
            title=other_memory.title, content=other_memory.content,
            provenance={
                "source_type": "legacy_memory",
                "source_id": str(other_memory.id),
            },
        )
        result = self.memory.forget_candidate(
            "cross-owner-memory-reference", reason="Forget Alice candidate",
        )
        self.assertEqual(result["source_records_deleted"], 0)
        self.assertIsNotNone(other_store.get_memory(other_memory.id))

    def test_invalid_legacy_memory_source_id_blocks_candidate_forget(self):
        self.memory.create_candidate(
            "invalid-legacy-memory-reference", kind="semantic_fact",
            title="Malformed provenance", content="Must remain until source is resolvable.",
            provenance={"source_type": "legacy_memory", "source_id": "not-an-id"},
        )
        with self.assertRaisesRegex(CognitiveMemoryError, "source ID is invalid"):
            self.memory.forget_candidate(
                "invalid-legacy-memory-reference", reason="Forget malformed source",
            )
        self.assertEqual(
            self.memory.list_candidates("draft")[0]["id"],
            "invalid-legacy-memory-reference",
        )

    def test_non_integer_legacy_memory_source_id_is_rejected(self):
        self.memory.create_candidate(
            "float-legacy-memory-reference", kind="semantic_fact",
            title="Malformed numeric provenance", content="Must not truncate a float ID.",
            provenance={"source_type": "legacy_memory", "source_id": 1.5},
        )
        with self.assertRaisesRegex(CognitiveMemoryError, "source ID is invalid"):
            self.memory.forget_candidate(
                "float-legacy-memory-reference", reason="Reject malformed source ID",
            )
        self.assertEqual(
            self.memory.list_candidates("draft")[0]["id"],
            "float-legacy-memory-reference",
        )

    def test_default_owner_candidate_forget_deletes_unowned_legacy_memory(self):
        store = MemoryStore(self.path)
        memory = store.create_memory(
            "long_term", "Default profile fact", "This default source must be forgotten.",
        )
        default_cognitive = CognitiveMemory(self.path, owner_id="default")
        provenance = {
            "source_type": "legacy_memory",
            "source_id": str(memory.id),
            "memory_kind": "long_term",
        }
        default_cognitive.create_candidate(
            "default-legacy-memory-candidate", kind="semantic_fact",
            title=memory.title, content=memory.content, provenance=provenance,
        )
        result = default_cognitive.forget_candidate(
            "default-legacy-memory-candidate", reason="Forget default profile fact",
        )
        self.assertEqual(result["source_records_deleted"], 1)
        self.assertIsNone(store.get_memory(memory.id))

    def test_candidate_forget_removes_pending_dialogue_suggestion_source(self):
        store = MemoryStore(self.path, owner_id="alice")
        suggestions._initialize(store)
        with store._session() as db:
            cursor = db.execute(
                "INSERT INTO memory_suggestions("
                "owner,fingerprint,title,content,kind,quote,created_at"
                ") VALUES (?,?,?,?,?,?,?)",
                (
                    "alice", "suggestion-fingerprint", "User preference",
                    "Prefer concise answers.", "long_term",
                    "I prefer concise answers.", store._now(),
                ),
            )
            suggestion_id = cursor.lastrowid
        self.memory.create_candidate(
            "suggestion-candidate", kind="preference", title="User preference",
            content="Prefer concise answers.",
            provenance={
                "source_type": "dialogue_quote",
                "suggestion_id": suggestion_id,
            },
        )
        result = self.memory.forget_candidate(
            "suggestion-candidate", reason="Forget dialogue-derived candidate",
        )
        self.assertEqual(result["source_records_deleted"], 1)
        with store._session() as db:
            source = db.execute(
                "SELECT 1 FROM memory_suggestions WHERE id=? AND owner=?",
                (suggestion_id, "alice"),
            ).fetchone()
        self.assertIsNone(source)

    def test_forgotten_candidate_source_cannot_be_recreated_with_new_id(self):
        provenance = {
            "source_type": "web",
            "learning_entry_id": "legacy-entry-77",
        }
        self.memory.create_candidate(
            "candidate-before-forget", kind="semantic_fact", title="Legacy fact",
            content="A source-backed fact.", provenance=provenance,
        )
        self.memory.forget_candidate(
            "candidate-before-forget", reason="Forget source-backed fact",
        )
        self.assertIsNone(self.memory.create_candidate(
            "candidate-after-forget", kind="semantic_fact", title="Legacy fact",
            content="A source-backed fact.", provenance=provenance,
        ))

    def test_forgotten_candidate_source_id_cannot_be_reimported(self):
        provenance = {
            "source_type": "web",
            "source_id": "article-2027-001",
        }
        self.memory.create_candidate(
            "candidate-source-id-before", kind="semantic_fact",
            title="Web fact", content="A source-backed fact.",
            provenance=provenance,
        )
        self.memory.forget_candidate(
            "candidate-source-id-before", reason="Forget source-backed fact",
        )
        self.assertIsNone(self.memory.create_candidate(
            "candidate-source-id-after", kind="semantic_fact",
            title="Web fact", content="A source-backed fact.",
            provenance=provenance,
        ))

    def test_candidate_tombstones_do_not_cross_owner_boundaries(self):
        provenance = {"source_type": "web", "source_id": "shared-source-id"}
        self.memory.create_candidate(
            "alice-source", kind="semantic_fact", title="Alice fact",
            content="Alice source-backed fact.", provenance=provenance,
        )
        self.memory.forget_candidate(
            "alice-source", reason="Forget Alice fact",
        )
        other = CognitiveMemory(self.path, owner_id="bob")
        self.assertEqual(
            other.create_candidate(
                "bob-source", kind="semantic_fact", title="Bob fact",
                content="Bob source-backed fact.", provenance=provenance,
            ),
            "bob-source",
        )

    def test_forgotten_candidate_id_cannot_be_reused(self):
        provenance = {"source": "user"}
        self.memory.create_candidate(
            "candidate-id-tombstone", kind="preference",
            title="Preference", content="A private preference.",
            provenance=provenance,
        )
        self.memory.forget_candidate(
            "candidate-id-tombstone", reason="Forget preference",
        )
        self.assertIsNone(self.memory.create_candidate(
            "candidate-id-tombstone", kind="preference",
            title="Preference", content="A private preference.",
            provenance=provenance,
        ))

    def test_episode_forget_blocks_when_candidate_provenance_depends_on_it(self):
        self.memory.record_episode(
            "source-episode", event_type="task.completed", payload={},
            provenance={"source": "test"},
            occurred_at="2027-01-02T00:00:00Z",
        )
        self.memory.create_candidate(
            "dependent-candidate", kind="semantic_fact", title="Derived fact",
            content="Fact derived from source episode.",
            provenance={"episode_ids": ["source-episode"]},
        )
        with self.assertRaises(CognitiveMemoryError):
            self.memory.forget_episode(
                "source-episode", reason="Remove source event",
            )
        self.memory.forget_candidate(
            "dependent-candidate", reason="Remove dependent knowledge first",
        )
        result = self.memory.forget_episode(
            "source-episode", reason="Remove source event",
        )
        self.assertTrue(result["deleted"])

    def test_episode_links_are_owner_scoped_idempotent_and_audited(self):
        for episode_id in ("step-a", "step-b"):
            self.memory.record_episode(
                episode_id, event_type="task.step.completed", payload={},
                provenance={"source": "test"},
                occurred_at="2027-01-02T00:00:00Z",
            )
        self.memory.link_episodes("step-a", "step-b", relation="followed_by")
        self.memory.link_episodes("step-a", "step-b", relation="followed_by")
        links = self.memory.list_episode_links("step-a")
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["relation"], "followed_by")
        listed = next(
            item for item in self.memory.list_episodes() if item["id"] == "step-a"
        )
        self.assertEqual(len(listed["links"]), 1)
        self.assertTrue(self.memory.verify_audit_chain())
        other = CognitiveMemory(self.path, owner_id="bob")
        with self.assertRaises(CognitiveMemoryError):
            other.list_episode_links("step-a")
        with self.assertRaises(CognitiveMemoryError):
            self.memory.link_episodes("step-a", "step-a")
        with self.assertRaises(CognitiveMemoryError):
            self.memory.link_episodes("step-a", "missing")

    def test_episode_timestamps_are_normalized_to_utc_for_ordering(self):
        self.memory.record_episode(
            "offset-episode", event_type="task.completed", payload={},
            provenance={"source": "test"},
            occurred_at="2027-01-02T03:00:00+03:00",
        )
        episode = self.memory.list_episodes()[0]
        self.assertEqual(
            episode["occurred_at"], "2027-01-02T00:00:00.000000+00:00"
        )

    def test_candidate_cannot_be_promoted_without_all_gates(self):
        self.memory.create_candidate(
            "c-1", kind="procedure", title="Safe retry",
            content="Retry only transient failures.", provenance={"episode_ids": ["ep-1"]},
        )
        artifact_id = self._artifact(self.memory, "c-1", regression=False)
        with self.assertRaises(CognitiveMemoryError):
            self.memory.promote_candidate("c-1", artifact_id)
        self.assertEqual(self.memory.list_candidates()[0]["state"], "draft")

    def test_candidate_mutation_invalidates_prior_evaluation(self):
        self.memory.create_candidate(
            "mutated", kind="semantic_fact", title="Before",
            content="Stable content", provenance={"source": "test"},
        )
        artifact_id = self._artifact(self.memory, "mutated")
        self.memory.set_candidate_validity(
            "mutated", valid_from="2027-01-01T00:00:00Z",
            valid_until=None, reason="Candidate temporal scope changed",
        )
        with self.assertRaises(CognitiveMemoryError):
            self.memory.promote_candidate("mutated", artifact_id)
        self.assertEqual(self.memory.list_candidates("draft")[0]["id"], "mutated")

    def test_candidate_promotes_with_complete_evidence(self):
        self.memory.create_candidate(
            "c-2", kind="semantic_fact", title="Fact",
            content="Verified statement.", provenance={"source": "test"},
        )
        result = self._promote("c-2")
        self.assertEqual(result["state"], "promoted")
        self.assertEqual(self.memory.list_candidates("promoted")[0]["id"], "c-2")
        self.assertTrue(self.memory.verify_audit_chain())

    def test_owner_cannot_promote_another_owners_candidate(self):
        self.memory.create_candidate(
            "private", kind="preference", title="Private",
            content="Only Alice.", provenance={"source": "user"},
        )
        other = CognitiveMemory(self.path, owner_id="bob")
        artifact_id = self._artifact(self.memory, "private")
        with self.assertRaises(CognitiveMemoryError):
            other.promote_candidate("private", artifact_id)

    def test_link_candidates_enforces_owner_and_relationship_rules(self):
        self.memory.create_candidate(
            "left", kind="semantic_fact", title="Left", content="A",
            provenance={"source": "test"},
        )
        self.memory.create_candidate(
            "right", kind="semantic_fact", title="Right", content="B",
            provenance={"source": "test"},
        )
        self.memory.link_candidates("left", "right", relation="supports")
        links = self.memory.list_candidate_links("left")
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["relation"], "supports")
        with self.assertRaises(CognitiveMemoryError):
            self.memory.link_candidates("left", "left")
        other = CognitiveMemory(self.path, owner_id="bob")
        with self.assertRaises(CognitiveMemoryError):
            other.link_candidates("left", "right")

    def test_invalid_numeric_and_null_inputs_are_rejected(self):
        with self.assertRaises(CognitiveMemoryError):
            self.memory.record_episode(
                None, event_type="tool.completed", payload={}, provenance={"source": "test"},
                occurred_at="2027-01-02T00:00:00Z",
            )
        with self.assertRaises(CognitiveMemoryError):
            self.memory.record_episode(
                "no-timezone", event_type="task.completed", payload={},
                provenance={"source": "test"}, occurred_at="2027-01-02T00:00:00",
            )
        with self.assertRaises(CognitiveMemoryError):
            self.memory.create_candidate(
                "bad", kind="semantic_fact", title="Bad", content="Value",
                provenance={"source": "test"}, confidence=float("nan"),
            )
        self.memory.create_candidate(
            "candidate", kind="semantic_fact", title="Candidate",
            content="Value", provenance={"source": "test"},
        )
        with self.assertRaises(CognitiveMemoryError):
            self.memory.promote_candidate("candidate", "")

    def test_rejection_and_supersession_are_audited_lifecycle_transitions(self):
        self.memory.create_candidate(
            "draft-reject", kind="semantic_fact", title="Unverified",
            content="Needs more evidence", provenance={"source": "test"},
        )
        rejected = self.memory.reject_candidate("draft-reject", "Insufficient evidence")
        self.assertEqual(rejected["state"], "rejected")

        self.memory.create_candidate(
            "old-fact", kind="semantic_fact", title="Old fact",
            content="Previous value", provenance={"source": "test"},
        )
        self.memory.create_candidate(
            "new-fact", kind="semantic_fact", title="New fact",
            content="Corrected value", provenance={"source": "test"},
        )
        self._promote("old-fact")
        self._promote("new-fact")
        result = self.memory.supersede_candidate(
            "new-fact", "old-fact", reason="Newer evidence replaces prior value"
        )
        self.assertEqual(result["state"], "superseded")
        self.assertEqual(self.memory.list_candidates("superseded")[0]["id"], "old-fact")
        links = self.memory.list_candidate_links("new-fact")
        self.assertEqual(links[0]["relation"], "supersedes")
        self.assertTrue(self.memory.verify_audit_chain())

    def test_episode_and_candidate_retries_are_idempotent(self):
        self.memory.record_episode(
            "retry-episode", event_type="task.completed",
            payload={"task_id": "t1"}, provenance={"source": "task"},
            occurred_at="2027-01-02T00:00:00Z",
        )
        self.memory.record_episode(
            "retry-episode", event_type="task.completed",
            payload={"task_id": "t1"}, provenance={"source": "task"},
            occurred_at="2027-01-02T00:00:00Z",
        )
        self.assertEqual(len(self.memory.list_episodes()), 1)
        with self.assertRaises(CognitiveMemoryError):
            self.memory.record_episode(
                "retry-episode", event_type="task.completed",
                payload={"task_id": "different"}, provenance={"source": "task"},
                occurred_at="2027-01-02T00:00:00Z",
            )
        self.memory.create_candidate(
            "retry-candidate", kind="semantic_fact", title="Stable",
            content="Same candidate", provenance={"source": "test"},
        )
        self.memory.create_candidate(
            "retry-candidate", kind="semantic_fact", title="Stable",
            content="Same candidate", provenance={"source": "test"},
        )
        self.assertEqual(len(self.memory.list_candidates()), 1)
        with self.assertRaises(CognitiveMemoryError):
            self.memory.create_candidate(
                "retry-candidate", kind="semantic_fact", title="Changed",
                content="Different content", provenance={"source": "test"},
            )

    def test_schema_upgrades_v1_to_v8_idempotently(self):
        with self.memory._session() as db:
            db.execute("DROP TRIGGER trg_cognitive_links_validate_insert")
            db.execute("DELETE FROM cognitive_schema WHERE version >= 2")
        CognitiveMemory(self.path, owner_id="alice")
        CognitiveMemory(self.path, owner_id="alice")
        with self.memory._session() as db:
            versions = [
                row[0] for row in db.execute(
                    "SELECT version FROM cognitive_schema ORDER BY version"
                ).fetchall()
            ]
            trigger = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='trigger' "
                "AND name='trg_cognitive_links_validate_insert'"
            ).fetchone()
        self.assertEqual(versions, [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertIsNotNone(trigger)

    def test_schema_initialization_is_idempotent(self):
        CognitiveMemory(self.path, owner_id="alice")
        with self.memory._session() as db:
            versions = db.execute("SELECT version FROM cognitive_schema").fetchall()
        self.assertEqual([row[0] for row in versions], [1, 2, 3, 4, 5, 6, 7, 8])


    def test_procedure_versions_require_promoted_candidate_and_verified_artifact(self):
        self.memory.create_candidate(
            "procedure-v1", kind="procedure", title="Deploy service",
            content="Deploy the service using the approved release process.",
            provenance={"source": "test"},
        )
        version = self.memory.create_procedure_version("release.deploy", "procedure-v1")
        self.assertEqual(version["version"], 1)
        self.assertEqual(version["status"], "draft")
        with self.assertRaises(CognitiveMemoryError):
            self.memory.activate_procedure_version(
                "release.deploy", 1, "missing-artifact",
            )
        artifact = self._artifact(self.memory, "procedure-v1")
        self.memory.promote_candidate("procedure-v1", artifact)
        active = self.memory.activate_procedure_version(
            "release.deploy", 1, artifact,
        )
        self.assertEqual(active["status"], "active")
        listed = self.memory.list_procedure_versions("release.deploy", active_only=True)
        self.assertEqual([item["version"] for item in listed], [1])
        self.assertTrue(self.memory.verify_audit_chain())

    def test_procedure_activation_retires_previous_version_atomically(self):
        for candidate_id, text in (
            ("procedure-old", "Use deployment method A."),
            ("procedure-new", "Use deployment method B after validation."),
        ):
            self.memory.create_candidate(
                candidate_id, kind="procedure", title="Deployment",
                content=text, provenance={"source": "test"},
            )
        old_artifact = self._artifact(self.memory, "procedure-old")
        self.memory.promote_candidate("procedure-old", old_artifact)
        self.memory.create_procedure_version("release.deploy", "procedure-old")
        self.memory.activate_procedure_version("release.deploy", 1, old_artifact)
        new_artifact = self._artifact(self.memory, "procedure-new")
        self.memory.promote_candidate("procedure-new", new_artifact)
        self.memory.create_procedure_version("release.deploy", "procedure-new")
        self.memory.activate_procedure_version("release.deploy", 2, new_artifact)
        versions = self.memory.list_procedure_versions("release.deploy")
        self.assertEqual(
            [(item["version"], item["status"]) for item in versions],
            [(2, "active"), (1, "retired")],
        )

    def test_superseding_procedure_retires_its_active_version(self):
        for candidate_id, body in (
            ("procedure-current", "Current approved deployment process."),
            ("procedure-replacement", "Replacement approved deployment process."),
        ):
            self.memory.create_candidate(
                candidate_id, kind="procedure", title="Deployment process",
                content=body, provenance={"source": "test"},
            )
            self._promote(candidate_id)
        artifact = self._artifact(self.memory, "procedure-current")
        self.memory.create_procedure_version("deployment.process", "procedure-current")
        self.memory.activate_procedure_version("deployment.process", 1, artifact)
        result = self.memory.supersede_candidate(
            "procedure-replacement", "procedure-current",
            reason="Replacement procedure passed validation",
        )
        self.assertEqual(result["procedure_versions_retired"], 1)
        versions = self.memory.list_procedure_versions("deployment.process")
        self.assertEqual(versions[0]["status"], "retired")
        with self.assertRaises(CognitiveMemoryError):
            self.memory.create_procedure_version(
                "deployment.process", "procedure-current",
            )

    def test_procedure_rollback_creates_new_gated_version(self):
        self.memory.create_candidate(
            "procedure-stable", kind="procedure", title="Stable deploy",
            content="Deploy using the stable release procedure.",
            provenance={"source": "test"},
        )
        self.memory.create_candidate(
            "procedure-regression", kind="procedure", title="Fast deploy",
            content="Deploy using the experimental fast procedure.",
            provenance={"source": "test"},
        )
        stable_artifact = self._artifact(self.memory, "procedure-stable")
        self.memory.promote_candidate("procedure-stable", stable_artifact)
        self.memory.create_procedure_version("release.deploy", "procedure-stable")
        self.memory.activate_procedure_version("release.deploy", 1, stable_artifact)
        fast_artifact = self._artifact(self.memory, "procedure-regression")
        self.memory.promote_candidate("procedure-regression", fast_artifact)
        self.memory.create_procedure_version("release.deploy", "procedure-regression")
        self.memory.activate_procedure_version("release.deploy", 2, fast_artifact)
        with self.assertRaises(CognitiveMemoryError):
            self.memory.create_procedure_rollback_version(
                "release.deploy", 2, reason="Cannot roll back to the active version",
            )

        self.memory.supersede_candidate(
            "procedure-regression", "procedure-stable",
            reason="The previous procedure was superseded before rollback",
        )
        rollback = self.memory.create_procedure_rollback_version(
            "release.deploy", 1, reason="Regression observed in version 2",
        )
        self.assertEqual(rollback["version"], 3)
        self.assertNotEqual(rollback["candidate_id"], "procedure-stable")
        fresh_artifact = self._artifact(self.memory, rollback["candidate_id"])
        self.memory.promote_candidate(rollback["candidate_id"], fresh_artifact)
        self.memory.activate_procedure_version(
            "release.deploy", 3, fresh_artifact,
        )
        versions = self.memory.list_procedure_versions("release.deploy")
        self.assertEqual(
            [(item["version"], item["status"]) for item in versions],
            [(3, "active"), (2, "retired"), (1, "retired")],
        )
        self.assertTrue(self.memory.verify_audit_chain())

    def test_procedure_version_identity_is_owner_scoped_and_forget_propagates(self):
        self.memory.create_candidate(
            "procedure-private", kind="procedure", title="Private procedure",
            content="Private deployment procedure.", provenance={"source": "test"},
        )
        self.memory.create_procedure_version("private.deploy", "procedure-private")
        other = CognitiveMemory(self.path, owner_id="bob")
        self.assertEqual(other.list_procedure_versions(), [])
        result = self.memory.forget_candidate(
            "procedure-private", reason="Forget procedure",
        )
        self.assertEqual(result["procedure_versions_deleted"], 1)
        self.assertEqual(self.memory.list_procedure_versions(), [])

    def test_procedure_candidate_cannot_be_registered_twice_for_same_key(self):
        self.memory.create_candidate(
            "procedure-duplicate", kind="procedure", title="Duplicate guard",
            content="One candidate, one initial version.", provenance={"source": "test"},
        )
        self.memory.create_procedure_version("duplicate.guard", "procedure-duplicate")
        with self.assertRaises(CognitiveMemoryError):
            self.memory.create_procedure_version("duplicate.guard", "procedure-duplicate")

    def test_procedure_state_transitions_are_database_enforced(self):
        self.memory.create_candidate(
            "procedure-state", kind="procedure", title="State guard",
            content="A guarded procedure.", provenance={"source": "test"},
        )
        self.memory.create_procedure_version("guarded.procedure", "procedure-state")
        with self.assertRaises(sqlite3.IntegrityError), self.memory._session() as db:
            db.execute(
                "UPDATE cognitive_procedure_versions SET status='retired',"
                "retired_at='2027-01-02T00:00:00+00:00' "
                "WHERE owner_id='alice' AND procedure_key='guarded.procedure' "
                "AND version=1"
            )

    def test_active_procedure_evaluation_evidence_cannot_be_rewritten(self):
        self.memory.create_candidate(
            "procedure-evidence", kind="procedure", title="Evidence guard",
            content="A procedure with immutable evidence.", provenance={"source": "test"},
        )
        artifact = self._artifact(self.memory, "procedure-evidence")
        self.memory.promote_candidate("procedure-evidence", artifact)
        self.memory.create_procedure_version("evidence.guard", "procedure-evidence")
        self.memory.activate_procedure_version("evidence.guard", 1, artifact)
        with self.assertRaises(sqlite3.IntegrityError), self.memory._session() as db:
            db.execute(
                "UPDATE cognitive_procedure_versions SET evaluation_artifact_id='forged' "
                "WHERE owner_id='alice' AND procedure_key='evidence.guard' AND version=1"
            )

    def test_procedure_key_and_version_validation(self):
        self.memory.create_candidate(
            "procedure-key", kind="procedure", title="Key test",
            content="Safe procedure.", provenance={"source": "test"},
        )
        with self.assertRaises(CognitiveMemoryError):
            self.memory.create_procedure_version("../unsafe", "procedure-key")
        self.memory.create_procedure_version("safe.procedure", "procedure-key")
        with self.assertRaises(CognitiveMemoryError):
            self.memory.activate_procedure_version(
                "safe.procedure", True, "artifact",
            )

    def test_project_scope_includes_global_and_matching_candidates_only(self):
        candidates = (
            ("global", None),
            ("alpha", "Project Alpha"),
            ("beta", "Project Beta"),
        )
        for candidate_id, project in candidates:
            self.memory.create_candidate(
                candidate_id, kind="semantic_fact", title="Database cache policy",
                content="Use a bounded database cache for safe retrieval.",
                provenance={"source": "test"}, project=project,
            )
            self._promote(candidate_id)
        alpha_results = self.memory.retrieve_promoted(
            "database cache", project="Project Alpha",
        )
        self.assertEqual(
            {item["id"] for item in alpha_results}, {"global", "alpha"}
        )
        beta_results = self.memory.retrieve_promoted(
            "database cache", project="Project Beta",
        )
        self.assertEqual(
            {item["id"] for item in beta_results}, {"global", "beta"}
        )
        all_results = self.memory.retrieve_promoted("database cache")
        self.assertEqual(
            {item["id"] for item in all_results}, {"global", "alpha", "beta"}
        )

    def test_supersession_cannot_cross_project_scopes(self):
        for candidate_id, project in (
            ("alpha-current", "Project Alpha"),
            ("beta-old", "Project Beta"),
        ):
            self.memory.create_candidate(
                candidate_id, kind="semantic_fact", title="Database policy",
                content="Project-specific database policy.",
                provenance={"source": "test"}, project=project,
            )
            self._promote(candidate_id)
        with self.assertRaises(CognitiveMemoryError):
            self.memory.supersede_candidate(
                "alpha-current", "beta-old", reason="Different project scopes",
            )
        states = {
            item["id"]: item["state"] for item in self.memory.list_candidates()
        }
        self.assertEqual(states["alpha-current"], "promoted")
        self.assertEqual(states["beta-old"], "promoted")

    def test_candidate_idempotency_includes_project_scope(self):
        self.memory.create_candidate(
            "project-bound", kind="semantic_fact", title="Project fact",
            content="Scoped fact.", provenance={"source": "test"},
            project="Project Alpha",
        )
        with self.assertRaises(CognitiveMemoryError):
            self.memory.create_candidate(
                "project-bound", kind="semantic_fact", title="Project fact",
                content="Scoped fact.", provenance={"source": "test"},
                project="Project Beta",
            )

    def test_retrieval_returns_only_active_promoted_candidates(self):
        self.memory.create_candidate(
            "draft-hit", kind="semantic_fact", title="RTX graphics tuning",
            content="Draft tuning guidance", provenance={"source": "test"},
        )
        self.memory.create_candidate(
            "active-hit", kind="semantic_fact", title="RTX graphics tuning",
            content="Use a stable driver for graphics performance",
            provenance={"source": "verified"}, confidence=0.9,
        )
        self._promote("active-hit")
        other = CognitiveMemory(self.path, owner_id="bob")
        other.create_candidate(
            "bob-hit", kind="semantic_fact", title="RTX graphics tuning",
            content="Private data", provenance={"source": "bob"},
        )
        other.promote_candidate("bob-hit", self._artifact(other, "bob-hit"))

        results = self.memory.retrieve_promoted("RTX graphics tuning")
        self.assertEqual([item["id"] for item in results], ["active-hit"])
        expected_reason = "bm25+lexical" if self.memory._fts_available else "lexical"
        self.assertEqual(results[0]["retrieval_reason"], expected_reason)
        if self.memory._fts_available:
            self.assertEqual(results[0]["bm25_rank"], 1)
            self.assertIsInstance(results[0]["bm25_score"], float)
        self.assertIn("rtx", results[0]["matched_terms"])
        self.assertIn("lexical_score", results[0]["score_components"])
        self.assertIn("confidence_multiplier", results[0]["score_components"])

    def test_fts_index_tracks_candidate_lifecycle_and_owner_scope(self):
        if not self.memory._fts_available:
            self.skipTest("SQLite build does not provide FTS5")
        self.memory.create_candidate(
            "fts-private", kind="semantic_fact", title="Orchid database tuning",
            content="Private database retrieval strategy",
            provenance={"source": "test"},
        )
        self._promote("fts-private")
        self.assertEqual(
            [item["id"] for item in self.memory.retrieve_promoted("orchid database")],
            ["fts-private"],
        )
        other = CognitiveMemory(self.path, owner_id="bob")
        self.assertEqual(other.retrieve_promoted("orchid database"), [])
        self.memory.forget_candidate(
            "fts-private", reason="Remove candidate and its derived search index",
        )
        self.assertEqual(self.memory.retrieve_promoted("orchid database"), [])

    def test_fts_index_backfills_existing_candidates_after_upgrade(self):
        if not self.memory._fts_available:
            self.skipTest("SQLite build does not provide FTS5")
        self.memory.create_candidate(
            "legacy-fts", kind="semantic_fact", title="Cedar cache indexing",
            content="Existing candidate before FTS index rebuild",
            provenance={"source": "test"},
        )
        self._promote("legacy-fts")
        with self.memory._session() as db:
            db.execute("DROP TRIGGER trg_cognitive_fts_insert")
            db.execute("DROP TRIGGER trg_cognitive_fts_update")
            db.execute("DROP TRIGGER trg_cognitive_fts_delete")
            db.execute("DROP TABLE cognitive_candidate_fts")
            db.execute("DROP TABLE cognitive_fts_metadata")
        rebuilt = CognitiveMemory(self.path, owner_id="alice")
        self.assertTrue(rebuilt._fts_available)
        results = rebuilt.retrieve_promoted("cedar cache")
        self.assertEqual([item["id"] for item in results], ["legacy-fts"])
        self.assertEqual(results[0]["retrieval_reason"], "bm25+lexical")

    def test_dense_retrieval_adds_semantic_candidates_and_forget_clears_vectors(self):
        self.memory.create_candidate(
            "dense-only", kind="semantic_fact", title="Orchid protocol",
            content="A distinct semantic description.",
            provenance={"source": "test"}, confidence=0.9,
        )
        self._promote("dense-only")
        self.memory.create_candidate(
            "sparse-hit", kind="semantic_fact", title="Unrelated terminology",
            content="A lexical retrieval candidate.",
            provenance={"source": "test"}, confidence=0.8,
        )
        self._promote("sparse-hit")

        class FakeEmbeddingClient:
            settings = SimpleNamespace(embedding_model="test-embedding-v1")

            @staticmethod
            def embed(texts, timeout=15):
                return [[1.0, 0.0] for _ in texts]

        client = FakeEmbeddingClient()
        self.assertEqual(index_cognitive_candidates(self.memory, client), 2)
        results = self.memory.retrieve_promoted(
            "unrelated terminology", embedding_client=client,
        )
        by_id = {item["id"]: item for item in results}
        self.assertIn("dense-only", by_id)
        self.assertIn("sparse-hit", by_id)
        self.assertEqual(by_id["dense-only"]["retrieval_reason"], "dense")
        self.assertEqual(by_id["dense-only"]["dense_similarity"], 1.0)
        self.memory.supersede_candidate(
            "dense-only", "sparse-hit", reason="Replace older sparse candidate",
        )
        with self.memory._session() as db:
            superseded_vector = db.execute(
                "SELECT 1 FROM cognitive_candidate_vectors "
                "WHERE owner_id=? AND candidate_id=?",
                ("alice", "sparse-hit"),
            ).fetchone()
        self.assertIsNone(superseded_vector)
        self.memory.forget_candidate(
            "dense-only", reason="Remove vectorized candidate",
        )
        with self.memory._session() as db:
            cached = db.execute(
                "SELECT 1 FROM cognitive_candidate_vectors "
                "WHERE owner_id=? AND candidate_id=?",
                ("alice", "dense-only"),
            ).fetchone()
        self.assertIsNone(cached)

    def test_retrieval_excludes_superseded_and_expands_one_graph_hop(self):
        for candidate_id, title, body in (
            ("seed", "Python deployment", "Deploy Python service safely"),
            ("neighbour", "Rollback procedure", "Restore the previous release"),
            ("old", "Python legacy deployment", "Old deployment method"),
        ):
            self.memory.create_candidate(
                candidate_id, kind="procedure", title=title, content=body,
                provenance={"source": "verified"},
            )
            self._promote(candidate_id)
        self.memory.link_candidates("seed", "neighbour", relation="supports")
        self.memory.supersede_candidate(
            "seed", "old", reason="The current procedure replaces the old one",
        )

        results = self.memory.retrieve_promoted("Python deployment")
        by_id = {item["id"]: item for item in results}
        self.assertIn("seed", by_id)
        self.assertIn("neighbour", by_id)
        self.assertNotIn("old", by_id)
        self.assertEqual(by_id["neighbour"]["retrieval_reason"], "graph_expansion")
        self.assertEqual(by_id["neighbour"]["via_candidate_id"], "seed")

    def test_temporal_validity_normalizes_offsets_and_filters_retrieval(self):
        self.memory.create_candidate(
            "current", kind="semantic_fact", title="Current policy",
            content="Deployment policy is active", provenance={"source": "test"},
            valid_from="2027-01-01T03:00:00+03:00",
            valid_until="2027-01-03T00:00:00Z",
        )
        self.memory.create_candidate(
            "future", kind="semantic_fact", title="Future policy",
            content="Deployment policy starts later", provenance={"source": "test"},
            valid_from="2099-01-01T00:00:00Z",
        )
        self.memory.create_candidate(
            "expired", kind="semantic_fact", title="Expired policy",
            content="Deployment policy ended", provenance={"source": "test"},
            valid_until="2000-01-01T00:00:00Z",
        )
        for candidate_id in ("current", "future", "expired"):
            self._promote(candidate_id)

        results = self.memory.retrieve_promoted("deployment policy", graph_expansion=False)
        self.assertEqual([item["id"] for item in results], ["current"])
        self.assertEqual(results[0]["valid_from"], "2027-01-01T00:00:00.000000+00:00")
        self.assertEqual(results[0]["valid_until"], "2027-01-03T00:00:00.000000+00:00")

    def test_invalid_temporal_validity_is_rejected(self):
        for field_value in (
            {"valid_from": "2027-01-01T00:00:00"},
            {"valid_until": "not-a-date"},
            {
                "valid_from": "2027-01-03T00:00:00Z",
                "valid_until": "2027-01-02T00:00:00Z",
            },
        ):
            with self.subTest(field_value=field_value), self.assertRaises(
                CognitiveMemoryError
            ):
                self.memory.create_candidate(
                    "invalid-" + str(len(field_value)), kind="semantic_fact",
                    title="Invalid validity", content="Should not be stored",
                    provenance={"source": "test"}, **field_value,
                )

    def test_audited_validity_update_changes_active_retrieval(self):
        self.memory.create_candidate(
            "validity-update", kind="semantic_fact", title="Deployment policy",
            content="Current deployment policy", provenance={"source": "test"},
        )
        self._promote("validity-update")
        changed = self.memory.set_candidate_validity(
            "validity-update", valid_from=None,
            valid_until="2000-01-01T00:00:00Z",
            reason="Evidence is no longer current",
        )
        self.assertEqual(changed["valid_until"], "2000-01-01T00:00:00.000000+00:00")
        self.assertEqual(
            self.memory.retrieve_promoted("deployment policy", graph_expansion=False), []
        )
        self.assertTrue(self.memory.verify_audit_chain())

    def test_validity_update_is_owner_scoped_and_rejects_terminal_candidates(self):
        self.memory.create_candidate(
            "private-validity", kind="semantic_fact", title="Private",
            content="Private fact", provenance={"source": "test"},
        )
        other = CognitiveMemory(self.path, owner_id="bob")
        with self.assertRaises(CognitiveMemoryError):
            other.set_candidate_validity(
                "private-validity", valid_from=None, valid_until=None,
                reason="Should not access another owner",
            )
        self.memory.reject_candidate("private-validity", "Not verified")
        with self.assertRaises(CognitiveMemoryError):
            self.memory.set_candidate_validity(
                "private-validity", valid_from=None, valid_until=None,
                reason="Cannot mutate rejected record",
            )

    def test_forget_candidate_deletes_record_and_all_graph_links(self):
        self.memory.create_candidate(
            "forget-me", kind="semantic_fact", title="Private fact",
            content="Sensitive content that must be removed",
            provenance={"source": "user"},
        )
        self.memory.create_candidate(
            "keep-me", kind="semantic_fact", title="Related fact",
            content="Independent content", provenance={"source": "user"},
        )
        self.memory.link_candidates("forget-me", "keep-me", relation="related_to")
        self.memory.link_candidates("keep-me", "forget-me", relation="supports")
        forgotten = next(
            item for item in self.memory.list_candidates() if item["id"] == "forget-me"
        )
        candidate_snapshot = self.memory.candidate_evaluation_text(forgotten)
        artifact_id = self._artifact(self.memory, "forget-me")

        result = self.memory.forget_candidate(
            "forget-me", reason="User requested deletion",
        )
        self.assertEqual(result["state"], "forgotten")
        self.assertEqual(result["links_deleted"], 2)
        self.assertEqual(result["evaluation_artifacts_deleted"], 1)
        pipeline = ReplayEvaluationPipeline(self.path, owner_id="alice")
        self.assertFalse(pipeline.verify(
            artifact_id, candidate_id="forget-me", candidate_text=candidate_snapshot,
        ))
        self.assertEqual([item["id"] for item in self.memory.list_candidates()], ["keep-me"])
        self.assertEqual(self.memory.list_candidate_links("keep-me"), [])
        self.assertTrue(self.memory.verify_audit_chain())

    def test_forget_candidate_is_owner_scoped_and_audits_only_reason_digest(self):
        self.memory.create_candidate(
            "owner-private", kind="preference", title="Private preference",
            content="Sensitive preference text", provenance={"source": "user"},
        )
        other = CognitiveMemory(self.path, owner_id="bob")
        with self.assertRaises(CognitiveMemoryError):
            other.forget_candidate("owner-private", reason="Unauthorized request")

        self.memory.forget_candidate("owner-private", reason="User request with private details")
        with self.memory._session() as db:
            audit = db.execute(
                "SELECT details_json FROM cognitive_audit WHERE owner_id=? "
                "AND event='candidate.forgotten'",
                ("alice",),
            ).fetchone()
        self.assertNotIn("private details", audit["details_json"])
        self.assertIn("reason_sha256", audit["details_json"])
        self.assertTrue(self.memory.verify_audit_chain())

    def test_validity_update_rejects_invalid_interval(self):
        self.memory.create_candidate(
            "invalid-update", kind="semantic_fact", title="Fact",
            content="Fact content", provenance={"source": "test"},
        )
        with self.assertRaises(CognitiveMemoryError):
            self.memory.set_candidate_validity(
                "invalid-update",
                valid_from="2027-01-03T00:00:00Z",
                valid_until="2027-01-02T00:00:00Z",
                reason="Invalid interval",
            )

    def test_graph_expansion_respects_neighbour_temporal_validity(self):
        self.memory.create_candidate(
            "seed-time", kind="procedure", title="Python deployment",
            content="Deploy Python service", provenance={"source": "test"},
        )
        self.memory.create_candidate(
            "future-neighbour", kind="procedure", title="Rollback",
            content="Restore release", provenance={"source": "test"},
            valid_from="2099-01-01T00:00:00Z",
        )
        self._promote("seed-time")
        self._promote("future-neighbour")
        self.memory.link_candidates("seed-time", "future-neighbour", relation="supports")

        results = self.memory.retrieve_promoted("Python deployment")
        self.assertEqual([item["id"] for item in results], ["seed-time"])

    def test_retrieval_rejects_empty_queries_and_invalid_limits(self):
        with self.assertRaises(CognitiveMemoryError):
            self.memory.retrieve_promoted("   ")
        with self.assertRaises(CognitiveMemoryError):
            self.memory.retrieve_promoted("memory", limit=0)


if __name__ == "__main__":
    unittest.main()
