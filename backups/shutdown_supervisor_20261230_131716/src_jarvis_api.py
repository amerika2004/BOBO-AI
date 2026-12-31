"""Local API with SQLite-backed account sessions for BoboAI."""

from __future__ import annotations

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
from urllib.parse import parse_qs, unquote, urlsplit

from jarvis.accounts import AccountError, AccountStore
from jarvis.config import Settings
from jarvis.memory import MemoryStore
from jarvis.memory.commands import resolve_memory_command
from jarvis.ollama import OllamaClient, OllamaError
from jarvis.researcher import WebResearcher
from jarvis.tool_registry import ToolRegistry, run_tool_chat
from jarvis.tools import WindowsToolError, WindowsTools

MAX_BODY_BYTES = 32_768
MAX_HISTORY_MESSAGES = 20
MAX_MESSAGE_CHARS = 8_000
SYSTEM_PROMPT = (
    "Ты BoboAI, локальный персональный ИИ-ассистент. Отвечай по-русски, "
    "ясно и по делу. Не выдумывай факты, источники, действия или детали инфраструктуры. "
    "Не выдавай догадки за подтверждённое; если точных данных нет, прямо скажи, "
    "что не знаешь. Не утверждай, что выполнил действия на компьютере, "
    "если инструмент этого не подтвердил. Для текущих данных о компьютере и "
    "внешнем мире вызывай соответствующий инструмент. Для явных просьб открыть "
    "приложение, файл или сайт вызывай инструмент открытия. Для создания, просмотра "
    "и изменения задач используй task-инструменты. Для проверки ветки, статуса, diff "
    "и истории локального Git используй git-инструменты. Если подходящего "
    "инструмента нет или он вернул ошибку, сообщи об этом прямо. Для изменения "
    "существующего текстового файла используй prepare_file_edit и скажи, что "
    "изменение подготовлено; не называй его выполненным, пока пользователь не подтвердит его кнопкой."
)
USER_TOOL_NAMES = {
    "web_research",
    "memory_search",
    "task_list",
    "task_create",
    "task_update",
    "jarvis_health",
}


def conversation_messages(
    payload: Any, settings: Settings | None = None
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
                f"{SYSTEM_PROMPT} Текущие дата и время компьютера: {local_time}. "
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
    ollama = client or OllamaClient(settings)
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

    class JarvisHandler(BaseHTTPRequestHandler):
        server_version = "BoboAI/0.1"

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

        def _read_json(self) -> dict[str, Any]:
            content_length = int(self.headers.get("Content-Length", "0"))
            if content_length <= 0 or content_length > MAX_BODY_BYTES:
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
            if request.path == "/memory":
                query = parse_qs(request.query)
                try:
                    items = self.user_memory.search_memories(
                        query.get("q", [""])[0],
                        kind=query.get("kind", [None])[0],
                        project=query.get("project", [None])[0],
                        limit=int(query.get("limit", [50])[0]),
                    )
                except (ValueError, TypeError) as exc:
                    self._send_invalid(exc)
                    return
                self._send_json(200, {"items": [asdict(item) for item in items]})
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
            try:
                models = ollama.list_models()
            except OllamaError:
                self._send_json(503, {"status": "unavailable", "ollama": False})
                return
            installed = settings.model in models
            self._send_json(
                200 if installed else 503,
                {
                    "status": "ok" if installed else "model_missing",
                    "ollama": True,
                    "model": settings.model,
                    "model_installed": installed,
                },
            )

        def do_POST(self) -> None:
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
                self._send_json(200, {"user": accounts.get_user(self.jarvis_user["id"])})
                return
            if not self._require_auth():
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
                try:
                    result = windows_tools.replace_text_file(
                        pending["path"],
                        pending["content"],
                        pending["expected_size"],
                        pending["expected_modified_ns"],
                    )
                except (ValueError, OSError) as exc:
                    self.user_memory.log_tool_action("file_edit", "failed", ["path"], str(exc))
                    self._send_json(409, {"error": "file_changed", "detail": str(exc)})
                    return
                self.user_memory.log_tool_action("file_edit", "completed", ["path"], "Файл изменён после подтверждения пользователя.")
                self._send_json(200, {"updated": True, **result})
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
                    conversation_id = self.user_memory.create_conversation()
                elif not self.user_memory.conversation_exists(conversation_id):
                    self._send_json(404, {"error": "conversation_not_found"})
                    return
                context_payload = dict(payload)
                context_payload["history"] = self.user_memory.get_messages(conversation_id, limit=20)
                messages = conversation_messages(context_payload, settings)
                messages[0]["content"] += (
                    f" Текущий пользователь: {self.jarvis_user['name']}; "
                    f"уровень доступа: {self.jarvis_user['role']}. "
                    "Обращайся к пользователю по имени, если это уместно."
                )
            except (TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._send_invalid(exc)
                return
            memory_command = resolve_memory_command(memories, payload["message"])
            if memory_command is not None:
                reply, command_name = memory_command
                tool_events = [{"tool": command_name, "status": "completed"}]
            else:
                memory_items = self.user_memory.search_memories(payload["message"], limit=5)
                if memory_items:
                    facts = "\n".join(
                        f"- [{item.kind}; project={item.project or 'none'}; "
                        f"source={item.source or 'unspecified'}; confidence={item.confidence:.2f}] "
                        f"{item.title}: {item.content}"
                        for item in memory_items
                    )
                    messages[0]["content"] += (
                        "\nПодходящие записи локальной памяти; используй только относящиеся к вопросу. "
                        "Если в них нет ответа, скажи, что данных нет:\n" + facts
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

        def do_PATCH(self) -> None:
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
            self._send_json(200, {"item": asdict(item)})

        def do_DELETE(self) -> None:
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
            deleted = self.user_memory.delete_memory(item_id) if is_memory else self.user_memory.delete_task(item_id)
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
    print(f"BoboAI API listening on http://{configured.host}:{configured.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopping BoboAI API")
    finally:
        server.server_close()
