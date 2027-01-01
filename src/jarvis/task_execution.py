"""Persist progress for explicitly supplied, verifiable task steps."""

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from jarvis.task_contracts import AgentResult, TaskArtifact, TaskEvidence, TaskPlan

_PROCESS_INSTANCE = uuid.uuid4().hex


def _initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS task_steps (
        task_id TEXT NOT NULL, position INTEGER NOT NULL, instruction TEXT NOT NULL,
        status TEXT NOT NULL, result TEXT, PRIMARY KEY(task_id, position))""")
    db.execute("""CREATE TABLE IF NOT EXISTS task_plans (
        task_id TEXT PRIMARY KEY NOT NULL, schema_version INTEGER NOT NULL,
        payload TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS agent_results (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL,
        agent_id TEXT NOT NULL, schema_version INTEGER NOT NULL,
        payload TEXT NOT NULL, payload_hash TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(task_id, agent_id, payload_hash))""")
    db.execute("""CREATE TABLE IF NOT EXISTS task_leases (
        task_id TEXT PRIMARY KEY NOT NULL, owner_id TEXT, agent_id TEXT NOT NULL,
        lease_token TEXT NOT NULL UNIQUE, heartbeat_at REAL NOT NULL,
        expires_at REAL NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_task_leases_expiry ON task_leases(owner_id, expires_at)")
    db.execute("""CREATE TABLE IF NOT EXISTS task_evidence (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL,
        agent_id TEXT NOT NULL, schema_version INTEGER NOT NULL,
        payload TEXT NOT NULL, payload_hash TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(task_id, agent_id, payload_hash))""")
    db.execute("""CREATE TABLE IF NOT EXISTS task_artifacts (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL,
        agent_id TEXT NOT NULL, schema_version INTEGER NOT NULL,
        payload TEXT NOT NULL, payload_hash TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(task_id, agent_id, payload_hash))""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_task_evidence_step ON task_evidence(task_id, agent_id)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_task_artifacts_step ON task_artifacts(task_id, agent_id)")


def set_steps(store, task_id, instructions):
    if store.get_task(task_id) is None:
        raise ValueError("Task not found")
    if not isinstance(instructions, list) or not instructions or len(instructions) > 100:
        raise ValueError("Provide between 1 and 100 steps")
    if any(not isinstance(step, str) or not step.strip() for step in instructions):
        raise ValueError("Steps must be nonempty strings")
    with store._session() as db:
        _initialize(db)
        if (
            db.execute("SELECT 1 FROM task_plans WHERE task_id=?", (task_id,)).fetchone()
            or db.execute("SELECT 1 FROM task_steps WHERE task_id=?", (task_id,)).fetchone()
        ):
            raise ValueError("Task already has a plan or steps")
        db.executemany("INSERT INTO task_steps VALUES (?, ?, ?, 'pending', NULL)",
                       [(task_id, i, step.strip()) for i, step in enumerate(instructions)])


def set_plan(store, task_id, plan):
    """Atomically persist a validated plan envelope and its ordered pending steps."""
    if store.get_task(task_id) is None:
        raise ValueError("Task not found")
    if not isinstance(plan, TaskPlan):
        raise TypeError("plan must be a TaskPlan")
    validated = TaskPlan.from_dict(plan.to_dict())
    payload = validated.to_json()
    instructions = [step.to_json() for step in validated.steps]
    with store._session() as db:
        _initialize(db)
        if (
            db.execute("SELECT 1 FROM task_plans WHERE task_id=?", (task_id,)).fetchone()
            or db.execute("SELECT 1 FROM task_steps WHERE task_id=?", (task_id,)).fetchone()
        ):
            raise ValueError("Task already has a plan or steps")
        db.execute(
            "INSERT INTO task_plans(task_id, schema_version, payload) VALUES (?, ?, ?)",
            (task_id, validated.schema_version, payload),
        )
        db.executemany(
            "INSERT INTO task_steps VALUES (?, ?, ?, 'pending', NULL)",
            [(task_id, position, instruction)
             for position, instruction in enumerate(instructions)],
        )
    return validated


def get_plan(store, task_id):
    """Load and verify a persisted plan; return None for legacy step-only tasks."""
    if store.get_task(task_id) is None:
        raise ValueError("Task not found")
    with store._session() as db:
        _initialize(db)
        row = db.execute(
            "SELECT schema_version, payload FROM task_plans WHERE task_id=?",
            (task_id,),
        ).fetchone()
    if row is None:
        return None
    plan = TaskPlan.from_json(row["payload"])
    if row["schema_version"] != plan.schema_version:
        raise ValueError("Stored task plan version does not match its envelope")
    return plan


def _agent_result_record(row):
    payload = row["payload"]
    result = AgentResult.from_json(payload)
    if (
        row["schema_version"] != result.schema_version
        or row["task_id"] != result.task_id
        or row["agent_id"] != result.agent_id
    ):
        raise ValueError("Stored agent result metadata does not match its envelope")
    expected_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    if row["payload_hash"] != expected_hash:
        raise ValueError("Stored agent result hash does not match its payload")
    return {
        "id": int(row["id"]),
        "created_at": row["created_at"],
        "result": result,
    }


def _insert_agent_result(db, result):
    """Insert an already validated result in the caller's transaction."""
    payload = result.to_json()
    payload_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    db.execute(
        "INSERT OR IGNORE INTO agent_results "
        "(task_id, agent_id, schema_version, payload, payload_hash) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            result.task_id,
            result.agent_id,
            result.schema_version,
            payload,
            payload_hash,
        ),
    )
    row = db.execute(
        "SELECT * FROM agent_results WHERE task_id=? AND agent_id=? AND payload_hash=?",
        (result.task_id, result.agent_id, payload_hash),
    ).fetchone()
    if row is None:
        raise RuntimeError("Agent result could not be persisted")
    return _agent_result_record(row)


def record_agent_result(store, result):
    """Persist a bounded agent result idempotently for an owned task."""
    if not isinstance(result, AgentResult):
        raise TypeError("result must be an AgentResult")
    validated = AgentResult.from_dict(result.to_dict())
    if store.get_task(validated.task_id) is None:
        raise ValueError("Task not found")
    with store._session() as db:
        _initialize(db)
        record = _insert_agent_result(db, validated)
    return record


def get_agent_results(store, task_id, agent_id=None):
    """Read validated agent result records for one owned task."""
    if store.get_task(task_id) is None:
        raise ValueError("Task not found")
    if agent_id is not None and (
        not isinstance(agent_id, str) or not agent_id.strip()
    ):
        raise ValueError("agent_id must be a nonempty string")
    with store._session() as db:
        _initialize(db)
        if agent_id is None:
            rows = db.execute(
                "SELECT * FROM agent_results WHERE task_id=? ORDER BY id",
                (task_id,),
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT * FROM agent_results WHERE task_id=? AND agent_id=? ORDER BY id",
                (task_id, agent_id.strip()),
            ).fetchall()
    return [_agent_result_record(row) for row in rows]


def _typed_task_record(db, table, record):
    payload = json.dumps(record.to_dict(), ensure_ascii=False, sort_keys=True)
    payload_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    db.execute(
        f"INSERT OR IGNORE INTO {table} "
        "(task_id, agent_id, schema_version, payload, payload_hash) VALUES (?, ?, ?, ?, ?)",
        (record.task_id, record.agent_id, record.schema_version, payload, payload_hash),
    )
    row = db.execute(
        f"SELECT * FROM {table} WHERE task_id=? AND agent_id=? AND payload_hash=?",
        (record.task_id, record.agent_id, payload_hash),
    ).fetchone()
    if row is None:
        raise RuntimeError(f"{table} record could not be persisted")
    return row


def _verified_payload(row, label):
    payload = row["payload"]
    if hashlib.sha256(payload.encode("utf-8")).hexdigest() != row["payload_hash"]:
        raise ValueError(f"Stored {label} payload hash does not match")
    return json.loads(payload)


def _evidence_record(row):
    return {
        "id": row["id"],
        "created_at": row["created_at"],
        "evidence": TaskEvidence.from_dict(_verified_payload(row, "evidence")),
    }


def _artifact_record(row, store):
    artifact = TaskArtifact.from_dict(_verified_payload(row, "artifact"))
    parsed = urlsplit(artifact.uri)
    if parsed.scheme == "file":
        if parsed.netloc:
            raise ValueError("Task artifact file URI must be local")
        parent = Path(store.path).expanduser().resolve().parent
        root_candidate = parent / "task_artifacts"
        if root_candidate.is_symlink():
            raise ValueError("Task artifact directory must not be a symbolic link")
        artifact_root = root_candidate.resolve()
        candidate = Path(url2pathname(unquote(parsed.path)))
        if candidate.is_symlink():
            raise ValueError("Task artifact target must not be a symbolic link")
        artifact_path = candidate.resolve()
        artifact_path.relative_to(artifact_root)
        if not artifact_path.is_file():
            raise ValueError("Task artifact file is missing")
        payload = artifact_path.read_bytes()
        if len(payload) != artifact.size_bytes or hashlib.sha256(payload).hexdigest() != artifact.content_hash:
            raise ValueError("Task artifact file failed integrity verification")
    return {"id": row["id"], "created_at": row["created_at"], "artifact": artifact}


def _insert_task_evidence(db, evidence):
    if not isinstance(evidence, TaskEvidence):
        raise TypeError("evidence records must be TaskEvidence")
    validated = TaskEvidence.from_dict(evidence.to_dict())
    row = _typed_task_record(db, "task_evidence", validated)
    return _evidence_record(row)


def _insert_task_artifact(db, artifact, store):
    if not isinstance(artifact, TaskArtifact):
        raise TypeError("artifact records must be TaskArtifact")
    validated = TaskArtifact.from_dict(artifact.to_dict())
    row = _typed_task_record(db, "task_artifacts", validated)
    return _artifact_record(row, store)


def _require_task_step_position(store, task_id, step_position):
    if step_position is None:
        return
    if type(step_position) is not int or step_position < 0:
        raise ValueError("step_position must be a nonnegative integer")
    if not any(item["position"] == step_position for item in get_steps(store, task_id)):
        raise ValueError("Task step not found")


def record_task_evidence(store, evidence, *, agent_id=None, lease_token=None):
    validated = TaskEvidence.from_dict(evidence.to_dict()) if isinstance(evidence, TaskEvidence) else TaskEvidence.from_dict(evidence)
    _validate_engineering_lease(agent_id, lease_token)
    if lease_token is not None and validated.agent_id != agent_id.strip():
        raise ValueError("Evidence agent_id must match the active lease owner")
    if store.get_task(validated.task_id) is None:
        raise ValueError("Task not found")
    _require_task_step_position(store, validated.task_id, validated.step_position)
    with store._session() as db:
        _initialize(db)
        if lease_token is not None:
            _require_active_lease(db, store, validated.task_id, agent_id.strip(), lease_token)
        return _insert_task_evidence(db, validated)


def get_task_evidence(store, task_id, *, step_position=None):
    if store.get_task(task_id) is None:
        raise ValueError("Task not found")
    if step_position is not None and (type(step_position) is not int or step_position < 0):
        raise ValueError("step_position must be a nonnegative integer")
    with store._session() as db:
        _initialize(db)
        rows = db.execute(
            "SELECT * FROM task_evidence WHERE task_id=? ORDER BY id", (task_id,)
        ).fetchall()
    records = [_evidence_record(row) for row in rows]
    if step_position is not None:
        records = [item for item in records if item["evidence"].step_position == step_position]
    return records


def record_task_artifact(store, artifact, *, agent_id=None, lease_token=None):
    validated = TaskArtifact.from_dict(artifact.to_dict()) if isinstance(artifact, TaskArtifact) else TaskArtifact.from_dict(artifact)
    _validate_engineering_lease(agent_id, lease_token)
    if lease_token is not None and validated.agent_id != agent_id.strip():
        raise ValueError("Artifact agent_id must match the active lease owner")
    if store.get_task(validated.task_id) is None:
        raise ValueError("Task not found")
    _require_task_step_position(store, validated.task_id, validated.step_position)
    with store._session() as db:
        _initialize(db)
        if lease_token is not None:
            _require_active_lease(db, store, validated.task_id, agent_id.strip(), lease_token)
        return _insert_task_artifact(db, validated, store)


def get_task_artifacts(store, task_id, *, step_position=None):
    if store.get_task(task_id) is None:
        raise ValueError("Task not found")
    if step_position is not None and (type(step_position) is not int or step_position < 0):
        raise ValueError("step_position must be a nonnegative integer")
    with store._session() as db:
        _initialize(db)
        rows = db.execute(
            "SELECT * FROM task_artifacts WHERE task_id=? ORDER BY id", (task_id,)
        ).fetchall()
    records = [_artifact_record(row, store) for row in rows]
    if step_position is not None:
        records = [item for item in records if item["artifact"].step_position == step_position]
    return records


def redact_sensitive_text(value):
    """Redact common credential assignments and bearer/private-key material."""
    if not isinstance(value, str):
        return str(value)
    value = re.sub(
        r"""(?i)(["']?(?:[A-Z0-9_]*(?:API[_-]?KEY|TOKEN|SECRET|PASSWORD|PASSWD|"""
        r"""PRIVATE[_-]?KEY|DATABASE_URL|DB_URL)[A-Z0-9_]*|AUTHORIZATION)["']?\s*:\s*)"""
        r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^,}\r\n]+)""",
        r'\1"[REDACTED]"',
        value,
    )
    value = re.sub(
        r"(?im)^([+\-]?\s*[^:\r\n]*?(?:API[_-]?KEY|TOKEN|SECRET|PASSWORD|PASSWD|"
        r"PRIVATE[_-]?KEY|DATABASE_URL|DB_URL|AUTHORIZATION)[^:\r\n]*[:=]\s*)[^\r\n]+",
        r"\1[REDACTED]",
        value,
    )
    value = re.sub(
        r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/=-]+",
        r"\1[REDACTED]",
        value,
    )
    value = re.sub(
        r"(?is)-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----",
        "[REDACTED PRIVATE KEY]",
        value,
    )
    return value


_SENSITIVE_KEY_RE = re.compile(
    r"API[_-]?KEY|TOKEN|SECRET|PASSWORD|PASSWD|PRIVATE[_-]?KEY|DATABASE_URL|DB_URL|AUTHORIZATION",
    re.IGNORECASE,
)


def redact_sensitive_data(value):
    """Recursively redact credential-like mapping keys and sensitive string values."""
    if isinstance(value, dict):
        return {
            key: "[REDACTED]" if _SENSITIVE_KEY_RE.search(str(key))
            else redact_sensitive_data(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_sensitive_data(item) for item in value]
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return redact_sensitive_text(value)
        if isinstance(parsed, (dict, list)):
            return json.dumps(redact_sensitive_data(parsed), ensure_ascii=False)
        return redact_sensitive_text(value)
    return value


def prepare_task_artifact(
    store, task_id, agent_id, step_position, content, *,
    kind="agent_output", media_type="text/markdown",
):
    """Write an immutable content-addressed task artifact and return its typed reference."""
    if store.get_task(task_id) is None:
        raise ValueError("Task not found")
    if not isinstance(agent_id, str) or not agent_id.strip() or len(agent_id) > 128:
        raise ValueError("agent_id must contain 1 to 128 characters")
    if type(step_position) is not int or step_position < 0:
        raise ValueError("step_position must be a nonnegative integer")
    _require_task_step_position(store, task_id, step_position)
    if not isinstance(kind, str) or kind not in {"agent_output", "review_report", "file", "diff", "test_report", "log"}:
        raise ValueError("Invalid task artifact kind")
    if not isinstance(media_type, str) or not media_type.strip() or len(media_type) > 120:
        raise ValueError("media_type must contain 1 to 120 characters")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Artifact content must be a nonempty string")
    content = redact_sensitive_text(content)
    payload = content.encode("utf-8")
    if len(payload) > 50 * 1024 * 1024:
        raise ValueError("Artifact content exceeds 50 MiB")
    digest = hashlib.sha256(payload).hexdigest()
    owner_key = hashlib.sha256(str(store.owner_id or "").encode("utf-8")).hexdigest()[:20]
    task_key = hashlib.sha256(task_id.encode("utf-8")).hexdigest()[:20]
    parent = Path(store.path).expanduser().resolve().parent
    root_candidate = parent / "task_artifacts"
    if root_candidate.is_symlink():
        raise ValueError("Task artifact directory must not be a symbolic link")
    root = root_candidate.resolve()
    root.relative_to(parent)
    directory = (root / owner_key / task_key).resolve()
    directory.relative_to(root)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"step-{step_position:04d}-{digest}.md"
    if target.is_symlink():
        raise ValueError("Task artifact target must not be a symbolic link")
    created = False
    if target.exists():
        existing = target.read_bytes()
        if len(existing) != len(payload) or hashlib.sha256(existing).hexdigest() != digest:
            raise RuntimeError("Existing content-addressed artifact failed integrity verification")
    else:
        temporary = directory / f".{digest}.{uuid.uuid4().hex}.tmp"
        try:
            temporary.write_bytes(payload)
            os.replace(temporary, target)
            created = True
        finally:
            temporary.unlink(missing_ok=True)
    try:
        return TaskArtifact.from_dict({
            "schema_version": 1,
            "task_id": task_id,
            "agent_id": agent_id,
            "kind": kind,
            "uri": target.as_uri(),
            "content_hash": digest,
            "size_bytes": len(payload),
            "media_type": media_type,
            "step_position": step_position,
        })
    except Exception:
        if created:
            target.unlink(missing_ok=True)
        raise


def discard_unreferenced_task_artifact(store, artifact):
    """Remove a staged artifact only when no durable metadata references its file."""
    if not isinstance(artifact, TaskArtifact):
        return False
    try:
        validated = TaskArtifact.from_dict(artifact.to_dict())
        if store.get_task(validated.task_id) is None:
            return False
        with store._session() as db:
            _initialize(db)
            rows = db.execute(
                "SELECT payload, payload_hash FROM task_artifacts WHERE task_id=?",
                (validated.task_id,),
            ).fetchall()
        for row in rows:
            existing = TaskArtifact.from_dict(_verified_payload(row, "artifact"))
            if existing.uri == validated.uri and existing.content_hash == validated.content_hash:
                return False
        parsed = urlsplit(validated.uri)
        if parsed.scheme != "file" or parsed.netloc:
            return False
        candidate = Path(url2pathname(unquote(parsed.path)))
        if candidate.is_symlink():
            return False
        parent = Path(store.path).expanduser().resolve().parent
        root_candidate = parent / "task_artifacts"
        if root_candidate.is_symlink():
            return False
        root = root_candidate.resolve()
        target = candidate.resolve()
        target.relative_to(root)
        if not target.is_file():
            return False
        content = target.read_bytes()
        if len(content) != validated.size_bytes or hashlib.sha256(content).hexdigest() != validated.content_hash:
            return False
        target.unlink()
        return True
    except (OSError, TypeError, ValueError, sqlite3.Error):
        return False


def get_steps(store, task_id):
    if store.get_task(task_id) is None:
        raise ValueError("Task not found")
    with store._session() as db:
        _initialize(db)
        rows = db.execute("SELECT * FROM task_steps WHERE task_id=? ORDER BY position",
                          (task_id,)).fetchall()
    return [dict(row) for row in rows]


def resolve_step(store, task_id, position, *, completed, result=None):
    """Record a reviewed outcome or explicitly allow a step to be retried."""
    get_steps(store, task_id)
    if not isinstance(completed, bool):
        raise TypeError("completed must be a boolean")
    encoded = json.dumps(result, ensure_ascii=False) if completed else None
    with store._session() as db:
        changed = db.execute(
            "UPDATE task_steps SET status=?, result=? WHERE task_id=? AND position=? "
            "AND status='blocked'",
            ("completed" if completed else "pending", encoded, task_id, position),
        )
        if changed.rowcount != 1:
            raise ValueError("Step does not require resolution")
        remaining = db.execute(
            "SELECT 1 FROM task_steps WHERE task_id=? AND status!='completed' LIMIT 1",
            (task_id,),
        ).fetchone()
        next_status = "pending" if remaining is not None else "completed"
        db.execute(
            "UPDATE tasks SET status=?, updated_at=?, completed_at=? "
            "WHERE id=? AND owner_id IS ? AND status IN ('running', 'blocked')",
            (next_status, store._now(), store._now() if next_status == "completed" else None,
             task_id, store.owner_id),
        )


def _lease_time(now=None):
    value = time.time() if now is None else now
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("now must be a numeric Unix timestamp")
    timestamp = float(value)
    if not math.isfinite(timestamp):
        raise ValueError("now must be a finite Unix timestamp")
    return timestamp


def _validate_lease_request(agent_id, lease_seconds):
    if not isinstance(agent_id, str) or not agent_id.strip() or len(agent_id.strip()) > 120:
        raise ValueError("agent_id must contain 1 to 120 characters")
    if (
        isinstance(lease_seconds, bool)
        or not isinstance(lease_seconds, (int, float))
        or not 1 <= lease_seconds <= 3600
    ):
        raise ValueError("lease_seconds must be between 1 and 3600")
    return agent_id.strip(), float(lease_seconds)


def _require_active_lease(db, store, task_id, agent_id, lease_token, now=None):
    current = _lease_time(now)
    row = db.execute(
        "SELECT 1 FROM task_leases WHERE task_id=? AND owner_id IS ? "
        "AND agent_id=? AND lease_token=? AND expires_at>?",
        (task_id, store.owner_id, agent_id, lease_token, current),
    ).fetchone()
    if row is None:
        raise ValueError("Task lease is missing, expired, or no longer owned by this agent")


def claim_task(store, task_id, agent_id, *, lease_seconds=60, now=None):
    """Atomically acquire one task; expired leases are blocked for explicit review, never stolen."""
    agent_id, lease_seconds = _validate_lease_request(agent_id, lease_seconds)
    current = _lease_time(now)
    token = uuid.uuid4().hex
    expired = False
    with store._session() as db:
        _initialize(db)
        db.execute("BEGIN IMMEDIATE")
        task = db.execute(
            "SELECT status FROM tasks WHERE id=? AND owner_id IS ?",
            (task_id, store.owner_id),
        ).fetchone()
        if task is None:
            raise ValueError("Task not found")
        existing = db.execute(
            "SELECT agent_id, expires_at FROM task_leases "
            "WHERE task_id=? AND owner_id IS ?",
            (task_id, store.owner_id),
        ).fetchone()
        if existing is not None and existing["expires_at"] <= current:
            db.execute(
                "UPDATE tasks SET status='blocked', updated_at=?, completed_at=NULL "
                "WHERE id=? AND owner_id IS ? AND status IN ('running', 'pending')",
                (store._now(), task_id, store.owner_id),
            )
            db.execute(
                "UPDATE task_steps SET status='blocked' "
                "WHERE task_id=? AND status IN ('running', 'pending')",
                (task_id,),
            )
            db.execute(
                "DELETE FROM task_leases WHERE task_id=? AND owner_id IS ?",
                (task_id, store.owner_id),
            )
            expired = True
        elif existing is not None:
            raise ValueError("Task is already leased by an active agent")
        elif task["status"] == "running":
            db.execute(
                "UPDATE tasks SET status='blocked', updated_at=?, completed_at=NULL "
                "WHERE id=? AND owner_id IS ? AND status IN ('running', 'pending')",
                (store._now(), task_id, store.owner_id),
            )
            db.execute(
                "UPDATE task_steps SET status='blocked' "
                "WHERE task_id=? AND status IN ('running', 'pending')",
                (task_id,),
            )
            expired = True
        elif task["status"] != "pending":
            raise ValueError("Task is not eligible for claiming")
        else:
            inserted = db.execute(
                "INSERT INTO task_leases(task_id, owner_id, agent_id, lease_token, "
                "heartbeat_at, expires_at) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(task_id) DO NOTHING",
                (task_id, store.owner_id, agent_id, token, current, current + lease_seconds),
            )
            if inserted.rowcount != 1:
                raise ValueError("Task was claimed concurrently")
            db.execute(
                "UPDATE tasks SET status='running', updated_at=?, completed_at=NULL "
                "WHERE id=? AND owner_id IS ?",
                (store._now(), task_id, store.owner_id),
            )
    if expired:
        raise ValueError("Expired or missing task lease was recovered; task requires review before retry")
    return {
        "task_id": task_id,
        "owner_id": store.owner_id,
        "agent_id": agent_id,
        "lease_token": token,
        "heartbeat_at": current,
        "expires_at": current + lease_seconds,
    }


def heartbeat_task(store, task_id, agent_id, lease_token, *, lease_seconds=60, now=None):
    """Extend only a live lease owned by the exact agent and fencing token."""
    agent_id, lease_seconds = _validate_lease_request(agent_id, lease_seconds)
    if not isinstance(lease_token, str) or not lease_token:
        raise ValueError("lease_token is required")
    current = _lease_time(now)
    with store._session() as db:
        _initialize(db)
        changed = db.execute(
            "UPDATE task_leases SET heartbeat_at=?, expires_at=? "
            "WHERE task_id=? AND owner_id IS ? AND agent_id=? AND lease_token=? "
            "AND expires_at>?",
            (current, current + lease_seconds, task_id, store.owner_id,
             agent_id, lease_token, current),
        )
        if changed.rowcount != 1:
            raise ValueError("Task lease is missing, expired, or no longer owned by this agent")
    return {
        "task_id": task_id,
        "owner_id": store.owner_id,
        "agent_id": agent_id,
        "lease_token": lease_token,
        "heartbeat_at": current,
        "expires_at": current + lease_seconds,
    }


def get_task_lease(store, task_id, *, now=None):
    """Read lease ownership without exposing another profile's task metadata."""
    current = _lease_time(now)
    with store._session() as db:
        _initialize(db)
        row = db.execute(
            "SELECT task_id, owner_id, agent_id, lease_token, heartbeat_at, expires_at "
            "FROM task_leases WHERE task_id=? AND owner_id IS ?",
            (task_id, store.owner_id),
        ).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["expired"] = result["expires_at"] <= current
    return result


