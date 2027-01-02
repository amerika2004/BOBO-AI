"""SQLite storage for conversation, user, project, knowledge, and task memory."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

MEMORY_KINDS = {"long_term", "project", "knowledge", "experience"}
TASK_STATUSES = {"pending", "running", "blocked", "completed", "cancelled"}
_UNSET = object()


class MemoryValidationError(ValueError):
    """A memory or task has invalid fields."""


@dataclass(frozen=True, slots=True)
class MemoryItem:
    id: int
    kind: str
    title: str
    content: str
    project: str | None
    source: str | None
    confidence: float
    tags: tuple[str, ...]
    created_at: str
    updated_at: str
    archived_at: str | None = None


@dataclass(frozen=True, slots=True)
class TaskItem:
    id: str
    title: str
    description: str
    project: str | None
    status: str
    created_at: str
    updated_at: str
    completed_at: str | None


class MemoryStore:
    """Small SQLite-backed store with explicit source metadata and CRUD methods."""

    def __init__(self, path: str | Path, *, owner_id: str | None = None) -> None:
        self.path = Path(path).expanduser().resolve()
        self.owner_id = owner_id
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.create_function("casefold", 1, lambda value: (value or "").casefold(), deterministic=True)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat(timespec="seconds")

    def _initialize(self) -> None:
        with self._session() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT,
                    project TEXT,
                    started_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    ended_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_conversations_open
                    ON conversations(ended_at, updated_at);

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                    content TEXT NOT NULL CHECK(length(trim(content)) > 0),
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_conversation
                    ON messages(conversation_id, id);

                CREATE TABLE IF NOT EXISTS conversation_records (
                    message_id INTEGER PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    owner_id TEXT,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_id TEXT,
                    kind TEXT NOT NULL CHECK(kind IN
                        ('long_term', 'project', 'knowledge', 'experience')),
                    title TEXT NOT NULL CHECK(length(trim(title)) > 0),
                    content TEXT NOT NULL CHECK(length(trim(content)) > 0),
                    project TEXT,
                    source TEXT,
                    confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
                    tags TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_memories_kind_project
                    ON memories(kind, project, updated_at);

                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT,
                    title TEXT NOT NULL CHECK(length(trim(title)) > 0),
                    description TEXT NOT NULL DEFAULT '',
                    project TEXT,
                    status TEXT NOT NULL CHECK(status IN
                        ('pending', 'running', 'blocked', 'completed', 'cancelled')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_status_project
                    ON tasks(status, project, updated_at);

                CREATE TABLE IF NOT EXISTS tool_actions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT REFERENCES conversations(id),
                    tool_name TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('completed', 'failed')),
                    argument_keys TEXT NOT NULL DEFAULT '[]',
                    summary TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_tool_actions_created
                    ON tool_actions(created_at DESC, id DESC);
                """
            )
            for table in ("conversations", "memories", "tasks", "tool_actions"):
                columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
                if "owner_id" not in columns:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN owner_id TEXT")

            columns = {row["name"] for row in connection.execute("PRAGMA table_info(memories)")}
            if "archived_at" not in columns:
                connection.execute("ALTER TABLE memories ADD COLUMN archived_at TEXT")

            # Старые действия связываются только с владельцем известного разговора.
            connection.execute(
                """
                UPDATE tool_actions
                SET owner_id = (
                    SELECT c.owner_id
                    FROM conversations c
                    WHERE c.id = tool_actions.conversation_id
                )
                WHERE owner_id IS NULL
                  AND conversation_id IS NOT NULL
                  AND EXISTS (
                    SELECT 1 FROM conversations c
                    WHERE c.id = tool_actions.conversation_id
                  )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_tool_actions_owner_created "
                "ON tool_actions(owner_id, created_at DESC, id DESC)"
            )

    @staticmethod
    def _clean_text(value: str | None, field: str, *, required: bool = True) -> str:
        if value is None and not required:
            return ""
        if not isinstance(value, str):
            raise MemoryValidationError(f"{field} must be text")
        cleaned = value.strip()
        if required and not cleaned:
            raise MemoryValidationError(f"{field} must not be empty")
        return cleaned

    def open_conversation(self, project: str | None = None) -> str:
        """Resume the latest unfinished conversation for this project or create one."""
        now = self._now()
        with self._session() as connection:
            row = connection.execute(
                "SELECT id FROM conversations WHERE ended_at IS NULL "
                "AND project IS ? AND owner_id IS ? ORDER BY updated_at DESC LIMIT 1",
                (project, self.owner_id),
            ).fetchone()
            if row is not None:
                return str(row["id"])
            conversation_id = str(uuid.uuid4())
            connection.execute(
                "INSERT INTO conversations(id, owner_id, project, started_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (conversation_id, self.owner_id, project, now, now),
            )
            return conversation_id

    def create_conversation(self, project: str | None = None) -> str:
        """Always create a fresh conversation instead of resuming another interface."""
        now = self._now()
        conversation_id = str(uuid.uuid4())
        with self._session() as connection:
            connection.execute(
                "INSERT INTO conversations(id, owner_id, project, started_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (conversation_id, self.owner_id, project, now, now),
            )
        return conversation_id

    def conversation_exists(self, conversation_id: str) -> bool:
        with self._session() as connection:
            row = connection.execute(
                "SELECT 1 FROM conversations WHERE id = ? AND owner_id IS ?", (conversation_id, self.owner_id)
            ).fetchone()
        return row is not None

    def list_conversations(self, limit: int = 100) -> list[dict[str, str | None]]:
        if not 1 <= limit <= 500:
            raise MemoryValidationError("limit must be between 1 and 500")
        with self._session() as connection:
            rows = connection.execute(
                "SELECT c.id, c.project, c.started_at, c.updated_at, c.ended_at, "
                "(SELECT content FROM messages m WHERE m.conversation_id = c.id "
                "AND m.role = 'user' ORDER BY m.id LIMIT 1) AS title "
                "FROM conversations c WHERE c.owner_id IS ? ORDER BY c.updated_at DESC LIMIT ?",
                (self.owner_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_conversation(self, conversation_id: str) -> bool:
        with self._session() as connection:
            exists = connection.execute(
                "SELECT 1 FROM conversations WHERE id = ? AND owner_id IS ?", (conversation_id, self.owner_id)
            ).fetchone()
            if exists is None:
                return False
            connection.execute(
                "INSERT OR IGNORE INTO conversation_records "
                "SELECT id, conversation_id, ?, role, content, created_at FROM messages "
                "WHERE conversation_id = ?", (self.owner_id, conversation_id),
            )
            connection.execute(
                "UPDATE tool_actions SET conversation_id = NULL "
                "WHERE conversation_id = ? AND owner_id IS ?",
                (conversation_id, self.owner_id),
            )
            connection.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
            connection.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
        return True

    def add_message(self, conversation_id: str, role: str, content: str) -> int:
        if role not in {"user", "assistant"}:
            raise MemoryValidationError("role must be user or assistant")
        cleaned = self._clean_text(content, "content")
        now = self._now()
        with self._session() as connection:
            cursor = connection.execute(
                """
                INSERT INTO messages(conversation_id, role, content, created_at)
                SELECT ?, ?, ?, ?
                WHERE EXISTS (
                    SELECT 1 FROM conversations
                    WHERE id = ? AND owner_id IS ?
                )
                """,
                (conversation_id, role, cleaned, now, conversation_id, self.owner_id),
            )
            if cursor.rowcount != 1:
                raise MemoryValidationError("conversation not found")

            message_id = int(cursor.lastrowid)
            connection.execute(
                "INSERT INTO conversation_records VALUES (?, ?, ?, ?, ?, ?)",
                (message_id, conversation_id, self.owner_id, role, cleaned, now),
            )

            connection.execute(
                "UPDATE conversations SET updated_at = ? "
                "WHERE id = ? AND owner_id IS ?",
                (now, conversation_id, self.owner_id),
            )
            return message_id

    def get_messages(self, conversation_id: str, limit: int = 12) -> list[dict[str, str]]:
        if not 1 <= limit <= 500:
            raise MemoryValidationError("limit must be between 1 and 500")
        with self._session() as connection:
            rows = connection.execute(
                """
                SELECT m.role, m.content
                FROM messages m
                JOIN conversations c ON c.id = m.conversation_id
                WHERE c.id = ? AND c.owner_id IS ?
                ORDER BY m.id DESC LIMIT ?
                """,
                (conversation_id, self.owner_id, limit),
            ).fetchall()
        return [{"role": row["role"], "content": row["content"]} for row in reversed(rows)]

    def close_conversation(self, conversation_id: str) -> bool:
        now = self._now()
        with self._session() as connection:
            cursor = connection.execute(
                "UPDATE conversations SET ended_at = ?, updated_at = ? "
                "WHERE id = ? AND owner_id IS ? AND ended_at IS NULL",
                (now, now, conversation_id, self.owner_id),
            )
            return cursor.rowcount > 0

    def log_tool_action(
        self,
        tool_name: str,
        status: str,
        argument_keys: list[str] | tuple[str, ...] = (),
        summary: str = "",
        conversation_id: str | None = None,
    ) -> int:
        if not isinstance(tool_name, str) or not tool_name.strip():
            raise MemoryValidationError("tool_name must not be empty")
        if status not in {"completed", "failed"}:
            raise MemoryValidationError("tool action status must be completed or failed")
        keys = tuple(sorted({self._clean_text(key, "argument key") for key in argument_keys}))
        clean_summary = self._clean_text(summary, "summary", required=False)[:500]
        with self._session() as connection:
            if conversation_id is not None:
                allowed = connection.execute(
                    "SELECT 1 FROM conversations WHERE id = ? AND owner_id IS ?",
                    (conversation_id, self.owner_id),
                ).fetchone()
                if allowed is None:
                    raise MemoryValidationError("conversation not found")

            cursor = connection.execute(
                "INSERT INTO tool_actions(owner_id, conversation_id, tool_name, status, "
                "argument_keys, summary, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    self.owner_id,
                    conversation_id,
                    tool_name.strip(),
                    status,
                    json.dumps(keys, ensure_ascii=False),
                    clean_summary,
                    self._now(),
                ),
            )
            return int(cursor.lastrowid)

    def list_tool_actions(self, limit: int = 100) -> list[dict[str, Any]]:
        if not 1 <= limit <= 500:
            raise MemoryValidationError("limit must be between 1 and 500")
        with self._session() as connection:
            rows = connection.execute(
                "SELECT id, conversation_id, tool_name, status, argument_keys, summary, created_at "
                "FROM tool_actions WHERE owner_id IS ? ORDER BY id DESC LIMIT ?",
                (self.owner_id, limit),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "conversation_id": row["conversation_id"],
                "tool_name": row["tool_name"],
                "status": row["status"],
                "argument_keys": json.loads(row["argument_keys"]),
                "summary": row["summary"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def create_memory(
        self,
        kind: str,
        title: str,
        content: str,
        *,
        project: str | None = None,
        source: str | None = None,
        confidence: float = 1.0,
        tags: tuple[str, ...] | list[str] = (),
    ) -> MemoryItem:
        if kind not in MEMORY_KINDS:
            raise MemoryValidationError(f"kind must be one of {', '.join(sorted(MEMORY_KINDS))}")
        title = self._clean_text(title, "title")
        content = self._clean_text(content, "content")
        source = self._clean_text(source, "source", required=False) or None
        if kind == "knowledge" and source is None:
            raise MemoryValidationError("knowledge memories require a source")
        if not 0 <= confidence <= 1:
            raise MemoryValidationError("confidence must be between 0 and 1")
        clean_tags = tuple(dict.fromkeys(self._clean_text(tag, "tag") for tag in tags))
        now = self._now()
        with self._session() as connection:
            cursor = connection.execute(
                "INSERT INTO memories(owner_id, kind, title, content, project, source, confidence, "
                "tags, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    self.owner_id,
                    kind,
                    title,
                    content,
                    project,
                    source,
                    confidence,
                    json.dumps(clean_tags, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            memory_id = int(cursor.lastrowid)
        result = self.get_memory(memory_id)
        if result is None:
            raise RuntimeError("created memory could not be read")
        return result

    @staticmethod
    def _memory_from_row(row: sqlite3.Row) -> MemoryItem:
        return MemoryItem(
            id=int(row["id"]),
            kind=row["kind"],
            title=row["title"],
            content=row["content"],
            project=row["project"],
            source=row["source"],
            confidence=float(row["confidence"]),
            tags=tuple(json.loads(row["tags"])),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            archived_at=row["archived_at"],
        )

    def get_memory(self, memory_id: int) -> MemoryItem | None:
        with self._session() as connection:
            row = connection.execute(
                "SELECT * FROM memories WHERE id = ? AND owner_id IS ?", (memory_id, self.owner_id)
            ).fetchone()
        return None if row is None else self._memory_from_row(row)

    @staticmethod
    def _next_updated_at(previous: str) -> str:
        now = datetime.now(UTC)
        try:
            previous_time = datetime.fromisoformat(previous)
        except (TypeError, ValueError):
            previous_time = None
        if previous_time is not None and now <= previous_time:
            now = previous_time + timedelta(microseconds=1)
        return now.isoformat(timespec="microseconds")

    def _cognitive_store_if_initialized(self):
        """Return the existing cognitive store, upgrading older schemas only as needed."""
        from jarvis.memory.cognitive import CognitiveMemory

        owner_id = self.owner_id or "default"
        cognitive = CognitiveMemory(self.path, owner_id=owner_id, initialize=False)
        if cognitive._schema_available:
            return cognitive
        with self._session() as connection:
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='cognitive_candidates'"
            ).fetchone()
        if exists is None:
            return None
        return CognitiveMemory(self.path, owner_id=owner_id, initialize=True)

    def update_memory(
        self,
        memory_id: int,
        *,
        title: str | object = _UNSET,
        content: str | object = _UNSET,
        project: str | None | object = _UNSET,
        source: str | None | object = _UNSET,
        confidence: float | object = _UNSET,
        tags: tuple[str, ...] | list[str] | object = _UNSET,
    ) -> MemoryItem | None:
        cognitive = self._cognitive_store_if_initialized()
        with self._session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM memories WHERE id=? AND owner_id IS ?",
                (memory_id, self.owner_id),
            ).fetchone()
            if row is None:
                return None
            current = self._memory_from_row(row)
            new_title = current.title if title is _UNSET else self._clean_text(title, "title")
            new_content = current.content if content is _UNSET else self._clean_text(content, "content")
            new_project = current.project if project is _UNSET else project
            new_source = current.source if source is _UNSET else source
            if new_source is not None:
                new_source = self._clean_text(new_source, "source")
            new_confidence = current.confidence if confidence is _UNSET else confidence
            if (
                not isinstance(new_confidence, (int, float))
                or isinstance(new_confidence, bool)
                or not 0 <= new_confidence <= 1
            ):
                raise MemoryValidationError("confidence must be between 0 and 1")
            raw_tags = current.tags if tags is _UNSET else tags
            clean_tags = tuple(dict.fromkeys(self._clean_text(tag, "tag") for tag in raw_tags))
            if current.kind == "knowledge" and new_source is None:
                raise MemoryValidationError("knowledge memories require a source")

            changed = (
                new_title != current.title
                or new_content != current.content
                or new_project != current.project
                or new_source != current.source
                or float(new_confidence) != current.confidence
                or clean_tags != current.tags
            )
            if not changed:
                return current

            now = self._next_updated_at(current.updated_at)
            connection.execute(
                "UPDATE memories SET title=?,content=?,project=?,source=?,confidence=?,"
                "tags=?,updated_at=? WHERE id=? AND owner_id IS ?",
                (
                    new_title, new_content, new_project, new_source,
                    float(new_confidence), json.dumps(clean_tags, ensure_ascii=False),
                    now, memory_id, self.owner_id,
                ),
            )
            if cognitive is not None:
                cognitive.invalidate_legacy_memory_source(
                    memory_id, reason="Legacy memory edited by user",
                    connection=connection, occurred_at=now,
                )
            updated = connection.execute(
                "SELECT * FROM memories WHERE id=? AND owner_id IS ?",
                (memory_id, self.owner_id),
            ).fetchone()
            return self._memory_from_row(updated)

    def set_memory_archived(self, memory_id: int, archived: bool) -> bool:
        if not isinstance(archived, bool):
            raise MemoryValidationError("archived must be boolean")
        cognitive = self._cognitive_store_if_initialized()
        with self._session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT archived_at,updated_at FROM memories WHERE id=? AND owner_id IS ?",
                (memory_id, self.owner_id),
            ).fetchone()
            if row is None:
                return False
            is_archived = row["archived_at"] is not None
            if is_archived == archived:
                return True
            now = self._next_updated_at(row["updated_at"])
            connection.execute(
                "UPDATE memories SET archived_at=?,updated_at=? WHERE id=? AND owner_id IS ?",
                (now if archived else None, now, memory_id, self.owner_id),
            )
            if cognitive is not None:
                cognitive.invalidate_legacy_memory_source(
                    memory_id,
                    reason="Legacy memory archived by user" if archived
                    else "Legacy memory restored by user",
                    connection=connection, occurred_at=now,
                )
            return True

    def delete_memory(self, memory_id: int) -> bool:
        # If any cognitive schema exists, upgrade it before applying the full
        # source/candidate/artifact forget contract. Do not rely on latest-column
        # detection here: older schemas still contain derived candidates to purge.
        cognitive = self._cognitive_store_if_initialized()
        if cognitive is not None:
            result = cognitive.forget_legacy_memory_source(
                memory_id, reason="Legacy memory deleted by user",
            )
            return result["deleted"]
        with self._session() as connection:
            cursor = connection.execute(
                "DELETE FROM memories WHERE id = ? AND owner_id IS ?", (memory_id, self.owner_id)
            )
            return cursor.rowcount > 0

    def iter_memories(self, *, include_archived=False) -> Iterator[MemoryItem]:
        """Stream this profile's records for contextual retrieval."""
        with self._session() as connection:
            rows = connection.execute(
                "SELECT * FROM memories WHERE owner_id IS ? "
                + ("" if include_archived else "AND archived_at IS NULL ")
                + "ORDER BY updated_at DESC, id DESC",
                (self.owner_id,),
            )
            for row in rows:
                yield self._memory_from_row(row)

    def search_memories(
        self,
        query: str = "",
        *,
        kind: str | None = None,
        project: str | None = None,
        limit: int = 50,
        include_archived: bool = False,
    ) -> list[MemoryItem]:
        if not 1 <= limit <= 500:
            raise MemoryValidationError("limit must be between 1 and 500")
        if kind is not None and kind not in MEMORY_KINDS:
            raise MemoryValidationError(f"kind must be one of {', '.join(sorted(MEMORY_KINDS))}")
        clauses: list[str] = []
        parameters: list[Any] = []
        terms = tuple(
            dict.fromkeys(
                term
                for term in re.findall(r"[\w-]+", query.casefold())
                if len(term) >= 3
            )
        )[:8]
        if terms:
            clauses.append(
                "(" + " OR ".join("(instr(casefold(title), ?) > 0 OR instr(casefold(content), ?) > 0 OR instr(casefold(source), ?) > 0 OR instr(casefold(project), ?) > 0)" for _ in terms) + ")"
            )
            for term in terms:
                parameters.extend((term, term, term, term))
        if kind is not None:
            clauses.append("kind = ?")
            parameters.append(kind)
        if project is not None:
            clauses.append("project = ?")
            parameters.append(project)
        if not include_archived:
            clauses.append("archived_at IS NULL")
        clauses.append("owner_id IS ?")
        parameters.append(self.owner_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        parameters.append(limit)
        with self._session() as connection:
            rows = connection.execute(
                f"SELECT * FROM memories{where} ORDER BY updated_at DESC, id DESC LIMIT ?",
                parameters,
            ).fetchall()
        return [self._memory_from_row(row) for row in rows]

    def memory_page(
        self, *, kind: str | None = None, project: str | None = None,
        before_id: int | None = None, limit: int = 50,
    ) -> tuple[list[MemoryItem], int | None]:
        """Enumerate active records in stable ID order without relevance ranking."""
        if not 1 <= limit <= 500:
            raise MemoryValidationError("limit must be between 1 and 500")
        if kind is not None and kind not in MEMORY_KINDS:
            raise MemoryValidationError("unknown memory kind")
        if before_id is not None and before_id < 1:
            raise MemoryValidationError("before_id must be positive")
        clauses = ["owner_id IS ?", "archived_at IS NULL"]
        parameters: list[Any] = [self.owner_id]
        for column, value in (("kind", kind), ("project", project)):
            if value is not None:
                clauses.append(f"{column} = ?")
                parameters.append(value)
        if before_id is not None:
            clauses.append("id < ?")
            parameters.append(before_id)
        parameters.append(limit + 1)
        with self._session() as connection:
            rows = connection.execute(
                "SELECT * FROM memories WHERE " + " AND ".join(clauses)
                + " ORDER BY id DESC LIMIT ?", parameters,
            ).fetchall()
        items = [self._memory_from_row(row) for row in rows[:limit]]
        return items, items[-1].id if len(rows) > limit else None

    def create_task(
        self, title: str, description: str = "", *, project: str | None = None
    ) -> TaskItem:
        title = self._clean_text(title, "title")
        description = self._clean_text(description, "description", required=False)
        task_id = str(uuid.uuid4())
        now = self._now()
        with self._session() as connection:
            connection.execute(
                "INSERT INTO tasks(id, owner_id, title, description, project, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)",
                (task_id, self.owner_id, title, description, project, now, now),
            )
        task = self.get_task(task_id)
        if task is None:
            raise RuntimeError("created task could not be read")
        return task

    @staticmethod
    def _task_from_row(row: sqlite3.Row) -> TaskItem:
        return TaskItem(
            id=row["id"],
            title=row["title"],
            description=row["description"],
            project=row["project"],
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            completed_at=row["completed_at"],
        )

    def get_task(self, task_id: str) -> TaskItem | None:
        with self._session() as connection:
            row = connection.execute(
                "SELECT * FROM tasks WHERE id = ? AND owner_id IS ?", (task_id, self.owner_id)
            ).fetchone()
        return None if row is None else self._task_from_row(row)

    def list_tasks(
        self, *, status: str | None = None, project: str | None = None, limit: int = 100
    ) -> list[TaskItem]:
        if not 1 <= limit <= 500:
            raise MemoryValidationError("limit must be between 1 and 500")
        if status is not None and status not in TASK_STATUSES:
            raise MemoryValidationError(f"status must be one of {', '.join(sorted(TASK_STATUSES))}")
        clauses: list[str] = []
        parameters: list[Any] = []
        if status is not None:
            clauses.append("status = ?")
            parameters.append(status)
        if project is not None:
            clauses.append("project = ?")
            parameters.append(project)
        clauses.append("owner_id IS ?")
        parameters.append(self.owner_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        parameters.append(limit)
        with self._session() as connection:
            rows = connection.execute(
                f"SELECT * FROM tasks{where} ORDER BY updated_at DESC LIMIT ?", parameters
            ).fetchall()
        return [self._task_from_row(row) for row in rows]

    def iter_tasks(self) -> Iterator[TaskItem]:
        with self._session() as connection:
            rows = connection.execute("SELECT * FROM tasks WHERE owner_id IS ? ORDER BY id",
                                      (self.owner_id,))
            for row in rows:
                yield self._task_from_row(row)

    def update_task(
        self,
        task_id: str,
        *,
        title: str | object = _UNSET,
        description: str | object = _UNSET,
        project: str | None | object = _UNSET,
        status: str | object = _UNSET,
    ) -> TaskItem | None:
        current = self.get_task(task_id)
        if current is None:
            return None
        new_title = current.title if title is _UNSET else self._clean_text(title, "title")
        new_description = (
            current.description
            if description is _UNSET
            else self._clean_text(description, "description", required=False)
        )
        new_project = current.project if project is _UNSET else project
        new_status = current.status if status is _UNSET else status
        if new_status not in TASK_STATUSES:
            raise MemoryValidationError(f"status must be one of {', '.join(sorted(TASK_STATUSES))}")
        changed = (
            new_title != current.title or new_description != current.description
            or new_project != current.project or new_status != current.status
        )
        completed_at = (
            self._now() if new_status == "completed" and
            (current.status != "completed" or changed) else current.completed_at
        ) if new_status == "completed" else None
        cognitive = self._cognitive_store_if_initialized() if changed else None
        with self._session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if changed and cognitive is not None:
                cognitive.invalidate_task_source(
                    task_id, reason="Task source edited by user",
                    connection=connection, occurred_at=self._now(),
                )
            connection.execute(
                "UPDATE tasks SET title=?, description=?, project=?, status=?, updated_at=?, "
                "completed_at=? WHERE id=? AND owner_id IS ?",
                (
                    new_title,
                    new_description,
                    new_project,
                    new_status,
                    self._now(),
                    completed_at,
                    task_id,
                    self.owner_id,
                ),
            )
        return self.get_task(task_id)

    def delete_task(self, task_id: str) -> bool:
        cognitive = self._cognitive_store_if_initialized()
        with self._session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            exists = connection.execute(
                "SELECT 1 FROM tasks WHERE id=? AND owner_id IS ?",
                (task_id, self.owner_id),
            ).fetchone()
            if exists is None:
                return False
            if cognitive is not None:
                cognitive.invalidate_task_source(
                    task_id, reason="Task deleted by user",
                    connection=connection, occurred_at=self._now(),
                )
            cursor = connection.execute(
                "DELETE FROM tasks WHERE id = ? AND owner_id IS ?", (task_id, self.owner_id)
            )
            return cursor.rowcount > 0
