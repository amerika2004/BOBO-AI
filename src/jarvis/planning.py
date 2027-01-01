"""Plan and execute research and writing tasks using persisted steps."""
from __future__ import annotations

import json
import re
from dataclasses import asdict

from jarvis import intent, learning, research_analysis, task_execution
from jarvis.task_contracts import TaskPlan, TaskStep

PLAN_SCHEMA_VERSION = 1
_KINDS = {"research", "analyze", "write"}


def requested_goal(text):
    if not isinstance(text, str):
        return None
    match = re.fullmatch(r"\\s*выполни\\s+задачу\\s*[:—-]\\s*(.+)", text,
                         re.IGNORECASE | re.DOTALL)
    return match.group(1).strip() if match else None


def complete_goal(store, client, researcher, goal):
    parsed = intent.parse_intent(client, goal)
    if parsed.clarification:
        return parsed.clarification, "clarification"
    task = create_plan(store, client, goal)
    steps = execute_plan(store, task.id, client, researcher)
    for step in reversed(steps):
        result = json.loads(step["result"])
        if result.get("text"):
            return result["text"], task.id
    return "Исследование завершено. Результаты сохранены в шагах задачи.", task.id


PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "steps": {"type": "array", "minItems": 1, "maxItems": 6, "items": {
            "type": "object", "properties": {
                "kind": {"type": "string", "enum": sorted(_KINDS)},
                "instruction": {"type": "string"}},
            "required": ["kind", "instruction"], "additionalProperties": False}},
    }, "required": ["steps"], "additionalProperties": False,
}


def validate_plan(plan):
    steps = plan.get("steps") if isinstance(plan, dict) else None
    if not isinstance(steps, list) or not 1 <= len(steps) <= 6:
        raise ValueError("Expected one to six steps")
    return [TaskStep.from_dict(step).to_dict() for step in steps]


def serialize_step(step):
    """Persist a plan step in a versioned envelope."""
    validated = TaskStep.from_dict(step)
    return json.dumps(
        {"schema_version": PLAN_SCHEMA_VERSION, "step": validated.to_dict()},
        ensure_ascii=False,
    )


def deserialize_step(value):
    """Read a versioned step while retaining compatibility with legacy rows."""
    try:
        payload = json.loads(value)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid stored plan step") from exc
    if isinstance(payload, dict) and "schema_version" in payload:
        if set(payload) != {"schema_version", "step"}:
            raise ValueError("Invalid versioned plan step")
        if (type(payload["schema_version"]) is not int
                or payload["schema_version"] != PLAN_SCHEMA_VERSION):
            raise ValueError("Unsupported plan schema version")
        payload = payload["step"]
    return TaskStep.from_dict(payload).to_dict()


def create_plan(store, client, goal):
    if not isinstance(goal, str) or not 1 <= len(goal.strip()) <= 4000:
        raise ValueError("Invalid goal")
    plan = client.structured_chat([
        {"role": "system", "content": "Составь минимальный план задачи. research используй только "
         "если пользователь просит поиск или нужны актуальные внешние факты. "
         "analyze используй для сравнения предоставленных данных. write создаёт текст. "
         "Для приветствия, перевода и творческого текста достаточно write. "
         "Не добавляй поиск ради поиска. Верни JSON по схеме."},
        {"role": "user", "content": goal}], PLAN_SCHEMA, response_tokens=1024)
    task_plan = TaskPlan.from_dict({
        "schema_version": PLAN_SCHEMA_VERSION,
        "goal": goal,
        "steps": plan.get("steps") if isinstance(plan, dict) else None,
    })
    task = store.create_task(goal[:120], goal)
    task_execution.set_steps(
        store, task.id, [serialize_step(step.to_dict()) for step in task_plan.steps]
    )
    return task


def execute_plan(store, task_id, client, researcher):
    task = store.get_task(task_id)
    if task is None:
        raise ValueError("Task not found")
    if not task_execution.get_steps(store, task_id):
        raise ValueError("Task has no planned steps")

    def execute(instruction):
        step = deserialize_step(instruction)
        if step["kind"] == "research":
            _, pages = researcher.research(step["instruction"], limit=3)
            for page in pages:
                learning.propose_page_candidates(store, page)
            findings = research_analysis.analyze(client, step["instruction"], pages)
            return {"pages": [{"title": p.title, "url": p.url, "content": p.content}
                              for p in pages], "findings": [asdict(f) for f in findings]}
        previous = [json.loads(s["result"]) for s in task_execution.get_steps(store, task_id)
                    if s["status"] == "completed" and s["result"]]
        return {"text": client.chat([
            {"role": "system", "content": "Выполни указанный этап по предоставленным данным. "
             "Отмечай источники и неопределённость."},
            {"role": "user", "content": json.dumps({"goal": task.description, "step": step,
                                                   "previous": previous}, ensure_ascii=False)}],
            response_tokens=1024)}

    def verify(instruction, result):
        return bool(result.get("text", "").strip() or result.get("pages"))

    store.update_task(task_id, status="running")
    try:
        while task_execution.run_next(store, task_id, execute, verify):
            pass
    except Exception:
        store.update_task(task_id, status="blocked")
        raise
    store.update_task(task_id, status="completed")
    return task_execution.get_steps(store, task_id)
