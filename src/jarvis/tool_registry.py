"""Allowlisted tool catalog used by BoboAI chat orchestration."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from jarvis.memory import MemoryStore
from jarvis.researcher import WebResearcher
from jarvis.tools import GitTools, WindowsTools


def _string(name: str, description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


def _tool_call_key(name: str, arguments: Any) -> str:
    """Stable per-request key preventing duplicate side effects from repeated model calls."""
    try:
        payload = json.dumps(arguments, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        payload = repr(arguments)
    return f"{name}:{payload}"


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {"type": "function", "function": {"name": "run_project_check", "description": "Запустить только один из фиксированных read-only проверочных наборов проекта: Ruff, unittest или pytest. Выполняется внутри разрешённого корня с тайм-аутом; произвольные команды запрещены.", "parameters": {"type": "object", "properties": {"path": _string("path", "Корень локального Python-проекта BoboAI"), "check": {"type": "string", "enum": ["ruff", "unittest", "pytest"]}, "timeout": {"type": "integer", "minimum": 1, "maximum": 300}}, "required": ["path", "check"]}}},
    {"type": "function", "function": {"name": "system_status", "description": "Проверить актуальное состояние компьютера, ОЗУ и дисков.", "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {"name": "list_processes", "description": "Получить текущие процессы компьютера.", "parameters": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50}}, "required": []}}},
    {"type": "function", "function": {"name": "open_target", "description": "Открыть явно запрошенное приложение, разрешённый файл/каталог или URL.", "parameters": {"type": "object", "properties": {"target": _string("target", "Приложение, путь или адрес, который попросил открыть пользователь")}, "required": ["target"]}}},
    {"type": "function", "function": {"name": "list_directory", "description": "Посмотреть содержимое каталога в разрешённых корнях.", "parameters": {"type": "object", "properties": {"path": _string("path", "Путь к каталогу"), "limit": {"type": "integer", "minimum": 1, "maximum": 100}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "read_text_file", "description": "Прочитать текстовый файл в разрешённом корне.", "parameters": {"type": "object", "properties": {"path": _string("path", "Путь к текстовому файлу")}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "web_research", "description": "Найти актуальную информацию в интернете и прочитать найденные страницы.", "parameters": {"type": "object", "properties": {"query": _string("query", "Поисковый запрос")}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "web_fetch", "description": "Открыть и прочитать конкретную публичную веб-страницу по URL из источника или запроса пользователя.", "parameters": {"type": "object", "properties": {"url": _string("url", "Полный публичный URL страницы")}, "required": ["url"]}}},
    {"type": "function", "function": {"name": "memory_search", "description": "Найти ранее сохранённые сведения о пользователе и проектах.", "parameters": {"type": "object", "properties": {"query": _string("query", "Что искать в памяти"), "limit": {"type": "integer", "minimum": 1, "maximum": 20}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "jarvis_health", "description": "Проверить локальный BoboAI, Ollama, микрофон, голосовые модели и базу памяти.", "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {"name": "recent_event_errors", "description": "Прочитать последние ошибки и критические события журнала Windows.", "parameters": {"type": "object", "properties": {"log": {"type": "string", "enum": ["System", "Application"]}, "limit": {"type": "integer", "minimum": 1, "maximum": 20}}, "required": []}}},
    {"type": "function", "function": {"name": "service_status", "description": "Проверить состояние разрешённой службы Windows.", "parameters": {"type": "object", "properties": {"name": {"type": "string", "enum": ["audio", "time", "defender"]}}, "required": ["name"]}}},
    {"type": "function", "function": {"name": "find_windows", "description": "Найти видимые окна по части заголовка.", "parameters": {"type": "object", "properties": {"name": _string("name", "Часть заголовка окна")}, "required": ["name"]}}},
    {"type": "function", "function": {"name": "set_window_state", "description": "Свернуть, развернуть или восстановить найденное окно.", "parameters": {"type": "object", "properties": {"name": _string("name", "Заголовок нужного окна"), "state": {"type": "string", "enum": ["minimize", "maximize", "restore"]}}, "required": ["name", "state"]}}},
    {"type": "function", "function": {"name": "create_text_draft", "description": "Создать новый текстовый черновик в разрешённом корне; существующий файл не перезаписывается.", "parameters": {"type": "object", "properties": {"path": _string("path", "Путь нового .txt или .md файла"), "content": _string("content", "Содержимое черновика")}, "required": ["path", "content"]}}},
    {"type": "function", "function": {"name": "task_list", "description": "Посмотреть сохранённые задачи и их статусы.", "parameters": {"type": "object", "properties": {"status": {"type": "string", "enum": ["pending", "running", "blocked", "completed", "cancelled"]}, "project": _string("project", "Название проекта"), "limit": {"type": "integer", "minimum": 1, "maximum": 100}}, "required": []}}},
    {"type": "function", "function": {"name": "task_create", "description": "Сохранить новую пользовательскую задачу в списке BoboAI.", "parameters": {"type": "object", "properties": {"title": _string("title", "Краткое название задачи"), "description": _string("description", "Подробности задачи"), "project": _string("project", "Название проекта")}, "required": ["title"]}}},
    {"type": "function", "function": {"name": "task_update", "description": "Обновить статус или описание существующей задачи.", "parameters": {"type": "object", "properties": {"id": _string("id", "Идентификатор задачи"), "status": {"type": "string", "enum": ["pending", "running", "blocked", "completed", "cancelled"]}, "title": _string("title", "Новое название"), "description": _string("description", "Новое описание")}, "required": ["id"]}}},
    {"type": "function", "function": {"name": "git_status", "description": "Проверить текущую ветку и изменения локального Git-репозитория без его изменения.", "parameters": {"type": "object", "properties": {"path": _string("path", "Путь к каталогу репозитория")}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "git_diff", "description": "Прочитать diff локального Git-репозитория без его изменения.", "parameters": {"type": "object", "properties": {"path": _string("path", "Путь к каталогу репозитория"), "staged": {"type": "boolean"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "git_recent_commits", "description": "Показать недавние коммиты локального Git-репозитория.", "parameters": {"type": "object", "properties": {"path": _string("path", "Путь к каталогу репозитория"), "limit": {"type": "integer", "minimum": 1, "maximum": 50}}, "required": ["path"]}}},
]


class ToolRegistry:
    """Validates model tool calls and dispatches only registered functions."""

    def __init__(
        self,
        windows: WindowsTools,
        researcher: WebResearcher,
        memory: MemoryStore,
        git: GitTools | None = None,
        allowed_names: set[str] | None = None,
        owner_id: str | None = None,
    ):
        self.windows = windows
        self.researcher = researcher
        self.memory = memory
        self.git = git or GitTools(windows)
        self.allowed_names = allowed_names
        self.owner_id = owner_id
        self._extensions: dict[str, tuple[dict[str, Any], Callable[[dict[str, Any]], dict[str, Any]]]] = {}

    def register(
        self,
        name: str,
        description: str,
        parameters: dict[str, Any],
        handler: Callable[[dict[str, Any]], dict[str, Any]],
    ) -> None:
        """Register one named extension; its schema and handler stay explicit."""
        if not name.isidentifier() or name in {item["function"]["name"] for item in TOOL_DEFINITIONS} or name in self._extensions:
            raise ValueError("Tool name must be a unique Python identifier")
        if not description.strip() or not isinstance(parameters, dict):
            raise ValueError("Tool description and JSON schema are required")
        definition = {
            "type": "function",
            "function": {"name": name, "description": description, "parameters": parameters},
        }
        self._extensions[name] = (definition, handler)

    def for_scope(
        self, memory: MemoryStore, allowed_names: set[str] | None,
        owner_id: str | None = None,
    ) -> ToolRegistry:
        """Create a request-scoped registry with user-owned memory and tool access."""
        scoped = ToolRegistry(
            self.windows,
            self.researcher,
            memory,
            self.git,
            allowed_names=allowed_names,
            owner_id=owner_id,
        )
        scoped._extensions = {
            name: extension
            for name, extension in self._extensions.items()
            if allowed_names is None or name in allowed_names
        }
        return scoped

    @property
    def definitions(self) -> list[dict[str, Any]]:
        definitions = TOOL_DEFINITIONS
        if self.allowed_names is not None:
            definitions = [
                item for item in definitions if item["function"]["name"] in self.allowed_names
            ]
        return [*definitions, *(item[0] for item in self._extensions.values())]

    def execute(self, name: str, arguments: Any) -> dict[str, Any]:
        if self.allowed_names is not None and name not in self.allowed_names and name not in self._extensions:
            raise ValueError("Этот инструмент доступен только разработчику BoboAI")
        if not isinstance(arguments, dict):
            raise TypeError("Параметры инструмента должны быть объектом")
        extension = self._extensions.get(name)
        if extension is not None:
            extension_arguments = dict(arguments)
            if name in {"prepare_file_edit", "prepare_file_create"}:
                if not self.owner_id:
                    raise ValueError("File operation requires an authenticated owner")
                extension_arguments["_owner_id"] = self.owner_id
            return extension[1](extension_arguments)
        if name == "system_status" and not arguments:
            return self.windows.system_status()
        if name == "list_processes" and set(arguments) <= {"limit"}:
            return {"items": [asdict(item) for item in self.windows.list_processes(int(arguments.get("limit", 30)))]}
        if name == "open_target" and set(arguments) == {"target"} and isinstance(arguments["target"], str):
            return self.windows.open_target(arguments["target"])
        if name == "list_directory" and set(arguments) <= {"path", "limit"} and isinstance(arguments.get("path"), str):
            return {"items": [asdict(item) for item in self.windows.list_directory(arguments["path"], int(arguments.get("limit", 50)))]}
        if name == "read_text_file" and set(arguments) == {"path"} and isinstance(arguments["path"], str):
            return self.windows.read_text_file(arguments["path"])
        if name == "web_research" and set(arguments) == {"query"} and isinstance(arguments["query"], str):
            results, pages = self.researcher.research(arguments["query"], limit=5)
            return {"results": [asdict(item) for item in results], "pages": [asdict(page) for page in pages]}
        if name == "web_fetch" and set(arguments) == {"url"} and isinstance(arguments["url"], str):
            return asdict(self.researcher.fetch(arguments["url"]))
        if name == "memory_search" and set(arguments) <= {"query", "limit"} and isinstance(arguments.get("query"), str):
            return {"items": [asdict(item) for item in self.memory.search_memories(arguments["query"], limit=int(arguments.get("limit", 10)))]}
        if name == "jarvis_health" and not arguments:
            return self.windows.jarvis_health()
        if name == "recent_event_errors" and set(arguments) <= {"log", "limit"}:
            return {"items": [asdict(item) for item in self.windows.recent_event_errors(arguments.get("log", "System"), int(arguments.get("limit", 10)))]}
        if name == "service_status" and set(arguments) == {"name"} and isinstance(arguments["name"], str):
            return self.windows.service_status(arguments["name"])
        if name == "find_windows" and set(arguments) == {"name"} and isinstance(arguments["name"], str):
            return {"items": [asdict(item) for item in self.windows.find_windows(arguments["name"])]}
        if name == "set_window_state" and set(arguments) == {"name", "state"} and all(isinstance(arguments[key], str) for key in ("name", "state")):
            windows = self.windows.find_windows(arguments["name"])
            if len(windows) != 1:
                raise ValueError("Найдено не ровно одно окно; уточните заголовок")
            window = windows[0]
            self.windows.set_window_state(window.hwnd, window.pid, arguments["state"])
            return {"title": window.title, "state": arguments["state"]}
        if name == "create_text_draft" and set(arguments) == {"path", "content"} and all(isinstance(arguments[key], str) for key in ("path", "content")):
            return self.windows.create_text_draft(arguments["path"], arguments["content"])
        if name == "task_list" and set(arguments) <= {"status", "project", "limit"}:
            return {
                "items": [
                    asdict(item)
                    for item in self.memory.list_tasks(
                        status=arguments.get("status"),
                        project=arguments.get("project"),
                        limit=int(arguments.get("limit", 50)),
                    )
                ]
            }
        if name == "task_create" and set(arguments) <= {"title", "description", "project"} and isinstance(arguments.get("title"), str):
            return {"item": asdict(self.memory.create_task(**arguments))}
        if name == "task_update" and set(arguments) <= {"id", "status", "title", "description"} and isinstance(arguments.get("id"), str):
            item_id = arguments["id"]
            changes = {key: value for key, value in arguments.items() if key != "id"}
            item = self.memory.update_task(item_id, **changes)
            if item is None:
                raise ValueError("Задача с таким ID не найдена")
            return {"item": asdict(item)}
        if name == "run_project_check" and set(arguments) <= {"path", "check", "timeout"} and {"path", "check"} <= set(arguments) and isinstance(arguments["path"], str) and isinstance(arguments["check"], str) and ("timeout" not in arguments or (isinstance(arguments["timeout"], int) and not isinstance(arguments["timeout"], bool))):
            return self.windows.run_project_check(arguments["path"], arguments["check"], arguments.get("timeout", 180))
        if name == "git_status" and set(arguments) == {"path"} and isinstance(arguments["path"], str):
            return self.git.status(arguments["path"])
        if name == "git_diff" and set(arguments) <= {"path", "staged"} and isinstance(arguments.get("path"), str) and isinstance(arguments.get("staged", False), bool):
            return self.git.diff(arguments["path"], arguments.get("staged", False))
        if name == "git_recent_commits" and set(arguments) <= {"path", "limit"} and isinstance(arguments.get("path"), str):
            return self.git.recent_commits(arguments["path"], int(arguments.get("limit", 10)))
        raise ValueError(f"Вызов инструмента {name!r} или его параметры не разрешены")

    def audit(
        self,
        name: str,
        status: str,
        arguments: Any,
        summary: str,
        conversation_id: str | None,
    ) -> None:
        keys = list(arguments) if isinstance(arguments, dict) else []
        self.memory.log_tool_action(name or "unknown", status, keys, summary, conversation_id)


def _direct_project_check_request(
    message: str, registry: ToolRegistry, conversation_id: str | None
) -> tuple[str, list[dict[str, Any]]] | None:
    """Run explicit fixed project checks directly, without model tool selection."""
    if not isinstance(message, str):
        return None
    normalized = " ".join(message.casefold().split())
    action_requested = any(term in normalized for term in (
        "провер", "запуст", "выполн", "run", "check", "линтер", "прогони",
    ))
    explicit_tool = "run_project_check" in normalized
    all_checks = (
        action_requested
        and any(term in normalized for term in (
            "все проверки", "полная проверка", "полный набор проверок",
            "all checks", "quality checks",
        ))
    )
    requested_checks: list[str] = []
    if all_checks:
        requested_checks = ["ruff", "unittest"]
    elif explicit_tool:
        requested_checks = ["ruff"]
        for name in ("unittest", "pytest"):
            if name in normalized:
                requested_checks = [name]
                break
    elif action_requested:
        if "ruff" in normalized or "линтер" in normalized:
            requested_checks = ["ruff"]
        elif any(term in normalized for term in (
            "unittest", "unit test", "unit-test", "unit-тест", "unit тест",
            "юнит-тест", "юнит тест",
        )):
            requested_checks = ["unittest"]
        elif "pytest" in normalized:
            requested_checks = ["pytest"]
    if not requested_checks:
        return None

    exposed = {item["function"]["name"] for item in registry.definitions}
    if "run_project_check" not in exposed:
        return None

    roots = [Path(item).expanduser() for item in getattr(registry.windows, "allowed_roots", ())]
    requested_path = next(
        (str(root) for root in roots
         if str(root).casefold().rstrip("\\/") in normalized),
        None,
    )
    if requested_path is None:
        requested_path = next(
            (str(root) for root in roots
             if root.is_dir() and (root / "pyproject.toml").is_file()
             and (root / "src" / "jarvis").is_dir()),
            None,
        )
    if requested_path is None:
        error = "Не найден разрешённый корень проекта BoboAI."
        return (
            error,
            [{"tool": "run_project_check", "status": "failed",
              "execution": "direct", "error": "No configured BoboAI project root."}],
        )

    events: list[dict[str, Any]] = []
    summaries: list[str] = []
    for check in requested_checks:
        arguments = {"path": requested_path, "check": check, "timeout": 180}
        try:
            result = registry.execute("run_project_check", arguments)
            status = str(result.get("status", "unknown"))
            event_status = "completed" if status == "passed" else status
            registry.audit(
                "run_project_check", "completed" if status == "passed" else "failed",
                arguments, f"{check} завершился со статусом {status}.", conversation_id,
            )
            events.append({
                "tool": "run_project_check",
                "status": event_status,
                "execution": "direct",
                "result": result,
            })
            summaries.append(
                f"[{check.upper()}] {status.upper()}\n"
                f"Проект: {result.get('path', requested_path)}\n"
                f"Код завершения: {result.get('return_code')}\n"
                f"{result.get('stdout', '')}{result.get('stderr', '')}".rstrip()
            )
        except (ValueError, TypeError, OSError, RuntimeError, KeyError) as exc:
            error = str(exc)[:1000]
            registry.audit("run_project_check", "failed", arguments, error, conversation_id)
            events.append({
                "tool": "run_project_check", "status": "failed",
                "execution": "direct", "error": error,
            })
            summaries.append(f"[{check.upper()}] FAILED\n{error}")
    return "\n\n".join(summaries), events


def _project_root_listing_request(message: str, registry: ToolRegistry) -> str | None:
    """Resolve explicit project-root listing requests to the allowlisted directory tool."""
    if not isinstance(message, str):
        return None
    text = " ".join(message.casefold().split())
    listing = any(term in text for term in (
        "список файлов", "перечисли файлы", "покажи файлы", "содержимое папки",
        "list files", "directory listing",
    ))
    project = any(term in text for term in ("проект", "boboai", "репозитор", "project"))
    root_requested = any(term in text for term in ("корнев", "корень", "root"))
    exposed = {item["function"]["name"] for item in registry.definitions}
    if not (listing and project and root_requested) or "list_directory" not in exposed:
        return None
    for candidate in getattr(registry.windows, "allowed_roots", ()):
        root = Path(candidate).expanduser()
        if root.is_dir() and (
            (root / "src" / "jarvis").is_dir()
            or (root / "scripts" / "run_jarvis.cmd").is_file()
        ):
            return str(root.resolve())
    return None


def _run_direct_project_listing(message: str, registry: ToolRegistry,
                                conversation_id: str | None):
    root = _project_root_listing_request(message, registry)
    if root is None:
        return None
    arguments = {"path": root, "limit": 100}
    try:
        result = registry.execute("list_directory", arguments)
        event = {"tool": "list_directory", "status": "completed",
                 "execution": "direct", "result": result}
        registry.audit("list_directory", "completed", arguments,
                       "Получен фактический список корневого каталога проекта.", conversation_id)
        items = result.get("items", [])
        if not items:
            reply = f"Корневая папка проекта BoboAI пуста: {root}"
        else:
            lines = []
            for item in items:
                kind = "папка" if item.get("kind") == "directory" else "файл"
                lines.append(f"- {kind}: {item.get('name', '(без имени)')}")
            reply = f"Содержимое корневой папки BoboAI ({root}):\n" + "\n".join(lines)
        return reply, [event]
    except (ValueError, TypeError, OSError, RuntimeError, KeyError) as exc:
        event = {"tool": "list_directory", "status": "failed",
                 "execution": "direct", "error": str(exc)[:500]}
        registry.audit("list_directory", "failed", arguments, str(exc), conversation_id)
        return f"Не удалось получить список файлов корневой папки BoboAI: {exc}", [event]


def run_tool_chat(
    client: Any,
    messages: list[dict[str, Any]],
    registry: ToolRegistry,
    max_rounds: int = 4,
    conversation_id: str | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Run a bounded model/tool loop shared by chat and voice interfaces."""
    user_message = messages[-1].get("content", "") if messages else ""
    direct_check = _direct_project_check_request(user_message, registry, conversation_id)
    if direct_check is not None:
        return direct_check
    direct_result = _run_direct_project_listing(user_message, registry, conversation_id)
    if direct_result is not None:
        return direct_result
    events: list[dict[str, Any]] = []
    completed_calls: dict[str, tuple[dict[str, Any], str]] = {}
    if not hasattr(client, "chat_response"):
        return client.chat(messages), events
    for _ in range(max_rounds):
        result = client.chat_response(messages, registry.definitions)
        assistant_message = result["message"]
        calls = assistant_message.get("tool_calls", [])
        if not calls:
            return assistant_message["content"].strip(), events
        messages.append(assistant_message)
        for call in calls:
            function = call.get("function", {}) if isinstance(call, dict) else {}
            if not isinstance(function, dict):
                function = {}
            raw_name = function.get("name")
            name = raw_name if isinstance(raw_name, str) else "unknown"
            arguments = function.get("arguments", {})
            call_key = _tool_call_key(name, arguments)
            if call_key in completed_calls:
                _, content = completed_calls[call_key]
                events.append({
                    "tool": name, "status": "deduplicated",
                    "detail": "Повтор идентичного вызова в рамках задачи; повторное выполнение предотвращено.",
                })
            else:
                try:
                    result_value = registry.execute(name, arguments)
                    event = {"tool": name, "status": "completed", "result": result_value}
                    content = json.dumps(result_value, ensure_ascii=False)
                    registry.audit(name, "completed", arguments, "Вызов завершён.", conversation_id)
                except (ValueError, TypeError, OSError, RuntimeError, KeyError) as exc:
                    error = str(exc)[:500]
                    event = {"tool": name, "status": "failed", "error": error}
                    content = json.dumps({"error": error}, ensure_ascii=False)
                    registry.audit(name or "unknown", "failed", arguments, error, conversation_id)
                events.append(event)
                completed_calls[call_key] = (event, content)
            messages.append({"role": "tool", "tool_name": name or "unknown", "content": content})
    return "Не удалось завершить обработку инструментов за отведённое число шагов.", events


