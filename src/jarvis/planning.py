"""Plan and execute research and writing tasks using persisted steps."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from dataclasses import asdict

from jarvis import intent, learning, research_analysis, task_execution
from jarvis.task_contracts import (
    CONTRACT_SCHEMA_VERSION,
    AgentContext,
    AgentResult,
    TaskEvidence,
    TaskPlan,
    TaskStep,
)

PLAN_SCHEMA_VERSION = CONTRACT_SCHEMA_VERSION
_KINDS = {"research", "analyze", "write"}


def requested_goal(text):
    if not isinstance(text, str):
        return None
    match = re.fullmatch(
        r"\s*выполни\s+задачу\s*[:—-]\s*(.+)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    return match.group(1).strip() if match else None


PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "steps": {
            "type": "array",
            "minItems": 1,
            "maxItems": 6,
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": sorted(_KINDS)},
                    "instruction": {"type": "string"},
                    "depends_on": {
                        "type": "array",
                        "items": {"type": "integer", "minimum": 0},
                        "maxItems": 5,
                        "uniqueItems": True,
                    },
                },
                "required": ["kind", "instruction", "depends_on"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["steps"],
    "additionalProperties": False,
}


def validate_plan(plan):
    steps = plan.get("steps") if isinstance(plan, dict) else None
    if not isinstance(steps, list) or not 1 <= len(steps) <= 6:
        raise ValueError("Expected one to six steps")
    validated = TaskPlan.from_dict(
        {"schema_version": PLAN_SCHEMA_VERSION, "goal": "Plan validation", "steps": steps}
    )
    return [step.to_dict() for step in validated.steps]


def serialize_step(step):
    """Persist a plan step in a versioned envelope."""
    return TaskStep.from_dict(step).to_json()


def deserialize_step(value):
    """Read a versioned step while retaining compatibility with legacy rows."""
    return TaskStep.from_json(value).to_dict()


def create_plan(store, client, goal):
    if not isinstance(goal, str) or not 1 <= len(goal.strip()) <= 4000:
        raise ValueError("Invalid goal")
    plan = client.structured_chat(
        [
            {
                "role": "system",
                "content": (
                    "Составь минимальный план задачи. research используй только "
                    "если пользователь просит поиск или нужны актуальные внешние факты. "
                    "analyze используй для сравнения предоставленных данных. write создаёт текст. "
                    "Для приветствия, перевода и творческого текста достаточно write. "
                    "Для каждого шага укажи depends_on: индексы только реально необходимых "
                    "предыдущих шагов (нумерация с нуля); [] означает отсутствие зависимостей. "
                    "Не добавляй зависимость только из-за порядка шагов. Не добавляй поиск ради "
                    "поиска. Верни JSON по схеме."
                ),
            },
            {"role": "user", "content": goal},
        ],
        PLAN_SCHEMA,
        response_tokens=1024,
    )
    task_plan = TaskPlan.from_dict(
        {
            "schema_version": PLAN_SCHEMA_VERSION,
            "goal": goal,
            "steps": plan.get("steps") if isinstance(plan, dict) else None,
        }
    )
    task = store.create_task(goal[:120], goal)
    task_execution.set_plan(store, task.id, task_plan)
    return task


def complete_goal(store, client, researcher, goal):
    parsed = intent.parse_intent(client, goal)
    if parsed.clarification:
        return parsed.clarification, "clarification"
    task = create_plan(store, client, goal)
    lease = task_execution.claim_task(store, task.id, "planner")
    try:
        steps = execute_plan(
            store, task.id, client, researcher,
            agent_id=lease["agent_id"], lease_token=lease["lease_token"],
        )
    except Exception:
        task_execution.release_task(
            store, task.id, lease["agent_id"], lease["lease_token"], status="blocked"
        )
        raise
    for step in reversed(steps):
        result = json.loads(step["result"])
        if result.get("text"):
            return result["text"], task.id
    return "Исследование завершено. Результаты сохранены в шагах задачи.", task.id


def execute_plan(store, task_id, client, researcher, *, agent_id=None, lease_token=None):
    if (agent_id is None) != (lease_token is None):
        raise ValueError("agent_id and lease_token must be supplied together")
    if lease_token is not None:
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise ValueError("agent_id is required")
        lease = task_execution.get_task_lease(store, task_id)
        if (
            lease is None or lease["expired"] or lease["agent_id"] != agent_id.strip()
            or lease["lease_token"] != lease_token
        ):
            raise ValueError("Task lease is missing, expired, or no longer owned by this agent")
    task = store.get_task(task_id)
    if task is None:
        raise ValueError("Task not found")
    if not task_execution.get_steps(store, task_id):
        raise ValueError("Task has no planned steps")
    persisted_plan = task_execution.get_plan(store, task_id)
    task_goal = (
        persisted_plan.goal
        if persisted_plan is not None
        else (task.description or task.title)
    )

    def build_context(instruction):
        step = deserialize_step(instruction)
        steps = task_execution.get_steps(store, task_id)
        running = [
            item for item in steps
            if item["status"] == "running" and item["instruction"] == instruction
        ]
        if len(running) != 1:
            raise RuntimeError("Unable to identify the active plan step")
        position = running[0]["position"]
        if persisted_plan is not None and position < len(persisted_plan.steps):
            step["depends_on"] = list(persisted_plan.steps[position].depends_on)
        results = {
            record["result"].step_position: record["result"]
            for record in task_execution.get_agent_results(store, task_id)
            if record["result"].step_position is not None
        }
        dependencies = []
        for dependency_position in step.get("depends_on", []):
            dependency_step = steps[dependency_position]
            if dependency_step["status"] != "completed":
                raise RuntimeError("A declared dependency has not completed")
            dependency_result = results.get(dependency_position)
            if dependency_result is None:
                raise RuntimeError("A declared dependency has no typed AgentResult")
            dependencies.append(dependency_result)
        return AgentContext.from_dict(
            {
                "schema_version": CONTRACT_SCHEMA_VERSION,
                "task_id": task_id,
                "goal": task_goal,
                "step_position": position,
                "step": step,
                "dependencies": [result.to_dict() for result in dependencies],
            }
        )

    def execute(instruction):
        context = build_context(instruction)
        step = context.step.to_dict()
        if step["kind"] == "research":
            query = step["instruction"]
            if context.dependencies:
                query += "\n\nVerified dependency context:\n" + json.dumps(
                    [item.to_dict() for item in context.dependencies], ensure_ascii=False
                )
            _, pages = researcher.research(query, limit=3)
            for page in pages:
                learning.propose_page_candidates(store, page)
            findings = research_analysis.analyze(client, query, pages)
            return {
                "pages": [
                    {"title": page.title, "url": page.url, "content": page.content}
                    for page in pages
                ],
                "findings": [asdict(finding) for finding in findings],
            }
        return {
            "text": client.chat(
                [
                    {
                        "role": "system",
                        "content": (
                            "Выполни указанный этап по предоставленному типизированному контексту. "
                            "Используй только результаты явно объявленных зависимостей. "
                            "Отмечай источники и неопределённость."
                        ),
                    },
                    {
                        "role": "user",
                        "content": json.dumps(context.to_dict(), ensure_ascii=False),
                    },
                ],
                response_tokens=1024,
            )
        }

    def verify(instruction, result):
        return bool(result.get("text", "").strip() or result.get("pages"))

    def build_agent_result(instruction, result):
        step = deserialize_step(instruction)
        agent_id = {
            "research": "researcher",
            "analyze": "analyst",
            "write": "writer",
        }[step["kind"]]
        summary = result.get("text", "")
        if not summary:
            findings = result.get("findings", [])
            summary = json.dumps(findings, ensure_ascii=False) if findings else (
                "Исследование завершено: " + ", ".join(
                    page.get("title", "Источник") for page in result.get("pages", [])
                )
            )
        evidence = [
            page["url"] for page in result.get("pages", [])
            if isinstance(page.get("url"), str) and page["url"].strip()
        ]
        running = [
            item for item in task_execution.get_steps(store, task_id)
            if item["status"] == "running" and item["instruction"] == instruction
        ]
        if len(running) != 1:
            raise RuntimeError("Unable to identify the active plan step result")
        return AgentResult.from_dict(
            {
                "schema_version": CONTRACT_SCHEMA_VERSION,
                "task_id": task_id,
                "step_position": running[0]["position"],
                "agent_id": agent_id,
                "status": "success",
                "summary": summary[:4000],
                "evidence": evidence[:20],
            }
        )

    def active_step_position(instruction):
        running = [
            item for item in task_execution.get_steps(store, task_id)
            if item["status"] == "running" and item["instruction"] == instruction
        ]
        if len(running) != 1:
            raise RuntimeError("Unable to identify the active plan step")
        return running[0]["position"]

    def build_task_evidence(instruction, result):
        position = active_step_position(instruction)
        records = []
        for page in result.get("pages", [])[:20]:
            if not isinstance(page, dict) or not isinstance(page.get("url"), str):
                continue
            content = page.get("content", "")
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest() if isinstance(content, str) and content else None
            records.append(TaskEvidence.from_dict({
                "schema_version": CONTRACT_SCHEMA_VERSION,
                "task_id": task_id,
                "agent_id": {
                    "research": "researcher", "analyze": "analyst", "write": "writer"
                }[deserialize_step(instruction)["kind"]],
                "kind": "url",
                "uri": page["url"],
                "title": page.get("title", "")[:500] if isinstance(page.get("title", ""), str) else "",
                "content_hash": digest,
                "step_position": position,
            }))
        return records

    def build_task_artifacts(instruction, result):
        position = active_step_position(instruction)
        text_output = result.get("text", "")
        if not text_output and result.get("findings"):
            text_output = json.dumps(result["findings"], ensure_ascii=False, indent=2)
        if not text_output and result.get("pages"):
            text_output = "\n\n".join(
                f"## {page.get('title', 'Source')}\n{page.get('url', '')}\n\n"
                f"{page.get('content', '')[:4000]}"
                for page in result["pages"] if isinstance(page, dict)
            )
        if not text_output:
            return []
        agent = {
            "research": "researcher", "analyze": "analyst", "write": "writer"
        }[deserialize_step(instruction)["kind"]]
        artifact = task_execution.prepare_task_artifact(
            store, task_id, agent, position, text_output,
            kind="agent_output", media_type="text/markdown",
        )
        return [artifact]

    heartbeat_stop = None
    heartbeat_thread = None
    heartbeat_errors = []
    if lease_token is not None:
        lease_duration = max(1.0, lease["expires_at"] - lease["heartbeat_at"])
        heartbeat_interval = max(0.25, min(lease_duration / 3, 20.0))
        heartbeat_stop = threading.Event()

        def keep_lease_alive():
            while not heartbeat_stop.wait(heartbeat_interval):
                try:
                    task_execution.heartbeat_task(
                        store, task_id, agent_id, lease_token,
                        lease_seconds=lease_duration,
                    )
                except (TypeError, ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
                    heartbeat_errors.append(exc)
                    return

        heartbeat_thread = threading.Thread(
            target=keep_lease_alive, name="boboai-task-heartbeat", daemon=True
        )
        heartbeat_thread.start()

    store.update_task(task_id, status="running")
    try:
        while True:
            if heartbeat_errors:
                raise ValueError("Task heartbeat failed; execution ownership is no longer trusted") from heartbeat_errors[0]
            if not task_execution.run_next(
                store, task_id, execute, verify, agent_result_factory=build_agent_result,
                evidence_factory=build_task_evidence, artifact_factory=build_task_artifacts,
                agent_id=agent_id, lease_token=lease_token,
            ):
                break
    except Exception:
        if lease_token is None:
            store.update_task(task_id, status="blocked")
        else:
            task_execution.release_task(
                store, task_id, agent_id, lease_token, status="blocked"
            )
        raise
    finally:
        if heartbeat_stop is not None:
            heartbeat_stop.set()
        if heartbeat_thread is not None:
            heartbeat_thread.join(timeout=2)
    if lease_token is None:
        store.update_task(task_id, status="completed")
    elif heartbeat_errors:
        raise ValueError("Task heartbeat failed; execution ownership is no longer trusted") from heartbeat_errors[0]
    elif not task_execution.release_task(
        store, task_id, agent_id, lease_token, status="completed"
    ):
        raise ValueError("Task lease expired before plan completion could be committed")
    return task_execution.get_steps(store, task_id)