"""Plan and execute research and writing tasks using persisted steps."""
from __future__ import annotations

import json
import re
from dataclasses import asdict

from jarvis import intent, learning, research_analysis, task_execution

PLAN_SCHEMA_VERSION = 1
_KINDS = {"research", "analyze", "write"}


def requested_goal(text):
    if not isinstance(text, str):
        return None
    match = re.fullmatch(r"\s*выполни\s+задачу\s*[:—-]\s*(.+)", text, re.IGNORECASE | re.DOTALL)
    return match.group(1).strip() if match else None


def complete_goal(store, client, researcher, goal):
    parsed = intent.parse_intent(client, goal)
    if parsed.clarification:
        return parsed.clarification, "clarification"
    task = create_plan(store, client, goal)
    steps = execute_plan(store, task.id, client, researcher)
    for step in reversed(steps):
        result = json.loads(step["result"])
        if result.get("text"):
            return result["text"], task.id
    return "Исследование завершено. Результаты сохранены в шагах задачи.", task.id
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "steps": {"type": "array", "minItems": 1, "maxItems": 6, "items": {
            "type": "object", "properties": {
                "kind": {"type": "string", "enum": sorted(_KINDS)},
                "instruction": {"type": "string"}},
            "required": ["kind", "instruction"], "additionalProperties": False}},
    }, "required": ["steps"], "additionalProperties": False,
}


def validate_plan(plan):
    steps = plan.get("steps") if isinstance(plan, dict) else None
    if not isinstance(steps, list) or not 1 <= len(steps) <= 6:
        raise ValueError("Expected one to six steps")
    for step in steps:
        if not isinstance(step, dict) or set(step) != {"kind", "instruction"}:
            raise ValueError("Invalid plan step")
        kind = step["kind"]
        instruction = step["instruction"]
        if (not isinstance(kind, str) or kind not in _KINDS
                or not isinstance(instruction, str)
                or not 1 <= len(instruction.strip()) <= 1000):
            raise ValueError("Invalid plan step")
    return steps


def serialize_step(step):
    """Persist a plan step in a versioned envelope."""
    validated = validate_plan({"steps": [step]})[0]
    return json.dumps(
        {"schema_version": PLAN_SCHEMA_VERSION, "step": validated},
        ensure_ascii=False,
    )


def deserialize_step(value):
    """Read a versioned step while retaining compatibility with legacy rows."""
    try:
        payload = json.loads(value)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid stored plan step") from exc
    if isinstance(payload, dict) and "schema_version" in payload:
        if set(payload) != {"schema_version", "step"}:
            raise ValueError("Invalid versioned plan step")
        if (type(payload["schema_version"]) is not int
                or payload["schema_version"] != PLAN_SCHEMA_VERSION):
            raise ValueError("Unsupported plan schema version")
        payload = payload["step"]
    return validate_plan({"steps": [payload]})[0]


def create_plan(store, client, goal):
    if not isinstance(goal, str) or not 1 <= len(goal.strip()) <= 4000:
        raise ValueError("Invalid goal")
    plan = client.structured_chat([
        {"role": "system", "content": "Составь минимальный план задачи. research используй только "
         "если пользователь просит поиск или нужны актуальные внешние факты. "
         "analyze используй для сравнения предоставленных данных. write создаёт текст. "
         "Для приветствия, перевода и творческого текста достаточно write. "
         "Не добавляй поиск ради поиска. Верни JSON по схеме."},
        {"role": "user", "content": goal}], PLAN_SCHEMA, response_tokens=1024)
    steps = validate_plan(plan)
    task = store.create_task(goal[:120], goal)
    task_execution.set_steps(store, task.id, [serialize_step(step) for step in steps])
    return task


def execute_plan(store, task_id, client, researcher):
    task = store.get_task(task_id)
    if task is None:
        raise ValueError("Task not found")
    if not task_execution.get_steps(store, task_id):
        raise ValueError("Task has no planned steps")
    def execute(instruction):
        step = deserialize_step(instruction)
        if step["kind"] == "research":
            _, pages = researcher.research(step["instruction"], limit=3)
            for page in pages:
                learning.propose_page_candidates(store, page)
            findings = research_analysis.analyze(client, step["instruction"], pages)
            return {"pages": [{"title": p.title, "url": p.url, "content": p.content}
                              for p in pages], "findings": [asdict(f) for f in findings]}
        previous = [json.loads(s["result"]) for s in task_execution.get_steps(store, task_id)
                    if s["status"] == "completed" and s["result"]]
        return {"text": client.chat([
            {"role": "system", "content": "Выполни указанный этап по предоставленным данным. "
             "Отмечай источники и неопределённость."},
            {"role": "user", "content": json.dumps({"goal": task.description, "step": step,
                                                   "previous": previous}, ensure_ascii=False)}],
            response_tokens=1024)}

    def verify(instruction, result):
        return bool(result.get("text", "").strip() or result.get("pages"))

    store.update_task(task_id, status="running")
    try:
        while task_execution.run_next(store, task_id, execute, verify):
            pass
    except Exception:
        store.update_task(task_id, status="blocked")
        raise
    store.update_task(task_id, status="completed")
    return task_execution.get_steps(store, task_id)
