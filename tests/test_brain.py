import json
import tempfile
import threading
import unittest
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

from jarvis.accounts import AccountStore
from jarvis.api import conversation_messages, make_handler
from jarvis.config import Settings
from jarvis.memory import MemoryStore
from jarvis.ollama import OllamaClient, OllamaError
from jarvis.tool_registry import ToolRegistry
from jarvis.tools import WindowsTools
from jarvis.tools.windows import DirectoryEntry, ProcessInfo


class SettingsTests(unittest.TestCase):
    def test_default_settings_are_loopback_only(self):
        settings = Settings()
        settings.validate()
        self.assertEqual(settings.host, "127.0.0.1")

    def test_remote_ollama_is_rejected(self):
        settings = Settings(ollama_url="http://192.0.2.1:11434")
        with self.assertRaises(ValueError):
            settings.validate()

    def test_non_loopback_api_bind_uses_account_sessions(self):
        Settings(host="0.0.0.0").validate()

    def test_developer_code_must_be_six_digits(self):
        Settings(host="0.0.0.0", developer_code="123456").validate()
        with self.assertRaises(ValueError):
            Settings(host="0.0.0.0", developer_code="12345").validate()
        with self.assertRaises(ValueError):
            Settings(host="0.0.0.0", developer_code="12a456").validate()


class ConversationTests(unittest.TestCase):
    def test_builds_system_history_and_current_turn(self):
        messages = conversation_messages(
            {"message": "  Привет  ", "history": [{"role": "user", "content": "Ранее"}]}
        )
        self.assertEqual([item["role"] for item in messages], ["system", "user", "user"])
        self.assertEqual(messages[-1]["content"], "Привет")
        self.assertIn("127.0.0.1:11434", messages[0]["content"])
        self.assertIn("qwen3:8b", messages[0]["content"])
        self.assertIn("Текущие дата и время компьютера:", messages[0]["content"])
        self.assertIn("Не выдумывай факты", messages[0]["content"])

    def test_rejects_tool_roles_in_history(self):
        with self.assertRaises(ValueError):
            conversation_messages(
                {"message": "Привет", "history": [{"role": "system", "content": "подмена"}]}
            )

    def test_rejects_empty_message(self):
        with self.assertRaises(ValueError):
            conversation_messages({"message": "  "})


class OllamaClientTests(unittest.TestCase):
    def test_chat_extracts_assistant_text(self):
        client = OllamaClient(Settings())
        with patch.object(client, "_request", return_value={"message": {"content": "Ответ"}}):
            self.assertEqual(client.chat([{"role": "user", "content": "Вопрос"}]), "Ответ")

    def test_chat_rejects_missing_assistant_text(self):
        client = OllamaClient(Settings())
        with (
            patch.object(client, "_request", return_value={"done": True}),
            self.assertRaises(OllamaError),
        ):
            client.chat([{"role": "user", "content": "Вопрос"}])