def release_task(store, task_id, agent_id, lease_token, *, status="blocked", now=None):
    """Release a live lease and leave the task in a safe, explicit state."""
    if status not in {"blocked", "completed"}:
        raise ValueError("release status must be blocked or completed")
    if not isinstance(agent_id, str) or not agent_id.strip():
        raise ValueError("agent_id is required")
    if not isinstance(lease_token, str) or not lease_token:
        raise ValueError("lease_token is required")
    current = _lease_time(now)
    with store._session() as db:
        _initialize(db)
        db.execute("BEGIN IMMEDIATE")
        lease = db.execute(
            "SELECT 1 FROM task_leases WHERE task_id=? AND owner_id IS ? "
            "AND agent_id=? AND lease_token=? AND expires_at>?",
            (task_id, store.owner_id, agent_id.strip(), lease_token, current),
        ).fetchone()
        if lease is None:
            return False
        if status == "completed":
            unfinished = db.execute(
                "SELECT 1 FROM task_steps WHERE task_id=? AND status!='completed' LIMIT 1",
                (task_id,),
            ).fetchone()
            if unfinished is not None:
                raise ValueError("Cannot complete a task with unfinished steps")
        changed = db.execute(
            "UPDATE tasks SET status=?, updated_at=?, completed_at=? "
            "WHERE id=? AND owner_id IS ? AND status='running'",
            (status, store._now(), store._now() if status == "completed" else None,
             task_id, store.owner_id),
        )
        if changed.rowcount != 1:
            return False
        if status != "completed":
            db.execute(
                "UPDATE task_steps SET status='blocked' "
                "WHERE task_id=? AND status IN ('running', 'pending')",
                (task_id,),
            )
        db.execute(
            "DELETE FROM task_leases WHERE task_id=? AND owner_id IS ? "
            "AND agent_id=? AND lease_token=?",
            (task_id, store.owner_id, agent_id.strip(), lease_token),
        )
    return True



