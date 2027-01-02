"""Deterministic replay and independent-review evidence for cognitive candidates.

The pipeline stores immutable, content-bound evaluation artifacts. It does not
promote candidates or execute candidate text as code; callers supply bounded,
trusted test runners and independent review functions.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ReplayCase:
    case_id: str
    input_text: str
    expected_output: str


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    artifact_id: str
    candidate_id: str
    candidate_hash: str
    replay_passed: bool
    regression_passed: bool
    independent_review_passed: bool
    evaluator_version: str
    artifact_hash: str
    expires_at: str


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


class ReplayEvaluationPipeline:
    """Persist replay, regression and independent-review evidence in SQLite."""

    def __init__(self, database: str | Path, *, owner_id: str,
                 evaluator_version: str = "replay-v1") -> None:
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id is required")
        if not isinstance(evaluator_version, str) or not evaluator_version.strip():
            raise ValueError("evaluator_version is required")
        self.database = Path(database).expanduser().resolve()
        self.owner_id = owner_id.strip()
        self.evaluator_version = evaluator_version.strip()
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS cognitive_evaluations (
                    artifact_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    candidate_id TEXT NOT NULL,
                    candidate_hash TEXT NOT NULL,
                    evaluator_version TEXT NOT NULL,
                    replay_passed INTEGER NOT NULL CHECK(replay_passed IN (0,1)),
                    regression_passed INTEGER NOT NULL CHECK(regression_passed IN (0,1)),
                    independent_review_passed INTEGER NOT NULL
                        CHECK(independent_review_passed IN (0,1)),
                    artifact_json TEXT NOT NULL,
                    artifact_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS idx_cognitive_evaluations_candidate
                ON cognitive_evaluations(owner_id,candidate_id,created_at DESC)
            """)
            columns = {
                row["name"] for row in db.execute(
                    "PRAGMA table_info(cognitive_evaluations)"
                ).fetchall()
            }
            if "expires_at" not in columns:
                db.execute("ALTER TABLE cognitive_evaluations ADD COLUMN expires_at TEXT")
                db.execute(
                    "UPDATE cognitive_evaluations SET expires_at=created_at "
                    "WHERE expires_at IS NULL"
                )
            db.execute("""
                CREATE TRIGGER IF NOT EXISTS trg_cognitive_evaluations_no_update
                BEFORE UPDATE ON cognitive_evaluations
                BEGIN
                    SELECT RAISE(ABORT, 'cognitive evaluation artifacts are immutable');
                END
            """)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=10000")
        return db

    def evaluate(
        self,
        candidate_id: str,
        candidate_text: str,
        cases: Sequence[ReplayCase],
        *,
        replay: Callable[[str, str], str],
        regression: Callable[[], bool],
        independent_review: Callable[[str, tuple[dict[str, object], ...]], bool | dict[str, object]],
        reviewer_id: str,
        ttl_seconds: int = 3600,
    ) -> EvaluationResult:
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise ValueError("candidate_id is required")
        if not isinstance(candidate_text, str) or not candidate_text.strip():
            raise ValueError("candidate_text is required")
        if not cases or len(cases) > 500:
            raise ValueError("between 1 and 500 replay cases are required")
        if not all(
            isinstance(case, ReplayCase)
            and isinstance(case.case_id, str)
            and bool(case.case_id.strip())
            and isinstance(case.input_text, str)
            and isinstance(case.expected_output, str)
            for case in cases
        ):
            raise ValueError("replay cases require string IDs, inputs and expected outputs")
        ids = [case.case_id for case in cases]
        if len(set(ids)) != len(ids):
            raise ValueError("replay case IDs must be unique")

        if (not isinstance(ttl_seconds, int) or isinstance(ttl_seconds, bool)
                or not 1 <= ttl_seconds <= 604800):
            raise ValueError("ttl_seconds must be between 1 and 604800")
        if not isinstance(reviewer_id, str) or not reviewer_id.strip():
            raise ValueError("reviewer_id is required")
        if reviewer_id.strip().casefold() == self.evaluator_version.casefold():
            raise ValueError("independent reviewer must have a distinct identity")

        candidate_hash = _digest(candidate_text)
        outcomes = []
        for case in cases:
            actual = replay(candidate_text, case.input_text)
            passed = isinstance(actual, str) and actual == case.expected_output
            outcomes.append({
                "case_id": case.case_id,
                "input_hash": _digest(case.input_text),
                "expected_hash": _digest(case.expected_output),
                "actual_hash": _digest(actual) if isinstance(actual, str) else None,
                "passed": passed,
            })
        replay_passed = all(item["passed"] is True for item in outcomes)
        regression_passed = regression() is True
        raw_review = independent_review(candidate_text, tuple(outcomes))
        if isinstance(raw_review, dict):
            approved = raw_review.get("approved")
            rationale = raw_review.get("rationale")
            risks = raw_review.get("risks")
            valid_risks = (
                isinstance(risks, list)
                and len(risks) <= 32
                and all(
                    isinstance(risk, str) and 0 < len(risk.strip()) <= 1000
                    for risk in risks
                )
            )
            if (
                isinstance(approved, bool)
                and isinstance(rationale, str)
                and 0 < len(rationale.strip()) <= 4000
                and valid_risks
                and set(raw_review) == {"approved", "rationale", "risks"}
            ):
                reviewer_decision = {
                    "approved": approved,
                    "rationale": rationale.strip(),
                    "risks": [risk.strip() for risk in risks],
                }
            else:
                reviewer_decision = {
                    "approved": False,
                    "rationale": "Reviewer returned a malformed structured decision.",
                    "risks": ["malformed_reviewer_decision"],
                }
        else:
            reviewer_decision = {
                "approved": False,
                "rationale": "Reviewer must return a structured decision object.",
                "risks": ["unsupported_reviewer_decision"],
            }
        review_passed = (
            reviewer_decision["approved"] is True
            and not reviewer_decision["risks"]
        )
        payload = {
            "owner_id": self.owner_id,
            "candidate_id": candidate_id,
            "candidate_hash": candidate_hash,
            "evaluator_version": self.evaluator_version,
            "reviewer_id": reviewer_id.strip(),
            "reviewer_decision": reviewer_decision,
            "replay_passed": replay_passed,
            "regression_passed": regression_passed,
            "independent_review_passed": review_passed,
            "cases": outcomes,
        }
        created = datetime.now(UTC)
        created_at = created.isoformat(timespec="microseconds")
        expires_at = (created + timedelta(seconds=ttl_seconds)).isoformat(
            timespec="microseconds"
        )
        payload["expires_at"] = expires_at
        artifact_json = _canonical(payload)
        artifact_hash = _digest(artifact_json)
        artifact_id = artifact_hash
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT OR IGNORE INTO cognitive_evaluations(
                    artifact_id,owner_id,candidate_id,candidate_hash,evaluator_version,
                    replay_passed,regression_passed,independent_review_passed,
                    artifact_json,artifact_hash,created_at,expires_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (artifact_id, self.owner_id, candidate_id, candidate_hash,
                 self.evaluator_version, int(replay_passed), int(regression_passed),
                 int(review_passed), artifact_json, artifact_hash, created_at, expires_at),
            )
        return EvaluationResult(
            artifact_id, candidate_id, candidate_hash, replay_passed,
            regression_passed, review_passed, self.evaluator_version, artifact_hash,
            expires_at,
        )

    def verify(self, artifact_id: str, *, candidate_id: str,
               candidate_text: str, now: datetime | None = None) -> bool:
        """Verify owner, candidate binding, content hash and immutable payload digest."""
        with closing(self._connect()) as db, db:
            row = db.execute(
                """SELECT * FROM cognitive_evaluations
                   WHERE artifact_id=? AND owner_id=? AND candidate_id=?""",
                (artifact_id, self.owner_id, candidate_id),
            ).fetchone()
        if row is None or row["candidate_hash"] != _digest(candidate_text):
            return False
        checked_at = now or datetime.now(UTC)
        if checked_at.tzinfo is None or checked_at.utcoffset() is None:
            return False
        try:
            expiry = datetime.fromisoformat(row["expires_at"])
        except (TypeError, ValueError):
            return False
        if expiry.tzinfo is None or expiry.utcoffset() is None:
            return False
        if checked_at.astimezone(UTC) >= expiry.astimezone(UTC):
            return False
        try:
            payload = json.loads(row["artifact_json"])
        except (TypeError, json.JSONDecodeError):
            return False
        expected_fields = {
            "owner_id", "candidate_id", "candidate_hash", "evaluator_version",
            "reviewer_id", "reviewer_decision", "replay_passed",
            "regression_passed", "independent_review_passed", "cases", "expires_at",
        }
        cases = payload.get("cases") if isinstance(payload, dict) else None
        cases_valid = (
            isinstance(cases, list)
            and 1 <= len(cases) <= 500
            and all(
                isinstance(case, dict)
                and set(case) == {
                    "case_id", "input_hash", "expected_hash", "actual_hash", "passed",
                }
                and isinstance(case["case_id"], str)
                and bool(case["case_id"].strip())
                and isinstance(case["input_hash"], str)
                and len(case["input_hash"]) == 64
                and isinstance(case["expected_hash"], str)
                and len(case["expected_hash"]) == 64
                and (
                    case["actual_hash"] is None
                    or (
                        isinstance(case["actual_hash"], str)
                        and len(case["actual_hash"]) == 64
                    )
                )
                and isinstance(case["passed"], bool)
                and case["passed"] is (
                    case["actual_hash"] is not None
                    and case["actual_hash"] == case["expected_hash"]
                )
                for case in cases
            )
            and len({case["case_id"] for case in cases}) == len(cases)
        )
        decision = payload.get("reviewer_decision") if isinstance(payload, dict) else None
        risks = decision.get("risks") if isinstance(decision, dict) else None
        reviewer_decision_valid = (
            isinstance(decision, dict)
            and set(decision) == {"approved", "rationale", "risks"}
            and isinstance(decision.get("approved"), bool)
            and isinstance(decision.get("rationale"), str)
            and 0 < len(decision["rationale"].strip()) <= 4000
            and isinstance(risks, list)
            and len(risks) <= 32
            and all(
                isinstance(risk, str) and 0 < len(risk.strip()) <= 1000
                for risk in risks
            )
        )
        return (
            isinstance(payload, dict)
            and set(payload) == expected_fields
            and cases_valid
            and reviewer_decision_valid
            and payload.get("replay_passed") is all(
                case["passed"] for case in cases
            )
            and _digest(row["artifact_json"]) == row["artifact_hash"]
            == artifact_id
            and payload.get("owner_id") == self.owner_id
            and payload.get("candidate_id") == candidate_id
            and payload.get("candidate_hash") == _digest(candidate_text)
            and payload.get("evaluator_version") == row["evaluator_version"]
            and payload.get("expires_at") == row["expires_at"]
            and payload.get("replay_passed") is bool(row["replay_passed"])
            and payload.get("regression_passed") is bool(row["regression_passed"])
            and payload.get("independent_review_passed")
            is bool(row["independent_review_passed"])
            and isinstance(payload.get("reviewer_id"), str)
            and bool(payload["reviewer_id"].strip())
            and payload["reviewer_id"].strip().casefold()
            != row["evaluator_version"].strip().casefold()
            and isinstance(payload.get("reviewer_decision"), dict)
            and isinstance(payload["reviewer_decision"].get("approved"), bool)
            and isinstance(payload["reviewer_decision"].get("rationale"), str)
            and bool(payload["reviewer_decision"]["rationale"].strip())
            and isinstance(payload["reviewer_decision"].get("risks"), list)
            and all(
                isinstance(risk, str) and bool(risk.strip())
                for risk in payload["reviewer_decision"]["risks"]
            )
            and payload["independent_review_passed"] is (
                payload["reviewer_decision"]["approved"]
                and not payload["reviewer_decision"]["risks"]
            )
        )
