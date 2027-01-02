"""Capture completed task episodes and stage source-backed learning candidates.

The worker is deliberately non-promoting: background consolidation may capture
observations and create drafts, but only a separately validated review pipeline
may promote them into active semantic or procedural memory.
"""
from __future__ import annotations

import hashlib
import logging
import sqlite3
import threading

from jarvis import learning, task_execution
from jarvis.memory import MemoryStore, suggestions
from jarvis.memory.cognitive import CognitiveMemory
from jarvis.memory.strategy_consolidation import consolidate_repeated_strategies


def _stable_id(owner_id: str, namespace: str, source_id: object) -> str:
    digest = hashlib.sha256(f"{owner_id}:{namespace}:{source_id}".encode()).hexdigest()
    return f"{namespace}:{digest}"


def assess_knowledge(content, memories):
    """Flag exact duplicates for review; never accept or reject automatically."""
    normalized = " ".join(content.casefold().split())
    for memory in memories:
        other = " ".join(memory.content.casefold().split())
        if normalized == other:
            return "duplicate"
    return None


def consolidate(store: MemoryStore) -> None:
    """Capture task outcomes and stage evidence-backed knowledge as drafts only."""
    cognitive = CognitiveMemory(store.path, owner_id=store.owner_id or "default")
    for task in store.iter_tasks():
        if task.status != "completed" or not task.completed_at:
            continue
        steps = task_execution.get_steps(store, task.id)
        episode_id = _stable_id(cognitive.owner_id, "task", f"{task.id}:{task.completed_at}")
        task_episode_recorded = cognitive.record_episode(
            episode_id,
            event_type="task.completed",
            payload={
                "task_id": task.id,
                "project": getattr(task, "project", None),
                "title": task.title,
                "description": task.description,
                "completed_at": task.completed_at,
                "completed_steps": sum(1 for step in steps if step.get("status") == "completed"),
            },
            provenance={"source_type": "task", "source_id": task.id},
            occurred_at=task.completed_at,
            task_id=task.id,
            outcome="completed",
            trust=0.8,
        )
        previous_step_id = None
        completed_steps = sorted(
            (step for step in steps if step.get("status") == "completed"),
            key=lambda step: step.get("position", -1),
        )
        procedure_steps: list[tuple[int, str]] = []
        for step in completed_steps:
            position = step["position"]
            instruction = step["instruction"]
            step_episode_id = _stable_id(
                cognitive.owner_id, "task-step",
                f"{task.id}:{position}:{task.completed_at}",
            )
            recorded_step_id = cognitive.record_episode(
                step_episode_id,
                event_type="task.step.completed",
                payload={
                    "task_id": task.id,
                    "project": getattr(task, "project", None),
                    "step_position": position,
                    "instruction_hash": hashlib.sha256(
                        instruction.encode("utf-8")
                    ).hexdigest(),
                },
                provenance={
                    "source_type": "task_step",
                    "source_id": f"{task.id}:{position}",
                },
                occurred_at=task.completed_at,
                task_id=task.id,
                outcome="completed",
                trust=0.75,
            )
            if recorded_step_id is None:
                continue
            if previous_step_id is not None:
                cognitive.link_episodes(
                    previous_step_id, recorded_step_id, relation="followed_by",
                )
            previous_step_id = recorded_step_id
            if (
                isinstance(position, int) and not isinstance(position, bool)
                and isinstance(instruction, str)
                and 0 < len(instruction.strip()) <= 1000
            ):
                procedure_steps.append((position, instruction.strip()))
        if previous_step_id is not None and task_episode_recorded is not None:
            cognitive.link_episodes(
                previous_step_id, task_episode_recorded, relation="followed_by",
            )

        # Completed multi-step workflows become reviewable procedural drafts.
        # Never promote them here: replay, regression and independent review
        # remain mandatory before they can affect active behavior.
        if len(procedure_steps) >= 2:
            procedure_steps.sort(key=lambda item: item[0])
            procedure_content = "\n".join(
                f"{index}. {instruction}"
                for index, (_, instruction) in enumerate(procedure_steps, start=1)
            )
            if len(procedure_content) <= 6000:
                procedure_digest = hashlib.sha256(
                    procedure_content.encode("utf-8")
                ).hexdigest()
                procedure_id = _stable_id(
                    cognitive.owner_id, "procedure",
                    f"{task.id}:{task.completed_at}:{procedure_digest}",
                )
                cognitive.create_candidate(
                    procedure_id,
                    kind="procedure",
                    title=f"Procedure: {task.title}",
                    content=procedure_content,
                    project=getattr(task, "project", None),
                    provenance={
                        "source_type": "task_procedure",
                        "source_id": task.id,
                        "completed_at": task.completed_at,
                        "step_count": len(procedure_steps),
                        "evidence_episode_id": task_episode_recorded,
                    },
                    confidence=0.45,
                )

    for action in store.list_tool_actions(limit=500):
        action_id = action["id"]
        summary = action.get("summary") or ""
        cognitive.record_episode(
            _stable_id(cognitive.owner_id, "tool", action_id),
            event_type=f"tool.{action['status']}",
            payload={
                "tool_name": action["tool_name"],
                "status": action["status"],
                "argument_keys": action["argument_keys"],
                "summary_hash": hashlib.sha256(
                    summary.encode("utf-8")
                ).hexdigest() if summary else None,
            },
            provenance={
                "source_type": "tool_action",
                "source_id": str(action_id),
                "conversation_id": action["conversation_id"],
            },
            occurred_at=action["created_at"],
            session_id=action["conversation_id"],
            outcome=action["status"],
            trust=0.65,
        )

    existing = {item["id"] for item in cognitive.list_candidates(limit=500)}
    active_memories = list(store.iter_memories())

    # Explicitly saved long-term memories are user-authored evidence. Stage them
    # as owner-scoped drafts so they can enter the same review/governance path as
    # other semantic knowledge; never promote them in the background.
    for memory in active_memories:
        # Each source revision gets a fresh draft identity. Edits/archive changes
        # supersede the previous derived candidate before this worker stages the new
        # snapshot, so an old promoted copy can never remain active.
        candidate_id = _stable_id(
            cognitive.owner_id, "memory", f"{memory.id}:{memory.updated_at}",
        )
        if candidate_id in existing:
            continue
        cognitive.create_candidate(
            candidate_id,
            kind="semantic_fact",
            title=memory.title,
            content=memory.content,
            project=memory.project,
            provenance={
                "source_type": "legacy_memory",
                "source_id": str(memory.id),
                "memory_kind": memory.kind,
                "source": memory.source,
                "tags": list(memory.tags),
            },
            confidence=memory.confidence,
        )
        existing.add(candidate_id)

    for entry in learning.list_entries(store, "pending", limit=500):
        if entry["kind"] != "knowledge":
            continue
        candidate_id = _stable_id(cognitive.owner_id, "learning", entry["id"])
        if candidate_id in existing:
            continue
        cognitive.create_candidate(
            candidate_id,
            kind="semantic_fact",
            title=entry["title"],
            content=entry["content"],
            provenance={
                "source_type": entry["source_type"],
                "source_ref": entry["source_ref"],
                "source_title": entry["source_title"],
                "evidence": entry["evidence"],
                "duplicate_review_hint": assess_knowledge(entry["content"], active_memories),
                "learning_entry_id": entry["id"],
            },
            confidence=0.5,
        )
        existing.add(candidate_id)

    for item in suggestions.list_suggestions(store):
        candidate_id = _stable_id(cognitive.owner_id, "suggestion", item["id"])
        if candidate_id in existing:
            continue
        cognitive.create_candidate(
            candidate_id,
            kind="semantic_fact",
            title=item["title"],
            content=item["content"],
            provenance={
                "source_type": "dialogue_quote",
                "legacy_kind": item["kind"],
                "quote": item["quote"],
                "related_memory_ids": [memory["id"] for memory in item["related"]],
                "suggestion_id": item["id"],
            },
            confidence=0.5,
        )
        existing.add(candidate_id)

    # Repeated, identical workflows across distinct completed tasks are stronger
    # evidence than a single trajectory, but still remain draft-only candidates.
    consolidate_repeated_strategies(store, cognitive)


def run_cycle(path) -> None:
    base = MemoryStore(path)
    with base._session() as db:
        learning._initialize(db)
    suggestions._initialize(base)
    with base._session() as db:
        owners = {row[0] for row in db.execute(
            "SELECT owner_id FROM tasks UNION SELECT owner FROM learning_entries "
            "UNION SELECT owner FROM memory_suggestions "
            "UNION SELECT owner_id FROM tool_actions "
            "UNION SELECT owner_id FROM memories WHERE archived_at IS NULL"
        )}
    for owner in owners:
        consolidate(MemoryStore(path, owner_id=owner or None))


def start(path, interval=60):
    stop = threading.Event()

    def worker():
        while not stop.is_set():
            try:
                run_cycle(path)
            except (OSError, RuntimeError, ValueError, sqlite3.Error):
                logging.getLogger(__name__).exception("Cognitive consolidation cycle failed")
            stop.wait(interval)

    threading.Thread(target=worker, name="cognitive-consolidation", daemon=True).start()
    return stop
