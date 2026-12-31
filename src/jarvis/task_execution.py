"""Persist progress for explicitly supplied, verifiable task steps."""
from __future__ import annotations

import json


def _initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS task_steps (
        task_id TEXT NOT NULL, position INTEGER NOT NULL, instruction TEXT NOT NULL,
        status TEXT NOT NULL, result TEXT, PRIMARY KEY(task_id, position))""")


def set_steps(store, task_id, instructions):
    if store.get_task(task_id) is None:
        raise ValueError("Task not found")
    if not isinstance(instructions, list) or not instructions or len(instructions) > 100:
        raise ValueError("Provide between 1 and 100 steps")
    if any(not isinstance(step, str) or not step.strip() for step in instructions):
        raise ValueError("Steps must be nonempty strings")
    with store._session() as db:
        _initialize(db)
        if db.execute("SELECT 1 FROM task_steps WHERE task_id=?", (task_id,)).fetchone():
            raise ValueError("Task already has steps")
        db.executemany("INSERT INTO task_steps VALUES (?, ?, ?, 'pending', NULL)",
                       [(task_id, i, step.strip()) for i, step in enumerate(instructions)])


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
            "AND status IN ('running', 'blocked')",
            ("completed" if completed else "pending", encoded, task_id, position),
        )
        if changed.rowcount != 1:
            raise ValueError("Step does not require resolution")


def run_next(store, task_id, execute, verify):
    """Run one step. An interrupted or failed step requires explicit resolution."""
    steps = get_steps(store, task_id)
    step = next((item for item in steps if item["status"] != "completed"), None)
    if step is None:
        return False
    if step["status"] != "pending":
        raise ValueError("Previous step requires review before continuing")
    with store._session() as db:
        changed = db.execute("UPDATE task_steps SET status='running' WHERE task_id=? "
                             "AND position=? AND status='pending'", (task_id, step["position"]))
        if changed.rowcount != 1:
            raise ValueError("Step already started")
    try:
        result = execute(step["instruction"])
        encoded = json.dumps(result, ensure_ascii=False)
        if not verify(step["instruction"], result):
            raise ValueError("Step verification failed")
    except Exception:
        with store._session() as db:
            db.execute("UPDATE task_steps SET status='blocked' WHERE task_id=? AND position=?",
                       (task_id, step["position"]))
        raise
    with store._session() as db:
        db.execute("UPDATE task_steps SET status='completed', result=? WHERE task_id=? AND position=?",
                   (encoded, task_id, step["position"]))
    return True
