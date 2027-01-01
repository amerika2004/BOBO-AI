import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from jarvis.tool_registry import ToolRegistry, run_tool_chat, run_tool_chat_stream
from jarvis.tools.windows import DirectoryEntry


class ToolRegistryScopeTests(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry(Mock(), Mock(), Mock())
        self.registry.register(
            "developer_only",
            "Developer-only extension",
            {"type": "object", "properties": {}, "required": []},
            lambda arguments: {"ok": True},
        )

    def test_restricted_scope_does_not_expose_or_execute_extensions(self):
        restricted = self.registry.for_scope(Mock(), {"web_research"}, owner_id="user")
        names = {item["function"]["name"] for item in restricted.definitions}
        self.assertNotIn("developer_only", names)
        with self.assertRaises(ValueError):
            restricted.execute("developer_only", {})

    def test_explicit_boboai_root_listing_calls_directory_tool_without_llm_guessing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "src" / "jarvis").mkdir(parents=True)
            windows = Mock()
            windows.allowed_roots = (root,)
            windows.list_directory.return_value = [
                DirectoryEntry("README.md", str(root / "README.md"), "file", 120, "2026-01-01")
            ]
            registry = ToolRegistry(windows, Mock(), Mock())
            client = Mock()
            reply, events = run_tool_chat(
                client,
                [{"role": "user", "content":
                  "Используй инструменты, получи список файлов корневой папки проекта BoboAI."}],
                registry,
            )
            self.assertIn("README.md", reply)
            self.assertEqual(events[0]["tool"], "list_directory")
            self.assertEqual(events[0]["status"], "completed")
            self.assertEqual(events[0]["execution"], "direct")
            windows.list_directory.assert_called_once_with(str(root.resolve()), 100)
            windows.system_status.assert_not_called()
            client.chat_response.assert_not_called()

    def test_explicit_unit_tests_run_without_model_tool_selection(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "pyproject.toml").write_text("[tool.ruff]\\n", encoding="utf-8")
            (root / "src" / "jarvis").mkdir(parents=True)
            windows = Mock()
            windows.allowed_roots = (root,)
            windows.run_project_check.return_value = {
                "status": "passed", "path": str(root), "return_code": 0,
                "stdout": "Ran 178 tests\\nOK\\n", "stderr": "",
            }
            registry = ToolRegistry(windows, Mock(), Mock())
            client = Mock()
            reply, events = run_tool_chat(
                client,
                [{"role": "user", "content": "Запусти unit-тесты проекта BoboAI"}],
                registry,
            )
            self.assertIn("[UNITTEST] PASSED", reply)
            self.assertEqual(events[0]["execution"], "direct")
            windows.run_project_check.assert_called_once_with(
                str(root), "unittest", 180
            )
            client.chat_response.assert_not_called()

    def test_full_quality_request_runs_ruff_and_unittest_in_order(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "pyproject.toml").write_text("[tool.ruff]\\n", encoding="utf-8")
            (root / "src" / "jarvis").mkdir(parents=True)
            windows = Mock()
            windows.allowed_roots = (root,)
            windows.run_project_check.side_effect = [
                {"status": "passed", "path": str(root), "return_code": 0,
                 "stdout": "All checks passed!\\n", "stderr": ""},
                {"status": "passed", "path": str(root), "return_code": 0,
                 "stdout": "Ran 178 tests\\nOK\\n", "stderr": ""},
            ]
            registry = ToolRegistry(windows, Mock(), Mock())
            client = Mock()
            reply, events = run_tool_chat(
                client,
                [{"role": "user", "content": "Запусти все проверки проекта BoboAI"}],
                registry,
            )
            self.assertIn("[RUFF] PASSED", reply)
            self.assertIn("[UNITTEST] PASSED", reply)
            self.assertEqual([event["status"] for event in events], ["completed", "completed"])
            self.assertEqual(
                [call.args[1] for call in windows.run_project_check.call_args_list],
                ["ruff", "unittest"],
            )
            client.chat_response.assert_not_called()

    def test_streaming_root_listing_uses_same_direct_tool_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "src" / "jarvis").mkdir(parents=True)
            windows = Mock()
            windows.allowed_roots = (root,)
            windows.list_directory.return_value = []
            registry = ToolRegistry(windows, Mock(), Mock())
            client = Mock()
            events = list(run_tool_chat_stream(
                client,
                [{"role": "user", "content": "Список файлов корневой папки проекта BoboAI"}],
                registry,
            ))
            self.assertEqual([kind for kind, _ in events], ["tool", "token", "done"])
            self.assertEqual(events[0][1]["tool"], "list_directory")
            client.chat_stream.assert_not_called()

    def test_developer_scope_keeps_extensions(self):
        developer = self.registry.for_scope(Mock(), None, owner_id="developer")
        names = {item["function"]["name"] for item in developer.definitions}
        self.assertIn("developer_only", names)
        self.assertEqual(developer.execute("developer_only", {}), {"ok": True})


if __name__ == "__main__":
    unittest.main()