class TaskLeaseHeartbeat:
    """Maintain a task lease during a long synchronous agent operation."""

    def __init__(self, store, task_id, agent_id, lease_token, *, lease_seconds=300):
        self.store = store
        self.task_id = task_id
        self.agent_id, self.lease_seconds = _validate_lease_request(agent_id, lease_seconds)
        if not isinstance(lease_token, str) or not lease_token:
            raise ValueError("lease_token is required")
        self.lease_token = lease_token
        self._stop = threading.Event()
        self._thread = None
        self._error = None
        self._interval = max(0.25, min(self.lease_seconds / 3, 20.0))

    def __enter__(self):
        self._thread = threading.Thread(
            target=self._run, name="boboai-task-heartbeat", daemon=True
        )
        self._thread.start()
        return self

    def _run(self):
        while not self._stop.wait(self._interval):
            try:
                heartbeat_task(
                    self.store, self.task_id, self.agent_id, self.lease_token,
                    lease_seconds=self.lease_seconds,
                )
            except (TypeError, ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
                self._error = exc
                return

    def check(self):
        if self._error is not None:
            raise ValueError(
                "Task heartbeat failed; execution ownership is no longer trusted"
            ) from self._error

    def __exit__(self, exc_type, exc_value, traceback):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        if exc_type is None:
            self.check()
        return False


def recover_expired_leases(store, *, now=None, limit=100):
    """Block expired in-flight tasks and steps; never replay ambiguous side effects."""
    current = _lease_time(now)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500")
    recovered = []
    with store._session() as db:
        _initialize(db)
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(
            "SELECT task_id, agent_id, expires_at FROM task_leases "
            "WHERE owner_id IS ? AND expires_at<=? ORDER BY expires_at LIMIT ?",
            (store.owner_id, current, limit),
        ).fetchall()
        for row in rows:
            task_id = row["task_id"]
            db.execute(
                "UPDATE tasks SET status='blocked', updated_at=?, completed_at=NULL "
                "WHERE id=? AND owner_id IS ? AND status IN ('running', 'pending')",
                (store._now(), task_id, store.owner_id),
            )
            db.execute(
                "UPDATE task_steps SET status='blocked' "
                "WHERE task_id=? AND status IN ('running', 'pending')",
                (task_id,),
            )
            db.execute(
                "DELETE FROM task_leases WHERE task_id=? AND owner_id IS ? AND expires_at<=?",
                (task_id, store.owner_id, current),
            )
            recovered.append({
                "task_id": task_id,
                "agent_id": row["agent_id"],
                "expired_at": row["expires_at"],
                "status": "blocked",
            })
    return recovered


def run_next(
    store, task_id, execute, verify, agent_result_factory=None, *,
    evidence_factory=None, artifact_factory=None, agent_id=None, lease_token=None,
):
    """Run one step and atomically persist its verified agent result when supplied."""
    if (lease_token is not None and (not isinstance(agent_id, str) or not agent_id.strip())):
        raise ValueError("agent_id is required when lease_token is supplied")
    if agent_id is not None and lease_token is None:
        raise ValueError("lease_token is required when agent_id is supplied")
    steps = get_steps(store, task_id)
    step = next((item for item in steps if item["status"] != "completed"), None)
    if step is None:
        return False
    if step["status"] != "pending":
        raise ValueError("Previous step requires review before continuing")
    with store._session() as db:
        if lease_token is not None:
            _require_active_lease(db, store, task_id, agent_id.strip(), lease_token)
        changed = db.execute("UPDATE task_steps SET status='running' WHERE task_id=? "
                             "AND position=? AND status='pending'", (task_id, step["position"]))
        if changed.rowcount != 1:
            raise ValueError("Step already started")
    evidence_records = []
    artifact_records = []
    try:
        result = execute(step["instruction"])
        encoded = json.dumps(result, ensure_ascii=False)
        if not verify(step["instruction"], result):
            raise ValueError("Step verification failed")
        agent_result = None
        if agent_result_factory is not None:
            agent_result = agent_result_factory(step["instruction"], result)
            if not isinstance(agent_result, AgentResult):
                raise TypeError("agent_result_factory must return an AgentResult")
            agent_result = AgentResult.from_dict(agent_result.to_dict())
            if (
                agent_result.task_id != task_id
                or agent_result.status != "success"
                or (
                    agent_result.step_position is not None
                    and agent_result.step_position != step["position"]
                )
            ):
                raise ValueError("Agent result does not match the completed task step")
        evidence_records = evidence_factory(step["instruction"], result) if evidence_factory else []
        artifact_records = artifact_factory(step["instruction"], result) if artifact_factory else []
        if not isinstance(evidence_records, (list, tuple)) or len(evidence_records) > 20:
            raise ValueError("evidence_factory must return at most 20 records")
        if not isinstance(artifact_records, (list, tuple)) or len(artifact_records) > 20:
            raise ValueError("artifact_factory must return at most 20 records")
        if (evidence_records or artifact_records) and agent_result is None:
            raise ValueError("Evidence and artifacts require a verified AgentResult")
        for record in evidence_records:
            if not isinstance(record, TaskEvidence):
                raise TypeError("evidence_factory must return TaskEvidence records")
            record = TaskEvidence.from_dict(record.to_dict())
            if (
                record.task_id != task_id
                or record.agent_id != agent_result.agent_id
                or record.step_position != step["position"]
            ):
                raise ValueError("Task evidence does not match the completed step")
        evidence_records = [TaskEvidence.from_dict(item.to_dict()) for item in evidence_records]
        for record in artifact_records:
            if not isinstance(record, TaskArtifact):
                raise TypeError("artifact_factory must return TaskArtifact records")
            record = TaskArtifact.from_dict(record.to_dict())
            if (
                record.task_id != task_id
                or record.agent_id != agent_result.agent_id
                or record.step_position != step["position"]
            ):
                raise ValueError("Task artifact does not match the completed step")
        artifact_records = [TaskArtifact.from_dict(item.to_dict()) for item in artifact_records]
    except Exception:
        for artifact in artifact_records:
            discard_unreferenced_task_artifact(store, artifact)
        with store._session() as db:
            if lease_token is not None:
                _require_active_lease(db, store, task_id, agent_id.strip(), lease_token)
            db.execute(
                "UPDATE task_steps SET status='blocked' "
                "WHERE task_id=? AND position=? AND status='running'",
                (task_id, step["position"]),
            )
        raise
    try:
        with store._session() as db:
            if lease_token is not None:
                _require_active_lease(db, store, task_id, agent_id.strip(), lease_token)
            if agent_result is not None:
                _initialize(db)
                _insert_agent_result(db, agent_result)
                for evidence in evidence_records:
                    _insert_task_evidence(db, evidence)
                for artifact in artifact_records:
                    _insert_task_artifact(db, artifact, store)
            changed = db.execute(
                "UPDATE task_steps SET status='completed', result=? "
                "WHERE task_id=? AND position=? AND status='running'",
                (encoded, task_id, step["position"]),
            )
            if changed.rowcount != 1:
                raise ValueError("Step state changed before completion")
    except Exception:
        for artifact in artifact_records:
            discard_unreferenced_task_artifact(store, artifact)
        with store._session() as db:
            if lease_token is not None:
                _require_active_lease(db, store, task_id, agent_id.strip(), lease_token)
            db.execute(
                "UPDATE task_steps SET status='blocked' "
                "WHERE task_id=? AND position=? AND status='running'",
                (task_id, step["position"]),
            )
        raise
    return True

def begin_engineering_task(store, conversation_id, message, project=None):
    """Persist a coding turn and recover interrupted turns from the same conversation."""
    if not isinstance(conversation_id, str) or not conversation_id.strip():
        raise ValueError("A conversation ID is required")
    if not isinstance(message, str) or not message.strip():
        raise ValueError("An engineering request is required")
    if project is not None and (
        not isinstance(project, str) or not project.strip() or len(project) > 120
    ):
        raise ValueError("Project must be a nonempty string of at most 120 characters")
    marker = f"conversation_id={conversation_id}"
    previous = [
        task for task in store.list_tasks(limit=500)
        if marker in task.description and task.status in {"running", "blocked"}
    ]
    recovered = []
    for task in previous[:3]:
        if task.status == "running":
            lease = get_task_lease(store, task.id)
            if lease is not None and not lease["expired"]:
                continue
            if lease is not None:
                recover_expired_leases(store, limit=100)
            else:
                # Legacy running work has no fencing record; block it before reuse.
                with store._session() as db:
                    _initialize(db)
                    db.execute(
                        "UPDATE task_steps SET status='blocked' "
                        "WHERE task_id=? AND status IN ('running', 'pending')",
                        (task.id,),
                    )
                store.update_task(task.id, status="blocked")
        recovered.append({
            "id": task.id,
            "title": task.title,
            "status": "blocked",
            "steps": get_steps(store, task.id),
        })

    task = store.create_task(
        message.strip()[:120],
        f"{marker}\nprocess_instance={_PROCESS_INSTANCE}\n{message.strip()}",
        project=project,
    )
    set_steps(store, task.id, [message.strip()])
    claim_task(
        store, task.id, f"engineering:{_PROCESS_INSTANCE[:12]}", lease_seconds=300
    )
    with store._session() as db:
        _initialize(db)
        changed = db.execute(
            "UPDATE task_steps SET status='running' "
            "WHERE task_id=? AND position=0 AND status='pending'",
            (task.id,),
        )
        if changed.rowcount != 1:
            raise RuntimeError("Could not start the engineering task")
    return task, recovered


def _engineering_result(reply, tool_events):
    """Build a bounded, JSON-safe checkpoint for an engineering turn."""
    if not isinstance(reply, str):
        reply = str(reply)
    if not isinstance(tool_events, list):
        tool_events = []
    safe_events = []
    for event in tool_events[:20]:
        if not isinstance(event, dict):
            continue
        safe = {
            key: redact_sensitive_text(str(event[key]))[:1000]
            for key in ("tool", "status", "execution", "error", "detail")
            if key in event
        }
        if "result" in event:
            safe_result = redact_sensitive_data(event["result"])
            serialized = json.dumps(safe_result, ensure_ascii=False, default=str)
            safe["result_summary"] = redact_sensitive_text(serialized)[:600]
        safe_events.append(safe)
    return json.dumps(
        {"reply": reply[:8000], "tool_events": safe_events},
        ensure_ascii=False,
    )


def _validate_engineering_lease(agent_id, lease_token):
    if (agent_id is None) != (lease_token is None):
        raise ValueError("agent_id and lease_token must be supplied together")
    if lease_token is not None and (
        not isinstance(agent_id, str) or not agent_id.strip()
        or not isinstance(lease_token, str) or not lease_token
    ):
        raise ValueError("A valid agent_id and lease_token are required")


def record_engineering_progress(
    store, task_id, reply, tool_events, *, agent_id=None, lease_token=None
):
    """Checkpoint progress only while the caller still owns the engineering lease."""
    _validate_engineering_lease(agent_id, lease_token)
    result = _engineering_result(reply, tool_events)
    with store._session() as db:
        _initialize(db)
        if lease_token is not None:
            _require_active_lease(db, store, task_id, agent_id.strip(), lease_token)
        changed = db.execute(
            "UPDATE task_steps SET result=? "
            "WHERE task_id=? AND position=0 AND status='running'",
            (result, task_id),
        )
        if changed.rowcount != 1:
            raise ValueError("Engineering task is not running")
    if lease_token is not None:
        heartbeat_task(store, task_id, agent_id, lease_token, lease_seconds=300)
    return get_steps(store, task_id)


def _engineering_checks_failed(tool_events):
    events = tool_events if isinstance(tool_events, list) else []
    latest_diff = None
    checks = {}
    latest_review = None
    for event in events:
        if not isinstance(event, dict):
            continue
        result = event.get("result") if isinstance(event.get("result"), dict) else {}
        if event.get("tool") == "git_diff" and event.get("status") != "deduplicated":
            latest_diff = (event, result)
        elif event.get("tool") == "run_project_check":
            if event.get("status") == "deduplicated":
                continue
            check_name = str(result.get("check") or "unknown")
            checks[check_name] = (event, result)
        elif event.get("tool") == "independent_review" and event.get("status") != "skipped":
            latest_review = (event, result)

    if latest_diff is not None:
        diff_event, diff_result = latest_diff
        if (
            diff_event.get("status") != "completed"
            or not isinstance(diff_result.get("diff"), str)
        ):
            return True
        has_diff = bool(diff_result["diff"].strip())
    else:
        has_diff = False
    if any(
        event.get("status") != "completed"
        or result.get("status") != "passed"
        or result.get("return_code") != 0
        for event, result in checks.values()
    ):
        return True
    if has_diff and not checks:
        return True
    if latest_review is not None:
        event, result = latest_review
        if (
            event.get("status") != "completed"
            or result.get("status") != "passed"
            or result.get("decision") != "approve"
        ):
            return True
    elif has_diff:
        return True
    return False


def _persist_engineering_diff_evidence(
    store, task_id, tool_events, *, agent_id=None, lease_token=None
):
    """Create per-file provenance records from captured Git diff sections."""
    owner_agent = agent_id or "coder"
    records = []
    for event in (tool_events if isinstance(tool_events, list) else [])[:20]:
        if not isinstance(event, dict) or event.get("tool") != "git_diff":
            continue
        result = event.get("result")
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("diff"), str)
            or result.get("truncated")
        ):
            continue
        file_hashes = result.get("file_hashes")
        if not isinstance(file_hashes, dict):
            file_hashes = {}
        sections = re.split(r"(?m)(?=^diff --git )", result["diff"])
        for section in sections:
            match = re.search(r"(?m)^\+\+\+ b/(.+)$", section)
            if match is not None and match.group(1) != "/dev/null":
                file_path = match.group(1).strip().strip('"')
            else:
                deleted = re.search(r"(?m)^--- a/(.+)$", section)
                if deleted is None:
                    continue
                file_path = deleted.group(1).strip().strip('"')
            if not file_path or file_path.startswith(("../", "/")):
                continue
            evidence = TaskEvidence.from_dict({
                "schema_version": 1,
                "task_id": task_id,
                "agent_id": owner_agent,
                "kind": "file",
                "uri": "repo://" + file_path,
                "title": file_path,
                "content_hash": file_hashes.get(file_path) or hashlib.sha256(
                    redact_sensitive_text(section).encode("utf-8")
                ).hexdigest(),
                "source_revision": result.get("head_sha"),
                "step_position": 0,
            })
            record_task_evidence(
                store, evidence, agent_id=agent_id, lease_token=lease_token
            )
            records.append(evidence)
            if len(records) >= 20:
                return records
    return records


