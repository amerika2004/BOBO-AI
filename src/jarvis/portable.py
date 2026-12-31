"""Explicit JSON migration of personal memory and task data."""
from dataclasses import asdict

from jarvis import community, task_execution

FORMAT = "boboai-portable-v1"


def export_data(store):
    memories = [asdict(item) for item in store.iter_memories(include_archived=True)]
    tasks = [{**asdict(item), "steps": task_execution.get_steps(store, item.id)}
             for item in store.iter_tasks()]
    preferences = community.preferences(store) if store.owner_id else None
    return {"format": FORMAT, "memories": memories, "tasks": tasks, "preferences": preferences}


def import_data(store, data):
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("Unsupported migration format")
    memories, tasks = data.get("memories"), data.get("tasks")
    if not isinstance(memories, list) or not isinstance(tasks, list):
        raise TypeError("Invalid migration data")
    existing = {(m.kind, m.title, m.content, m.source)
                for m in store.iter_memories(include_archived=True)}
    added = 0
    for item in memories:
        key = (item["kind"], item["title"], item["content"], item.get("source"))
        if key in existing:
            continue
        memory = store.create_memory(item["kind"], item["title"], item["content"],
                            project=item.get("project"), source=item.get("source"),
                            confidence=item.get("confidence", 1.0), tags=tuple(item.get("tags", ())))
        if item.get("archived_at"):
            store.set_memory_archived(memory.id, True)
        existing.add(key)
        added += 1
    existing_tasks = {(t.title, t.description, t.project) for t in store.iter_tasks()}
    task_count = 0
    for item in tasks:
        key = (item["title"], item.get("description", ""), item.get("project"))
        if key in existing_tasks:
            continue
        task = store.create_task(key[0], key[1], project=key[2])
        steps = item.get("steps", [])
        if steps:
            task_execution.set_steps(store, task.id, [step["instruction"] for step in steps])
            with store._session() as db:
                for position, step in enumerate(steps):
                    state = step.get("status")
                    if state == "running":
                        state = "blocked"
                    if state in {"completed", "blocked"}:
                        db.execute("UPDATE task_steps SET status=?, result=? "
                                   "WHERE task_id=? AND position=?",
                                   (state, step.get("result"), task.id, position))
        status = item.get("status", "pending")
        if status in {"completed", "cancelled", "blocked"}:
            store.update_task(task.id, status=status)
        existing_tasks.add(key)
        task_count += 1
    if store.owner_id and isinstance(data.get("preferences"), dict):
        community.save_preferences(store, data["preferences"])
    return {"memories": added, "tasks": task_count}
