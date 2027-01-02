"""Discover repeated successful task strategies and stage governed procedure drafts.

This consolidation pass is intentionally conservative: it requires the same
ordered, normalized workflow in multiple distinct completed tasks, keeps
project scope, and never promotes the resulting candidate.
"""
from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from typing import Any

from jarvis import task_execution
from jarvis.memory.cognitive import CognitiveMemory


def _normalize_instruction(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = re.sub(r"\s+", " ", value).strip()
    if not normalized or len(normalized) > 1000:
        return None
    return normalized


def _episode_id(owner_id: str, task_id: object, completed_at: str) -> str:
    digest = hashlib.sha256(
        f"{owner_id}:task:{task_id}:{completed_at}".encode()
    ).hexdigest()
    return f"task:{digest}"


def consolidate_repeated_strategies(
    store: Any,
    cognitive: CognitiveMemory,
    *,
    minimum_tasks: int = 3,
    task_limit: int = 500,
) -> int:
    """Stage one draft per repeated ordered workflow; return drafts created.

    Evidence must come from distinct completed tasks owned by the supplied
    MemoryStore. Strategies are isolated by project and exact normalized step
    sequence. No user-facing execution path is changed by this operation.
    """
    if isinstance(minimum_tasks, bool) or not isinstance(minimum_tasks, int):
        raise TypeError("minimum_tasks must be an integer")
    if minimum_tasks < 2:
        raise ValueError("minimum_tasks must be at least 2")
    if isinstance(task_limit, bool) or not isinstance(task_limit, int):
        raise TypeError("task_limit must be an integer")
    if not 1 <= task_limit <= 5000:
        raise ValueError("task_limit must be between 1 and 5000")

    groups: dict[tuple[str | None, tuple[str, ...]], dict[str, Any]] = defaultdict(
        lambda: {"task_ids": [], "episode_ids": [], "display_steps": None}
    )
    tasks = sorted(
        store.iter_tasks(),
        key=lambda task: (getattr(task, "completed_at", "") or "", str(task.id)),
        reverse=True,
    )
    for task in tasks[:task_limit]:
        completed_at = getattr(task, "completed_at", None)
        if getattr(task, "status", None) != "completed" or not completed_at:
            continue
        steps = task_execution.get_steps(store, task.id)
        ordered = sorted(
            (
                step for step in steps
                if step.get("status") == "completed"
                and isinstance(step.get("position"), int)
                and not isinstance(step.get("position"), bool)
            ),
            key=lambda step: step["position"],
        )
        normalized = tuple(
            instruction for step in ordered
            if (instruction := _normalize_instruction(step.get("instruction")))
        )
        if len(normalized) < 2 or len(normalized) != len(ordered):
            continue
        project = getattr(task, "project", None)
        if project is not None and not isinstance(project, str):
            continue
        key = (project, normalized)
        group = groups[key]
        task_id = str(task.id)
        if task_id in group["task_ids"]:
            continue
        group["task_ids"].append(task_id)
        group["episode_ids"].append(_episode_id(
            cognitive.owner_id, task.id, completed_at
        ))
        if group["display_steps"] is None:
            group["display_steps"] = normalized

    created = 0
    for (project, normalized), evidence in groups.items():
        if len(evidence["task_ids"]) < minimum_tasks:
            continue
        sequence_digest = hashlib.sha256(
            "\0".join(normalized).encode()
        ).hexdigest()
        project_key = project or "global"
        evidence_digest = hashlib.sha256(
            "\\0".join(sorted(
                [*evidence["task_ids"], *evidence["episode_ids"]]
            )).encode()
        ).hexdigest()
        candidate_id = "strategy:" + hashlib.sha256(
            f"{cognitive.owner_id}:{project_key}:{sequence_digest}:{evidence_digest}".encode()
        ).hexdigest()
        # create_candidate is idempotent and returns the stable ID for an
        # identical existing record. Count only genuinely new snapshots.
        existing_candidate = cognitive.get_candidate(candidate_id)
        candidate = cognitive.create_candidate(
            candidate_id,
            kind="procedure",
            title="Repeated successful workflow strategy",
            content="\n".join(
                f"{index}. {instruction}"
                for index, instruction in enumerate(normalized, start=1)
            ),
            project=project,
            provenance={
                "source_type": "repeated_task_strategy",
                "source_id": sequence_digest,
                "task_ids": sorted(evidence["task_ids"]),
                "episode_ids": sorted(evidence["episode_ids"]),
                "independent_task_count": len(evidence["task_ids"]),
                "consolidation_rule": "identical_ordered_steps_v1",
            },
            confidence=min(0.75, 0.45 + 0.05 * len(evidence["task_ids"])),
        )
        if candidate is not None and existing_candidate is None:
            created += 1
    return created