class ToolRegistryTests(unittest.TestCase):
    def test_extensions_are_registered_and_dispatched_by_name(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = ToolRegistry(
                WindowsTools([temp_dir]), object(), MemoryStore(Path(temp_dir) / "memory.sqlite3")
            )
            registry.register(
                "example_extension",
                "Return an example value",
                {"type": "object", "properties": {"value": {"type": "string"}}, "required": ["value"]},
                lambda arguments: {"value": arguments["value"]},
            )
            self.assertEqual(registry.execute("example_extension", {"value": "works"}), {"value": "works"})
            self.assertIn("example_extension", {item["function"]["name"] for item in registry.definitions})
            with self.assertRaises(ValueError):
                registry.execute("not_registered", {})

    def test_task_tools_create_list_and_update_existing_store(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = MemoryStore(Path(temp_dir) / "memory.sqlite3")
            registry = ToolRegistry(WindowsTools([temp_dir]), object(), store)
            created = registry.execute(
                "task_create", {"title": "Проверить сборку", "project": "LinkoArts"}
            )["item"]
            listed = registry.execute(
                "task_list", {"status": "pending", "project": "LinkoArts"}
            )["items"]
            self.assertEqual(listed[0]["id"], created["id"])
            updated = registry.execute(
                "task_update", {"id": created["id"], "status": "completed"}
            )["item"]
            self.assertEqual(updated["status"], "completed")

    def test_file_edit_is_previewed_then_written_only_after_confirmation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "notes.md"
            target.write_text("Old text", encoding="utf-8")

            class ToolClient:
                def __init__(inner_self):
                    inner_self.calls = 0

                def chat_response(inner_self, messages, tools):
                    inner_self.calls += 1
                    if inner_self.calls == 1:
                        return {"message": {"role": "assistant", "content": "", "tool_calls": [
                            {"function": {"name": "prepare_file_edit", "arguments": {
                                "path": str(target), "content": "New text"
                            }}}
                        ]}}
                    return {"message": {"role": "assistant", "content": "Подготовил изменение."}}

            memory = MemoryStore(Path(temp_dir) / "memory.sqlite3")
            accounts = AccountStore(memory.path)
            developer = accounts.register("Editor", "1987-01-02", "6420", role="developer")
            session = accounts.make_session(developer["id"])
            server = ThreadingHTTPServer(
                ("127.0.0.1", 0),
                make_handler(Settings(), ToolClient(), memory, WindowsTools([temp_dir])),
            )
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base_url = f"http://127.0.0.1:{server.server_port}"
            try:
                body = json.dumps({"message": "Замени текст в файле"}).encode("utf-8")
                cookie = {"Cookie": f"jarvis_session={session}"}
                request = Request(base_url + "/chat", data=body, method="POST", headers={"Content-Type": "application/json", **cookie})
                with urlopen(request, timeout=5) as response:
                    chat = json.loads(response.read().decode("utf-8"))
                action = chat["tool_events"][0]["result"]
                self.assertTrue(action["confirmation_required"])
                self.assertEqual(target.read_text(encoding="utf-8"), "Old text")

                pending_request = urlopen(Request(base_url + "/tools/files/pending-edit/" + action["token"], headers=cookie), timeout=3)
                pending = json.loads(pending_request.read().decode("utf-8"))
                self.assertEqual(pending["content"], "New text")
                confirm_body = json.dumps({"token": action["token"], "confirmed": True}).encode("utf-8")
                confirm_request = Request(
                    base_url + "/tools/files/confirm-edit", data=confirm_body, method="POST",
                    headers={"Content-Type": "application/json", **cookie},
                )
                with urlopen(confirm_request, timeout=3) as response:
                    self.assertTrue(json.loads(response.read().decode("utf-8"))["updated"])
                self.assertEqual(target.read_text(encoding="utf-8"), "New text")
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


class AccountAuthenticationTests(unittest.TestCase):
    def test_register_login_cookie_and_role_permissions(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            class Client:
                def list_models(inner_self):
                    return ["qwen3:8b"]

            settings = Settings(host="0.0.0.0", developer_code="654321")
            server = ThreadingHTTPServer(
                ("127.0.0.1", 0),
                make_handler(
                    settings,
                    Client(),
                    MemoryStore(Path(temp_dir) / "memory.sqlite3"),
                    WindowsTools([temp_dir]),
                ),
            )
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base_url = f"http://127.0.0.1:{server.server_port}"
            browser = build_opener(HTTPCookieProcessor(CookieJar()))
            try:
                with urlopen(base_url + "/", timeout=3) as page:
                    self.assertEqual(page.status, 200)
                with urlopen(base_url + "/auth/status", timeout=3) as status:
                    self.assertTrue(json.loads(status.read())["registration_required"])
                with self.assertRaises(HTTPError) as denied:
                    urlopen(base_url + "/health", timeout=3)
                self.assertEqual(denied.exception.code, 401)

                registration = Request(
                    base_url + "/auth/register",
                    data=json.dumps({
                        "name": "Test User", "birth_date": "1990-04-03", "pin": "4826",
                    }).encode(),
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                with browser.open(registration, timeout=3) as response:
                    self.assertTrue(json.loads(response.read())["authenticated"])
                login_with_birth_date = Request(
                    base_url + "/auth/login",
                    data=json.dumps({
                        "name": "Test User", "pin": "4826", "birth_date": "1990-04-03",
                    }).encode(),
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                with self.assertRaises(HTTPError) as rejected_birth_date:
                    urlopen(login_with_birth_date, timeout=3)
                self.assertEqual(rejected_birth_date.exception.code, 400)
                login_request = Request(
                    base_url + "/auth/login",
                    data=json.dumps({"name": "Test User", "pin": "4826"}).encode(),
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(login_request, timeout=3) as response:
                    self.assertTrue(json.loads(response.read())["authenticated"])
                with browser.open(base_url + "/health", timeout=3) as response:
                    self.assertEqual(response.status, 200)
                with self.assertRaises(HTTPError) as developer_only:
                    browser.open(base_url + "/tools/system/status", timeout=3)
                self.assertEqual(developer_only.exception.code, 403)
                upgrade = Request(
                    base_url + "/auth/developer",
                    data=json.dumps({"code": "654321"}).encode(),
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                with browser.open(upgrade, timeout=3) as response:
                    self.assertEqual(json.loads(response.read())["user"]["role"], "developer")
                for attempt in range(5):
                    failed_login = Request(
                        base_url + "/auth/login",
                        data=json.dumps({
                            "name": "Test User", "pin": "0000",
                        }).encode(),
                        method="POST",
                        headers={"Content-Type": "application/json"},
                    )
                    with self.assertRaises(HTTPError) as failed:
                        urlopen(failed_login, timeout=3)
                    self.assertEqual(failed.exception.code, 401)
                blocked_login = Request(
                    base_url + "/auth/login",
                    data=json.dumps({
                        "name": "Test User", "pin": "4826",
                    }).encode(),
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                with self.assertRaises(HTTPError) as blocked:
                    urlopen(blocked_login, timeout=3)
                self.assertEqual(blocked.exception.code, 429)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


class AccountMemoryOwnershipTests(unittest.TestCase):
    def test_first_account_adopts_legacy_memory_and_new_accounts_are_isolated(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "jarvis.sqlite3"
            legacy = MemoryStore(path)
            legacy.create_memory("long_term", "Owner fact", "Existing private fact")
            accounts = AccountStore(path)
            first = accounts.register("First", "1990-01-02", "1357")
            second = accounts.register("Second", "1991-02-03", "2468")
            first_memory = MemoryStore(path, owner_id=first["id"])
            second_memory = MemoryStore(path, owner_id=second["id"])
            self.assertEqual(first_memory.search_memories("private")[0].content, "Existing private fact")
            first_memory.create_memory("long_term", "First only", "Private to first user")
            self.assertEqual(second_memory.search_memories("first"), [])


class MemoryApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        memory = MemoryStore(Path(self.temp_dir.name) / "memory.sqlite3")
        accounts = AccountStore(memory.path)
        developer = accounts.register("Test Developer", "1988-02-01", "2468", role="developer")
        self.session_token = accounts.make_session(developer["id"])

        class Client:
            def chat(inner_self, messages):
                inner_self.messages = messages
                return "Ответ из локальной модели"

        self.client = Client()
        class Windows:
            def system_status(inner_self):
                return {"os": "Windows test", "cpu_logical_cores": 8, "drives": []}

            def list_processes(inner_self, limit=30):
                return [ProcessInfo("python.exe", 101, "10,000 K")][:limit]

            def list_directory(inner_self, path, limit=100):
                return [DirectoryEntry("README.md", path + r"\README.md", "file", 20, "now")][
                    :limit
                ]

            def read_text_file(inner_self, path):
                return {"path": path, "size_bytes": 6, "content": "Привет"}

            def open_application(inner_self, name):
                return {"application": name, "pid": 101}

        self.windows = Windows()
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler(Settings(), self.client, memory, self.windows)
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp_dir.cleanup()

    def request_json(self, method, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = Request(
            self.base_url + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json", "Cookie": f"jarvis_session={self.session_token}"},
        )
        with urlopen(request, timeout=3) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_memory_create_search_update_delete_and_chat_grounding(self):
        status, created = self.request_json(
            "POST",
            "/memory",
            {
                "kind": "knowledge",
                "title": "Проект LinkoArts",
                "content": "Репозиторий находится на D диске",
                "project": "LinkoArts",
                "source": "Пользователь",
            },
        )
        self.assertEqual(status, 201)
        memory_id = created["item"]["id"]

        _, reply = self.request_json("POST", "/chat", {"message": "Где проект LinkoArts?"})
        self.assertEqual(reply["reply"], "Ответ из локальной модели")
        self.assertIn("Репозиторий находится на D диске", self.client.messages[0]["content"])
        self.assertIn("Пользователь", self.client.messages[0]["content"])

        _, results = self.request_json("GET", "/memory?q=LinkoArts&project=LinkoArts")
        self.assertEqual(len(results["items"]), 1)
        self.assertEqual(results["items"][0]["id"], memory_id)

        _, updated = self.request_json(
            "PATCH", f"/memory/{memory_id}", {"content": "Репозиторий находится на D:"}
        )
        self.assertEqual(updated["item"]["content"], "Репозиторий находится на D:")

        _, deleted = self.request_json("DELETE", f"/memory/{memory_id}")
        self.assertTrue(deleted["deleted"])
        _, audit = self.request_json("GET", "/audit?limit=20")
        action_names = [item["tool_name"] for item in audit["items"]]
        self.assertIn("memory_create", action_names)
        self.assertIn("memory_update", action_names)
        self.assertIn("memory_delete", action_names)
        self.assertNotIn("Репозиторий находится", json.dumps(audit, ensure_ascii=False))

    def test_knowledge_without_source_is_rejected(self):
        request = Request(
            self.base_url + "/memory",
            data=json.dumps(
                {"kind": "knowledge", "title": "Факт", "content": "Без источника"}
            ).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json", "Cookie": f"jarvis_session={self.session_token}"},
        )
        with self.assertRaises(HTTPError) as context:
            urlopen(request, timeout=3)
        self.assertEqual(context.exception.code, 400)

    def test_task_api_supports_create_search_update_and_delete(self):
        _, created = self.request_json(
            "POST", "/tasks", {"title": "Проверить LinkoArts", "project": "LinkoArts"}
        )
        task_id = created["item"]["id"]
        _, results = self.request_json("GET", "/tasks?status=pending&project=LinkoArts")
        self.assertEqual(len(results["items"]), 1)

        _, updated = self.request_json("PATCH", f"/tasks/{task_id}", {"status": "completed"})
        self.assertEqual(updated["item"]["status"], "completed")
        _, deleted = self.request_json("DELETE", f"/tasks/{task_id}")
        self.assertTrue(deleted["deleted"])

    def test_task_lease_api_claim_heartbeat_status_and_release(self):
        _, created = self.request_json("POST", "/tasks", {"title": "Lease API"})
        task_id = created["item"]["id"]

        _, claimed = self.request_json(
            "POST", f"/tasks/{task_id}/claim",
            {"agent_id": "api-worker", "lease_seconds": 30},
        )
        token = claimed["lease"]["lease_token"]
        self.assertTrue(token)

        with self.assertRaises(HTTPError) as competing:
            self.request_json(
                "POST", f"/tasks/{task_id}/claim",
                {"agent_id": "second-worker", "lease_seconds": 30},
            )
        self.assertEqual(competing.exception.code, 409)

        _, status = self.request_json("GET", f"/tasks/{task_id}/lease")
        self.assertEqual(status["lease"]["agent_id"], "api-worker")
        self.assertNotIn("lease_token", status["lease"])

        _, renewed = self.request_json(
            "POST", f"/tasks/{task_id}/heartbeat",
            {"agent_id": "api-worker", "lease_token": token, "lease_seconds": 45},
        )
        self.assertGreater(renewed["lease"]["expires_at"], claimed["lease"]["expires_at"])

        _, released = self.request_json(
            "POST", f"/tasks/{task_id}/release",
            {"agent_id": "api-worker", "lease_token": token, "status": "blocked"},
        )
        self.assertTrue(released["released"])
        _, status = self.request_json("GET", f"/tasks/{task_id}/lease")
        self.assertIsNone(status["lease"])

    def test_chat_conversation_is_persisted_and_can_be_reloaded(self):
        _, first = self.request_json("POST", "/chat", {"message": "Первый вопрос"})
        conversation_id = first["conversation_id"]
        _, second = self.request_json(
            "POST", "/chat", {"message": "Продолжение", "conversation_id": conversation_id}
        )
        self.assertEqual(second["conversation_id"], conversation_id)
        self.assertEqual(self.client.messages[1]["content"], "Первый вопрос")
        _, history = self.request_json("GET", f"/conversations/{conversation_id}")
        self.assertEqual([item["role"] for item in history["messages"]], ["user", "assistant", "user", "assistant"])
        _, conversations = self.request_json("GET", "/conversations")
        self.assertEqual(conversations["items"][0]["id"], conversation_id)
        _, deleted = self.request_json("DELETE", f"/conversations/{conversation_id}")
        self.assertTrue(deleted["deleted"])
        with self.assertRaises(HTTPError) as missing:
            urlopen(Request(self.base_url + f"/conversations/{conversation_id}", headers={"Cookie": f"jarvis_session={self.session_token}"}), timeout=3)
        self.assertEqual(missing.exception.code, 404)

    def test_chat_preferences_are_saved_recalled_and_deleted_without_model_guessing(self):
        _, saved = self.request_json(
            "POST", "/chat", {"message": "Я предпочитаю развёрнутые ответы."}
        )
        self.assertIn("Сохранил ваше предпочтение", saved["reply"])
        self.assertEqual(saved["tool_events"][0]["tool"], "memory_preference")
        self.assertFalse(hasattr(self.client, "messages"))

        _, recalled = self.request_json("POST", "/chat", {"message": "Что я предпочитаю?"})
        self.assertIn("развёрнутые ответы", recalled["reply"])
        _, deleted = self.request_json("POST", "/chat", {"message": "Удали предпочтение 1"})
        self.assertIn("Удалил предпочтение №1", deleted["reply"])
        _, empty = self.request_json("POST", "/chat", {"message": "Что я предпочитаю?"})
        self.assertIn("нет сохранённых данных", empty["reply"])

    def test_windows_tools_api_exposes_read_only_inspection_and_explicit_launch(self):
        _, status = self.request_json("GET", "/tools/system/status")
        self.assertEqual(status["cpu_logical_cores"], 8)
        _, processes = self.request_json("GET", "/tools/processes?limit=5")
        self.assertEqual(processes["items"][0]["name"], "python.exe")
        _, listing = self.request_json(
            "POST", "/tools/files/list", {"path": r"D:\myLLM", "limit": 10}
        )
        self.assertEqual(listing["items"][0]["name"], "README.md")
        _, content = self.request_json(
            "POST", "/tools/files/read", {"path": r"D:\myLLM\README.md"}
        )
        self.assertEqual(content["content"], "Привет")
        _, opened = self.request_json(
            "POST", "/tools/applications/open", {"name": "калькулятор"}
        )
        self.assertEqual(opened["pid"], 101)

    def test_chat_uses_registered_tool_calls_and_returns_activity(self):
        calls = []
        def chat_response(messages, tools):
                calls.append(1)
                self.assertGreater(len(tools), 0)
                if len(calls) == 1:
                    return {"message": {"role": "assistant", "content": "", "tool_calls": [
                        {"function": {"name": "system_status", "arguments": {}}}
                    ]}}
                self.assertTrue(any(item.get("role") == "tool" for item in messages))
                return {"message": {"role": "assistant", "content": "Система проверена."}}

        self.client.chat_response = chat_response
        try:
            status, result = self.request_json("POST", "/chat", {"message": "Проверь компьютер"})
        finally:
            del self.client.chat_response
        self.assertEqual(status, 200)
        self.assertEqual(result["reply"], "Система проверена.")
        self.assertEqual(result["tool_events"][0]["tool"], "system_status")
        self.assertEqual(result["tool_events"][0]["status"], "completed")
        _, audit = self.request_json("GET", "/audit")
        self.assertEqual(audit["items"][0]["tool_name"], "system_status")
        self.assertEqual(audit["items"][0]["argument_keys"], [])

    def test_chat_interface_is_served_at_root(self):
        with urlopen(self.base_url + "/", timeout=3) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("text/html", response.headers["Content-Type"])
            page = response.read().decode("utf-8")
        self.assertIn("BoboAI", page)


if __name__ == "__main__":
    unittest.main()