def run_tool_chat_stream(client, messages, registry, conversation_id=None, max_rounds=4):
    """Yield text and tool events while Ollama generates the final answer."""
    user_message = messages[-1].get("content", "") if messages else ""
    direct_check = _direct_project_check_request(user_message, registry, conversation_id)
    if direct_check is not None:
        reply, events = direct_check
        yield "tool", events[0]
        yield "token", reply
        yield "done", (reply, events)
        return
    direct_result = _run_direct_project_listing(user_message, registry, conversation_id)
    if direct_result is not None:
        reply, events = direct_result
        yield "tool", events[0]
        yield "token", reply
        yield "done", (reply, events)
        return
    events = []
    completed_calls = {}
    for _ in range(max_rounds):
        text = ""
        calls = []
        for part in client.chat_stream(messages, registry.definitions):
            text += part.get("content", "")
            calls.extend(part.get("tool_calls") or [])
            if part.get("content"):
                yield "token", part["content"]
        if not calls:
            yield "done", (text.strip(), events)
            return
        messages.append({"role": "assistant", "content": text, "tool_calls": calls})
        for call in calls:
            function = call.get("function", {}) if isinstance(call, dict) else {}
            name = function.get("name", "unknown")
            arguments = function.get("arguments", {})
            call_key = _tool_call_key(name, arguments)
            if call_key in completed_calls:
                _, content = completed_calls[call_key]
                event = {
                    "tool": name, "status": "deduplicated",
                    "detail": "Повтор идентичного вызова в рамках задачи; повторное выполнение предотвращено.",
                }
            else:
                try:
                    result = registry.execute(name, arguments)
                    event = {"tool": name, "status": "completed", "result": result}
                    content = json.dumps(result, ensure_ascii=False)
                    registry.audit(name, "completed", arguments, "Вызов завершён.", conversation_id)
                except (ValueError, TypeError, OSError, RuntimeError, KeyError) as exc:
                    error = str(exc)[:500]
                    event = {"tool": name, "status": "failed", "error": error}
                    content = json.dumps({"error": error}, ensure_ascii=False)
                    registry.audit(name, "failed", arguments, error, conversation_id)
                completed_calls[call_key] = (event, content)
            events.append(event)
            yield "tool", event
            messages.append({"role": "tool", "tool_name": name, "content": content})
    yield "done", ("Не удалось завершить обработку инструментов.", events)
