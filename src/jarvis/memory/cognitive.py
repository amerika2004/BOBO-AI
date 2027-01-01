"""Governed cognitive memory foundation.

This module is deliberately separate from legacy memory CRUD. It introduces
versioned episodic capture and gated candidate promotion without silently
changing existing user data or treating raw trajectories as instructions.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any


SCHEMA_VERSION = 1
CANDIDATE_STATES = {"draft", "validated", "promoted", "rejected", "superseded"}
CANDIDATE_KINDS = {"semantic_fact", "preference", "constraint", "procedure"}


class CognitiveMemoryError(ValueError):
    """Invalid cognitive-memory operation or state transition."""


@dataclass(frozen=True, slots=True)
class PromotionEvidence:
    """Machine-readable evidence required before a candidate can be promoted."""

    replay_passed: bool
    regression_passed: bool
    independent_review_passed: bool
    evidence_refs: tuple[str, ...]
    evaluator: str


class CognitiveMemory:
    """Owner-scoped SQLite store for episodes, candidates, links and audit events."""

    def __init__(self, path: str | Path, *, owner_id: str) -> None:
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise CognitiveMemoryError("owner_id is required")
        self.path = Path(path).expanduser().resolve()
        self.owner_id = owner_id.strip()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=10000")
        return db

    @contextmanager
    def _session(self):
        db = self._connect()
        try:
            with db:
                yield db
        finally:
            db.close()

    def _initialize(self) -> None:
        with self._session() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS cognitive_schema (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cognitive_episodes (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    session_id TEXT,
                    task_id TEXT,
                    event_type TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    outcome TEXT,
                    provenance_json TEXT NOT NULL,
                    trust REAL NOT NULL CHECK(trust >= 0 AND trust <= 1),
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_cognitive_episodes_owner_time
                    ON cognitive_episodes(owner_id, occurred_at DESC);
                CREATE TABLE IF NOT EXISTS cognitive_candidates (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK(kind IN
                        ('semantic_fact','preference','constraint','procedure')),
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN
                        ('draft','validated','promoted','rejected','superseded')),
                    provenance_json TEXT NOT NULL,
                    confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
                    validation_json TEXT,
                    promoted_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_cognitive_candidates_owner_state
                    ON cognitive_candidates(owner_id, state, updated_at DESC);
                CREATE TABLE IF NOT EXISTS cognitive_links (
                    owner_id TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    relation TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(owner_id, source_id, target_id, relation)
                );
                CREATE TABLE IF NOT EXISTS cognitive_audit (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_id TEXT NOT NULL,
                    event TEXT NOT NULL,
                    subject_id TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    previous_hash TEXT NOT NULL,
                    event_hash TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL
                );
                """
            )
            row = db.execute("SELECT MAX(version) FROM cognitive_schema").fetchone()
            current = int(row[0] or 0)
            if current > SCHEMA_VERSION:
                raise CognitiveMemoryError("database cognitive schema is newer than this BoboAI")
            if current < 1:
                now = self._now()
                db.execute("INSERT INTO cognitive_schema(version, applied_at) VALUES (?, ?)",
                           (1, now))

    @staticmethod
    def _now() -> str:
        from datetime import UTC, datetime
        return datetime.now(UTC).isoformat(timespec="microseconds")

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def _audit(self, db: sqlite3.Connection, event: str, subject_id: str,
               details: dict[str, Any], now: str) -> None:
        previous = db.execute(
            "SELECT event_hash FROM cognitive_audit WHERE owner_id=? "
            "ORDER BY sequence DESC LIMIT 1", (self.owner_id,)
        ).fetchone()
        previous_hash = previous[0] if previous else "0" * 64
        body = self._json([self.owner_id, event, subject_id, details, previous_hash, now])
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        db.execute(
            "INSERT INTO cognitive_audit(owner_id,event,subject_id,details_json,"
            "previous_hash,event_hash,created_at) VALUES (?,?,?,?,?,?,?)",
            (self.owner_id, event, subject_id, self._json(details),
             previous_hash, digest, now),
        )

    def record_episode(self, episode_id: str, *, event_type: str,
                       payload: dict[str, Any], provenance: dict[str, Any],
                       occurred_at: str, session_id: str | None = None,
                       task_id: str | None = None, outcome: str | None = None,
                       trust: float = 0.5) -> str:
        if not episode_id.strip() or not event_type.strip():
            raise CognitiveMemoryError("episode id and event_type are required")
        if not 0 <= trust <= 1:
            raise CognitiveMemoryError("trust must be between 0 and 1")
        if not isinstance(payload, dict) or not isinstance(provenance, dict):
            raise CognitiveMemoryError("payload and provenance must be objects")
        now = self._now()
        with self._session() as db:
            db.execute(
                "INSERT INTO cognitive_episodes(id,owner_id,session_id,task_id,event_type,"
                "occurred_at,payload_json,outcome,provenance_json,trust,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (episode_id, self.owner_id, session_id, task_id, event_type,
                 occurred_at, self._json(payload), outcome, self._json(provenance), trust, now),
            )
            self._audit(db, "episode.recorded", episode_id,
                        {"event_type": event_type, "trust": trust}, now)
        return episode_id

    def create_candidate(self, candidate_id: str, *, kind: str, title: str,
                         content: str, provenance: dict[str, Any],
                         confidence: float = 0.5) -> str:
        if kind not in CANDIDATE_KINDS:
            raise CognitiveMemoryError("unsupported candidate kind")
        if not candidate_id.strip() or not title.strip() or not content.strip():
            raise CognitiveMemoryError("candidate id, title and content are required")
        if not 0 <= confidence <= 1:
            raise CognitiveMemoryError("confidence must be between 0 and 1")
        now = self._now()
        with self._session() as db:
            db.execute(
                "INSERT INTO cognitive_candidates(id,owner_id,kind,title,content,state,"
                "provenance_json,confidence,created_at,updated_at) "
                "VALUES (?,?,?,?,?,'draft',?,?,?,?)",
                (candidate_id, self.owner_id, kind, title.strip(), content.strip(),
                 self._json(provenance), confidence, now, now),
            )
            self._audit(db, "candidate.created", candidate_id, {"kind": kind}, now)
        return candidate_id

    def promote_candidate(self, candidate_id: str,
                          evidence: PromotionEvidence) -> dict[str, str]:
        if not (evidence.replay_passed and evidence.regression_passed
                and evidence.independent_review_passed and evidence.evidence_refs
                and evidence.evaluator.strip()):
            raise CognitiveMemoryError("promotion requires replay, regression, independent review and evidence")
        now = self._now()
        validation = {
            "replay_passed": evidence.replay_passed,
            "regression_passed": evidence.regression_passed,
            "independent_review_passed": evidence.independent_review_passed,
            "evidence_refs": list(evidence.evidence_refs),
            "evaluator": evidence.evaluator,
        }
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT state FROM cognitive_candidates WHERE id=? AND owner_id=?",
                (candidate_id, self.owner_id),
            ).fetchone()
            if row is None:
                raise CognitiveMemoryError("candidate not found")
            if row["state"] != "draft":
                raise CognitiveMemoryError("only draft candidates can be promoted")
            db.execute(
                "UPDATE cognitive_candidates SET state='validated',validation_json=?,updated_at=? "
                "WHERE id=? AND owner_id=? AND state='draft'",
                (self._json(validation), now, candidate_id, self.owner_id),
            )
            self._audit(db, "candidate.validated", candidate_id, validation, now)
            db.execute(
                "UPDATE cognitive_candidates SET state='promoted',promoted_at=?,updated_at=? "
                "WHERE id=? AND owner_id=? AND state='validated'",
                (now, now, candidate_id, self.owner_id),
            )
            self._audit(db, "candidate.promoted", candidate_id, validation, now)
        return {"id": candidate_id, "state": "promoted"}

    def list_candidates(self, state: str | None = None) -> list[dict[str, Any]]:
        if state is not None and state not in CANDIDATE_STATES:
            raise CognitiveMemoryError("invalid candidate state")
        with self._session() as db:
            rows = db.execute(
                "SELECT id,kind,title,content,state,confidence,provenance_json,"
                "validation_json,created_at,updated_at FROM cognitive_candidates "
                "WHERE owner_id=? AND (? IS NULL OR state=?) ORDER BY created_at DESC",
                (self.owner_id, state, state),
            ).fetchall()
        return [dict(row) for row in rows]

    def verify_audit_chain(self) -> bool:
        with self._session() as db:
            rows = db.execute(
                "SELECT event,subject_id,details_json,previous_hash,event_hash,created_at "
                "FROM cognitive_audit WHERE owner_id=? ORDER BY sequence",
                (self.owner_id,),
            ).fetchall()
        previous = "0" * 64
        for row in rows:
            details = json.loads(row["details_json"])
            body = self._json([self.owner_id, row["event"], row["subject_id"],
                               details, previous, row["created_at"]])
            digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
            if row["previous_hash"] != previous or row["event_hash"] != digest:
                return False
            previous = digest
        return True
