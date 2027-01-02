"""Governed cognitive memory foundation.

This module is deliberately separate from legacy memory CRUD. It introduces
versioned episodic capture and gated candidate promotion without silently
changing existing user data or treating raw trajectories as instructions.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 8
CANDIDATE_STATES = {"draft", "validated", "promoted", "rejected", "superseded"}
CANDIDATE_KINDS = {"semantic_fact", "preference", "constraint", "procedure"}


class CognitiveMemoryError(ValueError):
    """Invalid cognitive-memory operation or state transition."""


def _tombstone_fingerprints(
    record_type: str, record_id: str, provenance: dict[str, Any]
) -> list[str]:
    references = [("id", record_id)]
    if record_type == "candidate":
        if provenance.get("learning_entry_id") is not None:
            references.append(("learning_entry", str(provenance["learning_entry_id"])))
        if provenance.get("suggestion_id") is not None:
            references.append(("suggestion", str(provenance["suggestion_id"])))
    source_type = provenance.get("source_type")
    source_id = provenance.get("source_id")
    if isinstance(source_type, str) and source_type and source_id is not None:
        references.append((source_type, str(source_id)))
    return [
        hashlib.sha256(
            f"{record_type}\\0{namespace}\\0{source_id}".encode()
        ).hexdigest()
        for namespace, source_id in dict.fromkeys(references)
    ]


def _contains_reference(value: Any, target_id: str) -> bool:
    if isinstance(value, str):
        return value == target_id
    if isinstance(value, dict):
        return any(_contains_reference(item, target_id) for item in value.values())
    if isinstance(value, list):
        return any(_contains_reference(item, target_id) for item in value)
    return False


def _normalize_validity(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise CognitiveMemoryError(
            f"{field} must be a timezone-aware ISO-8601 timestamp"
        )
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise CognitiveMemoryError(
            f"{field} must be a timezone-aware ISO-8601 timestamp"
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise CognitiveMemoryError(f"{field} must include a timezone offset")
    return parsed.astimezone(UTC).isoformat(timespec="microseconds")


class CognitiveMemory:
    """Owner-scoped SQLite store for episodes, candidates, links and audit events."""

    def __init__(
        self, path: str | Path, *, owner_id: str, initialize: bool = True
    ) -> None:
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise CognitiveMemoryError("owner_id is required")
        if not isinstance(initialize, bool):
            raise CognitiveMemoryError("initialize must be a boolean")
        self.path = Path(path).expanduser().resolve()
        self.owner_id = owner_id.strip()
        self._fts_available = False
        self._schema_available = False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if initialize:
            self._initialize()
            self._schema_available = True
        else:
            self._detect_schema()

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

    def _detect_schema(self) -> None:
        """Detect an already initialized cognitive store without performing DDL."""
        if not self.path.is_file():
            return
        with self._session() as db:
            tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "cognitive_candidates" not in tables:
                return
            columns = {
                row["name"] for row in db.execute(
                    "PRAGMA table_info(cognitive_candidates)"
                ).fetchall()
            }
            self._schema_available = {"valid_from", "valid_until", "project"}.issubset(columns)
            self._fts_available = (
                self._schema_available and "cognitive_candidate_fts" in tables
            )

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
                    project TEXT,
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
                CREATE TABLE IF NOT EXISTS cognitive_episode_links (
                    owner_id TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    relation TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(owner_id, source_id, target_id, relation)
                );
                CREATE TABLE IF NOT EXISTS cognitive_candidate_vectors (
                    owner_id TEXT NOT NULL,
                    candidate_id TEXT NOT NULL,
                    model TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    vector_json TEXT NOT NULL,
                    dimension INTEGER NOT NULL CHECK(dimension > 0),
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(owner_id,candidate_id,model)
                );
                CREATE TABLE IF NOT EXISTS cognitive_tombstones (
                    owner_id TEXT NOT NULL,
                    record_type TEXT NOT NULL CHECK(record_type IN ('candidate','episode')),
                    fingerprint TEXT NOT NULL,
                    reason_digest TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(owner_id,record_type,fingerprint)
                );
                CREATE TABLE IF NOT EXISTS cognitive_procedure_versions (
                    owner_id TEXT NOT NULL,
                    procedure_key TEXT NOT NULL,
                    version INTEGER NOT NULL CHECK(version > 0),
                    candidate_id TEXT NOT NULL,
                    candidate_hash TEXT NOT NULL,
                    evaluation_artifact_id TEXT,
                    status TEXT NOT NULL CHECK(status IN ('draft','active','retired')),
                    created_at TEXT NOT NULL,
                    activated_at TEXT,
                    retired_at TEXT,
                    PRIMARY KEY(owner_id,procedure_key,version),
                    CHECK (
                        (status='draft' AND evaluation_artifact_id IS NULL
                            AND activated_at IS NULL AND retired_at IS NULL)
                        OR (status='active' AND evaluation_artifact_id IS NOT NULL
                            AND activated_at IS NOT NULL AND retired_at IS NULL)
                        OR (status='retired' AND evaluation_artifact_id IS NOT NULL
                            AND activated_at IS NOT NULL AND retired_at IS NOT NULL)
                    )
                );
                CREATE INDEX IF NOT EXISTS idx_cognitive_procedure_active
                    ON cognitive_procedure_versions(owner_id,status,procedure_key,version);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_cognitive_one_active_procedure
                    ON cognitive_procedure_versions(owner_id,procedure_key) WHERE status='active';
                CREATE TRIGGER IF NOT EXISTS trg_cognitive_procedure_status_transition
                BEFORE UPDATE OF status ON cognitive_procedure_versions
                WHEN NOT (
                    (OLD.status='draft' AND NEW.status='active')
                    OR (OLD.status='active' AND NEW.status='retired')
                )
                BEGIN
                    SELECT RAISE(ABORT, 'invalid procedure version state transition');
                END;
                CREATE TRIGGER IF NOT EXISTS trg_cognitive_procedure_activation_fields_immutable
                BEFORE UPDATE OF evaluation_artifact_id,activated_at ON cognitive_procedure_versions
                WHEN NOT (
                    OLD.status='draft' AND NEW.status='active'
                    AND OLD.evaluation_artifact_id IS NULL AND OLD.activated_at IS NULL
                    AND NEW.evaluation_artifact_id IS NOT NULL AND NEW.activated_at IS NOT NULL
                )
                BEGIN
                    SELECT RAISE(ABORT, 'procedure activation evidence is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS trg_cognitive_procedure_retirement_immutable
                BEFORE UPDATE OF retired_at ON cognitive_procedure_versions
                WHEN NOT (
                    OLD.status='active' AND NEW.status='retired'
                    AND OLD.retired_at IS NULL AND NEW.retired_at IS NOT NULL
                )
                BEGIN
                    SELECT RAISE(ABORT, 'procedure retirement timestamp is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS trg_cognitive_procedure_identity_immutable
                BEFORE UPDATE OF owner_id,procedure_key,version,candidate_id,candidate_hash,created_at
                ON cognitive_procedure_versions
                BEGIN
                    SELECT RAISE(ABORT, 'procedure version identity is immutable');
                END;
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
            now = self._now()
            if current < 1:
                db.execute(
                    "INSERT INTO cognitive_schema(version, applied_at) VALUES (?, ?)",
                    (1, now),
                )
                current = 1
            if current < 2:
                db.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS trg_cognitive_links_validate_insert
                    BEFORE INSERT ON cognitive_links
                    BEGIN
                        SELECT CASE WHEN NEW.source_id = NEW.target_id
                            THEN RAISE(ABORT, 'cognitive link cannot target itself') END;
                        SELECT CASE WHEN NOT EXISTS (
                            SELECT 1 FROM cognitive_candidates
                            WHERE id=NEW.source_id AND owner_id=NEW.owner_id
                        ) OR NOT EXISTS (
                            SELECT 1 FROM cognitive_candidates
                            WHERE id=NEW.target_id AND owner_id=NEW.owner_id
                        ) THEN RAISE(ABORT, 'cognitive link candidates must share owner') END;
                        SELECT CASE WHEN NEW.relation NOT IN
                            ('related_to','supports','contradicts','supersedes','derived_from')
                            THEN RAISE(ABORT, 'unsupported cognitive relationship') END;
                    END;
                    """
                )
                db.execute(
                    "INSERT INTO cognitive_schema(version, applied_at) VALUES (?, ?)",
                    (2, now),
                )
            if current < 3:
                columns = {
                    row["name"] for row in db.execute(
                        "PRAGMA table_info(cognitive_candidates)"
                    ).fetchall()
                }
                if "valid_from" not in columns:
                    db.execute(
                        "ALTER TABLE cognitive_candidates ADD COLUMN valid_from TEXT"
                    )
                if "valid_until" not in columns:
                    db.execute(
                        "ALTER TABLE cognitive_candidates ADD COLUMN valid_until TEXT"
                    )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_cognitive_candidates_validity "
                    "ON cognitive_candidates(owner_id,state,valid_from,valid_until)"
                )
                db.execute(
                    "INSERT INTO cognitive_schema(version, applied_at) VALUES (?, ?)",
                    (3, now),
                )
            if current < 4:
                columns = {
                    row["name"] for row in db.execute(
                        "PRAGMA table_info(cognitive_candidates)"
                    ).fetchall()
                }
                if "project" not in columns:
                    db.execute(
                        "ALTER TABLE cognitive_candidates ADD COLUMN project TEXT"
                    )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_cognitive_candidates_project "
                    "ON cognitive_candidates(owner_id,state,project,valid_from,valid_until)"
                )
                db.execute(
                    "INSERT INTO cognitive_schema(version, applied_at) VALUES (?, ?)",
                    (4, now),
                )
            if current < 5:
                db.execute("""
                    CREATE TRIGGER IF NOT EXISTS trg_cognitive_episode_links_validate_insert
                    BEFORE INSERT ON cognitive_episode_links
                    BEGIN
                        SELECT CASE WHEN NEW.source_id = NEW.target_id
                            THEN RAISE(ABORT, 'cognitive episode link cannot target itself') END;
                        SELECT CASE WHEN NOT EXISTS (
                            SELECT 1 FROM cognitive_episodes
                            WHERE id=NEW.source_id AND owner_id=NEW.owner_id
                        ) OR NOT EXISTS (
                            SELECT 1 FROM cognitive_episodes
                            WHERE id=NEW.target_id AND owner_id=NEW.owner_id
                        ) THEN RAISE(ABORT, 'cognitive episode links must share owner') END;
                        SELECT CASE WHEN NEW.relation NOT IN
                            ('followed_by','caused_by','part_of','related_to')
                            THEN RAISE(ABORT, 'unsupported episode relationship') END;
                    END;
                """)
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_cognitive_episode_links_source "
                    "ON cognitive_episode_links(owner_id,source_id,created_at)"
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_cognitive_episode_links_target "
                    "ON cognitive_episode_links(owner_id,target_id,created_at)"
                )
                db.execute(
                    "INSERT INTO cognitive_schema(version, applied_at) VALUES (?, ?)",
                    (5, now),
                )
            if current < 6:
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_cognitive_vectors_owner_model "
                    "ON cognitive_candidate_vectors(owner_id,model,candidate_id)"
                )
                db.execute("""
                    CREATE TRIGGER IF NOT EXISTS trg_cognitive_candidate_vectors_delete
                    AFTER DELETE ON cognitive_candidates
                    BEGIN
                        DELETE FROM cognitive_candidate_vectors
                        WHERE owner_id=old.owner_id AND candidate_id=old.id;
                    END
                """)
                db.execute("""
                    CREATE TRIGGER IF NOT EXISTS trg_cognitive_candidate_vectors_inactive
                    AFTER UPDATE OF state ON cognitive_candidates
                    WHEN NEW.state <> 'promoted'
                    BEGIN
                        DELETE FROM cognitive_candidate_vectors
                        WHERE owner_id=NEW.owner_id AND candidate_id=NEW.id;
                    END
                """)
                db.execute(
                    "INSERT INTO cognitive_schema(version, applied_at) VALUES (?, ?)",
                    (6, now),
                )
            if current < 7:
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_cognitive_tombstones_owner "
                    "ON cognitive_tombstones(owner_id,record_type,created_at)"
                )
                db.execute(
                    "INSERT INTO cognitive_schema(version, applied_at) VALUES (?, ?)",
                    (7, now),
                )
            if current < 8:
                db.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_cognitive_one_active_procedure "
                    "ON cognitive_procedure_versions(owner_id,procedure_key) "
                    "WHERE status='active'"
                )
                db.execute("""
                    CREATE TRIGGER IF NOT EXISTS trg_cognitive_procedure_status_transition
                    BEFORE UPDATE OF status ON cognitive_procedure_versions
                    WHEN NOT (
                        (OLD.status='draft' AND NEW.status='active')
                        OR (OLD.status='active' AND NEW.status='retired')
                    )
                    BEGIN
                        SELECT RAISE(ABORT, 'invalid procedure version state transition');
                    END
                """)
                db.execute("""
                    CREATE TRIGGER IF NOT EXISTS trg_cognitive_procedure_activation_fields_immutable
                    BEFORE UPDATE OF evaluation_artifact_id,activated_at ON cognitive_procedure_versions
                    WHEN NOT (
                        OLD.status='draft' AND NEW.status='active'
                        AND OLD.evaluation_artifact_id IS NULL AND OLD.activated_at IS NULL
                        AND NEW.evaluation_artifact_id IS NOT NULL AND NEW.activated_at IS NOT NULL
                    )
                    BEGIN
                        SELECT RAISE(ABORT, 'procedure activation evidence is immutable');
                    END
                """)
                db.execute("""
                    CREATE TRIGGER IF NOT EXISTS trg_cognitive_procedure_retirement_immutable
                    BEFORE UPDATE OF retired_at ON cognitive_procedure_versions
                    WHEN NOT (
                        OLD.status='active' AND NEW.status='retired'
                        AND OLD.retired_at IS NULL AND NEW.retired_at IS NOT NULL
                    )
                    BEGIN
                        SELECT RAISE(ABORT, 'procedure retirement timestamp is immutable');
                    END
                """)
                db.execute(
                    "INSERT INTO cognitive_schema(version, applied_at) VALUES (?, ?)",
                    (8, now),
                )
            self._initialize_fts(db)

    def _initialize_fts(self, db: sqlite3.Connection) -> None:
        """Create a transactionally maintained FTS5 index, falling back safely."""
        try:
            db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS cognitive_candidate_fts "
                "USING fts5(candidate_id UNINDEXED, owner_id UNINDEXED, title, content, "
                "tokenize='unicode61 remove_diacritics 2')"
            )
            db.execute("""
                CREATE TRIGGER IF NOT EXISTS trg_cognitive_fts_insert
                AFTER INSERT ON cognitive_candidates
                BEGIN
                    INSERT INTO cognitive_candidate_fts(
                        rowid,candidate_id,owner_id,title,content
                    ) VALUES (
                        new.rowid,new.id,new.owner_id,new.title,new.content
                    );
                END
            """)
            db.execute("""
                CREATE TRIGGER IF NOT EXISTS trg_cognitive_fts_update
                AFTER UPDATE ON cognitive_candidates
                BEGIN
                    DELETE FROM cognitive_candidate_fts WHERE rowid=old.rowid;
                    INSERT INTO cognitive_candidate_fts(
                        rowid,candidate_id,owner_id,title,content
                    ) VALUES (
                        new.rowid,new.id,new.owner_id,new.title,new.content
                    );
                END
            """)
            db.execute("""
                CREATE TRIGGER IF NOT EXISTS trg_cognitive_fts_delete
                AFTER DELETE ON cognitive_candidates
                BEGIN
                    DELETE FROM cognitive_candidate_fts WHERE rowid=old.rowid;
                END
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS cognitive_fts_metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)
            populated = db.execute(
                "SELECT 1 FROM cognitive_fts_metadata WHERE key='backfill-v1'"
            ).fetchone()
            if populated is None:
                db.execute("DELETE FROM cognitive_candidate_fts")
                db.execute("""
                    INSERT INTO cognitive_candidate_fts(
                        rowid,candidate_id,owner_id,title,content
                    )
                    SELECT rowid,id,owner_id,title,content FROM cognitive_candidates
                """)
                db.execute(
                    "INSERT INTO cognitive_fts_metadata(key,value) VALUES "
                    "('backfill-v1','complete')"
                )
            self._fts_available = True
        except sqlite3.OperationalError:
            self._fts_available = False

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat(timespec="microseconds")

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )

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
                       trust: float = 0.5) -> str | None:
        if not isinstance(episode_id, str) or not episode_id.strip():
            raise CognitiveMemoryError("episode id is required")
        if not isinstance(event_type, str) or not event_type.strip():
            raise CognitiveMemoryError("event_type is required")
        normalized_occurred_at = _normalize_validity(occurred_at, "occurred_at")
        if normalized_occurred_at is None:
            raise CognitiveMemoryError("occurred_at is required")
        if (not isinstance(trust, (int, float)) or isinstance(trust, bool)
                or not math.isfinite(trust) or not 0 <= trust <= 1):
            raise CognitiveMemoryError("trust must be a finite number between 0 and 1")
        if not isinstance(payload, dict) or not isinstance(provenance, dict) or not provenance:
            raise CognitiveMemoryError(
                "payload must be an object and provenance must be a non-empty object"
            )
        now = self._now()
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            tombstones = _tombstone_fingerprints("episode", episode_id, provenance)
            placeholders = ",".join("?" for _ in tombstones)
            blocked = db.execute(
                "SELECT 1 FROM cognitive_tombstones WHERE owner_id=? "
                "AND record_type='episode' "
                f"AND fingerprint IN ({placeholders}) LIMIT 1",
                (self.owner_id, *tombstones),
            ).fetchone()
            if blocked is not None:
                return None
            cursor = db.execute(
                "INSERT OR IGNORE INTO cognitive_episodes("
                "id,owner_id,session_id,task_id,event_type,"
                "occurred_at,payload_json,outcome,provenance_json,trust,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    episode_id, self.owner_id, session_id, task_id, event_type,
                    normalized_occurred_at, self._json(payload), outcome,
                    self._json(provenance), trust, now,
                ),
            )
            if cursor.rowcount:
                self._audit(db, "episode.recorded", episode_id,
                            {"event_type": event_type, "trust": trust}, now)
            else:
                row = db.execute(
                    "SELECT owner_id,session_id,task_id,event_type,occurred_at,payload_json,"
                    "outcome,provenance_json,trust FROM cognitive_episodes WHERE id=?",
                    (episode_id,),
                ).fetchone()
                expected = (
                    self.owner_id, session_id, task_id, event_type, normalized_occurred_at,
                    self._json(payload), outcome, self._json(provenance), trust,
                )
                actual = tuple(row[key] for key in (
                    "owner_id", "session_id", "task_id", "event_type", "occurred_at",
                    "payload_json", "outcome", "provenance_json", "trust",
                )) if row is not None else None
                if actual != expected:
                    raise CognitiveMemoryError(
                        "episode id already exists with different ownership or content"
                    )
        return episode_id

    def list_episodes(self, *, limit: int = 100) -> list[dict[str, Any]]:
        if not 1 <= limit <= 500:
            raise CognitiveMemoryError("limit must be between 1 and 500")
        if not self._schema_available:
            return []
        with self._session() as db:
            rows = db.execute(
                "SELECT id,session_id,task_id,event_type,occurred_at,payload_json,"
                "outcome,provenance_json,trust,created_at FROM cognitive_episodes "
                "WHERE owner_id=? ORDER BY occurred_at DESC, id DESC LIMIT ?",
                (self.owner_id, limit),
            ).fetchall()
            episode_ids = [row["id"] for row in rows]
            links_by_episode: dict[str, list[dict[str, str]]] = {
                episode_id: [] for episode_id in episode_ids
            }
            if episode_ids:
                placeholders = ",".join("?" for _ in episode_ids)
                source_links = db.execute(
                    "SELECT source_id,target_id,relation,created_at "
                    "FROM cognitive_episode_links WHERE owner_id=? "
                    f"AND source_id IN ({placeholders})",
                    (self.owner_id, *episode_ids),
                ).fetchall()
                target_links = db.execute(
                    "SELECT source_id,target_id,relation,created_at "
                    "FROM cognitive_episode_links WHERE owner_id=? "
                    f"AND target_id IN ({placeholders})",
                    (self.owner_id, *episode_ids),
                ).fetchall()
                unique_links = {
                    (row["source_id"], row["target_id"], row["relation"]): row
                    for row in (*source_links, *target_links)
                }
                for link in unique_links.values():
                    item = dict(link)
                    if link["source_id"] in links_by_episode:
                        links_by_episode[link["source_id"]].append(item)
                    if link["target_id"] in links_by_episode:
                        links_by_episode[link["target_id"]].append(item)
        return [
            {**dict(row), "links": links_by_episode[row["id"]]}
            for row in rows
        ]

    def invalidate_task_source(
        self, task_id: str, *, reason: str, connection: sqlite3.Connection,
        occurred_at: str,
    ) -> dict[str, int]:
        """Invalidate every derived task episode and candidate inside the source transaction."""
        if not isinstance(task_id, str) or not task_id.strip():
            raise CognitiveMemoryError("task id is required")
        if not isinstance(reason, str) or not reason.strip():
            raise CognitiveMemoryError("invalidation reason is required")
        reason_digest = hashlib.sha256(reason.strip().encode("utf-8")).hexdigest()
        now = _normalize_validity(occurred_at, "occurred_at")
        rows = connection.execute(
            "SELECT id,provenance_json FROM cognitive_candidates WHERE owner_id=?",
            (self.owner_id,),
        ).fetchall()
        candidate_ids: list[str] = []
        for row in rows:
            try:
                provenance = json.loads(row["provenance_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise CognitiveMemoryError("cannot invalidate task because candidate provenance is invalid") from exc
            if not isinstance(provenance, dict):
                raise CognitiveMemoryError("cannot invalidate task because candidate provenance is invalid")
            source_type = provenance.get("source_type")
            source_matches = (
                source_type == "task_procedure"
                and str(provenance.get("source_id")) == task_id
            ) or (
                source_type == "repeated_task_strategy"
                and isinstance(provenance.get("task_ids"), list)
                and task_id in provenance["task_ids"]
            )
            if source_matches:
                candidate_ids.append(row["id"])
        for candidate_id in candidate_ids:
            connection.execute(
                "UPDATE cognitive_candidates SET state='superseded',validation_json=NULL,"
                "promoted_at=NULL,updated_at=? WHERE id=? AND owner_id=? "
                "AND state IN ('draft','validated','promoted')",
                (now, candidate_id, self.owner_id),
            )
            connection.execute(
                "DELETE FROM cognitive_evaluations WHERE owner_id=? AND candidate_id=?",
                (self.owner_id, candidate_id),
            )
            connection.execute(
                "UPDATE cognitive_procedure_versions SET status='retired',retired_at=? "
                "WHERE owner_id=? AND candidate_id=? AND status='active'",
                (now, self.owner_id, candidate_id),
            )
            connection.execute(
                "DELETE FROM cognitive_procedure_versions WHERE owner_id=? "
                "AND candidate_id=? AND status='draft'",
                (self.owner_id, candidate_id),
            )
        episode_rows = connection.execute(
            "SELECT id,provenance_json FROM cognitive_episodes WHERE owner_id=? AND task_id=?",
            (self.owner_id, task_id),
        ).fetchall()
        episode_ids = [row["id"] for row in episode_rows]
        for row in episode_rows:
            try:
                provenance = json.loads(row["provenance_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise CognitiveMemoryError("cannot invalidate task because episode provenance is invalid") from exc
            if not isinstance(provenance, dict):
                raise CognitiveMemoryError("cannot invalidate task because episode provenance is invalid")
            fingerprint = hashlib.sha256(
                f"episode\\0id\\0{row['id']}".encode()
            ).hexdigest()
            connection.execute(
                "INSERT OR IGNORE INTO cognitive_tombstones(owner_id,record_type,fingerprint,reason_digest,created_at) "
                "VALUES (?,'episode',?,?,?)",
                (self.owner_id, fingerprint, reason_digest, now),
            )
        if episode_ids:
            placeholders = ",".join("?" for _ in episode_ids)
            connection.execute(
                "DELETE FROM cognitive_episode_links WHERE owner_id=? AND "
                f"(source_id IN ({placeholders}) OR target_id IN ({placeholders}))",
                (self.owner_id, *episode_ids, *episode_ids),
            )
            connection.execute(
                "DELETE FROM cognitive_episodes WHERE owner_id=? AND id IN (" + placeholders + ")",
                (self.owner_id, *episode_ids),
            )
        self._audit(connection, "task.source_invalidated", task_id, {
            "reason_digest": reason_digest, "candidates_superseded": len(candidate_ids),
            "episodes_deleted": len(episode_ids),
        }, now)
        return {"candidates_superseded": len(candidate_ids), "episodes_deleted": len(episode_ids)}

    def forget_episode(self, episode_id: str, *, reason: str) -> dict[str, Any]:
        """Hard-delete one episode and its links after checking provenance dependencies."""
        if not isinstance(episode_id, str) or not episode_id.strip():
            raise CognitiveMemoryError("episode id is required")
        if not isinstance(reason, str) or not reason.strip():
            raise CognitiveMemoryError("forget reason is required")
        reason_digest = hashlib.sha256(reason.strip().encode("utf-8")).hexdigest()
        now = self._now()
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            episode = db.execute(
                "SELECT id,provenance_json FROM cognitive_episodes "
                "WHERE id=? AND owner_id=?",
                (episode_id, self.owner_id),
            ).fetchone()
            if episode is None:
                raise CognitiveMemoryError("episode not found")
            try:
                episode_provenance = json.loads(episode["provenance_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise CognitiveMemoryError(
                    "cannot forget episode because provenance is invalid"
                ) from exc
            if not isinstance(episode_provenance, dict):
                raise CognitiveMemoryError(
                    "cannot forget episode because provenance is invalid"
                )
            tombstones = _tombstone_fingerprints(
                "episode", episode_id, episode_provenance,
            )
            dependencies = 0
            candidate_rows = db.execute(
                "SELECT provenance_json FROM cognitive_candidates WHERE owner_id=?",
                (self.owner_id,),
            ).fetchall()
            other_episodes = db.execute(
                "SELECT id,payload_json,provenance_json FROM cognitive_episodes "
                "WHERE owner_id=? AND id<>?",
                (self.owner_id, episode_id),
            ).fetchall()
            for row in candidate_rows:
                try:
                    provenance = json.loads(row["provenance_json"])
                except (TypeError, json.JSONDecodeError) as exc:
                    raise CognitiveMemoryError(
                        "cannot verify episode dependencies because candidate provenance is invalid"
                    ) from exc
                if _contains_reference(provenance, episode_id):
                    dependencies += 1
            for row in other_episodes:
                try:
                    payload = json.loads(row["payload_json"])
                    provenance = json.loads(row["provenance_json"])
                except (TypeError, json.JSONDecodeError) as exc:
                    raise CognitiveMemoryError(
                        "cannot verify episode dependencies because episode data is invalid"
                    ) from exc
                if (
                    _contains_reference(payload, episode_id)
                    or _contains_reference(provenance, episode_id)
                ):
                    dependencies += 1
            if dependencies:
                raise CognitiveMemoryError(
                    f"episode is referenced by {dependencies} records; "
                    "forget dependent records first"
                )
            for fingerprint in tombstones:
                db.execute(
                    "INSERT OR IGNORE INTO cognitive_tombstones("
                    "owner_id,record_type,fingerprint,reason_digest,created_at) "
                    "VALUES (?,'episode',?,?,?)",
                    (self.owner_id, fingerprint, reason_digest, now),
                )
            source_records_deleted = 0
            source_type = episode_provenance.get("source_type")
            source_id = episode_provenance.get("source_id")
            if source_type == "tool_action" and source_id is not None:
                try:
                    action_id = int(source_id)
                except (TypeError, ValueError):
                    action_id = None
                if action_id is not None:
                    tool_table = db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' "
                        "AND name='tool_actions'"
                    ).fetchone()
                    if tool_table is not None:
                        legacy_owner = None if self.owner_id == "default" else self.owner_id
                        source_records_deleted = db.execute(
                            "DELETE FROM tool_actions WHERE id=? AND owner_id IS ?",
                            (action_id, legacy_owner),
                        ).rowcount
            links = db.execute(
                "DELETE FROM cognitive_episode_links WHERE owner_id=? "
                "AND (source_id=? OR target_id=?)",
                (self.owner_id, episode_id, episode_id),
            ).rowcount
            db.execute(
                "DELETE FROM cognitive_episodes WHERE id=? AND owner_id=?",
                (episode_id, self.owner_id),
            )
            self._audit(
                db, "episode.forgotten", episode_id,
                {
                    "reason_digest": reason_digest, "links_deleted": links,
                    "tombstones_created": len(tombstones),
                    "source_records_deleted": source_records_deleted,
                }, now,
            )
        return {
            "deleted": True, "links_deleted": links,
            "tombstones_created": len(tombstones),
            "source_records_deleted": source_records_deleted,
        }

    def link_episodes(self, source_id: str, target_id: str, *,
                      relation: str = "related_to") -> None:
        """Create an owner-scoped causal or temporal link between two episodes."""
        allowed_relations = {"followed_by", "caused_by", "part_of", "related_to"}
        if not isinstance(source_id, str) or not source_id.strip():
            raise CognitiveMemoryError("source episode id is required")
        if not isinstance(target_id, str) or not target_id.strip():
            raise CognitiveMemoryError("target episode id is required")
        if source_id == target_id:
            raise CognitiveMemoryError("an episode cannot link to itself")
        if not isinstance(relation, str) or relation not in allowed_relations:
            raise CognitiveMemoryError("unsupported episode relationship")
        now = self._now()
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT id FROM cognitive_episodes WHERE owner_id=? AND id IN (?,?)",
                (self.owner_id, source_id, target_id),
            ).fetchall()
            if len(rows) != 2:
                raise CognitiveMemoryError("both episodes must exist for the current owner")
            cursor = db.execute(
                "INSERT OR IGNORE INTO cognitive_episode_links("
                "owner_id,source_id,target_id,relation,created_at) VALUES (?,?,?,?,?)",
                (self.owner_id, source_id, target_id, relation, now),
            )
            if cursor.rowcount:
                self._audit(
                    db, "episode.linked", source_id,
                    {"target_id": target_id, "relation": relation}, now,
                )

    def list_episode_links(self, episode_id: str) -> list[dict[str, str]]:
        if not isinstance(episode_id, str) or not episode_id.strip():
            raise CognitiveMemoryError("episode id is required")
        if not self._schema_available:
            return []
        with self._session() as db:
            exists = db.execute(
                "SELECT 1 FROM cognitive_episodes WHERE id=? AND owner_id=?",
                (episode_id, self.owner_id),
            ).fetchone()
            if exists is None:
                raise CognitiveMemoryError("episode not found")
            rows = db.execute(
                "SELECT source_id,target_id,relation,created_at FROM cognitive_episode_links "
                "WHERE owner_id=? AND (source_id=? OR target_id=?) "
                "ORDER BY created_at,source_id,target_id",
                (self.owner_id, episode_id, episode_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def create_candidate(self, candidate_id: str, *, kind: str, title: str,
                         content: str, provenance: dict[str, Any],
                         confidence: float = 0.5, project: str | None = None,
                         valid_from: str | None = None,
                         valid_until: str | None = None) -> str | None:
        if not isinstance(kind, str) or kind not in CANDIDATE_KINDS:
            raise CognitiveMemoryError("unsupported candidate kind")
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise CognitiveMemoryError("candidate id is required")
        if not isinstance(title, str) or not title.strip():
            raise CognitiveMemoryError("candidate title is required")
        if not isinstance(content, str) or not content.strip():
            raise CognitiveMemoryError("candidate content is required")
        if not isinstance(provenance, dict) or not provenance:
            raise CognitiveMemoryError("provenance must be a non-empty object")
        if (not isinstance(confidence, (int, float)) or isinstance(confidence, bool)
                or not math.isfinite(confidence) or not 0 <= confidence <= 1):
            raise CognitiveMemoryError("confidence must be a finite number between 0 and 1")
        if project is not None and (
            not isinstance(project, str) or not project.strip()
        ):
            raise CognitiveMemoryError("project must be a non-empty string or None")
        normalized_project = project.strip() if isinstance(project, str) else None

        normalized_from = _normalize_validity(valid_from, "valid_from")
        normalized_until = _normalize_validity(valid_until, "valid_until")
        if (normalized_from is not None and normalized_until is not None
                and normalized_until <= normalized_from):
            raise CognitiveMemoryError("valid_until must be later than valid_from")
        now = self._now()
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            tombstones = _tombstone_fingerprints("candidate", candidate_id, provenance)
            placeholders = ",".join("?" for _ in tombstones)
            blocked = db.execute(
                "SELECT 1 FROM cognitive_tombstones WHERE owner_id=? "
                "AND record_type='candidate' "
                f"AND fingerprint IN ({placeholders}) LIMIT 1",
                (self.owner_id, *tombstones),
            ).fetchone()
            if blocked is not None:
                return None
            cursor = db.execute(
                "INSERT OR IGNORE INTO cognitive_candidates("
                "id,owner_id,kind,title,content,project,state,"
                "provenance_json,confidence,created_at,updated_at,valid_from,valid_until) "
                "VALUES (?,?,?,?,?,?,'draft',?,?,?,?,?,?)",
                (candidate_id, self.owner_id, kind, title.strip(), content.strip(),
                 normalized_project, self._json(provenance), confidence, now, now,
                 normalized_from, normalized_until),
            )
            if cursor.rowcount:
                self._audit(
                    db, "candidate.created", candidate_id,
                    {"kind": kind, "project": normalized_project}, now,
                )
            else:
                row = db.execute(
                    "SELECT owner_id,kind,title,content,project,provenance_json,confidence,"
                    "valid_from,valid_until FROM cognitive_candidates WHERE id=?",
                    (candidate_id,),
                ).fetchone()
                expected = (
                    self.owner_id, kind, title.strip(), content.strip(), normalized_project,
                    self._json(provenance), confidence, normalized_from, normalized_until,
                )
                actual = tuple(row[key] for key in (
                    "owner_id", "kind", "title", "content", "project", "provenance_json",
                    "confidence", "valid_from", "valid_until",
                )) if row is not None else None
                if actual != expected:
                    raise CognitiveMemoryError(
                        "candidate id already exists with different ownership or content"
                    )
        return candidate_id

    def set_candidate_validity(
        self, candidate_id: str, *, valid_from: str | None,
        valid_until: str | None, reason: str,
    ) -> dict[str, str | None]:
        """Update a candidate validity window with an owner-scoped audit event."""
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise CognitiveMemoryError("candidate id is required")
        if not isinstance(reason, str) or not reason.strip():
            raise CognitiveMemoryError("a validity-change reason is required")
        normalized_from = _normalize_validity(valid_from, "valid_from")
        normalized_until = _normalize_validity(valid_until, "valid_until")
        if (normalized_from is not None and normalized_until is not None
                and normalized_until <= normalized_from):
            raise CognitiveMemoryError("valid_until must be later than valid_from")
        now = self._now()
        details = {
            "valid_from": normalized_from,
            "valid_until": normalized_until,
            "reason": reason.strip()[:1000],
        }
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT state FROM cognitive_candidates WHERE id=? AND owner_id=?",
                (candidate_id, self.owner_id),
            ).fetchone()
            if row is None:
                raise CognitiveMemoryError("candidate not found")
            if row["state"] not in {"draft", "promoted"}:
                raise CognitiveMemoryError(
                    "validity can only be changed for draft or active promoted candidates"
                )
            db.execute(
                "UPDATE cognitive_candidates SET valid_from=?,valid_until=?,updated_at=? "
                "WHERE id=? AND owner_id=?",
                (normalized_from, normalized_until, now, candidate_id, self.owner_id),
            )
            self._audit(db, "candidate.validity_changed", candidate_id, details, now)
        return {
            "id": candidate_id,
            "valid_from": normalized_from,
            "valid_until": normalized_until,
        }

    @classmethod
    def candidate_evaluation_text(cls, candidate: dict[str, Any]) -> str:
        """Canonical snapshot of every field that can change candidate meaning."""
        fields = (
            "id", "kind", "title", "content", "project", "provenance_json",
            "confidence", "valid_from", "valid_until",
        )
        if any(field not in candidate for field in fields):
            raise CognitiveMemoryError("candidate snapshot is incomplete")
        return cls._json({field: candidate[field] for field in fields})

    def promote_candidate(self, candidate_id: str, artifact_id: str) -> dict[str, str]:
        """Promote only against a persisted, verified, passing evaluation artifact."""
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise CognitiveMemoryError("candidate id is required")
        if not isinstance(artifact_id, str) or not artifact_id.strip():
            raise CognitiveMemoryError("persisted evaluation artifact id is required")

        # Initialize the artifact table before acquiring the candidate write lock.
        from jarvis.memory.evaluation import ReplayEvaluationPipeline

        pipeline = ReplayEvaluationPipeline(self.path, owner_id=self.owner_id)
        now = self._now()
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT id,kind,title,content,project,provenance_json,confidence,"
                "valid_from,valid_until,state FROM cognitive_candidates "
                "WHERE id=? AND owner_id=?",
                (candidate_id, self.owner_id),
            ).fetchone()
            if row is None:
                raise CognitiveMemoryError("candidate not found")
            if row["state"] != "draft":
                raise CognitiveMemoryError("only draft candidates can be promoted")
            if not pipeline.verify(
                artifact_id, candidate_id=candidate_id,
                candidate_text=self.candidate_evaluation_text(dict(row))
            ):
                raise CognitiveMemoryError(
                    "promotion requires a valid persisted artifact bound to this candidate version"
                )
            evidence = db.execute(
                "SELECT artifact_hash,evaluator_version,replay_passed,regression_passed,"
                "independent_review_passed,artifact_json,expires_at FROM cognitive_evaluations "
                "WHERE artifact_id=? AND owner_id=? AND candidate_id=?",
                (artifact_id, self.owner_id, candidate_id),
            ).fetchone()
            if (
                evidence is None
                or evidence["replay_passed"] != 1
                or evidence["regression_passed"] != 1
                or evidence["independent_review_passed"] != 1
            ):
                raise CognitiveMemoryError(
                    "promotion requires passing replay, regression and independent review"
                )
            artifact = json.loads(evidence["artifact_json"])
            validation = {
                "artifact_id": artifact_id,
                "artifact_hash": evidence["artifact_hash"],
                "evaluator_version": evidence["evaluator_version"],
                "reviewer_id": artifact.get("reviewer_id"),
                "candidate_hash": artifact.get("candidate_hash"),
                "expires_at": evidence["expires_at"],
            }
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

    @staticmethod
    def _validate_procedure_key(procedure_key: str) -> str:
        if not isinstance(procedure_key, str):
            raise CognitiveMemoryError("procedure key must be a string")
        normalized = procedure_key.strip()
        if not normalized or len(normalized) > 160:
            raise CognitiveMemoryError("procedure key must contain 1 to 160 characters")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]*", normalized):
            raise CognitiveMemoryError("procedure key contains unsupported characters")
        return normalized

    def create_procedure_version(
        self, procedure_key: str, candidate_id: str,
    ) -> dict[str, Any]:
        """Register an immutable draft version for an owned procedure candidate."""
        key = self._validate_procedure_key(procedure_key)
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise CognitiveMemoryError("candidate id is required")
        now = self._now()
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM cognitive_candidates WHERE id=? AND owner_id=?",
                (candidate_id, self.owner_id),
            ).fetchone()
            if (
                row is None or row["kind"] != "procedure"
                or row["state"] not in {"draft", "promoted"}
            ):
                raise CognitiveMemoryError(
                    "an owned draft or promoted procedure candidate is required"
                )
            exists = db.execute(
                "SELECT 1 FROM cognitive_procedure_versions "
                "WHERE owner_id=? AND procedure_key=? AND candidate_id=?",
                (self.owner_id, key, candidate_id),
            ).fetchone()
            if exists:
                raise CognitiveMemoryError("candidate already has a procedure version")
            version = int(db.execute(
                "SELECT COALESCE(MAX(version),0)+1 FROM cognitive_procedure_versions "
                "WHERE owner_id=? AND procedure_key=?",
                (self.owner_id, key),
            ).fetchone()[0])
            snapshot = self.candidate_evaluation_text(dict(row))
            candidate_hash = hashlib.sha256(snapshot.encode("utf-8")).hexdigest()
            db.execute(
                "INSERT INTO cognitive_procedure_versions("
                "owner_id,procedure_key,version,candidate_id,candidate_hash,status,created_at"
                ") VALUES (?,?,?,?,?,'draft',?)",
                (self.owner_id, key, version, candidate_id, candidate_hash, now),
            )
            details = {"procedure_key": key, "version": version, "candidate_id": candidate_id}
            self._audit(db, "procedure.version.created", candidate_id, details, now)
        return {**details, "status": "draft", "candidate_hash": candidate_hash}

    def activate_procedure_version(
        self, procedure_key: str, version: int, artifact_id: str,
    ) -> dict[str, Any]:
        """Atomically activate a promoted procedure version with matching evaluation evidence."""
        key = self._validate_procedure_key(procedure_key)
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise CognitiveMemoryError("procedure version must be a positive integer")
        if not isinstance(artifact_id, str) or not artifact_id.strip():
            raise CognitiveMemoryError("evaluation artifact id is required")
        from jarvis.memory.evaluation import ReplayEvaluationPipeline

        pipeline = ReplayEvaluationPipeline(self.path, owner_id=self.owner_id)
        now = self._now()
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT v.*,c.id AS id,c.state,c.kind,c.title,c.content,c.project,c.provenance_json,"
                "c.confidence,c.valid_from,c.valid_until FROM cognitive_procedure_versions v "
                "JOIN cognitive_candidates c ON c.id=v.candidate_id AND c.owner_id=v.owner_id "
                "WHERE v.owner_id=? AND v.procedure_key=? AND v.version=?",
                (self.owner_id, key, version),
            ).fetchone()
            if row is None:
                raise CognitiveMemoryError("procedure version not found")
            if row["status"] != "draft" or row["state"] != "promoted" or row["kind"] != "procedure":
                raise CognitiveMemoryError("only a draft version of a promoted procedure can activate")
            candidate = dict(row)
            snapshot = self.candidate_evaluation_text(candidate)
            digest = hashlib.sha256(snapshot.encode("utf-8")).hexdigest()
            if digest != row["candidate_hash"] or not pipeline.verify(
                artifact_id, candidate_id=row["candidate_id"], candidate_text=snapshot,
            ):
                raise CognitiveMemoryError("procedure activation requires matching verified evaluation")
            db.execute(
                "UPDATE cognitive_procedure_versions SET status='retired',retired_at=? "
                "WHERE owner_id=? AND procedure_key=? AND status='active'",
                (now, self.owner_id, key),
            )
            cursor = db.execute(
                "UPDATE cognitive_procedure_versions SET status='active',"
                "evaluation_artifact_id=?,activated_at=? WHERE owner_id=? "
                "AND procedure_key=? AND version=? AND status='draft'",
                (artifact_id, now, self.owner_id, key, version),
            )
            if cursor.rowcount != 1:
                raise CognitiveMemoryError("procedure version activation lost its state race")
            details = {
                "procedure_key": key, "version": version,
                "candidate_id": row["candidate_id"], "artifact_id": artifact_id,
            }
            self._audit(db, "procedure.version.activated", row["candidate_id"], details, now)
        return {**details, "status": "active"}

    def create_procedure_rollback_version(
        self, procedure_key: str, target_version: int, *, reason: str,
    ) -> dict[str, Any]:
        """Create a fresh draft version from a retained historical procedure snapshot."""
        key = self._validate_procedure_key(procedure_key)
        if not isinstance(target_version, int) or isinstance(target_version, bool) or target_version < 1:
            raise CognitiveMemoryError("rollback target version must be a positive integer")
        if not isinstance(reason, str) or not reason.strip():
            raise CognitiveMemoryError("a rollback reason is required")
        now = self._now()
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            target = db.execute(
                "SELECT candidate_id,candidate_hash,status FROM cognitive_procedure_versions "
                "WHERE owner_id=? AND procedure_key=? AND version=?",
                (self.owner_id, key, target_version),
            ).fetchone()
            if target is None:
                raise CognitiveMemoryError("rollback target version not found")
            if target["status"] != "retired":
                raise CognitiveMemoryError("rollback target must be a retained retired version")
            candidate = db.execute(
                "SELECT * FROM cognitive_candidates WHERE owner_id=? AND id=?",
                (self.owner_id, target["candidate_id"]),
            ).fetchone()
            if (
                candidate is None or candidate["kind"] != "procedure"
                or candidate["state"] not in {"promoted", "superseded"}
            ):
                raise CognitiveMemoryError("rollback target candidate is unavailable")
            snapshot = self.candidate_evaluation_text(dict(candidate))
            source_digest = hashlib.sha256(snapshot.encode("utf-8")).hexdigest()
            if source_digest != target["candidate_hash"]:
                raise CognitiveMemoryError("rollback target candidate snapshot has changed")
            version = int(db.execute(
                "SELECT COALESCE(MAX(version),0)+1 FROM cognitive_procedure_versions "
                "WHERE owner_id=? AND procedure_key=?",
                (self.owner_id, key),
            ).fetchone()[0])
            rollback_candidate_id = (
                "procedure-rollback-" + hashlib.sha256(
                    f"{self.owner_id}:{key}:{target_version}:{now}".encode()
                ).hexdigest()[:24]
            )
            try:
                provenance = json.loads(candidate["provenance_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise CognitiveMemoryError("rollback target provenance is invalid") from exc
            if not isinstance(provenance, dict):
                raise CognitiveMemoryError("rollback target provenance is invalid")
            provenance.update({
                "rollback_of_candidate_id": target["candidate_id"],
                "rollback_of_version": target_version,
                "rollback_reason": reason.strip()[:1000],
            })
            tombstones = _tombstone_fingerprints(
                "candidate", rollback_candidate_id, provenance,
            )
            placeholders = ",".join("?" for _ in tombstones)
            blocked = db.execute(
                "SELECT 1 FROM cognitive_tombstones WHERE owner_id=? "
                "AND record_type='candidate' "
                f"AND fingerprint IN ({placeholders}) LIMIT 1",
                (self.owner_id, *tombstones),
            ).fetchone()
            if blocked is not None:
                raise CognitiveMemoryError("rollback candidate is blocked by a forget tombstone")
            db.execute(
                "INSERT INTO cognitive_candidates("
                "id,owner_id,kind,title,content,project,state,provenance_json,"
                "confidence,validation_json,promoted_at,created_at,updated_at,valid_from,valid_until"
                ") VALUES (?,?,?,?,?,?,'draft',?,?,NULL,NULL,?,?,?,?)",
                (
                    rollback_candidate_id, self.owner_id, candidate["kind"],
                    candidate["title"], candidate["content"], candidate["project"],
                    self._json(provenance), candidate["confidence"], now, now,
                    candidate["valid_from"], candidate["valid_until"],
                ),
            )
            rollback_candidate = db.execute(
                "SELECT * FROM cognitive_candidates WHERE owner_id=? AND id=?",
                (self.owner_id, rollback_candidate_id),
            ).fetchone()
            rollback_snapshot = self.candidate_evaluation_text(dict(rollback_candidate))
            digest = hashlib.sha256(rollback_snapshot.encode("utf-8")).hexdigest()
            db.execute(
                "INSERT INTO cognitive_procedure_versions("
                "owner_id,procedure_key,version,candidate_id,candidate_hash,status,created_at"
                ") VALUES (?,?,?,?,?,'draft',?)",
                (self.owner_id, key, version, rollback_candidate_id, digest, now),
            )
            details = {
                "procedure_key": key, "version": version,
                "target_version": target_version,
                "target_candidate_id": target["candidate_id"],
                "candidate_id": rollback_candidate_id,
                "reason": reason.strip()[:1000],
            }
            self._audit(
                db, "procedure.rollback.requested", rollback_candidate_id, details, now,
            )
        return {**details, "status": "draft", "candidate_hash": digest}

    def retire_procedure(self, procedure_key: str, *, reason: str) -> dict[str, Any]:
        key = self._validate_procedure_key(procedure_key)
        if not isinstance(reason, str) or not reason.strip():
            raise CognitiveMemoryError("a retirement reason is required")
        now = self._now()
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute(
                "UPDATE cognitive_procedure_versions SET status='retired',retired_at=? "
                "WHERE owner_id=? AND procedure_key=? AND status='active'",
                (now, self.owner_id, key),
            )
            if cursor.rowcount != 1:
                raise CognitiveMemoryError("no active owned procedure version exists")
            row = db.execute(
                "SELECT version,candidate_id FROM cognitive_procedure_versions "
                "WHERE owner_id=? AND procedure_key=? AND status='retired' "
                "ORDER BY retired_at DESC,version DESC LIMIT 1",
                (self.owner_id, key),
            ).fetchone()
            details = {
                "procedure_key": key, "version": row["version"],
                "candidate_id": row["candidate_id"], "reason": reason.strip()[:1000],
            }
            self._audit(db, "procedure.version.retired", row["candidate_id"], details, now)
        return {**details, "status": "retired"}

    def list_procedure_versions(
        self, procedure_key: str | None = None, *, active_only: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if (
            not isinstance(limit, int) or isinstance(limit, bool)
            or not 1 <= limit <= 500
        ):
            raise CognitiveMemoryError("limit must be between 1 and 500")
        if procedure_key is not None:
            procedure_key = self._validate_procedure_key(procedure_key)
        if not self._schema_available:
            return []
        clauses = ["owner_id=?"]
        params: list[Any] = [self.owner_id]
        if procedure_key is not None:
            clauses.append("procedure_key=?")
            params.append(procedure_key)
        if active_only:
            clauses.append("status='active'")
        params.append(limit)
        with self._session() as db:
            rows = db.execute(
                "SELECT procedure_key,version,candidate_id,candidate_hash,"
                "evaluation_artifact_id,status,created_at,activated_at,retired_at "
                "FROM cognitive_procedure_versions WHERE " + " AND ".join(clauses) +
                " ORDER BY procedure_key,version DESC LIMIT ?",
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def reject_candidate(self, candidate_id: str, reason: str) -> dict[str, str]:
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise CognitiveMemoryError("candidate id is required")
        if not isinstance(reason, str) or not reason.strip():
            raise CognitiveMemoryError("a rejection reason is required")
        now = self._now()
        details = {"reason": reason.strip()[:1000]}
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute(
                "UPDATE cognitive_candidates SET state='rejected',validation_json=?,updated_at=? "
                "WHERE id=? AND owner_id=? AND state='draft'",
                (self._json(details), now, candidate_id, self.owner_id),
            )
            if cursor.rowcount != 1:
                raise CognitiveMemoryError("only an owned draft candidate can be rejected")
            self._audit(db, "candidate.rejected", candidate_id, details, now)
        return {"id": candidate_id, "state": "rejected"}

    def supersede_candidate(self, candidate_id: str, superseded_id: str, *,
                            reason: str) -> dict[str, Any]:
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise CognitiveMemoryError("replacement candidate id is required")
        if not isinstance(superseded_id, str) or not superseded_id.strip():
            raise CognitiveMemoryError("superseded candidate id is required")
        if candidate_id == superseded_id:
            raise CognitiveMemoryError("a candidate cannot supersede itself")
        if not isinstance(reason, str) or not reason.strip():
            raise CognitiveMemoryError("a supersession reason is required")
        now = self._now()
        details = {"superseded_id": superseded_id, "reason": reason.strip()[:1000]}
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT id,state,project FROM cognitive_candidates "
                "WHERE owner_id=? AND id IN (?,?)",
                (self.owner_id, candidate_id, superseded_id),
            ).fetchall()
            states = {row["id"]: row["state"] for row in rows}
            projects = {row["id"]: row["project"] for row in rows}
            if states.get(candidate_id) != "promoted":
                raise CognitiveMemoryError("replacement candidate must already be promoted")
            if states.get(superseded_id) != "promoted":
                raise CognitiveMemoryError("only an active promoted candidate can be superseded")
            if projects.get(candidate_id) != projects.get(superseded_id):
                raise CognitiveMemoryError(
                    "candidates from different project scopes cannot supersede each other"
                )
            db.execute(
                "UPDATE cognitive_candidates SET state='superseded',updated_at=? "
                "WHERE id=? AND owner_id=? AND state='promoted'",
                (now, superseded_id, self.owner_id),
            )
            db.execute(
                "INSERT INTO cognitive_links(owner_id,source_id,target_id,relation,created_at) "
                "VALUES (?,?,?,'supersedes',?)",
                (self.owner_id, candidate_id, superseded_id, now),
            )
            retired_versions = db.execute(
                "UPDATE cognitive_procedure_versions SET status='retired',retired_at=? "
                "WHERE owner_id=? AND candidate_id=? AND status='active'",
                (now, self.owner_id, superseded_id),
            ).rowcount
            details["procedure_versions_retired"] = retired_versions
            self._audit(db, "candidate.superseded", superseded_id, details, now)
        return {
            "id": superseded_id, "state": "superseded",
            "procedure_versions_retired": retired_versions,
        }

    def forget_candidate(self, candidate_id: str, *, reason: str) -> dict[str, Any]:
        """Hard-delete an owned candidate and its graph edges, retaining a minimal audit event."""
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise CognitiveMemoryError("candidate id is required")
        if not isinstance(reason, str) or not reason.strip():
            raise CognitiveMemoryError("a forget reason is required")
        now = self._now()
        reason_digest = hashlib.sha256(reason.strip().encode("utf-8")).hexdigest()
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT id,provenance_json FROM cognitive_candidates "
                "WHERE id=? AND owner_id=?",
                (candidate_id, self.owner_id),
            ).fetchone()
            if row is None:
                raise CognitiveMemoryError("candidate not found")
            try:
                provenance = json.loads(row["provenance_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise CognitiveMemoryError(
                    "cannot forget candidate because provenance is invalid"
                ) from exc
            if not isinstance(provenance, dict):
                raise CognitiveMemoryError(
                    "cannot forget candidate because provenance is invalid"
                )
            dependent_candidates = db.execute(
                "SELECT id,provenance_json FROM cognitive_candidates "
                "WHERE owner_id=? AND id<>?",
                (self.owner_id, candidate_id),
            ).fetchall()
            dependent_episodes = db.execute(
                "SELECT id,payload_json,provenance_json FROM cognitive_episodes "
                "WHERE owner_id=?",
                (self.owner_id,),
            ).fetchall()
            dependencies = 0
            for dependent in dependent_candidates:
                try:
                    dependent_provenance = json.loads(dependent["provenance_json"])
                except (TypeError, json.JSONDecodeError) as exc:
                    raise CognitiveMemoryError(
                        "cannot verify candidate dependencies because provenance is invalid"
                    ) from exc
                if _contains_reference(dependent_provenance, candidate_id):
                    dependencies += 1
            for dependent in dependent_episodes:
                try:
                    payload = json.loads(dependent["payload_json"])
                    dependent_provenance = json.loads(dependent["provenance_json"])
                except (TypeError, json.JSONDecodeError) as exc:
                    raise CognitiveMemoryError(
                        "cannot verify candidate dependencies because episode data is invalid"
                    ) from exc
                if (
                    _contains_reference(payload, candidate_id)
                    or _contains_reference(dependent_provenance, candidate_id)
                ):
                    dependencies += 1
            if dependencies:
                raise CognitiveMemoryError(
                    f"candidate is referenced by {dependencies} records; "
                    "forget dependent records first"
                )
            tombstones = _tombstone_fingerprints("candidate", candidate_id, provenance)
            for fingerprint in tombstones:
                db.execute(
                    "INSERT OR IGNORE INTO cognitive_tombstones("
                    "owner_id,record_type,fingerprint,reason_digest,created_at) "
                    "VALUES (?,'candidate',?,?,?)",
                    (self.owner_id, fingerprint, reason_digest, now),
                )
            legacy_owner = "" if self.owner_id == "default" else self.owner_id
            source_records_deleted = 0
            if provenance.get("source_type") == "legacy_memory":
                source_id = provenance.get("source_id")
                try:
                    if isinstance(source_id, bool) or not isinstance(source_id, (str, int)):
                        raise TypeError("memory ID must be an integer or digit string")
                    if isinstance(source_id, str) and not source_id.strip().isdecimal():
                        raise ValueError("memory ID string must contain only digits")
                    memory_id = int(source_id)
                    if memory_id < 1:
                        raise ValueError("memory ID must be positive")
                except (TypeError, ValueError) as exc:
                    raise CognitiveMemoryError(
                        "cannot forget legacy memory because its source ID is invalid"
                    ) from exc
                memory_table = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memories'"
                ).fetchone()
                if memory_table is None:
                    raise CognitiveMemoryError(
                        "cannot forget legacy memory because the source table is unavailable"
                    )
                memory_owner = None if self.owner_id == "default" else self.owner_id
                source_records_deleted += db.execute(
                    "DELETE FROM memories WHERE id=? AND owner_id IS ?",
                    (memory_id, memory_owner),
                ).rowcount
            for provenance_key, table in (
                ("learning_entry_id", "learning_entries"),
                ("suggestion_id", "memory_suggestions"),
            ):
                source_id = provenance.get(provenance_key)
                if source_id is None:
                    continue
                exists = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                    (table,),
                ).fetchone()
                if exists is None:
                    continue
                columns = {
                    item["name"] for item in db.execute(
                        f"PRAGMA table_info({table})"
                    ).fetchall()
                }
                if not {"id", "owner", "status"}.issubset(columns):
                    continue
                source_records_deleted += db.execute(
                    f"DELETE FROM {table} WHERE id=? AND owner=? AND status='pending'",
                    (source_id, legacy_owner),
                ).rowcount
            links = db.execute(
                "DELETE FROM cognitive_links WHERE owner_id=? "
                "AND (source_id=? OR target_id=?)",
                (self.owner_id, candidate_id, candidate_id),
            ).rowcount
            procedure_versions = db.execute(
                "DELETE FROM cognitive_procedure_versions WHERE owner_id=? AND candidate_id=?",
                (self.owner_id, candidate_id),
            ).rowcount
            evaluation_table = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='cognitive_evaluations'"
            ).fetchone()
            artifacts = 0
            if evaluation_table is not None:
                artifacts = db.execute(
                    "DELETE FROM cognitive_evaluations WHERE owner_id=? AND candidate_id=?",
                    (self.owner_id, candidate_id),
                ).rowcount
            db.execute(
                "DELETE FROM cognitive_candidates WHERE id=? AND owner_id=?",
                (candidate_id, self.owner_id),
            )
            self._audit(
                db, "candidate.forgotten", candidate_id,
                {
                    "reason_sha256": reason_digest,
                    "links_deleted": links,
                    "evaluation_artifacts_deleted": artifacts,
                    "procedure_versions_deleted": procedure_versions,
                    "tombstones_created": len(tombstones),
                    "source_records_deleted": source_records_deleted,
                }, now,
            )
        return {
            "id": candidate_id, "state": "forgotten", "deleted": True,
            "links_deleted": links, "evaluation_artifacts_deleted": artifacts,
            "procedure_versions_deleted": procedure_versions,
            "tombstones_created": len(tombstones),
            "source_records_deleted": source_records_deleted,
        }

    def invalidate_legacy_memory_source(
        self, memory_id: int, *, reason: str, connection: sqlite3.Connection,
        occurred_at: str,
    ) -> int:
        """Supersede every derived candidate when its legacy source changes.

        The caller owns an active write transaction that also mutates the source
        memory row. Keeping both operations on the same connection prevents stale
        promoted knowledge from surviving an edit or archive transition.
        """
        if not isinstance(memory_id, int) or isinstance(memory_id, bool) or memory_id < 1:
            raise CognitiveMemoryError("legacy memory id must be a positive integer")
        if not isinstance(reason, str) or not reason.strip():
            raise CognitiveMemoryError("an invalidation reason is required")
        if not isinstance(connection, sqlite3.Connection):
            raise CognitiveMemoryError("an active SQLite connection is required")
        if not isinstance(occurred_at, str) or not occurred_at.strip():
            raise CognitiveMemoryError("an invalidation timestamp is required")

        rows = connection.execute(
            "SELECT id,state,provenance_json FROM cognitive_candidates WHERE owner_id=?",
            (self.owner_id,),
        ).fetchall()
        matched: list[tuple[str, str]] = []
        for row in rows:
            try:
                provenance = json.loads(row["provenance_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise CognitiveMemoryError(
                    "cannot invalidate legacy memory because candidate provenance is invalid"
                ) from exc
            if not isinstance(provenance, dict):
                raise CognitiveMemoryError(
                    "cannot invalidate legacy memory because candidate provenance is invalid"
                )
            if (
                provenance.get("source_type") == "legacy_memory"
                and str(provenance.get("source_id")) == str(memory_id)
            ):
                matched.append((row["id"], row["state"]))

        if not matched:
            return 0
        evaluation_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='cognitive_evaluations'"
        ).fetchone()
        reason_digest = hashlib.sha256(reason.strip().encode("utf-8")).hexdigest()
        invalidated = 0
        for candidate_id, state in matched:
            if state in {"draft", "validated", "promoted"}:
                connection.execute(
                    "UPDATE cognitive_candidates SET state='superseded',"
                    "validation_json=NULL,updated_at=? WHERE id=? AND owner_id=?",
                    (occurred_at, candidate_id, self.owner_id),
                )
                invalidated += 1
            if evaluation_table is not None:
                connection.execute(
                    "DELETE FROM cognitive_evaluations WHERE owner_id=? AND candidate_id=?",
                    (self.owner_id, candidate_id),
                )
            self._audit(
                connection, "candidate.source_invalidated", candidate_id,
                {
                    "memory_id": memory_id,
                    "previous_state": state,
                    "reason_digest": reason_digest,
                },
                occurred_at,
            )
        return invalidated

    def forget_legacy_memory_source(
        self, memory_id: int, *, reason: str,
    ) -> dict[str, Any]:
        """Delete a legacy memory and its derived cognitive candidates atomically."""
        if not isinstance(memory_id, int) or isinstance(memory_id, bool) or memory_id < 1:
            raise CognitiveMemoryError("legacy memory id must be a positive integer")
        if not isinstance(reason, str) or not reason.strip():
            raise CognitiveMemoryError("a forget reason is required")
        now = self._now()
        reason_digest = hashlib.sha256(reason.strip().encode("utf-8")).hexdigest()
        memory_owner = None if self.owner_id == "default" else self.owner_id
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            source = db.execute(
                "SELECT id FROM memories WHERE id=? AND owner_id IS ?",
                (memory_id, memory_owner),
            ).fetchone()
            if source is None:
                return {
                    "deleted": False, "candidate_records_deleted": 0,
                    "links_deleted": 0, "evaluation_artifacts_deleted": 0,
                    "procedure_versions_deleted": 0, "tombstones_created": 0,
                }

            candidate_rows = db.execute(
                "SELECT id,provenance_json FROM cognitive_candidates WHERE owner_id=?",
                (self.owner_id,),
            ).fetchall()
            candidates = []
            for row in candidate_rows:
                try:
                    provenance = json.loads(row["provenance_json"])
                except (TypeError, json.JSONDecodeError) as exc:
                    raise CognitiveMemoryError(
                        "cannot forget legacy memory because candidate provenance is invalid"
                    ) from exc
                if not isinstance(provenance, dict):
                    raise CognitiveMemoryError(
                        "cannot forget legacy memory because candidate provenance is invalid"
                    )
                if (
                    provenance.get("source_type") == "legacy_memory"
                    and str(provenance.get("source_id")) == str(memory_id)
                ):
                    candidates.append((row["id"], provenance))

            candidate_ids = {candidate_id for candidate_id, _ in candidates}
            dependencies = 0
            for row in candidate_rows:
                if row["id"] in candidate_ids:
                    continue
                provenance = json.loads(row["provenance_json"])
                if any(_contains_reference(provenance, item) for item in candidate_ids):
                    dependencies += 1
            episode_rows = db.execute(
                "SELECT payload_json,provenance_json FROM cognitive_episodes WHERE owner_id=?",
                (self.owner_id,),
            ).fetchall()
            for row in episode_rows:
                try:
                    payload = json.loads(row["payload_json"])
                    provenance = json.loads(row["provenance_json"])
                except (TypeError, json.JSONDecodeError) as exc:
                    raise CognitiveMemoryError(
                        "cannot verify legacy memory dependencies because episode data is invalid"
                    ) from exc
                if any(
                    _contains_reference(value, item)
                    for value in (payload, provenance)
                    for item in candidate_ids
                ):
                    dependencies += 1
            if dependencies:
                raise CognitiveMemoryError(
                    f"legacy memory is referenced by {dependencies} cognitive records; "
                    "forget dependent records first"
                )

            evaluation_table = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='cognitive_evaluations'"
            ).fetchone()
            links_deleted = 0
            artifacts_deleted = 0
            versions_deleted = 0
            tombstones_created = 0
            for candidate_id, provenance in candidates:
                tombstones = _tombstone_fingerprints(
                    "candidate", candidate_id, provenance,
                )
                for fingerprint in tombstones:
                    cursor = db.execute(
                        "INSERT OR IGNORE INTO cognitive_tombstones("
                        "owner_id,record_type,fingerprint,reason_digest,created_at) "
                        "VALUES (?,'candidate',?,?,?)",
                        (self.owner_id, fingerprint, reason_digest, now),
                    )
                    tombstones_created += cursor.rowcount
                links_deleted += db.execute(
                    "DELETE FROM cognitive_links WHERE owner_id=? "
                    "AND (source_id=? OR target_id=?)",
                    (self.owner_id, candidate_id, candidate_id),
                ).rowcount
                versions_deleted += db.execute(
                    "DELETE FROM cognitive_procedure_versions "
                    "WHERE owner_id=? AND candidate_id=?",
                    (self.owner_id, candidate_id),
                ).rowcount
                if evaluation_table is not None:
                    artifacts_deleted += db.execute(
                        "DELETE FROM cognitive_evaluations "
                        "WHERE owner_id=? AND candidate_id=?",
                        (self.owner_id, candidate_id),
                    ).rowcount
                db.execute(
                    "DELETE FROM cognitive_candidates WHERE id=? AND owner_id=?",
                    (candidate_id, self.owner_id),
                )
                self._audit(
                    db, "candidate.forgotten", candidate_id,
                    {
                        "reason_sha256": reason_digest,
                        "source_type": "legacy_memory",
                        "source_id": str(memory_id),
                    }, now,
                )

            deleted = db.execute(
                "DELETE FROM memories WHERE id=? AND owner_id IS ?",
                (memory_id, memory_owner),
            ).rowcount
            if deleted != 1:
                raise CognitiveMemoryError("legacy memory deletion lost its state race")
            self._audit(
                db, "legacy_memory.forgotten", str(memory_id),
                {
                    "reason_sha256": reason_digest,
                    "candidate_records_deleted": len(candidates),
                    "links_deleted": links_deleted,
                    "evaluation_artifacts_deleted": artifacts_deleted,
                    "procedure_versions_deleted": versions_deleted,
                    "tombstones_created": tombstones_created,
                }, now,
            )
        return {
            "deleted": True,
            "candidate_records_deleted": len(candidates),
            "links_deleted": links_deleted,
            "evaluation_artifacts_deleted": artifacts_deleted,
            "procedure_versions_deleted": versions_deleted,
            "tombstones_created": tombstones_created,
        }

    def list_candidates(self, state: str | None = None, *,
                        limit: int = 100) -> list[dict[str, Any]]:
        if state is not None and state not in CANDIDATE_STATES:
            raise CognitiveMemoryError("invalid candidate state")
        if not 1 <= limit <= 500:
            raise CognitiveMemoryError("limit must be between 1 and 500")
        if not self._schema_available:
            return []
        with self._session() as db:
            rows = db.execute(
                "SELECT id,kind,title,content,project,state,confidence,provenance_json,"
                "validation_json,created_at,updated_at,valid_from,valid_until "
                "FROM cognitive_candidates "
                "WHERE owner_id=? AND (? IS NULL OR state=?) "
                "ORDER BY created_at DESC LIMIT ?",
                (self.owner_id, state, state, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_candidate(self, candidate_id: str) -> dict[str, Any] | None:
        """Return one candidate owned by this memory store, without cross-owner lookup."""
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise CognitiveMemoryError("candidate id is required")
        if not self._schema_available:
            return None
        with self._session() as db:
            row = db.execute(
                "SELECT id,kind,title,content,project,state,confidence,provenance_json,"
                "validation_json,created_at,updated_at,valid_from,valid_until "
                "FROM cognitive_candidates WHERE owner_id=? AND id=?",
                (self.owner_id, candidate_id.strip()),
            ).fetchone()
        return dict(row) if row is not None else None

    def link_candidates(self, source_id: str, target_id: str, *,
                        relation: str = "related_to") -> None:
        """Create an owner-scoped relationship between two existing candidates."""
        allowed_relations = {
            "related_to", "supports", "contradicts", "supersedes", "derived_from",
        }
        if not isinstance(source_id, str) or not source_id.strip():
            raise CognitiveMemoryError("source candidate id is required")
        if not isinstance(target_id, str) or not target_id.strip():
            raise CognitiveMemoryError("target candidate id is required")
        if source_id == target_id:
            raise CognitiveMemoryError("a candidate cannot link to itself")
        if not isinstance(relation, str) or relation not in allowed_relations:
            raise CognitiveMemoryError("unsupported cognitive relationship")
        now = self._now()
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT id FROM cognitive_candidates WHERE owner_id=? AND id IN (?,?)",
                (self.owner_id, source_id, target_id),
            ).fetchall()
            if len(rows) != 2:
                raise CognitiveMemoryError("both candidates must exist for the current owner")
            db.execute(
                "INSERT INTO cognitive_links(owner_id,source_id,target_id,relation,created_at) "
                "VALUES (?,?,?,?,?)",
                (self.owner_id, source_id, target_id, relation, now),
            )
            self._audit(db, "candidate.linked", source_id,
                        {"target_id": target_id, "relation": relation}, now)

    def list_candidate_links(self, candidate_id: str) -> list[dict[str, str]]:
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise CognitiveMemoryError("candidate id is required")
        if not self._schema_available:
            return []
        with self._session() as db:
            exists = db.execute(
                "SELECT 1 FROM cognitive_candidates WHERE id=? AND owner_id=?",
                (candidate_id, self.owner_id),
            ).fetchone()
            if exists is None:
                raise CognitiveMemoryError("candidate not found")
            rows = db.execute(
                "SELECT source_id,target_id,relation,created_at FROM cognitive_links "
                "WHERE owner_id=? AND (source_id=? OR target_id=?) ORDER BY created_at",
                (self.owner_id, candidate_id, candidate_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def retrieve_promoted(self, query: str, *, limit: int = 5,
                          graph_expansion: bool = True,
                          project: str | None = None,
                          embedding_client: Any | None = None) -> list[dict[str, Any]]:
        """Retrieve active promoted knowledge with sparse, optional dense evidence.

        Draft, rejected and superseded candidates are never eligible. A single
        bounded graph hop may add promoted neighbours, but graph expansion can
        only supplement an anchored lexical or dense match.
        """
        if not isinstance(query, str) or not query.strip():
            raise CognitiveMemoryError("retrieval query is required")
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise CognitiveMemoryError("limit must be between 1 and 100")
        if project is not None and (
            not isinstance(project, str) or not project.strip()
        ):
            raise CognitiveMemoryError("project must be a non-empty string or None")
        project = project.strip() if isinstance(project, str) else None
        if not self._schema_available:
            return []
        stop_words = {
            "что", "это", "как", "для", "или", "мне", "меня", "мои", "мой",
            "моя", "про", "при", "где", "когда", "есть", "был", "была",
            "были", "на", "по", "из", "от", "до", "за", "не", "но", "да",
            "the", "and", "for", "with", "what", "how", "are", "was",
        }
        terms = {
            token for token in re.findall(r"[^\W_]+", query.casefold().replace("ё", "е"))
            if len(token) >= 3 and token not in stop_words
        }
        dense_scores: dict[str, float] = {}
        if embedding_client is not None:
            try:
                from jarvis.memory.semantic import cognitive_semantic_scores

                dense_scores = cognitive_semantic_scores(
                    self, embedding_client, query, project=project,
                )
            except (
                OSError, ValueError, RuntimeError, sqlite3.Error,
                TypeError, AttributeError, KeyError,
            ):
                dense_scores = {}
        if not terms and not dense_scores:
            return []
        with self._session() as db:
            fts_matches: dict[str, dict[str, float | int]] = {}
            rows: list[sqlite3.Row] | None = None
            if self._fts_available and terms:
                fts_query = " OR ".join(f'"{term}"' for term in sorted(terms))
                try:
                    fts_rows = db.execute(
                        "SELECT c.id,c.kind,c.title,c.content,c.project,c.confidence,"
                        "c.provenance_json,c.promoted_at,c.valid_from,c.valid_until,"
                        "bm25(cognitive_candidate_fts,0.0,0.0,5.0,1.0) AS bm25_score "
                        "FROM cognitive_candidate_fts "
                        "JOIN cognitive_candidates c ON c.rowid=cognitive_candidate_fts.rowid "
                        "WHERE cognitive_candidate_fts MATCH ? AND c.owner_id=? "
                        "AND c.state='promoted' "
                        "AND (? IS NULL OR c.project IS NULL OR c.project=?) "
                        "AND (c.valid_from IS NULL OR c.valid_from <= ?) "
                        "AND (c.valid_until IS NULL OR c.valid_until > ?) "
                        "ORDER BY bm25_score,c.id",
                        (fts_query, self.owner_id, project, project, self._now(), self._now()),
                    ).fetchall()
                    if fts_rows:
                        rows = fts_rows
                    for rank, row in enumerate(fts_rows, start=1):
                        fts_matches[row["id"]] = {
                            "rank": rank,
                            "bm25_score": float(row["bm25_score"]),
                        }
                except sqlite3.OperationalError:
                    rows = None
                    fts_matches = {}
            if rows is None:
                rows = db.execute(
                    "SELECT id,kind,title,content,project,confidence,provenance_json,promoted_at,"
                    "valid_from,valid_until FROM cognitive_candidates "
                    "WHERE owner_id=? AND state='promoted' "
                    "AND (? IS NULL OR project IS NULL OR project=?) "
                    "AND (valid_from IS NULL OR valid_from <= ?) "
                    "AND (valid_until IS NULL OR valid_until > ?)",
                    (self.owner_id, project, project, self._now(), self._now()),
                ).fetchall()
            dense_ids = [
                candidate_id for candidate_id, similarity in sorted(
                    dense_scores.items(), key=lambda pair: (-pair[1], pair[0])
                )
                if similarity >= 0.65
            ][:min(100, limit * 10)]
            existing_ids = {row["id"] for row in rows}
            additional_ids = [candidate_id for candidate_id in dense_ids
                              if candidate_id not in existing_ids]
            if additional_ids:
                placeholders = ",".join("?" for _ in additional_ids)
                dense_rows = db.execute(
                    "SELECT id,kind,title,content,project,confidence,provenance_json,"
                    "promoted_at,valid_from,valid_until FROM cognitive_candidates "
                    "WHERE owner_id=? AND state='promoted' "
                    "AND (? IS NULL OR project IS NULL OR project=?) "
                    "AND (valid_from IS NULL OR valid_from <= ?) "
                    "AND (valid_until IS NULL OR valid_until > ?) "
                    f"AND id IN ({placeholders})",
                    (self.owner_id, project, project, self._now(), self._now(),
                     *additional_ids),
                ).fetchall()
                rows.extend(dense_rows)
            candidates = {row["id"]: dict(row) for row in rows}
            ranked: dict[str, dict[str, Any]] = {}
            for candidate_id, item in candidates.items():
                title_terms = set(re.findall(
                    r"[^\W_]+", item["title"].casefold().replace("ё", "е")
                ))
                body_terms = set(re.findall(
                    r"[^\W_]+", item["content"].casefold().replace("ё", "е")
                ))
                title_hits = sorted(terms & title_terms)
                body_hits = sorted(terms & body_terms)
                dense_similarity = float(dense_scores.get(candidate_id, 0.0))
                dense_active = dense_similarity >= 0.65
                if not title_hits and not body_hits and not dense_active:
                    continue
                raw_score = 3 * len(title_hits) + len(body_hits)
                match = fts_matches.get(candidate_id)
                fts_bonus = 1.0 / int(match["rank"]) if match else 0.0
                dense_bonus = 4 * dense_similarity if dense_active else 0.0
                confidence_multiplier = 0.75 + 0.25 * float(item["confidence"])
                score = (
                    raw_score * confidence_multiplier + fts_bonus + dense_bonus
                )
                reason_parts = []
                if dense_active:
                    reason_parts.append("dense")
                if match:
                    reason_parts.append("bm25")
                if title_hits or body_hits:
                    reason_parts.append("lexical")
                ranked[candidate_id] = {
                    **item, "retrieval_score": round(score, 6),
                    "matched_terms": sorted(set(title_hits + body_hits)),
                    "retrieval_reason": "+".join(reason_parts),
                    "bm25_rank": match["rank"] if match else None,
                    "bm25_score": round(float(match["bm25_score"]), 8) if match else None,
                    "dense_similarity": round(dense_similarity, 6) if dense_active else None,
                    "score_components": {
                        "title_term_hits": len(title_hits),
                        "body_term_hits": len(body_hits),
                        "lexical_score": raw_score,
                        "confidence_multiplier": round(confidence_multiplier, 4),
                        "bm25_rank_bonus": round(fts_bonus, 6),
                        "dense_similarity": round(dense_similarity, 6) if dense_active else 0.0,
                        "dense_bonus": round(dense_bonus, 6),
                    },
                    "via_candidate_id": None, "via_relation": None,
                }
            if graph_expansion and ranked:
                seed_rows = sorted(
                    ranked.values(),
                    key=lambda item: (-item["retrieval_score"], item["id"]),
                )[:min(limit, 50)]
                seeds = tuple(item["id"] for item in seed_rows)
                placeholders = ",".join("?" for _ in seeds)
                links = db.execute(
                    "SELECT l.source_id,l.target_id,l.relation,c.id,c.kind,c.title,c.content,"
                    "c.confidence,c.provenance_json,c.promoted_at,c.valid_from,c.valid_until,"
                    "c.project FROM cognitive_links l JOIN cognitive_candidates c "
                    "ON c.id=l.target_id AND c.owner_id=l.owner_id "
                    f"WHERE l.owner_id=? AND l.source_id IN ({placeholders}) "
                    "AND l.relation IN ('related_to','supports','derived_from') "
                    "AND c.state='promoted' "
                    "AND (? IS NULL OR c.project IS NULL OR c.project=?) "
                    "AND (c.valid_from IS NULL OR c.valid_from <= ?) "
                    "AND (c.valid_until IS NULL OR c.valid_until > ?)",
                    (self.owner_id, *seeds, project, project, self._now(), self._now()),
                ).fetchall()
                for row in links:
                    candidate_id = row["id"]
                    if candidate_id in ranked:
                        continue
                    seed_score = ranked[row["source_id"]]["retrieval_score"]
                    ranked[candidate_id] = {
                        "id": candidate_id, "kind": row["kind"], "title": row["title"],
                        "content": row["content"], "confidence": row["confidence"],
                        "provenance_json": row["provenance_json"],
                        "promoted_at": row["promoted_at"],
                        "valid_from": row["valid_from"],
                        "valid_until": row["valid_until"], "project": row["project"],
                        "retrieval_score": round(seed_score * 0.35, 6),
                        "matched_terms": [], "retrieval_reason": "graph_expansion",
                        "bm25_rank": None, "bm25_score": None,
                        "score_components": {
                            "graph_seed_weight": 0.35,
                            "seed_score": round(seed_score, 6),
                        },
                        "via_candidate_id": row["source_id"],
                        "via_relation": row["relation"],
                    }
        ordered = sorted(
            ranked.values(),
            key=lambda item: (-item["retrieval_score"], item["id"]),
        )
        return ordered[:limit]

    def verify_audit_chain(self) -> bool:
        with self._session() as db:
            rows = db.execute(
                "SELECT event,subject_id,details_json,previous_hash,event_hash,created_at "
                "FROM cognitive_audit WHERE owner_id=? ORDER BY sequence",
                (self.owner_id,),
            ).fetchall()
        previous = "0" * 64
        for row in rows:
            try:
                details = json.loads(row["details_json"])
                body = self._json([self.owner_id, row["event"], row["subject_id"],
                                   details, previous, row["created_at"]])
                digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
            except (TypeError, ValueError):
                # Corrupt or non-canonical audit payloads are verification
                # failures, not exceptions that callers must interpret.
                return False
            if row["previous_hash"] != previous or row["event_hash"] != digest:
                return False
            previous = digest
        return True
