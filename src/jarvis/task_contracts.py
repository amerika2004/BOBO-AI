"""Versioned, provider-neutral contracts for durable task and agent handoffs."""
from __future__ import annotations

import json
from dataclasses import dataclass

CONTRACT_SCHEMA_VERSION = 1
_STEP_KINDS = frozenset({"research", "analyze", "write"})
_RESULT_STATUSES = frozenset({"success", "failed", "blocked", "needs_approval"})
_RESULT_COLLECTIONS = ("evidence", "artifacts", "tests", "risks")


def _text(value, field, *, minimum=1, maximum=4000):
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    normalized = value.strip()
    if not minimum <= len(normalized) <= maximum:
        raise ValueError(f"{field} must contain {minimum} to {maximum} characters")
    return normalized


def _string_collection(value, field, *, maximum_items=20, maximum_length=1000):
    if not isinstance(value, (list, tuple)) or len(value) > maximum_items:
        raise ValueError(f"{field} must contain at most {maximum_items} strings")
    return tuple(
        _text(item, field, maximum=maximum_length)
        for item in value
    )


@dataclass(frozen=True, slots=True)
class TaskStep:
    """One validated unit of work in a persisted task plan."""

    kind: str
    instruction: str

    @classmethod
    def from_dict(cls, payload):
        if not isinstance(payload, dict) or set(payload) != {"kind", "instruction"}:
            raise ValueError("Invalid task step structure")
        kind = payload["kind"]
        if not isinstance(kind, str) or kind not in _STEP_KINDS:
            raise ValueError("Invalid task step kind")
        try:
            instruction = _text(payload["instruction"], "instruction", maximum=1000)
        except TypeError as exc:
            raise ValueError("Invalid task step instruction") from exc
        return cls(kind=kind, instruction=instruction)

    @classmethod
    def from_json(cls, value):
        try:
            payload = json.loads(value)
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid task step JSON") from exc
        if isinstance(payload, dict) and "schema_version" in payload:
            if set(payload) != {"schema_version", "step"}:
                raise ValueError("Invalid versioned task step")
            version = payload["schema_version"]
            if type(version) is not int or version != CONTRACT_SCHEMA_VERSION:
                raise ValueError("Unsupported task step schema version")
            payload = payload["step"]
        return cls.from_dict(payload)

    def to_dict(self):
        return {"kind": self.kind, "instruction": self.instruction}

    def to_json(self):
        return json.dumps(
            {
                "schema_version": CONTRACT_SCHEMA_VERSION,
                "step": self.to_dict(),
            },
            ensure_ascii=False,
            sort_keys=True,
        )


@dataclass(frozen=True, slots=True)
class TaskPlan:
    """Versioned plan envelope validated before its steps are persisted."""

    goal: str
    steps: tuple[TaskStep, ...]
    schema_version: int = CONTRACT_SCHEMA_VERSION

    @classmethod
    def from_dict(cls, payload):
        if not isinstance(payload, dict) or set(payload) != {
            "schema_version", "goal", "steps"
        }:
            raise ValueError("Invalid task plan structure")
        version = payload["schema_version"]
        if type(version) is not int or version != CONTRACT_SCHEMA_VERSION:
            raise ValueError("Unsupported task plan schema version")
        raw_steps = payload["steps"]
        if not isinstance(raw_steps, list) or not 1 <= len(raw_steps) <= 6:
            raise ValueError("A task plan must contain one to six steps")
        return cls(
            goal=_text(payload["goal"], "goal"),
            steps=tuple(TaskStep.from_dict(step) for step in raw_steps),
            schema_version=version,
        )

    @classmethod
    def from_json(cls, value):
        try:
            payload = json.loads(value)
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid task plan JSON") from exc
        return cls.from_dict(payload)

    def to_dict(self):
        return {
            "schema_version": self.schema_version,
            "goal": self.goal,
            "steps": [step.to_dict() for step in self.steps],
        }

    def to_json(self):
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)


@dataclass(frozen=True, slots=True)
class AgentResult:
    """Bounded, versioned result envelope for future durable agent handoffs."""

    task_id: str
    agent_id: str
    status: str
    summary: str
    evidence: tuple[str, ...] = ()
    artifacts: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()
    risks: tuple[str, ...] = ()
    schema_version: int = CONTRACT_SCHEMA_VERSION

    @classmethod
    def from_dict(cls, payload):
        required = {"schema_version", "task_id", "agent_id", "status", "summary"}
        allowed = required | set(_RESULT_COLLECTIONS)
        if not isinstance(payload, dict) or not required.issubset(payload) or not set(
            payload
        ).issubset(allowed):
            raise ValueError("Invalid agent result structure")
        version = payload["schema_version"]
        if type(version) is not int or version != CONTRACT_SCHEMA_VERSION:
            raise ValueError("Unsupported agent result schema version")
        status = payload["status"]
        if not isinstance(status, str) or status not in _RESULT_STATUSES:
            raise ValueError("Invalid agent result status")
        collections = {
            name: _string_collection(payload.get(name, []), name)
            for name in _RESULT_COLLECTIONS
        }
        return cls(
            task_id=_text(payload["task_id"], "task_id", maximum=128),
            agent_id=_text(payload["agent_id"], "agent_id", maximum=128),
            status=status,
            summary=_text(payload["summary"], "summary"),
            **collections,
            schema_version=version,
        )

    @classmethod
    def from_json(cls, value):
        try:
            payload = json.loads(value)
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid agent result JSON") from exc
        return cls.from_dict(payload)

    def to_dict(self):
        return {
            "schema_version": self.schema_version,
            "task_id": self.task_id,
            "agent_id": self.agent_id,
            "status": self.status,
            "summary": self.summary,
            "evidence": list(self.evidence),
            "artifacts": list(self.artifacts),
            "tests": list(self.tests),
            "risks": list(self.risks),
        }

    def to_json(self):
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)
