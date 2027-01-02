"""Local API with SQLite-backed account sessions for BoboAI."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import time
from dataclasses import asdict
from datetime import datetime
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit
from urllib.request import url2pathname

from jarvis import community, learning, planning, task_execution, vision
from jarvis.accounts import AccountError, AccountStore
from jarvis.build_info import REVISION
from jarvis.config import Settings
from jarvis.memory import MemoryStore
from jarvis.memory.cognitive import CognitiveMemory
from jarvis.memory.commands import resolve_memory_command
from jarvis.memory.context import chat_context
from jarvis.memory.suggestions import list_suggestions, review_suggestion, suggest_from_dialogue
from jarvis.model_router import ModelRouter
from jarvis.ollama import OllamaClient, OllamaError
from jarvis.researcher import WebResearcher
from jarvis.tool_registry import ToolRegistry, run_tool_chat, run_tool_chat_stream
from jarvis.tools import WindowsToolError, WindowsTools

MAX_BODY_BYTES = 32_768
MAX_HISTORY_MESSAGES = 20
MAX_MESSAGE_CHARS = 8_000
SYSTEM_PROMPT = (
    "Ты BoboAI, локальный персональный ИИ-ассистент. Отвечай на языке, заданном настройками профиля, "
    "ясно и по делу. Не выдумывай факты, источники, действия или детали инфраструктуры. "
    "Не выдавай догадки за подтверждённое; если точных данных нет, прямо скажи, "
    "что не знаешь. Не утверждай, что выполнил действия на компьютере, "
    "если инструмент этого не подтвердил. Для текущих данных о компьютере и "
    "внешнем мире вызывай соответствующий инструмент. Для явных просьб открыть "
    "приложение, файл или сайт вызывай инструмент открытия. Для создания, просмотра "
    "и изменения задач используй task-инструменты. Для проверки ветки, статуса, diff "
    "и истории локального Git используй git-инструменты. Для проверок Python-проекта применяй только run_project_check (ruff, unittest или pytest); не запускай произвольные команды и не заявляй об успехе без результата инструмента. Если подходящего "
    "инструмента нет или он вернул ошибку, сообщи об этом прямо. Для изменения "
    "существующего текстового файла используй prepare_file_edit; для нового исходного файла "
    "используй prepare_file_create. Создание и изменение подготавливаются и требуют подтверждения "
    "пользователя; не называй файл созданным или изменённым до успешного подтверждения."
)
USER_TOOL_NAMES = {
    "web_research",
    "web_fetch",
    "memory_search",
    "task_list",
    "task_create",
    "task_update",
    "jarvis_health",
}


def origin_is_allowed(origin: str | None, host: str, forwarded_proto: str = "") -> bool:
    """Allow non-browser API clients and enforce exact same-origin for browser mutations."""
    if not origin:
        return True
    scheme = forwarded_proto.split(",", 1)[0].strip().lower()
    if scheme not in {"http", "https"}:
        scheme = "http"
    parsed = urlsplit(origin)
    return (
        parsed.scheme == scheme and bool(parsed.netloc)
        and parsed.netloc.casefold() == host.casefold()
        and not parsed.username and not parsed.password
        and not parsed.path and not parsed.query and not parsed.fragment
    )


def conversation_messages(
    payload: Any, settings: Settings | None = None, response_language: str = "ru"
) -> list[dict[str, str]]:
    if not isinstance(payload, dict):
        raise TypeError("Request body must be a JSON object")
    message = payload.get("message")
    if not isinstance(message, str) or not message.strip():
        raise ValueError("message must be a non-empty string")
    if len(message) > MAX_MESSAGE_CHARS:
        raise ValueError(f"message must be at most {MAX_MESSAGE_CHARS} characters")

    history = payload.get("history", [])
    if not isinstance(history, list) or len(history) > MAX_HISTORY_MESSAGES:
        raise ValueError(f"history must contain at most {MAX_HISTORY_MESSAGES} messages")
    configured = settings or Settings.from_env()
    local_time = datetime.now().astimezone().isoformat(timespec="seconds")
    messages = [
        {
            "role": "system",
            "content": (
                f"{SYSTEM_PROMPT} {community.language_instruction(response_language)} "
                f"Текущие дата и время компьютера: {local_time}. "
                "Если спрашивают время или дату, отвечай по этому значению и не угадывай. "
                f"Подключение: локальный Ollama API {configured.ollama_url}, "
                f"модель {configured.model}. Не называй облачный сервер без оснований."
            ),
        }
    ]
    for item in history:
        if not isinstance(item, dict):
            raise TypeError("each history item must be an object")
        role, content = item.get("role"), item.get("content")
        if role not in {"user", "assistant"} or not isinstance(content, str) or not content.strip():
            raise ValueError("history items need a user/assistant role and non-empty content")
        if len(content) > MAX_MESSAGE_CHARS:
            raise ValueError(f"history content must be at most {MAX_MESSAGE_CHARS} characters")
        messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": message.strip()})
    return messages


def voice_input_devices() -> tuple[list[dict[str, Any]], int | None]:
    """Return currently available input devices without importing audio at startup."""
    try:
        import sounddevice as sd
    except ImportError as exc:
        raise RuntimeError("sounddevice is unavailable") from exc
    all_devices = sd.query_devices()
    devices = [
        {"index": index, "name": str(item["name"]), "channels": int(item["max_input_channels"])}
        for index, item in enumerate(all_devices)
        if item["max_input_channels"] > 0
    ]
    default_index = sd.default.device[0]
    default_name = (
        str(all_devices[default_index]["name"])
        if isinstance(default_index, int) and 0 <= default_index < len(all_devices)
        else None
    )
    for item in devices:
        item["default"] = item["name"] == default_name
    return devices, default_index if isinstance(default_index, int) else None


def make_handler(
    settings: Settings,
    client: OllamaClient | None = None,
    memory: MemoryStore | None = None,
    windows: WindowsTools | None = None,
    researcher: WebResearcher | None = None,
) -> type[BaseHTTPRequestHandler]:
    model_router = ModelRouter(settings, primary_client=client)
    ollama = model_router.primary
    embedding_client = client if client is not None else model_router.embeddings
    project_root = Path(__file__).resolve().parents[2]
    memories = memory or MemoryStore(
        os.getenv("JARVIS_MEMORY_DB", str(project_root / "data" / "jarvis.sqlite3"))
    )
    accounts = AccountStore(memories.path)
    windows_tools = windows or WindowsTools()
    web_researcher = researcher or WebResearcher()
    tool_registry = ToolRegistry(windows_tools, web_researcher, memories)
    pending_file_edits: dict[str, dict[str, Any]] = {}
    auth_attempts: dict[str, list[float]] = {}
    auth_attempts_lock = threading.Lock()

    def allow_auth_attempt(client_ip: str) -> tuple[bool, int]:
        now = time.monotonic()
        with auth_attempts_lock:
            recent = [stamp for stamp in auth_attempts.get(client_ip, []) if now - stamp < 60]
            if len(recent) >= 5:
                auth_attempts[client_ip] = recent
                return False, max(1, int(60 - (now - recent[0])))
            recent.append(now)
            auth_attempts[client_ip] = recent
            return True, 0

    def clear_auth_attempts(client_ip: str) -> None:
        with auth_attempts_lock:
            auth_attempts.pop(client_ip, None)

    def prepare_file_edit(arguments: dict[str, Any]) -> dict[str, Any]:
        if set(arguments) != {"path", "content", "_owner_id"} or not all(
            isinstance(arguments[key], str)
            for key in ("path", "content", "_owner_id")
        ) or not arguments["_owner_id"]:
            raise ValueError("File edit needs an authenticated owner")
        details = windows_tools.validate_text_edit(arguments["path"], arguments["content"])
        target = Path(details["path"])
        stat = target.stat()
        token = secrets.token_urlsafe(24)
        pending_file_edits[token] = {
            "owner_id": arguments["_owner_id"],
            "path": details["path"],
            "content": arguments["content"],
            "expected_size": stat.st_size,
            "expected_modified_ns": stat.st_mtime_ns,
            "expires_at": time.monotonic() + 180,
        }
        return {
            "confirmation_required": True,
            "token": token,
            "path": details["path"],
            "old_size_bytes": details["old_size_bytes"],
            "new_size_bytes": details["new_size_bytes"],
            "expires_in_seconds": 180,
        }

    tool_registry.register(
        "prepare_file_edit",
        "Подготовить замену существующего текстового файла с исходным кодом или документацией в разрешённом корне. Ничего не записывать: вернуть действие для явного подтверждения пользователем.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Путь к существующему текстовому файлу кода или документации"},
                "content": {"type": "string", "description": "Полный новый текст файла"},
            },
            "required": ["path", "content"],
        },
        prepare_file_edit,
    )

    def prepare_file_create(arguments: dict[str, Any]) -> dict[str, Any]:
        if set(arguments) != {"path", "content", "_owner_id"} or not all(
            isinstance(arguments[key], str)
            for key in ("path", "content", "_owner_id")
        ) or not arguments["_owner_id"]:
            raise ValueError("File creation requires an authenticated owner")
        details = windows_tools.validate_new_text_file(arguments["path"], arguments["content"])
        token = secrets.token_urlsafe(24)
        pending_file_edits[token] = {
            "owner_id": arguments["_owner_id"],
            "operation": "create",
            "path": details["path"],
            "content": arguments["content"],
            "new_size_bytes": details["new_size_bytes"],
            "expires_at": time.monotonic() + 180,
        }
        return {
            "confirmation_required": True,
            "operation": "create",
            "token": token,
            "path": details["path"],
            "new_size_bytes": details["new_size_bytes"],
            "expires_in_seconds": 180,
        }

    tool_registry.register(
        "prepare_file_create",
        "Подготовить создание нового файла исходного кода или веб-ресурса (.py, .html, .css, .js и других разрешённых типов) в существующем разрешённом каталоге. Не записывать файл до отдельного подтверждения пользователя. Не использовать для изменения существующего файла.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Полный путь нового файла внутри разрешённого корня"},
                "content": {"type": "string", "description": "Полное содержимое нового файла"},
            },
            "required": ["path", "content"],
        },
        prepare_file_create,
    )

    class JarvisHandler(BaseHTTPRequestHandler):
        server_version = "BoboAI/0.1"

        def handle(self) -> None:
            # A browser may close a long-running request; the API process must survive.
            try:
                super().handle()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return

        def _require_same_origin(self) -> bool:
            if origin_is_allowed(
                self.headers.get("Origin"), self.headers.get("Host", ""),
                self.headers.get("X-Forwarded-Proto", ""),
            ):
                return True
            self._send_json(403, {
                "error": "origin_not_allowed",
                "detail": "Запрос отклонён: источник не совпадает с адресом BoboAI.",
            })
            return False

        def _send_json(
            self, status: int, value: dict[str, Any], headers: dict[str, str] | None = None
        ) -> None:
            body = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for name, content in (headers or {}).items():
                self.send_header(name, content)
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self, max_bytes=MAX_BODY_BYTES) -> dict[str, Any]:
            content_length = int(self.headers.get("Content-Length", "0"))
            if content_length <= 0 or content_length > max_bytes:
                raise ValueError("request body size is invalid")
            payload = json.loads(self.rfile.read(content_length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise TypeError("request body must be a JSON object")
            return payload

        def _send_invalid(self, exc: Exception) -> None:
            self._send_json(400, {"error": "invalid_request", "detail": str(exc)})

        def _current_user(self) -> dict[str, Any] | None:
            cookies = SimpleCookie()
            try:
                cookies.load(self.headers.get("Cookie", ""))
            except CookieError:
                return None
            morsel = cookies.get("jarvis_session")
            return accounts.session_user(morsel.value) if morsel else None

        def _session_cookie(self, token: str, *, clear: bool = False) -> str:
            age = 0 if clear else 12 * 60 * 60
            value = "" if clear else token
            secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "").lower() == "https" else ""
            return f"jarvis_session={value}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict{secure}"

        def _auth_attempt_allowed(self) -> bool:
            client_ip = self.client_address[0]
            allowed, retry_after = allow_auth_attempt(client_ip)
            if not allowed:
                self._send_json(
                    429,
                    {
                        "error": "too_many_attempts",
                        "detail": f"Слишком много попыток. Повторите через {retry_after} сек.",
                    },
                )
            return allowed

        def _require_auth(self) -> bool:
            self.jarvis_user = self._current_user()
            if self.jarvis_user:
                self.user_memory = MemoryStore(memories.path, owner_id=self.jarvis_user["id"])
                return True
            self._send_json(401, {"error": "unauthorized", "detail": "Войдите в учётную запись BoboAI."})
            return False

        def _require_developer(self) -> bool:
            if not self._require_auth():
                return False
            if self.jarvis_user["role"] == "developer":
                return True
            self._send_json(403, {"error": "developer_required", "detail": "Эта функция доступна разработчику BoboAI."})
            return False

        def do_GET(self) -> None:
            request = urlsplit(self.path)
            if request.path == "/app/version" and not request.query:
                self._send_json(200, {"revision": REVISION})
                return
            # BOBOAI_STATIC_ASSETS_HANDLER
            if request.path.startswith("/assets/"):
                relative = unquote(request.path.lstrip("/"))

                if "\\" in relative or any(
                    part in ("", ".", "..")
                    for part in relative.split("/")
                ):
                    self._send_json(404, {"error": "not_found"})
                    return

                asset_root = (project_root / "interface").resolve()
                asset_path = (asset_root / relative).resolve()

                try:
                    asset_path.relative_to(asset_root)
                except ValueError:
                    self._send_json(404, {"error": "not_found"})
                    return

                if not asset_path.is_file():
                    self._send_json(404, {"error": "asset_not_found"})
                    return

                try:
                    body = asset_path.read_bytes()
                except OSError:
                    self._send_json(404, {"error": "asset_not_found"})
                    return

                content_type = {
                    ".css": "text/css; charset=utf-8",
                    ".js": "application/javascript; charset=utf-8",
                }.get(asset_path.suffix.lower())
                if not content_type:
                    self._send_json(404, {"error": "unsupported_asset_type"})
                    return

                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(body)
                return
            if request.path == "/" and not request.query:
                page = project_root / "interface" / "index.html"
                try:
                    body = page.read_bytes()
                except OSError:
                    self._send_json(404, {"error": "interface_not_found"})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if request.path == "/auth/status" and not request.query:
                user = self._current_user()
                self._send_json(
                    200,
                    {
                        "registration_required": accounts.count_users() == 0,
                        "authenticated": user is not None,
                        "user": user,
                    },
                )
                return
            if request.path == "/auth/me" and not request.query:
                self._send_json(200, {"user": self._current_user()})
                return
            if not self._require_auth():
                return
            if request.path == "/audit":
                if not self._require_developer():
                    return
                query = parse_qs(request.query)
                try:
                    items = self.user_memory.list_tool_actions(int(query.get("limit", [100])[0]))
                except (ValueError, TypeError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": items})
                return
            if request.path == "/conversations":
                query = parse_qs(request.query)
                try:
                    items = self.user_memory.list_conversations(int(query.get("limit", [100])[0]))
                except (ValueError, TypeError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": items})
                return
            if request.path.startswith("/conversations/") and not request.query:
                conversation_id = request.path.removeprefix("/conversations/")
                if not self.user_memory.conversation_exists(conversation_id):
                    self._send_json(404, {"error": "conversation_not_found"})
                    return
                self._send_json(
                    200,
                    {
                        "id": conversation_id,
                        "messages": self.user_memory.get_messages(conversation_id, limit=500),
                    },
                )
                return
            pending_prefix = "/tools/files/pending-edit/"
            if request.path.startswith(pending_prefix) and not request.query:
                if not self._require_developer():
                    return
                token = request.path.removeprefix(pending_prefix)
                pending = pending_file_edits.get(token)
                if pending is None or pending["expires_at"] < time.monotonic():
                    pending_file_edits.pop(token, None)
                    self._send_json(410, {"error": "edit_expired"})
                    return
                if pending["owner_id"] != self.jarvis_user["id"]:
                    self._send_json(404, {"error": "edit_not_found"})
                    return
                self._send_json(200, {"path": pending["path"], "content": pending["content"]})
                return
            if request.path == "/system/resources" and not request.query:
                if not self._require_developer():
                    return
                try:
                    self._send_json(200, model_router.resources.snapshot())
                except (OSError, RuntimeError) as exc:
                    self._send_json(503, {"error": "resource_snapshot_unavailable", "detail": str(exc)})
                return
            if request.path == "/coding/catalog" and not request.query:
                from jarvis import coding

                quality_model = model_router.coding.settings.model
                fast_model = model_router.primary.settings.model
                reviewer_model = os.getenv("JARVIS_REVIEWER_MODEL", "").strip() or fast_model
                try:
                    installed_models = {name.removesuffix(":latest") for name in ollama.list_models()}
                    quality_installed = quality_model.removesuffix(":latest") in installed_models
                    fast_installed = fast_model.removesuffix(":latest") in installed_models
                    reviewer_installed = reviewer_model.removesuffix(":latest") in installed_models
                except OllamaError:
                    quality_installed = fast_installed = reviewer_installed = None
                self._send_json(200, {
                    "model": quality_model, "installed": quality_installed,
                    "fast_model": fast_model, "fast_installed": fast_installed,
                    "quality_model": quality_model, "quality_installed": quality_installed,
                    "reviewer_model": reviewer_model, "reviewer_installed": reviewer_installed,
                    "default_mode": "auto",
                    "docs_ready": (coding.coding_docs.ROOT / "index.sqlite3").exists(),
                    "plugins": coding.catalog(),
                })
                return
            if request.path == "/research/search":
                query = parse_qs(request.query)
                try:
                    text_query = query.get("q", [""])[0]
                    limit = int(query.get("limit", [5])[0])
                    results = web_researcher.search(text_query, limit)
                except (ValueError, TypeError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"query": text_query, "items": [asdict(item) for item in results]})
                return
            if request.path == "/voice/devices" and not request.query:
                try:
                    devices, default_index = voice_input_devices()
                except RuntimeError as exc:
                    self._send_json(503, {"error": "audio_unavailable", "detail": str(exc)})
                    return
                config_path = project_root / "config" / "voice.json"
                try:
                    configured = json.loads(config_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    configured = {}
                selected_index = configured.get("input_device_index")
                self._send_json(
                    200,
                    {
                        "items": devices,
                        "default_index": default_index,
                        "selected_index": selected_index,
                        "selected_name": os.getenv("JARVIS_VOICE_DEVICE") or configured.get("input_device"),
                    },
                )
                return
            if request.path == "/project/index/status" and not request.query:
                if not self._require_developer():
                    return
                from jarvis.memory.project_semantic import semantic_stats
                index = self.user_memory.path.with_name("boboai_project_index.sqlite3")
                if not index.exists():
                    self._send_json(200, {"state": "pending", "embedded": 0, "total": 0})
                    return
                try:
                    result = semantic_stats(index, settings.embedding_model)
                except (OSError, ValueError, __import__("sqlite3").Error) as exc:
                    self._send_json(503, {"error": "index_unavailable", "detail": str(exc)})
                    return
                self._send_json(200, result)
                return
            if request.path == "/preferences" and not request.query:
                self._send_json(200, community.preferences(self.user_memory))
                return
            if request.path == "/shared":
                query = parse_qs(request.query)
                try:
                    items = community.list_shared(self.user_memory, query.get("q", [""])[0])
                except (ValueError, TypeError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": items})
                return
            if request.path == "/cognitive-memory/retrieve":
                query = parse_qs(request.query)
                try:
                    search_text = query.get("q", [""])[0]
                    project = query.get("project", [None])[0]
                    limit = int(query.get("limit", [5])[0])
                    cognitive = CognitiveMemory(
                        self.user_memory.path,
                        owner_id=self.user_memory.owner_id or "default",
                        initialize=False,
                    )
                    items = cognitive.retrieve_promoted(
                        search_text, limit=limit, project=project,
                        embedding_client=embedding_client,
                    )
                    for item in items:
                        item["provenance"] = json.loads(item.pop("provenance_json"))
                except (ValueError, TypeError, __import__("sqlite3").Error) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(
                    200, {"query": search_text, "project": project, "items": items}
                )
                return
            if request.path == "/cognitive-memory/candidate-links":
                query = parse_qs(request.query)
                try:
                    candidate_id = query.get("candidate_id", [""])[0]
                    cognitive = CognitiveMemory(
                        self.user_memory.path,
                        owner_id=self.user_memory.owner_id or "default",
                        initialize=False,
                    )
                    items = cognitive.list_candidate_links(candidate_id)
                except (ValueError, TypeError, __import__("sqlite3").Error) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": items})
                return
            if request.path == "/cognitive-memory/episode-links":
                query = parse_qs(request.query)
                try:
                    episode_id = query.get("episode_id", [""])[0]
                    cognitive = CognitiveMemory(
                        self.user_memory.path,
                        owner_id=self.user_memory.owner_id or "default",
                        initialize=False,
                    )
                    items = cognitive.list_episode_links(episode_id)
                except (ValueError, TypeError, __import__("sqlite3").Error) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": items})
                return
            if request.path in {"/cognitive-memory/episodes", "/cognitive-memory/candidates"}:
                query = parse_qs(request.query)
                try:
                    limit = int(query.get("limit", [100])[0])
                    cognitive = CognitiveMemory(
                        self.user_memory.path,
                        owner_id=self.user_memory.owner_id or "default",
                        initialize=False,
                    )
                    if request.path.endswith("/episodes"):
                        items = cognitive.list_episodes(limit=limit)
                    else:
                        state = query.get("state", [None])[0]
                        items = cognitive.list_candidates(state, limit=limit)
                        for item in items:
                            item["provenance"] = json.loads(item.pop("provenance_json"))
                            validation = item.pop("validation_json")
                            item["validation"] = json.loads(validation) if validation else None
                except (ValueError, TypeError, __import__("sqlite3").Error) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": items})
                return
            if request.path == "/learning":
                query = parse_qs(request.query)
                try:
                    items = learning.list_entries(self.user_memory, query.get("status", [None])[0],
                                                  int(query.get("limit", [100])[0]))
                except (ValueError, TypeError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": items})
                return
            if request.path == "/device/specs" and not request.query:
                from jarvis.device_specs import device_specs
                self._send_json(200, device_specs())
                return
            if request.path == "/voice/status" and not request.query:
                from jarvis.voice.web_service import status
                self._send_json(200, status())
                return
            if request.path == "/memory/suggestions" and not request.query:
                self._send_json(200, {"items": list_suggestions(self.user_memory)})
                return
            if request.path == "/memory/page":
                query = parse_qs(request.query)
                try:
                    cursor = query.get("before_id", [None])[0]
                    items, next_id = self.user_memory.memory_page(
                        kind=query.get("kind", [None])[0],
                        project=query.get("project", [None])[0],
                        before_id=int(cursor) if cursor is not None else None,
                        limit=int(query.get("limit", [50])[0]),
                    )
                except (ValueError, TypeError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": [asdict(item) for item in items],
                                      "next_before_id": next_id})
                return
            if request.path == "/memory":
                query = parse_qs(request.query)
                try:
                    items = self.user_memory.search_memories(
                        query.get("q", [""])[0],
                        kind=query.get("kind", [None])[0],
                        project=query.get("project", [None])[0],
                        limit=int(query.get("limit", [50])[0]),
                        include_archived=query.get("archived", ["0"])[0] == "1",
                    )
                except (ValueError, TypeError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": [asdict(item) for item in items]})
                return
            if request.path.startswith("/tasks/") and request.path.endswith("/lease"):
                task_id = request.path[len("/tasks/"):-len("/lease")]
                try:
                    lease = task_execution.get_task_lease(self.user_memory, task_id)
                except ValueError as exc:
                    self._send_invalid(exc)
                    return
                if lease is None:
                    self._send_json(200, {"lease": None})
                else:
                    # Fencing tokens are secrets: only expose lease status, never the token.
                    lease.pop("lease_token", None)
                    self._send_json(200, {"lease": lease})
                return
            if request.path.startswith("/tasks/") and "/artifacts/" in request.path and not request.query:
                parts = request.path.split("/")
                if len(parts) != 5 or parts[3] != "artifacts":
                    self._send_json(404, {"error": "not_found"})
                    return
                task_id = unquote(parts[2])
                try:
                    artifact_id = int(parts[4])
                    records = task_execution.get_task_artifacts(self.user_memory, task_id)
                    record = next((item for item in records if item["id"] == artifact_id), None)
                    if record is None:
                        self._send_json(404, {"error": "artifact_not_found"})
                        return
                    artifact = record["artifact"]
                    parsed = urlsplit(artifact.uri)
                    if parsed.scheme != "file" or parsed.netloc:
                        self._send_json(404, {"error": "artifact_not_available"})
                        return
                    parent = Path(self.user_memory.path).resolve().parent
                    root_candidate = parent / "task_artifacts"
                    if root_candidate.is_symlink():
                        self._send_json(404, {"error": "artifact_not_found"})
                        return
                    artifact_root = root_candidate.resolve()
                    candidate = Path(url2pathname(unquote(parsed.path)))
                    if candidate.is_symlink():
                        self._send_json(404, {"error": "artifact_not_found"})
                        return
                    artifact_path = candidate.resolve()
                    artifact_path.relative_to(artifact_root)
                    if not artifact_path.is_file():
                        self._send_json(404, {"error": "artifact_not_found"})
                        return
                    content = artifact_path.read_bytes()
                    if (
                        len(content) != artifact.size_bytes
                        or hashlib.sha256(content).hexdigest() != artifact.content_hash
                    ):
                        self._send_json(409, {"error": "artifact_integrity_failed"})
                        return
                except (ValueError, OSError):
                    self._send_json(404, {"error": "artifact_not_found"})
                    return
                self.send_response(200)
                self.send_header("Content-Type", artifact.media_type)
                self.send_header("Content-Length", str(len(content)))
                self.send_header(
                    "Content-Disposition",
                    "attachment; filename*=UTF-8''" + quote(artifact_path.name),
                )
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(content)
                return
            if request.path.startswith("/tasks/") and request.path.endswith("/results"):
                task_id = request.path[len("/tasks/"):-len("/results")]
                try:
                    items = task_execution.get_agent_results(self.user_memory, task_id)
                except ValueError as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": [
                    {"id": item["id"], "created_at": item["created_at"],
                     "result": asdict(item["result"])}
                    for item in items
                ]})
                return
            if request.path.startswith("/tasks/") and request.path.endswith("/evidence"):
                task_id = request.path[len("/tasks/"):-len("/evidence")]
                query = parse_qs(request.query)
                try:
                    position = query.get("step_position", [None])[0]
                    items = task_execution.get_task_evidence(
                        self.user_memory, task_id,
                        step_position=int(position) if position is not None else None,
                    )
                except (ValueError, TypeError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": [
                    {"id": item["id"], "created_at": item["created_at"],
                     "evidence": asdict(item["evidence"])}
                    for item in items
                ]})
                return
            if request.path.startswith("/tasks/") and request.path.endswith("/artifacts"):
                task_id = request.path[len("/tasks/"):-len("/artifacts")]
                query = parse_qs(request.query)
                try:
                    position = query.get("step_position", [None])[0]
                    items = task_execution.get_task_artifacts(
                        self.user_memory, task_id,
                        step_position=int(position) if position is not None else None,
                    )
                except (ValueError, TypeError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": [
                    {"id": item["id"], "created_at": item["created_at"],
                     "artifact": asdict(item["artifact"])}
                    for item in items
                ]})
                return
            if request.path.startswith("/tasks/") and request.path.endswith("/steps"):
                task_id = request.path[len("/tasks/"):-len("/steps")]
                try:
                    items = task_execution.get_steps(self.user_memory, task_id)
                except ValueError as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": items})
                return
            if request.path == "/tasks":
                query = parse_qs(request.query)
                try:
                    items = self.user_memory.list_tasks(
                        status=query.get("status", [None])[0],
                        project=query.get("project", [None])[0],
                        limit=int(query.get("limit", [100])[0]),
                    )
                except (ValueError, TypeError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": [asdict(item) for item in items]})
                return
            if request.path == "/tools/system/status" and not request.query:
                if not self._require_developer():
                    return
                try:
                    status = windows_tools.system_status()
                except WindowsToolError as exc:
                    self._send_json(503, {"error": "tool_unavailable", "detail": str(exc)})
                    return
                self._send_json(200, status)
                return
            if request.path == "/tools/processes":
                if not self._require_developer():
                    return
                query = parse_qs(request.query)
                try:
                    limit = int(query.get("limit", [30])[0])
                    processes = windows_tools.list_processes(limit)
                except (ValueError, TypeError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": [asdict(item) for item in processes]})
                return
            if request.path == "/tools/events/errors":
                if not self._require_developer():
                    return
                query = parse_qs(request.query)
                try:
                    log = query.get("log", ["System"])[0]
                    limit = int(query.get("limit", [10])[0])
                    events = windows_tools.recent_event_errors(log, limit)
                except (ValueError, TypeError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": [asdict(event) for event in events]})
                return
            if request.path.startswith("/tools/services/"):
                if not self._require_developer():
                    return
                service_name = request.path.removeprefix("/tools/services/")
                if request.query:
                    self._send_json(404, {"error": "not_found"})
                    return
                try:
                    status = windows_tools.service_status(service_name)
                except ValueError as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, status)
                return
            if request.path == "/tools/health" and not request.query:
                self._send_json(200, windows_tools.jarvis_health())
                return
            if request.path != "/health" or request.query:
                self._send_json(404, {"error": "not_found"})
                return
            status = model_router.status()
            if not status["ollama"]:
                self._send_json(503, {"status": "unavailable", **status})
                return
            installed = status["models"]["primary"]["installed"]
            self._send_json(
                200 if installed else 503,
                {
                    "status": "ok" if installed else "model_missing",
                    "ollama": True,
                    "model": settings.model,
                    "model_installed": installed,
                    "models": status["models"],
                },
            )

        def do_POST(self) -> None:
            if not self._require_same_origin():
                return
            request = urlsplit(self.path)
            if request.path == "/auth/register" and not request.query:
                if not self._auth_attempt_allowed():
                    return
                try:
                    payload = self._read_json()
                    if not {"name", "birth_date", "pin"} <= set(payload) or not set(payload) <= {
                        "name", "birth_date", "pin", "developer_code"
                    }:
                        raise ValueError("Нужны имя, дата рождения и PIN; код разработчика необязателен.")
                    developer_code = payload.get("developer_code", "")
                    role = "user"
                    if developer_code:
                        if not isinstance(developer_code, str) or not settings.developer_code or not secrets.compare_digest(
                            developer_code, settings.developer_code
                        ):
                            self._send_json(401, {"error": "invalid_developer_code", "detail": "Код разработчика не подошёл."})
                            return
                        role = "developer"
                    user = accounts.register(payload["name"], payload["birth_date"], payload["pin"], role=role)
                except AccountError as exc:
                    self._send_json(400, {"error": "invalid_account", "detail": str(exc)})
                    return
                except (ValueError, TypeError, KeyError) as exc:
                    self._send_invalid(exc)
                    return
                token = accounts.make_session(user["id"])
                clear_auth_attempts(self.client_address[0])
                self._send_json(201, {"authenticated": True, "user": user}, {"Set-Cookie": self._session_cookie(token)})
                return
            if request.path == "/auth/login" and not request.query:
                if not self._auth_attempt_allowed():
                    return
                try:
                    payload = self._read_json()
                    if set(payload) != {"name", "pin"}:
                        raise ValueError("Укажите имя и PIN.")
                    user = accounts.authenticate(payload["name"], payload["pin"])
                except (ValueError, TypeError, KeyError) as exc:
                    self._send_invalid(exc)
                    return
                if user is None:
                    self._send_json(401, {"error": "invalid_credentials", "detail": "Имя или PIN не совпали."})
                    return
                token = accounts.make_session(user["id"])
                clear_auth_attempts(self.client_address[0])
                self._send_json(200, {"authenticated": True, "user": user}, {"Set-Cookie": self._session_cookie(token)})
                return
            if request.path == "/auth/logout" and not request.query:
                cookies = SimpleCookie()
                cookies.load(self.headers.get("Cookie", ""))
                morsel = cookies.get("jarvis_session")
                if morsel:
                    accounts.revoke_session(morsel.value)
                self._send_json(200, {"logged_out": True}, {"Set-Cookie": self._session_cookie("", clear=True)})
                return
            if request.path == "/auth/developer" and not request.query:
                if not self._require_auth():
                    return
                if not self._auth_attempt_allowed():
                    return
                try:
                    payload = self._read_json()
                    if set(payload) != {"code"} or not isinstance(payload["code"], str):
                        raise ValueError("Укажите код разработчика.")
                except (ValueError, TypeError, KeyError) as exc:
                    self._send_invalid(exc)
                    return
                accepted = bool(settings.developer_code) and secrets.compare_digest(
                    payload["code"], settings.developer_code or ""
                )
                if not accepted:
                    self._send_json(401, {"error": "invalid_developer_code", "detail": "Код разработчика не подошёл."})
                    return
                accounts.set_role(self.jarvis_user["id"], "developer")
                clear_auth_attempts(self.client_address[0])
                self._send_json(200, {"user": accounts.get_user(self.jarvis_user["id"])})
                return
            if not self._require_auth():
                return
            if request.path == "/project/index/refresh" and not request.query:
                if not self._require_developer():
                    return
                from jarvis.memory.project_index import refresh, stats
                from jarvis.memory.project_semantic import schedule, semantic_stats
                index = self.user_memory.path.with_name("boboai_project_index.sqlite3")
                try:
                    refresh(project_root, index, force=True)
                    schedule(index, ollama)
                    result = {**stats(index), "semantic": semantic_stats(index, settings.embedding_model)}
                except (OSError, ValueError, __import__("sqlite3").Error) as exc:
                    self._send_json(503, {"error": "index_unavailable", "detail": str(exc)})
                    return
                self._send_json(200, result)
                return
            if request.path in {"/preferences", "/shared/publish", "/shared/remove", "/shared/import"} and not request.query:
                try:
                    payload = self._read_json()
                    if request.path == "/preferences":
                        result = community.save_preferences(self.user_memory, payload)
                    elif request.path == "/shared/publish":
                        if payload.get("confirmed") is not True:
                            raise ValueError("Подтвердите публикацию материала")
                        result = {"id": community.publish(self.user_memory, payload["title"],
                                  payload["content"], payload.get("author", ""))}
                    elif request.path == "/shared/remove":
                        result = {"removed": community.remove(self.user_memory, int(payload["id"]))}
                    else:
                        item = community.import_shared(self.user_memory, int(payload["id"]))
                        if item is None:
                            self._send_json(404, {"error": "publication_not_found"})
                            return
                        result = {"item": asdict(item)}
                except (ValueError, TypeError, KeyError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, result)
                return
            if request.path == "/learning/collect" and not request.query:
                tasks = self.user_memory.list_tasks(status="completed", limit=500)
                for task in tasks:
                    if task.completed_at:
                        learning.propose_task(self.user_memory, task)
                self._send_json(200, {"processed": len(tasks)})
                return
            if request.path == "/learning/review" and not request.query:
                try:
                    payload = self._read_json()
                    result = learning.review(self.user_memory, int(payload["id"]), payload["action"],
                                             confirmed=payload.get("confirmed", False),
                                             content=payload.get("content"), title=payload.get("title"))
                except (ValueError, TypeError, KeyError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200 if result else 404, {"result": result})
                return
            if request.path in {"/voice/warmup", "/voice/transcribe", "/voice/synthesize"} and not request.query:
                from jarvis.voice import web_service
                try:
                    if request.path == "/voice/warmup":
                        web_service.warmup()
                        self._send_json(202, web_service.status())
                    elif request.path == "/voice/transcribe":
                        length = int(self.headers.get("Content-Length", "0"))
                        if not 44 < length <= 1_920_044:
                            raise ValueError("Недопустимый размер записи")
                        text = web_service.transcribe(
                            self.rfile.read(length), self.headers.get("X-Bobo-Language", "ru")
                        )
                        self._send_json(200, {"text": text})
                    else:
                        payload = self._read_json()
                        audio = web_service.synthesize(
                            payload.get("text"),
                            payload.get("language", self.headers.get("X-Bobo-Language", "ru")),
                        )
                        self.send_response(200)
                        self.send_header("Content-Type", "audio/wav")
                        self.send_header("Content-Length", str(len(audio)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(audio)
                except (ValueError, RuntimeError, ImportError) as exc:
                    self._send_json(503 if isinstance(exc, RuntimeError) else 400, {"error": str(exc)})
                return
            if request.path == "/tools/files/confirm-edit":
                if not self._require_developer():
                    return
                try:
                    payload = self._read_json()
                    if set(payload) != {"token", "confirmed"} or not isinstance(payload["token"], str) or not isinstance(payload["confirmed"], bool):
                        raise ValueError("request needs a token and confirmation flag")
                except (ValueError, TypeError, KeyError) as exc:
                    self._send_invalid(exc)
                    return
                pending = pending_file_edits.get(payload["token"])
                if pending is None or pending["expires_at"] < time.monotonic():
                    self._send_json(410, {"error": "edit_expired", "detail": "Изменение не найдено или срок подтверждения истёк."})
                    return
                if pending["owner_id"] != self.jarvis_user["id"]:
                    self._send_json(404, {"error": "edit_not_found"})
                    return
                pending_file_edits.pop(payload["token"], None)
                if not payload["confirmed"]:
                    self.user_memory.log_tool_action("file_edit_cancel", "completed", [], "Подготовленное изменение отменено.")
                    self._send_json(200, {"cancelled": True})
                    return
                operation = pending.get("operation", "edit")
                try:
                    if operation == "create":
                        result = windows_tools.create_text_file(
                            pending["path"], pending["content"]
                        )
                    else:
                        result = windows_tools.replace_text_file(
                            pending["path"],
                            pending["content"],
                            pending["expected_size"],
                            pending["expected_modified_ns"],
                        )
                except (ValueError, OSError) as exc:
                    action = "file_create" if operation == "create" else "file_edit"
                    self.user_memory.log_tool_action(action, "failed", ["path"], str(exc))
                    self._send_json(409, {"error": "file_changed", "detail": str(exc)})
                    return
                action = "file_create" if operation == "create" else "file_edit"
                self.user_memory.log_tool_action(
                    action, "completed", ["path"],
                    "Новый файл создан после подтверждения пользователя."
                    if operation == "create"
                    else "Файл изменён после подтверждения пользователя.",
                )
                response = {"created": True} if operation == "create" else {"updated": True}
                self._send_json(200, {**response, **result})
                return
            if request.path == "/voice/device":
                try:
                    payload = self._read_json()
                    if set(payload) != {"index"} or not isinstance(payload["index"], int) or isinstance(payload["index"], bool):
                        raise ValueError("request needs only an integer device index")
                    devices, _ = voice_input_devices()
                    selected = next((item for item in devices if item["index"] == payload["index"]), None)
                    if selected is None:
                        raise ValueError("selected input device is not currently available")
                    config_path = project_root / "config" / "voice.json"
                    config_path.parent.mkdir(parents=True, exist_ok=True)
                    temporary = config_path.with_suffix(".json.tmp")
                    temporary.write_text(
                        json.dumps(
                            {"input_device_index": selected["index"], "input_device": selected["name"]},
                            ensure_ascii=False,
                            indent=2,
                        ),
                        encoding="utf-8",
                    )
                    temporary.replace(config_path)
                except (ValueError, TypeError, RuntimeError, OSError) as exc:
                    self._send_invalid(exc)
                    return
                self.user_memory.log_tool_action(
                    "voice_device_set", "completed", ["index"], "Сохранён выбор входного устройства."
                )
                self._send_json(
                    200,
                    {"selected": selected["name"], "index": selected["index"], "applies": "after voice restart"},
                )
                return
            if request.path == "/research":
                try:
                    payload = self._read_json()
                    if set(payload) != {"query"} or not isinstance(payload["query"], str):
                        raise ValueError("request needs only a string query")
                    results, pages = web_researcher.research(payload["query"], limit=5)
                    for page in pages:
                        if len(page.content.strip()) >= 20:
                            learning.propose_page_candidates(self.user_memory, page)
                except (ValueError, TypeError, KeyError) as exc:
                    self._send_invalid(exc)
                    return
                self.user_memory.log_tool_action("web_research", "completed", ["query"], "Поиск и чтение страниц завершены.")
                self._send_json(
                    200,
                    {
                        "query": payload["query"],
                        "items": [asdict(item) for item in results],
                        "pages": [asdict(page) for page in pages],
                    },
                )
                return
            if request.path in {
                "/tools/files/list",
                "/tools/files/read",
                "/tools/files/create-draft",
            }:
                if not self._require_developer():
                    return
                try:
                    payload = self._read_json()
                    allowed = {"path", "content"} if request.path.endswith("create-draft") else {
                        "path",
                        "limit",
                    }
                    if set(payload) - allowed or "path" not in payload:
                        raise ValueError("request fields are invalid")
                    if request.path == "/tools/files/list":
                        entries = windows_tools.list_directory(
                            payload["path"], int(payload.get("limit", 100))
                        )
                        value = {"items": [asdict(entry) for entry in entries]}
                    elif request.path.endswith("create-draft"):
                        if "content" not in payload:
                            raise ValueError("draft creation needs content")
                        value = windows_tools.create_text_draft(payload["path"], payload["content"])
                    elif "limit" in payload:
                        raise ValueError("read requests support only path")
                    else:
                        value = windows_tools.read_text_file(payload["path"])
                except (TypeError, ValueError, KeyError) as exc:
                    self._send_invalid(exc)
                    return
                action = "file_create_draft" if request.path.endswith("create-draft") else (
                    "file_read" if request.path.endswith("read") else "file_list"
                )
                self.user_memory.log_tool_action(action, "completed", list(payload), "Локальная файловая операция завершена.")
                self._send_json(200, value)
                return
            if request.path == "/tools/applications/open":
                if not self._require_developer():
                    return
                try:
                    payload = self._read_json()
                    if set(payload) != {"name"}:
                        raise ValueError("request needs only name")
                    result = windows_tools.open_application(payload["name"])
                except (TypeError, ValueError, KeyError) as exc:
                    self._send_invalid(exc)
                    return
                self.user_memory.log_tool_action("application_open", "completed", ["name"], "Запрос открытия передан Windows.")
                self._send_json(200, result)
                return
            if request.path == "/tools/browser/open":
                if not self._require_developer():
                    return
                try:
                    payload = self._read_json()
                    if set(payload) != {"url"}:
                        raise ValueError("request needs only url")
                    result = windows_tools.open_url(payload["url"])
                except (TypeError, ValueError, KeyError) as exc:
                    self._send_invalid(exc)
                    return
                self.user_memory.log_tool_action("browser_open", "completed", ["url"], "Адрес передан Windows Shell.")
                self._send_json(200, result)
                return
            if request.path == "/memory/archive" and not request.query:
                try:
                    payload = self._read_json()
                    found = self.user_memory.set_memory_archived(int(payload["id"]), payload["archived"])
                except (ValueError, TypeError, KeyError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200 if found else 404, {"updated": found})
                return
            cognitive_episode_forget_prefix = "/cognitive-memory/episodes/"
            cognitive_episode_forget_suffix = "/forget"
            if (request.path.startswith(cognitive_episode_forget_prefix)
                    and request.path.endswith(cognitive_episode_forget_suffix)
                    and not request.query):
                episode_id = unquote(
                    request.path[len(cognitive_episode_forget_prefix):-len(cognitive_episode_forget_suffix)]
                )
                try:
                    payload = self._read_json()
                    if set(payload) != {"reason"} or not isinstance(payload["reason"], str):
                        raise ValueError("request needs a non-empty reason")
                    cognitive = CognitiveMemory(
                        self.user_memory.path,
                        owner_id=self.user_memory.owner_id or "default",
                    )
                    result = cognitive.forget_episode(episode_id, reason=payload["reason"])
                except (ValueError, TypeError, __import__("sqlite3").Error) as exc:
                    self._send_invalid(exc)
                    return
                self.user_memory.log_tool_action(
                    "cognitive_episode_forget", "completed", ["episode_id", "reason"],
                    "Когнитивный эпизод удалён.",
                )
                self._send_json(200, result)
                return
            cognitive_candidate_forget_prefix = "/cognitive-memory/candidates/"
            cognitive_candidate_forget_suffix = "/forget"
            if (request.path.startswith(cognitive_candidate_forget_prefix)
                    and request.path.endswith(cognitive_candidate_forget_suffix)
                    and not request.query):
                candidate_id = unquote(
                    request.path[len(cognitive_candidate_forget_prefix):-len(cognitive_candidate_forget_suffix)]
                )
                try:
                    payload = self._read_json()
                    if set(payload) != {"reason"} or not isinstance(payload["reason"], str):
                        raise ValueError("request needs a non-empty reason")
                    cognitive = CognitiveMemory(
                        self.user_memory.path,
                        owner_id=self.user_memory.owner_id or "default",
                    )
                    result = cognitive.forget_candidate(candidate_id, reason=payload["reason"])
                except (ValueError, TypeError, __import__("sqlite3").Error) as exc:
                    self._send_invalid(exc)
                    return
                self.user_memory.log_tool_action(
                    "cognitive_candidate_forget", "completed", ["candidate_id", "reason"],
                    "Когнитивный кандидат удалён.",
                )
                self._send_json(200, result)
                return
            cognitive_reject_prefix = "/cognitive-memory/candidates/"
            cognitive_reject_suffix = "/reject"
            if (request.path.startswith(cognitive_reject_prefix)
                    and request.path.endswith(cognitive_reject_suffix) and not request.query):
                candidate_id = unquote(
                    request.path[len(cognitive_reject_prefix):-len(cognitive_reject_suffix)]
                )
                try:
                    payload = self._read_json()
                    if set(payload) != {"reason"} or not isinstance(payload["reason"], str):
                        raise ValueError("request needs a non-empty reason")
                    cognitive = CognitiveMemory(
                        self.user_memory.path,
                        owner_id=self.user_memory.owner_id or "default",
                    )
                    result = cognitive.reject_candidate(candidate_id, payload["reason"])
                except (ValueError, TypeError, __import__("sqlite3").Error) as exc:
                    self._send_invalid(exc)
                    return
                self.user_memory.log_tool_action(
                    "cognitive_candidate_reject", "completed", ["candidate_id", "reason"],
                    "Когнитивный кандидат отклонён.",
                )
                self._send_json(200, result)
                return
            if request.path == "/memory/suggestions/review" and not request.query:
                try:
                    payload = self._read_json()
                    found = review_suggestion(self.user_memory, int(payload["id"]),
                                              payload["action"], payload.get("replace_id"))
                except (ValueError, TypeError, KeyError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200 if found else 404, {"reviewed": found})
                return
            if request.path == "/memory":
                try:
                    payload = self._read_json()
                    allowed = {"kind", "title", "content", "project", "source", "confidence", "tags"}
                    unknown = set(payload) - allowed
                    if unknown:
                        raise ValueError(f"unsupported memory fields: {', '.join(sorted(unknown))}")
                    item = self.user_memory.create_memory(**payload)
                except (TypeError, ValueError, KeyError) as exc:
                    self._send_invalid(exc)
                    return
                self.user_memory.log_tool_action("memory_create", "completed", list(payload), "Создана запись памяти.")
                self._send_json(201, {"item": asdict(item)})
                return
            if request.path == "/vision/process" and not request.query:
                from jarvis.vision.faces import FaceModelUnavailable
                from jarvis.vision.progress import process

                try:
                    payload = self._read_json(max_bytes=22_000_000)
                    if payload.get("kind") not in {"image", "web"} or not isinstance(payload.get("data"), dict):
                        raise ValueError("Invalid processing request")
                except (TypeError, ValueError) as exc:
                    self._send_invalid(exc)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()

                def event(value):
                    self.wfile.write((json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8"))
                    self.wfile.flush()

                try:
                    for update in process(payload["kind"], payload["data"], ollama, web_researcher):
                        event(update)
                except (BrokenPipeError, ConnectionResetError):
                    return
                except (ValueError, TypeError, KeyError, FaceModelUnavailable, OllamaError) as exc:
                    try:
                        event({"error": str(exc)})
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                return
            if request.path == "/vision/web-research" and not request.query:
                from jarvis.research_analysis import analyze

                try:
                    payload = self._read_json()
                    if set(payload) != {"query"} or not isinstance(payload["query"], str):
                        raise ValueError("Expected a text query")
                    results, pages = web_researcher.research(payload["query"], limit=5)
                    findings = []
                    summary_error = None
                    try:
                        findings = analyze(ollama, payload["query"], pages)
                    except OllamaError:
                        summary_error = "Не удалось подготовить сводку. Источники доступны ниже."
                except (ValueError, TypeError, KeyError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": [asdict(item) for item in results],
                                      "findings": [asdict(item) for item in findings],
                                      "summary_error": summary_error})
                return
            if request.path == "/vision/analyze" and not request.query:
                from jarvis.vision.faces import FaceModelUnavailable, analyze_faces

                try:
                    payload = self._read_json(max_bytes=22_000_000)
                    if set(payload) - {"image", "question", "reference"} or not {"image", "question"} <= set(payload):
                        raise ValueError("Expected image and question")
                    image = base64.b64decode(payload["image"], validate=True)
                    reference = (base64.b64decode(payload["reference"], validate=True)
                                 if payload.get("reference") else None)
                    faces = analyze_faces(image, reference)
                    model = os.getenv("JARVIS_VISION_MODEL", "").strip()
                    description = None
                    vision_error = None
                    if not isinstance(payload["question"], str) or not 1 <= len(payload["question"].strip()) <= 2000:
                        raise ValueError("Некорректный вопрос.")
                    if model:
                        try:
                            description = vision.describe_image(
                                ollama, image, model, payload["question"],
                                context=f"AntelopeV2 обнаружил лиц: {faces['count']}. "
                                        "Результат детектора может содержать ошибки.")
                        except OllamaError:
                            vision_error = "Модель описания недоступна."
                except FaceModelUnavailable as exc:
                    self._send_json(503, {"error": "face_model_unavailable", "detail": str(exc)})
                    return
                except (TypeError, ValueError, OllamaError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"description": description, "face_analysis": faces, "vision_error": vision_error})
                return
            if request.path == "/vision/describe" and not request.query:
                model = os.getenv("JARVIS_VISION_MODEL", "qwen2.5vl:7b").strip()
                if not model:
                    self._send_json(503, {"error": "vision_model_not_configured"})
                    return
                try:
                    payload = self._read_json(max_bytes=11_000_000)
                    if set(payload) != {"image", "question"} or not isinstance(payload["image"], str):
                        raise ValueError("Expected image and question")
                    image = base64.b64decode(payload["image"], validate=True)
                    answer = vision.describe_image(ollama, image, model, payload["question"])
                except (TypeError, ValueError, OllamaError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"description": answer})
                return
            if request.path == "/tasks/plan" and not request.query:
                try:
                    payload = self._read_json()
                    if set(payload) != {"goal"}:
                        raise ValueError("Expected goal")
                    task = planning.create_plan(self.user_memory, ollama, payload["goal"])
                except (TypeError, ValueError, OllamaError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(201, {"item": asdict(task),
                                      "steps": task_execution.get_steps(self.user_memory, task.id)})
                return
            if request.path == "/tasks/recover-expired" and not request.query:
                try:
                    payload = self._read_json()
                    if set(payload) - {"limit"}:
                        raise ValueError("Only limit is supported")
                    recovered = task_execution.recover_expired_leases(
                        self.user_memory, limit=payload.get("limit", 100)
                    )
                except (TypeError, ValueError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": recovered})
                return
            if request.path.startswith("/tasks/") and request.path.endswith("/claim"):
                task_id = request.path[len("/tasks/"):-len("/claim")]
                try:
                    payload = self._read_json()
                    if set(payload) - {"agent_id", "lease_seconds"} or "agent_id" not in payload:
                        raise ValueError("Expected agent_id and optional lease_seconds")
                    lease = task_execution.claim_task(
                        self.user_memory, task_id, payload["agent_id"],
                        lease_seconds=payload.get("lease_seconds", 60),
                    )
                except (TypeError, ValueError) as exc:
                    self._send_json(409, {"error": "task_claim_rejected", "detail": str(exc)})
                    return
                self._send_json(200, {"lease": lease})
                return
            if request.path.startswith("/tasks/") and request.path.endswith("/heartbeat"):
                task_id = request.path[len("/tasks/"):-len("/heartbeat")]
                try:
                    payload = self._read_json()
                    if set(payload) - {"agent_id", "lease_token", "lease_seconds"} or not {
                        "agent_id", "lease_token"
                    } <= set(payload):
                        raise ValueError("Expected agent_id, lease_token and optional lease_seconds")
                    lease = task_execution.heartbeat_task(
                        self.user_memory, task_id, payload["agent_id"], payload["lease_token"],
                        lease_seconds=payload.get("lease_seconds", 60),
                    )
                except (TypeError, ValueError) as exc:
                    self._send_json(409, {"error": "heartbeat_rejected", "detail": str(exc)})
                    return
                self._send_json(200, {"lease": lease})
                return
            if request.path.startswith("/tasks/") and request.path.endswith("/release"):
                task_id = request.path[len("/tasks/"):-len("/release")]
                try:
                    payload = self._read_json()
                    if not {"agent_id", "lease_token"} <= set(payload) or set(payload) - {
                        "agent_id", "lease_token", "status"
                    }:
                        raise ValueError("Expected agent_id, lease_token and optional status")
                    released = task_execution.release_task(
                        self.user_memory, task_id, payload["agent_id"], payload["lease_token"],
                        status=payload.get("status", "blocked"),
                    )
                except (TypeError, ValueError) as exc:
                    self._send_json(409, {"error": "release_rejected", "detail": str(exc)})
                    return
                self._send_json(200 if released else 409, {"released": released})
                return
            if request.path.startswith("/tasks/") and request.path.endswith("/resolve"):
                task_id = request.path[len("/tasks/"):-len("/resolve")]
                try:
                    payload = self._read_json()
                    if not {"position", "completed"} <= set(payload) or set(payload) - {
                        "position", "completed", "result"
                    }:
                        raise ValueError("Expected position and completed")
                    task_execution.resolve_step(self.user_memory, task_id, **payload)
                    steps = task_execution.get_steps(self.user_memory, task_id)
                except (TypeError, ValueError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"steps": steps})
                return
            if request.path.startswith("/tasks/") and request.path.endswith("/run"):
                task_id = request.path[len("/tasks/"):-len("/run")]
                automatic_lease = None
                try:
                    if int(self.headers.get("Content-Length", "0")) > 0:
                        payload = self._read_json()
                        if set(payload) != {"agent_id", "lease_token"}:
                            raise ValueError("Expected agent_id and lease_token from an active claim")
                        agent_id, lease_token = payload["agent_id"], payload["lease_token"]
                    else:
                        # Backward-compatible UI calls still acquire an exclusive lease.
                        automatic_lease = task_execution.claim_task(
                            self.user_memory, task_id, "api-planner"
                        )
                        agent_id = automatic_lease["agent_id"]
                        lease_token = automatic_lease["lease_token"]
                    steps = planning.execute_plan(
                        self.user_memory, task_id, ollama, web_researcher,
                        agent_id=agent_id, lease_token=lease_token,
                    )
                except (TypeError, ValueError, OllamaError) as exc:
                    if automatic_lease is not None:
                        task_execution.release_task(
                            self.user_memory, task_id, automatic_lease["agent_id"],
                            automatic_lease["lease_token"], status="blocked",
                        )
                    self._send_json(409, {"error": "task_execution_rejected", "detail": str(exc)})
                    return
                self._send_json(200, {"steps": steps})
                return
            if request.path.startswith("/tasks/") and request.path.endswith("/steps"):
                task_id = request.path[len("/tasks/"):-len("/steps")]
                try:
                    payload = self._read_json()
                    if set(payload) != {"instructions"}:
                        raise ValueError("Expected instructions")
                    task_execution.set_steps(self.user_memory, task_id, payload["instructions"])
                    items = task_execution.get_steps(self.user_memory, task_id)
                except (TypeError, ValueError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(201, {"items": items})
                return
            if request.path == "/tasks":
                try:
                    payload = self._read_json()
                    allowed = {"title", "description", "project"}
                    unknown = set(payload) - allowed
                    if unknown:
                        raise ValueError(f"unsupported task fields: {', '.join(sorted(unknown))}")
                    item = self.user_memory.create_task(**payload)
                except (TypeError, ValueError, KeyError) as exc:
                    self._send_invalid(exc)
                    return
                self.user_memory.log_tool_action("task_create", "completed", list(payload), "Создана задача.")
                self._send_json(201, {"item": asdict(item)})
                return
            if request.path != "/chat" or request.query:
                self._send_json(404, {"error": "not_found"})
                return
            try:
                payload = self._read_json()
                conversation_id = payload.get("conversation_id")
                if conversation_id is not None and not isinstance(conversation_id, str):
                    raise ValueError("conversation_id must be a string")
                if conversation_id is None:
                    project = payload.get("project")
                    if project is not None:
                        if not isinstance(project, str) or not project.strip() or len(project) > 120:
                            raise ValueError("project must be a nonempty string of at most 120 characters")
                        project = project.strip()
                    conversation_id = self.user_memory.create_conversation(project=project)
                elif not self.user_memory.conversation_exists(conversation_id):
                    self._send_json(404, {"error": "conversation_not_found"})
                    return
                context_payload = dict(payload)
                context_payload["history"] = self.user_memory.get_messages(conversation_id, limit=20)
                profile_preferences = community.preferences(self.user_memory)
                response_language = community.resolve_language(
                    profile_preferences,
                    payload.get("device_languages") or payload.get("device_language"),
                )
                messages = conversation_messages(
                    context_payload, settings, response_language=response_language
                )
                messages[0]["content"] += " " + community.user_context_instruction(
                    response_language, self.jarvis_user["name"], self.jarvis_user["role"]
                )
            except (TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._send_invalid(exc)
                return
            if "coding" in payload:
                from jarvis import coding

                try:
                    enabled, plugins = coding.validate(payload["coding"])
                    if enabled:
                        route = coding.route_for(
                            payload["message"], coding.requested_mode(payload["coding"])
                        )
                        coding_client = model_router.provider(route["role"]).client
                        messages[0]["content"] = messages[0]["content"].replace(
                            f"модель {settings.model}.", f"модель {coding_client.settings.model}.")
                        messages[0]["content"] += coding.CODING_PROMPT
                        messages[0]["content"] += (
                            f"\nМаршрут модели: {route['tier']}. Причина: {route['reason']} "
                            "Не заявляй, что использовал инструмент, если его вызова нет в tool_events."
                        )
                        context_options = {
                            "project_root": project_root if self.jarvis_user["role"] == "developer" else None,
                            "project": payload.get("project"),
                            "data_dir": self.user_memory.path.parent,
                            "researcher": web_researcher,
                        }
                except (TypeError, ValueError) as exc:
                    self._send_invalid(exc)
                    return
                if enabled:
                    coding_registry = tool_registry.for_scope(
                        self.user_memory,
                        None if self.jarvis_user["role"] == "developer" else USER_TOOL_NAMES,
                        owner_id=self.jarvis_user["id"],
                    )
                    if "application/x-ndjson" in self.headers.get("Accept", ""):
                        self._stream_coding_chat(
                            messages, conversation_id, payload["message"], coding_client,
                            plugins, context_options, coding_registry, route, response_language,
                        )
                        return
                    engineering_task, recovered_tasks = task_execution.begin_engineering_task(
                        self.user_memory, conversation_id, payload["message"], payload.get("project")
                    )
                    engineering_lease = task_execution.get_task_lease(
                        self.user_memory, engineering_task.id
                    )
                    if engineering_lease is None or engineering_lease["expired"]:
                        raise RuntimeError("Engineering task lease was not acquired")
                    engineering_agent_id = engineering_lease["agent_id"]
                    engineering_lease_token = engineering_lease["lease_token"]
                    messages[0]["content"] += task_execution.engineering_recovery_context(recovered_tasks)
                    try:
                        with task_execution.TaskLeaseHeartbeat(
                            self.user_memory, engineering_task.id, engineering_agent_id,
                            engineering_lease_token, lease_seconds=300,
                        ):
                            messages[0]["content"] += coding.context(payload["message"], plugins, **context_options)
                            reply, tool_events = run_tool_chat(
                                coding_client, messages, coding_registry,
                                max_rounds=coding.CODING_TOOL_ROUNDS,
                                conversation_id=conversation_id,
                            )
                            review_event = coding.review_engineering_task(
                                lambda: model_router.provider("reviewer"),
                                payload["message"], reply, tool_events, response_language,
                            )
                            tool_events.append(review_event)
                            if coding.should_attempt_repair(tool_events):
                                messages.append({
                                    "role": "user",
                                    "content": coding.build_repair_prompt(
                                        tool_events, response_language
                                    ),
                                })
                                repair_reply, repair_events = run_tool_chat(
                                    coding_client, messages, coding_registry,
                                    max_rounds=coding.CODING_TOOL_ROUNDS,
                                    conversation_id=conversation_id,
                                )
                                tool_events.extend(repair_events)
                                if repair_reply:
                                    reply = repair_reply
                                repair_review = coding.review_engineering_task(
                                    lambda: model_router.provider("reviewer"),
                                    payload["message"], reply, tool_events, response_language,
                                )
                                tool_events.append(repair_review)
                            gate_notice = coding.completion_gate_notice(
                                tool_events, response_language
                            )
                            if gate_notice:
                                reply = (reply + "\n\n" + gate_notice).strip()
                    except OllamaError as exc:
                        try:
                            task_execution.finish_engineering_task(
                                self.user_memory, engineering_task.id, str(exc), [], failed=True,
                                agent_id=engineering_agent_id, lease_token=engineering_lease_token,
                            )
                        except (ValueError, RuntimeError):
                            pass
                        self._send_json(502, {"error": "coding_model_unavailable", "detail": str(exc)})
                        return
                    except Exception as exc:
                        try:
                            task_execution.finish_engineering_task(
                                self.user_memory, engineering_task.id, str(exc), [], failed=True,
                                agent_id=engineering_agent_id, lease_token=engineering_lease_token,
                            )
                        except (ValueError, RuntimeError):
                            pass
                        raise
                    task_execution.finish_engineering_task(
                        self.user_memory, engineering_task.id, reply, tool_events,
                        agent_id=engineering_agent_id, lease_token=engineering_lease_token,
                    )
                    self.user_memory.add_message(conversation_id, "user", payload["message"])
                    self.user_memory.add_message(conversation_id, "assistant", reply or "Ответ пуст.")
                    actual_model = (
                        "tools-only"
                        if tool_events and all(event.get("execution") == "direct" for event in tool_events)
                        else coding_client.settings.model
                    )
                    self._send_json(200, {
                        "reply": reply, "model": actual_model, "routing": route,
                        "conversation_id": conversation_id, "tool_events": tool_events,
                        "engineering_task_id": engineering_task.id,
                    })
                    return
            suggest_from_dialogue(self.user_memory, ollama, payload["message"])
            if "application/x-ndjson" in self.headers.get("Accept", ""):
                self._stream_chat(payload, messages, conversation_id, ollama, tool_registry)
                return
            goal = planning.requested_goal(payload["message"])
            if goal:
                try:
                    reply, task_id = planning.complete_goal(self.user_memory, ollama, web_researcher, goal)
                except (ValueError, OllamaError, RuntimeError) as exc:
                    self._send_json(502, {"error": "task_failed", "detail": str(exc)})
                    return
                memory_command = (reply, "task:" + task_id)
            else:
                memory_command = resolve_memory_command(self.user_memory, payload["message"])
            if memory_command is not None:
                reply, command_name = memory_command
                tool_events = [{"tool": command_name, "status": "completed"}]
            else:
                messages[0]["content"] += chat_context(
                    self.user_memory,
                    payload["message"],
                    conversation_id,
                    client=ollama,
                    embedding_client=embedding_client,
                    project_root=project_root if self.jarvis_user["role"] == "developer" else None,
                )
                try:
                    request_registry = tool_registry.for_scope(
                        self.user_memory,
                        None if self.jarvis_user["role"] == "developer" else USER_TOOL_NAMES,
                        owner_id=self.jarvis_user["id"],
                    )
                    reply, tool_events = run_tool_chat(
                        ollama,
                        messages,
                        request_registry,
                        conversation_id=conversation_id,
                    )
                except OllamaError:
                    self._send_json(502, {"error": "model_unavailable"})
                    return
            self.user_memory.add_message(conversation_id, "user", payload["message"])
            self.user_memory.add_message(conversation_id, "assistant", reply)
            self._send_json(
                200,
                {
                    "reply": reply,
                    "model": settings.model,
                    "tool_events": tool_events,
                    "conversation_id": conversation_id,
                },
            )

        def _stream_coding_chat(
            self, messages, conversation_id, message, client, plugins,
            context_options, registry, route, response_language="ru",
        ):
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            def emit(event):
                self.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
                self.wfile.flush()

            try:
                from jarvis import coding

                engineering_task, recovered_tasks = task_execution.begin_engineering_task(
                    self.user_memory, conversation_id, message, context_options.get("project")
                )
                engineering_lease = task_execution.get_task_lease(
                    self.user_memory, engineering_task.id
                )
                if engineering_lease is None or engineering_lease["expired"]:
                    raise RuntimeError("Engineering task lease was not acquired")
                engineering_agent_id = engineering_lease["agent_id"]
                engineering_lease_token = engineering_lease["lease_token"]
                messages[0]["content"] += task_execution.engineering_recovery_context(recovered_tasks)
                reply, tool_events = "", []
                with task_execution.TaskLeaseHeartbeat(
                    self.user_memory, engineering_task.id, engineering_agent_id,
                    engineering_lease_token, lease_seconds=300,
                ):
                    emit({"type": "status", "text": "Подбираю материалы для задачи"})
                    messages[0]["content"] += coding.context(message, plugins, **context_options)
                    emit({"type": "status", "text": f"Ожидаю ответ {client.settings.model}"})
                    for kind, value in run_tool_chat_stream(
                        client, messages, registry,
                        conversation_id=conversation_id,
                        max_rounds=coding.CODING_TOOL_ROUNDS,
                    ):
                        if kind == "token":
                            reply += value
                            emit({"type": "token", "text": value})
                        elif kind == "tool":
                            tool_events.append(value)
                            task_execution.record_engineering_progress(
                                self.user_memory, engineering_task.id, reply, tool_events,
                                agent_id=engineering_agent_id, lease_token=engineering_lease_token,
                            )
                            emit({"type": "tool", "event": value})
                        elif kind == "done":
                            reply, tool_events = value
                        elif kind == "error":
                            raise RuntimeError(
                                value.get("error", "Coding tool loop failed")
                                if isinstance(value, dict) else str(value)
                            )
                    review_status = {
                        "ru": "Выполняю независимую проверку изменений",
                        "en": "Running independent code review",
                        "ka": "ცვლილებების დამოუკიდებელი შემოწმება მიმდინარეობს",
                    }.get(response_language, "Running independent code review")
                    emit({"type": "status", "text": review_status})
                    review_event = coding.review_engineering_task(
                        lambda: model_router.provider("reviewer"),
                        message, reply, tool_events, response_language,
                    )
                    tool_events.append(review_event)
                    emit({"type": "tool", "event": review_event})
                    task_execution.record_engineering_progress(
                        self.user_memory, engineering_task.id, reply, tool_events,
                        agent_id=engineering_agent_id, lease_token=engineering_lease_token,
                    )
                    if coding.should_attempt_repair(tool_events):
                        repair_status = {
                            "ru": "Исправляю замечания — одна попытка",
                            "en": "Attempting one bounded repair",
                            "ka": "ხარვეზების გამოსწორების ერთი მცდელობა",
                        }.get(response_language, "Attempting one bounded repair")
                        emit({"type": "status", "text": repair_status})
                        messages.append({
                            "role": "user",
                            "content": coding.build_repair_prompt(
                                tool_events, response_language
                            ),
                        })
                        repair_reply = ""
                        repair_events = []
                        try:
                            for kind, value in run_tool_chat_stream(
                                client, messages, registry,
                                max_rounds=coding.CODING_TOOL_ROUNDS,
                                conversation_id=conversation_id,
                            ):
                                if kind == "token":
                                    repair_reply += value
                                    emit({"type": "token", "text": value})
                                elif kind == "tool":
                                    repair_events.append(value)
                                    task_execution.record_engineering_progress(
                                        self.user_memory, engineering_task.id,
                                        reply + "\n\n" + repair_reply,
                                        tool_events + repair_events,
                                        agent_id=engineering_agent_id,
                                        lease_token=engineering_lease_token,
                                    )
                                    emit({"type": "tool", "event": value})
                                elif kind == "status":
                                    emit({"type": "status", "text": value})
                                elif kind == "done":
                                    repair_reply, repair_events = value
                                elif kind == "error":
                                    raise RuntimeError(
                                        value.get("error", "Coding repair loop failed")
                                        if isinstance(value, dict) else str(value)
                                    )
                        except Exception:
                            tool_events.extend(repair_events)
                            raise
                        tool_events.extend(repair_events)
                        if repair_reply:
                            reply = repair_reply
                        repair_review = coding.review_engineering_task(
                            lambda: model_router.provider("reviewer"),
                            message, reply, tool_events, response_language,
                        )
                        tool_events.append(repair_review)
                        emit({"type": "tool", "event": repair_review})
                    gate_notice = coding.completion_gate_notice(tool_events, response_language)
                    if gate_notice:
                        reply = (reply + "\n\n" + gate_notice).strip()
                        emit({"type": "token", "text": "\n\n" + gate_notice})
                    task_execution.record_engineering_progress(
                        self.user_memory, engineering_task.id, reply, tool_events,
                        agent_id=engineering_agent_id, lease_token=engineering_lease_token,
                    )
                task_execution.finish_engineering_task(
                    self.user_memory, engineering_task.id, reply, tool_events,
                    agent_id=engineering_agent_id, lease_token=engineering_lease_token,
                )
                self.user_memory.add_message(conversation_id, "user", message)
                self.user_memory.add_message(conversation_id, "assistant", reply or "Ответ пуст.")
                actual_model = (
                    "tools-only"
                    if tool_events and all(event.get("execution") == "direct" for event in tool_events)
                    else client.settings.model
                )
                emit({"type": "done", "reply": reply, "tool_events": tool_events,
                      "conversation_id": conversation_id, "model": actual_model, "routing": route,
                      "engineering_task_id": engineering_task.id})
            except OllamaError as exc:
                if "engineering_agent_id" in locals() and "engineering_lease_token" in locals():
                    try:
                        task_execution.finish_engineering_task(
                            self.user_memory, engineering_task.id, str(exc),
                            locals().get("tool_events", []), failed=True,
                            agent_id=engineering_agent_id, lease_token=engineering_lease_token,
                        )
                    except (ValueError, RuntimeError):
                        pass
                try:
                    emit({"type": "error", "error": str(exc)})
                except OSError:
                    pass
            except Exception as exc:  # noqa: BLE001 - persist task failure for unexpected stream errors
                if "engineering_agent_id" in locals() and "engineering_lease_token" in locals():
                    try:
                        task_execution.finish_engineering_task(
                            self.user_memory, engineering_task.id, str(exc),
                            locals().get("tool_events", []), failed=True,
                            agent_id=engineering_agent_id, lease_token=engineering_lease_token,
                        )
                    except (ValueError, RuntimeError):
                        pass
                try:
                    emit({"type": "error", "error": str(exc)})
                except OSError:
                    pass

        def _stream_chat(self, payload, messages, conversation_id, ollama, tool_registry):
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            def emit(event):
                self.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
                self.wfile.flush()

            try:
                goal = planning.requested_goal(payload["message"])
                if goal:
                    reply, task_id = planning.complete_goal(self.user_memory, ollama, web_researcher, goal)
                    command = (reply, "task:" + task_id)
                else:
                    command = resolve_memory_command(self.user_memory, payload["message"])
                events = []
                reply = ""
                if command is not None:
                    reply, name = command
                    events = [{"tool": name, "status": "completed"}]
                    emit({"type": "token", "text": reply})
                else:
                    messages[0]["content"] += chat_context(
                        self.user_memory,
                        payload["message"],
                        conversation_id,
                        client=ollama,
                        embedding_client=embedding_client,
                        project_root=project_root if self.jarvis_user["role"] == "developer" else None,
                    )
                    registry = tool_registry.for_scope(
                        self.user_memory,
                        None if self.jarvis_user["role"] == "developer" else USER_TOOL_NAMES,
                        owner_id=self.jarvis_user["id"])
                    for kind, value in run_tool_chat_stream(ollama, messages, registry, conversation_id):
                        if kind == "token":
                            emit({"type": "token", "text": value})
                        elif kind == "tool":
                            emit({"type": "tool", "event": value})
                        elif kind == "done":
                            reply, events = value
                self.user_memory.add_message(conversation_id, "user", payload["message"])
                self.user_memory.add_message(conversation_id, "assistant", reply or "Ответ пуст.")
                emit({"type": "done", "reply": reply, "tool_events": events,
                      "conversation_id": conversation_id, "model": ollama.settings.model})
            except (OllamaError, ValueError, RuntimeError) as exc:
                try:
                    emit({"type": "error", "error": str(exc)})
                except OSError:
                    pass
            except OSError:
                pass

        def do_PATCH(self) -> None:
            if not self._require_same_origin():
                return
            if not self._require_auth():
                return
            request = urlsplit(self.path)
            prefix = "/memory/"
            task_prefix = "/tasks/"
            if request.query:
                self._send_json(404, {"error": "not_found"})
                return
            is_memory = request.path.startswith(prefix)
            if not is_memory and not request.path.startswith(task_prefix):
                self._send_json(404, {"error": "not_found"})
                return
            try:
                item_id = request.path[len(prefix) :] if is_memory else request.path[len(task_prefix) :]
                payload = self._read_json()
                if is_memory:
                    item_id = int(item_id)
                    allowed = {"title", "content", "project", "source", "confidence", "tags"}
                else:
                    allowed = {"title", "description", "project", "status"}
                unknown = set(payload) - allowed
                if unknown:
                    raise ValueError(f"unsupported fields: {', '.join(sorted(unknown))}")
                item = (
                    self.user_memory.update_memory(item_id, **payload)
                    if is_memory
                    else self.user_memory.update_task(item_id, **payload)
                )
            except (TypeError, ValueError, KeyError) as exc:
                self._send_invalid(exc)
                return
            if item is None:
                self._send_json(404, {"error": "item_not_found"})
                return
            self.user_memory.log_tool_action(
                "memory_update" if is_memory else "task_update",
                "completed",
                list(payload),
                "Обновлена запись памяти." if is_memory else "Обновлена задача.",
            )
            if not is_memory and item.status == "completed":
                learning.propose_task(self.user_memory, item)
            self._send_json(200, {"item": asdict(item)})

        def do_DELETE(self) -> None:
            if not self._require_same_origin():
                return
            if not self._require_auth():
                return
            request = urlsplit(self.path)
            conversation_prefix = "/conversations/"
            if request.path.startswith(conversation_prefix) and not request.query:
                conversation_id = request.path.removeprefix(conversation_prefix)
                deleted = self.user_memory.delete_conversation(conversation_id)
                if not deleted:
                    self._send_json(404, {"error": "conversation_not_found"})
                    return
                self.user_memory.log_tool_action("conversation_delete", "completed", ["id"], "Удалён разговор.")
                self._send_json(200, {"deleted": True, "id": conversation_id})
                return
            prefix = "/memory/"
            task_prefix = "/tasks/"
            if request.query:
                self._send_json(404, {"error": "not_found"})
                return
            is_memory = request.path.startswith(prefix)
            if not is_memory and not request.path.startswith(task_prefix):
                self._send_json(404, {"error": "not_found"})
                return
            try:
                item_id = request.path[len(prefix) :] if is_memory else request.path[len(task_prefix) :]
                if is_memory:
                    item_id = int(item_id)
            except ValueError as exc:
                self._send_invalid(exc)
                return
            try:
                deleted = (
                    self.user_memory.delete_memory(item_id)
                    if is_memory else self.user_memory.delete_task(item_id)
                )
            except ValueError as exc:
                self._send_invalid(exc)
                return
            if not deleted:
                self._send_json(404, {"error": "item_not_found"})
                return
            self.user_memory.log_tool_action(
                "memory_delete" if is_memory else "task_delete",
                "completed",
                ["id"],
                "Удалена запись памяти." if is_memory else "Удалена задача.",
            )
            self._send_json(200, {"deleted": True, "id": item_id})

        def log_message(self, format: str, *args: object) -> None:
            # Do not write prompts or replies to the default HTTP access log.
            return

    return JarvisHandler


def serve(settings: Settings | None = None) -> None:
    configured = settings or Settings.from_env()
    configured.validate()
    server = ThreadingHTTPServer(
        (configured.host, configured.port), make_handler(configured)
    )
    from jarvis.automatic_learning import start
    from jarvis.lifecycle import watch_shutdown

    shutdown_watch = watch_shutdown(server)
    project_root = Path(__file__).resolve().parents[2]
    learning_stop = start(os.getenv("JARVIS_MEMORY_DB", str(project_root / "data" / "jarvis.sqlite3")))
    print(f"BoboAI API listening on http://{configured.host}:{configured.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopping BoboAI API")
    finally:
        learning_stop.set()
        shutdown_watch.set()
        server.server_close()