def _persist_engineering_tool_artifacts(
    store, task_id, tool_events, *, agent_id=None, lease_token=None
):
    """Persist full test reports and Git diffs before the compact chat checkpoint."""
    owner_agent = agent_id or "coder"
    artifacts = []
    for event in (tool_events if isinstance(tool_events, list) else [])[:20]:
        if not isinstance(event, dict):
            continue
        tool = event.get("tool")
        result = event.get("result")
        if not isinstance(result, dict):
            continue
        result = redact_sensitive_data(result)
        if tool == "run_project_check" and isinstance(result.get("check"), str):
            check = result["check"]
            report = (
                f"# Project check: {check.upper()}\n\n"
                f"- Status: {result.get('status', 'unknown')}\n"
                f"- Command: {result.get('command', 'not reported')}\n"
                f"- Project: {result.get('path', 'unknown')}\n"
                f"- Exit code: {result.get('return_code')}\n"
                f"- Duration: {result.get('duration_ms', 'unknown')} ms\n"
                f"- Timeout: {result.get('timeout_seconds', 'unknown')} seconds\n\n"
                f"## stdout\n\n{result.get('stdout', '')}\n\n"
                f"## stderr\n\n{result.get('stderr', '')}\n"
            )
            kind = "test_report"
        elif tool == "git_diff" and isinstance(result.get("diff"), str) and result["diff"].strip():
            report = (
                f"# Git diff\n\nRepository: {result.get('repository', 'unknown')}\n\n"
                f"Truncated: {bool(result.get('truncated', False))}\n\n"
                f"Diff output:\n\n{result['diff']}\n"
            )
            kind = "diff"
        elif tool == "independent_review" and event.get("status") != "skipped":
            report = "# Independent review\n\n" + json.dumps(
                result, ensure_ascii=False, indent=2
            )
            kind = "review_report"
        else:
            continue
        artifact = prepare_task_artifact(
            store, task_id, owner_agent, 0, report,
            kind=kind, media_type="text/markdown",
        )
        try:
            record_task_artifact(
                store, artifact, agent_id=agent_id, lease_token=lease_token
            )
        except Exception:
            discard_unreferenced_task_artifact(store, artifact)
            raise
        artifacts.append(artifact)
    return artifacts


