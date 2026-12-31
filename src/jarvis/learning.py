"""Reviewable learning from retrieved pages and completed tasks."""
from __future__ import annotations

import hashlib
import json
import re

from jarvis.memory.store import MemoryValidationError


def _initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS learning_entries (
        id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL,
        fingerprint TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
        content TEXT NOT NULL, source_type TEXT NOT NULL, source_ref TEXT NOT NULL,
        source_title TEXT NOT NULL, evidence TEXT NOT NULL, observed_at TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', memory_id INTEGER,
        created_at TEXT NOT NULL, reviewed_at TEXT,
        UNIQUE(owner, fingerprint))""")


def _text(value, name, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise MemoryValidationError(f"{name}: требуется текст до {limit} символов")
    return value.strip()


def _propose(store, *, kind, title, content, source_type, source_ref,
             source_title, evidence, observed_at):
    title = _text(title, "title", 160)
    content = _text(content, "content", 2000)
    evidence = _text(evidence, "evidence", 1000)
    fingerprint = hashlib.sha256(
        json.dumps([kind, source_ref, content.casefold()], ensure_ascii=False).encode()
    ).hexdigest()
    with store._session() as db:
        _initialize(db)
        db.execute(
            "INSERT OR IGNORE INTO learning_entries "
            "(owner,fingerprint,kind,title,content,source_type,source_ref,source_title,"
            "evidence,observed_at,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (store.owner_id or "", fingerprint, kind, title, content, source_type, source_ref,
             source_title[:300], evidence, observed_at, store._now()))
        row = db.execute("SELECT id,status FROM learning_entries WHERE owner=? AND fingerprint=?",
                         (store.owner_id or "", fingerprint)).fetchone()
    return dict(row)


def propose_page(store, page):
    """Propose one complete sentence for review when possible."""
    sentences = page_statements(page.content)
    excerpt = sentences[0] if sentences else page.content.strip()[:300].strip()
    if len(excerpt) < 20:
        raise MemoryValidationError("Слишком мало текста для предложения знания")
    return _propose(store, kind="knowledge", title=page.title[:160] or page.url[:160],
                    content=excerpt, source_type="web", source_ref=page.url,
                    source_title=page.title, evidence=excerpt, observed_at=page.retrieved_at)


def page_statements(content: str) -> list[str]:
    """Select bounded sentence excerpts verbatim for human review."""
    parts = re.split(r"(?<=[.!?])\s+|[\r\n]+", content.strip())
    statements = []
    seen = set()
    for part in parts:
        part = part.strip()
        key = part.casefold()
        if 20 <= len(part) <= 1000 and key not in seen:
            statements.append(part)
            seen.add(key)
        if len(statements) == 8:
            break
    return statements


def propose_page_candidates(store, page):
    """Store separate source-backed excerpts without publishing them."""
    return [
        _propose(store, kind="knowledge", title=page.title[:160] or page.url[:160],
                 content=statement, source_type="web", source_ref=page.url,
                 source_title=page.title, evidence=statement, observed_at=page.retrieved_at)
        for statement in page_statements(page.content)
    ]


def propose_task(store, task):
    if task is None or task.status != "completed" or not task.completed_at:
        raise MemoryValidationError("Нужна завершённая задача")
    evidence = (task.title + (" — " + task.description if task.description else ""))[:1000]
    return _propose(store, kind="experience", title=task.title[:160],
                    content=("Завершена задача: " + evidence)[:2000],
                    source_type="task", source_ref=task.id, source_title=task.title,
                    evidence=evidence, observed_at=task.completed_at)


def propose_execution(store, task, steps):
    """Keep the observed final result of a completed task as experience."""
    if task.status != "completed" or not task.completed_at:
        raise MemoryValidationError("Нужна завершённая задача")
    for step in reversed(steps):
        if step["status"] == "completed" and step["result"]:
            result = json.loads(step["result"])
            text = result.get("text") if isinstance(result, dict) else None
            if isinstance(text, str) and text.strip():
                evidence = text.strip()[:1000]
                return _propose(store, kind="experience", title=task.title[:160],
                                content=evidence, source_type="task", source_ref=task.id,
                                source_title=task.title, evidence=evidence,
                                observed_at=task.completed_at)
    return propose_task(store, task)


def list_entries(store, status=None, limit=100):
    if status not in {None, "pending", "accepted", "rejected"} or not 1 <= limit <= 500:
        raise MemoryValidationError("Некорректный фильтр обучения")
    with store._session() as db:
        _initialize(db)
        rows = db.execute(
            "SELECT * FROM learning_entries WHERE owner=? AND (? IS NULL OR status=?) "
            "ORDER BY id DESC LIMIT ?", (store.owner_id or "", status, status, limit)).fetchall()
    return [dict(row) for row in rows]


def review(store, entry_id, action, *, confirmed=False, content=None, title=None):
    if action not in {"accept", "reject", "reopen"}:
        raise MemoryValidationError("Неизвестное действие")
    if action == "accept" and confirmed is not True:
        raise MemoryValidationError("Подтвердите проверку источника и содержания")
    with store._session() as db:
        _initialize(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM learning_entries WHERE id=? AND owner=?",
                         (entry_id, store.owner_id or "")).fetchone()
        if row is None:
            return None
        if action == "reopen":
            if row["status"] != "rejected":
                raise MemoryValidationError("Можно вернуть только отклонённое предложение")
            db.execute("UPDATE learning_entries SET status='pending',reviewed_at=NULL WHERE id=?",
                       (entry_id,))
            return {"status": "pending"}
        if row["status"] != "pending":
            raise MemoryValidationError("Предложение уже рассмотрено")
        memory_id = None
        if action == "accept":
            final_title = _text(title if title is not None else row["title"], "title", 160)
            final_content = _text(content if content is not None else row["content"], "content", 2000)
            source = row["source_ref"] if row["source_type"] == "web" else "task:" + row["source_ref"]
            now = store._now()
            cursor = db.execute(
                "INSERT INTO memories(owner_id,kind,title,content,source,confidence,tags,created_at,updated_at) "
                "VALUES (?,?,?,?,?,1.0,?,?,?)",
                (store.owner_id, row["kind"], final_title, final_content, source,
                 json.dumps(["learning"]), now, now))
            memory_id = cursor.lastrowid
        status = "accepted" if action == "accept" else "rejected"
        db.execute("UPDATE learning_entries SET status=?,memory_id=?,reviewed_at=? WHERE id=?",
                   (status, memory_id, store._now(), entry_id))
    return {"status": status, "memory_id": memory_id}
