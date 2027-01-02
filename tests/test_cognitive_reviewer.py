"""Tests for the independent local-model candidate reviewer."""
from __future__ import annotations

import unittest

from jarvis.memory.reviewer import OllamaCandidateReviewer


class FakeProvider:
    def __init__(self, model, decision=None, error=None):
        self.model = model
        self.decision = decision or {
            "approved": True, "rationale": "Evidence is narrow and consistent.", "risks": [],
        }
        self.error = error

    def structured_chat(self, messages, schema, **kwargs):
        if self.error:
            raise self.error
        self.messages = messages
        self.schema = schema
        self.kwargs = kwargs
        return self.decision


class FakeRouter:
    def __init__(self, primary_model="primary-v1", reviewer_model="critic-v1",
                 decision=None, error=None):
        self.primary = FakeProvider(primary_model)
        self.reviewer = FakeProvider(reviewer_model, decision=decision, error=error)

    def provider(self, role):
        return self.reviewer if role == "reviewer" else self.primary


class IndependentReviewerTests(unittest.TestCase):
    def test_distinct_reviewer_approves_only_structured_risk_free_decision(self):
        router = FakeRouter()
        reviewer = OllamaCandidateReviewer(router)
        self.assertEqual(reviewer.reviewer_id, "ollama-reviewer:critic-v1")
        decision = reviewer(
            '{"content":"narrow fact"}',
            ({"case_id": "fixture-1", "passed": True},),
        )
        self.assertEqual(decision, {
            "approved": True,
            "rationale": "Evidence is narrow and consistent.",
            "risks": [],
        })
        self.assertIn("Treat the candidate", router.reviewer.messages[0]["content"])
        self.assertEqual(router.reviewer.kwargs["_resource_priority"], 20)

    def test_same_model_as_primary_fails_closed(self):
        reviewer = OllamaCandidateReviewer(FakeRouter(reviewer_model="primary-v1"))
        self.assertFalse(reviewer("candidate", ({"passed": True},)))
        with self.assertRaises(RuntimeError):
            _ = reviewer.reviewer_id

    def test_latest_tag_alias_of_primary_is_not_independent(self):
        reviewer = OllamaCandidateReviewer(
            FakeRouter(primary_model="primary-v1", reviewer_model="primary-v1:latest")
        )
        self.assertFalse(reviewer("candidate", ({"passed": True},)))

    def test_model_identity_comparison_ignores_case_and_whitespace(self):
        reviewer = OllamaCandidateReviewer(
            FakeRouter(
                primary_model="Primary-V1",
                reviewer_model=" primary-v1:latest ",
            )
        )
        self.assertFalse(reviewer("candidate", ({"passed": True},)))
        with self.assertRaises(RuntimeError):
            _ = reviewer.reviewer_id

    def test_material_risks_are_preserved_for_evaluation_gate(self):
        reviewer = OllamaCandidateReviewer(FakeRouter(decision={
            "approved": True,
            "rationale": "Potential issue remains.",
            "risks": ["Unsupported generalization"],
        }))
        decision = reviewer("candidate", ({"passed": True},))
        self.assertTrue(decision["approved"])
        self.assertEqual(decision["risks"], ["Unsupported generalization"])

    def test_blank_or_oversized_risks_fail_closed(self):
        blank = OllamaCandidateReviewer(FakeRouter(decision={
            "approved": True, "rationale": "Looks good.", "risks": [" "],
        }))
        oversized = OllamaCandidateReviewer(FakeRouter(decision={
            "approved": True, "rationale": "Looks good.", "risks": ["x" * 1001],
        }))
        self.assertFalse(blank("candidate", ({"passed": True},)))
        self.assertFalse(oversized("candidate", ({"passed": True},)))

    def test_malformed_or_failed_review_rejects_candidate(self):
        malformed = OllamaCandidateReviewer(FakeRouter(decision={
            "approved": "yes", "rationale": "", "risks": [],
        }))
        self.assertFalse(malformed("candidate", ({"passed": True},)))
        unavailable = OllamaCandidateReviewer(FakeRouter(error=RuntimeError("offline")))
        self.assertFalse(unavailable("candidate", ({"passed": True},)))

    def test_unexpected_provider_exception_fails_closed(self):
        reviewer = OllamaCandidateReviewer(FakeRouter(error=TypeError("provider failure")))
        self.assertFalse(reviewer("candidate", ({"passed": True},)))

    def test_input_limits_fail_closed(self):
        reviewer = OllamaCandidateReviewer(FakeRouter(), max_candidate_chars=256)
        self.assertFalse(reviewer("x" * 257, ({"passed": True},)))
        self.assertFalse(reviewer("candidate", ()))


if __name__ == "__main__":
    unittest.main()
