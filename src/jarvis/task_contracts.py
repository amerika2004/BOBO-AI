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
    depends_on: tuple[int, ...] = ()

    @classmethod
    def from_dict(cls, payload):
        if (
            not isinstance(payload, dict)
            or not {"kind", "instruction"}.issubset(payload)
            or not set(payload).issubset({"kind", "instruction", "depends_on"})
        ):
            raise ValueError("Invalid task step structure")
        kind = payload["kind"]
        if not isinstance(kind, str) or kind not in _STEP_KINDS:
            raise ValueError("Invalid task step kind")
        try:
            instruction = _text(payload["instruction"], "instruction", maximum=1000)
        except TypeError as exc:
            raise ValueError("Invalid task step instruction") from exc
        dependencies = payload.get("depends_on", [])
        if (
            not isinstance(dependencies, (list, tuple))
            or len(dependencies) > 5
            or any(type(index) is not int or index < 0 for index in dependencies)
            or len(set(dependencies)) != len(dependencies)
        ):
            raise ValueError("Invalid task step dependencies")
        return cls(kind=kind, instruction=instruction, depends_on=tuple(dependencies))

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
                raise ValueError("Unsupported plan schema version")
            payload = payload["step"]
        return cls.from_dict(payload)

    def to_dict(self):
        return {
            "kind": self.kind,
            "instruction": self.instruction,
            "depends_on": list(self.depends_on),
        }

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
        steps = []
        for position, raw_step in enumerate(raw_steps):
            if not isinstance(raw_step, dict):
                raise TypeError("Task plan steps must be objects")
            step_payload = dict(raw_step)
            if "depends_on" not in step_payload and position:
                step_payload["depends_on"] = [position - 1]
            step = TaskStep.from_dict(step_payload)
            if any(index >= position for index in step.depends_on):
                raise ValueError("Task step dependencies must reference earlier steps")
            steps.append(step)
        return cls(
            goal=_text(payload["goal"], "goal"),
            steps=tuple(steps),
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
    """Bounded, versioned result envelope for a completed agent step."""

    task_id: str
    agent_id: str
    status: str
    summary: str
    evidence: tuple[str, ...] = ()
    artifacts: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()
    risks: tuple[str, ...] = ()
    step_position: int | None = None
    schema_version: int = CONTRACT_SCHEMA_VERSION

    @classmethod
    def from_dict(cls, payload):
        required = {"schema_version", "task_id", "agent_id", "status", "summary"}
        allowed = required | set(_RESULT_COLLECTIONS) | {"step_position"}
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
        step_position = payload.get("step_position")
        if step_position is not None and (
            type(step_position) is not int or step_position < 0
        ):
            raise ValueError("step_position must be a nonnegative integer")
        return cls(
            task_id=_text(payload["task_id"], "task_id", maximum=128),
            agent_id=_text(payload["agent_id"], "agent_id", maximum=128),
            status=status,
            summary=_text(payload["summary"], "summary"),
            **collections,
            step_position=step_position,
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
            **(
                {"step_position": self.step_position}
                if self.step_position is not None
                else {}
            ),
        }

    def to_json(self):
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)


@dataclass(frozen=True, slots=True)
class AgentContext:
    """Typed context containing only verified results from declared dependencies."""
    task_id: str
    goal: str
    step_position: int
    step: TaskStep
    dependencies: tuple[AgentResult, ...] = ()
    schema_version: int = CONTRACT_SCHEMA_VERSION

    @classmethod
    def from_dict(cls, payload):
        required = {
            "schema_version", "task_id", "goal", "step_position", "step", "dependencies"
        }
        if not isinstance(payload, dict) or set(payload) != required:
            raise ValueError("Invalid agent context structure")
        version = payload["schema_version"]
        if type(version) is not int or version != CONTRACT_SCHEMA_VERSION:
            raise ValueError("Unsupported agent context schema version")
        position = payload["step_position"]
        if type(position) is not int or position < 0:
            raise ValueError("Invalid agent context step position")
        step = TaskStep.from_dict(payload["step"])
        raw_dependencies = payload["dependencies"]
        if not isinstance(raw_dependencies, list) or len(raw_dependencies) > 5:
            raise ValueError("Invalid agent context dependencies")
        results = tuple(AgentResult.from_dict(item) for item in raw_dependencies)
        if any(
            result.task_id != payload["task_id"]
            or result.status != "success"
            or result.step_position is None
            or result.step_position not in step.depends_on
            for result in results
        ):
            raise ValueError("Agent context contains an unrelated dependency result")
        positions = [result.step_position for result in results]
        if any(dependency >= position for dependency in step.depends_on):
            raise ValueError("Agent context contains invalid dependency positions")
        if len(positions) != len(set(positions)) or any(
            dependency not in step.depends_on for dependency in positions
        ):
            raise ValueError("Agent context contains invalid dependency positions")
        if set(positions) != set(step.depends_on):
            raise ValueError("Agent context is missing a dependency result")
        if positions != list(step.depends_on):
            raise ValueError("Agent context dependency results are out of order")
        return cls(
            task_id=_text(payload["task_id"], "task_id", maximum=128),
            goal=_text(payload["goal"], "goal"),
            step_position=position,
            step=step,
            dependencies=results,
            schema_version=version,
        )

    def to_dict(self):
        return {
            "schema_version": self.schema_version,
            "task_id": self.task_id,
            "goal": self.goal,
            "step_position": self.step_position,
            "step": self.step.to_dict(),
            "dependencies": [result.to_dict() for result in self.dependencies],
        }