def finish_engineering_task(
    store, task_id, reply, tool_events, *, failed=False, agent_id=None, lease_token=None
):
    """Atomically persist the outcome and release the caller's engineering lease."""
    _validate_engineering_lease(agent_id, lease_token)
    result = _engineering_result(reply, tool_events)
    failed = failed or _engineering_checks_failed(tool_events)
    status = "blocked" if failed else "completed"
    _persist_engineering_tool_artifacts(
        store, task_id, tool_events, agent_id=agent_id, lease_token=lease_token
    )
    _persist_engineering_diff_evidence(
        store, task_id, tool_events, agent_id=agent_id, lease_token=lease_token
    )
    with store._session() as db:
        _initialize(db)
        if lease_token is not None:
            _require_active_lease(db, store, task_id, agent_id.strip(), lease_token)
        changed = db.execute(
            "UPDATE task_steps SET status=?, result=? "
            "WHERE task_id=? AND position=0 AND status='running'",
            (status, result, task_id),
        )
        if changed.rowcount != 1:
            raise ValueError("Engineering task is not running")
        if lease_token is not None:
            task_changed = db.execute(
                "UPDATE tasks SET status=?, updated_at=?, completed_at=? "
                "WHERE id=? AND owner_id IS ? AND status='running'",
                (status, store._now(), store._now() if status == "completed" else None,
                 task_id, store.owner_id),
            )
            if task_changed.rowcount != 1:
                raise ValueError("Engineering task state changed before completion")
            db.execute(
                "DELETE FROM task_leases WHERE task_id=? AND owner_id IS ? "
                "AND agent_id=? AND lease_token=?",
                (task_id, store.owner_id, agent_id.strip(), lease_token),
            )
    if lease_token is None:
        task = store.update_task(task_id, status=status)
        if task is None:
            raise ValueError("Engineering task not found")
    return get_steps(store, task_id)


def engineering_recovery_context(recovered):
    """Format bounded, factual recovery notes for the next model turn."""
    if not recovered:
        return ""
    sections = [
        ("\nПредыдущие инженерные сессии этого разговора были прерваны и сохранены "
         "как заблокированные задачи. Это контекст восстановления, не доказательство "
         "выполнения изменений. Сначала проверь фактическое состояние файлов и Git; "
         "не повторяй побочные действия вслепую.\n")
    ]
    for task in recovered:
        sections.append(f"Задача {task['id']} ({task['status']}): {task['title']}\n")
        for step in task["steps"]:
            sections.append(
                f"- Шаг {step['position']}: {step['instruction']} "
                f"[{step['status']}]\n"
            )
            if step.get("result"):
                sections.append(f"  Результат: {step['result'][:2000]}\n")
    return "".join(sections)[:8000]

