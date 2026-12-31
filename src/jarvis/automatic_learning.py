"""Periodically consolidate source-backed learning into personal memory."""
from __future__ import annotations

import logging
import re
import sqlite3
import threading

from jarvis import learning, task_execution
from jarvis.memory import MemoryStore, suggestions
from jarvis.memory.retrieval import _tokens


def assess_knowledge(content, memories):
    """Flag exact duplicates and possible negation conflicts."""
    normalized = " ".join(content.casefold().split())
    terms = _tokens(content)
    negative = bool(re.search(r"\b(?:не|нет|никогда)\b", content.casefold()))
    for memory in memories:
        other = " ".join(memory.content.casefold().split())
        if normalized == other:
            return "duplicate"
        other_terms = _tokens(memory.content)
        overlap = len(terms & other_terms) / max(1, len(terms | other_terms))
        other_negative = bool(re.search(r"\b(?:не|нет|никогда)\b", other))
        if len(terms & other_terms) >= 3 and overlap >= 0.7 and negative != other_negative:
            return "possible_conflict"
    return None


def record_decision(store, entry_id, reason):
    with store._session() as db:
        db.execute("CREATE TABLE IF NOT EXISTS learning_decisions "
                   "(entry_id INTEGER PRIMARY KEY, reason TEXT NOT NULL, decided_at TEXT NOT NULL)")
        db.execute("INSERT OR REPLACE INTO learning_decisions VALUES (?, ?, ?)",
                   (entry_id, reason, store._now()))


def consolidate(store):
    """Accept evidence-backed drafts and collect completed task experience."""
    for task in store.iter_tasks():
        if task.status == "completed" and task.completed_at:
            steps = task_execution.get_steps(store, task.id)
            learning.propose_execution(store, task, steps)
    for entry in learning.list_entries(store, "pending", limit=500):
        if entry["content"] == entry["evidence"] or entry["source_type"] == "task":
            reason = (assess_knowledge(entry["content"], store.iter_memories())
                      if entry["kind"] == "knowledge" else None)
            if reason:
                learning.review(store, entry["id"], "reject")
            else:
                learning.review(store, entry["id"], "accept", confirmed=True)
            record_decision(store, entry["id"], reason or "source_excerpt")
    for item in suggestions.list_suggestions(store):
        if item["content"] == item["quote"] and not item["related"]:
            suggestions.review_suggestion(store, item["id"], "accept")


def run_cycle(path):
    base = MemoryStore(path)
    with base._session() as db:
        learning._initialize(db)
    suggestions._initialize(base)
    with base._session() as db:
        owners = {row[0] for row in db.execute(
            "SELECT owner_id FROM tasks UNION SELECT owner FROM learning_entries "
            "UNION SELECT owner FROM memory_suggestions")}
    for owner in owners:
        consolidate(MemoryStore(path, owner_id=owner or None))


def start(path, interval=60):
    stop = threading.Event()

    def worker():
        while not stop.is_set():
            try:
                run_cycle(path)
            except (OSError, RuntimeError, ValueError, sqlite3.Error):
                logging.getLogger(__name__).exception("Automatic learning cycle failed")
            stop.wait(interval)

    threading.Thread(target=worker, name="automatic-learning", daemon=True).start()
    return stop
