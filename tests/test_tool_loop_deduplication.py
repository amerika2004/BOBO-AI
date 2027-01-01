import unittest
from unittest.mock import Mock

from jarvis.tool_registry import run_tool_chat


class ToolLoopDeduplicationTests(unittest.TestCase):
    def make_registry(self):
        registry = Mock()
        registry.windows.allowed_roots = []
        registry.definitions = []
        registry.execute.return_value = {"created": True}
        return registry

    @staticmethod
    def tool_call(name="task_create", arguments=None):
        return {
            "function": {
                "name": name,
                "arguments": arguments or {"title": "one-time action"},
            }
        }

    def test_identical_successful_tool_call_is_executed_only_once(self):
        registry = self.make_registry()
        client = Mock()
        client.chat_response.side_effect = [
            {"message": {"content": "", "tool_calls": [self.tool_call()]}},
            {"message": {"content": "", "tool_calls": [self.tool_call()]}},
            {"message": {"content": "Completed.", "tool_calls": []}},
        ]
        messages = [{"role": "user", "content": "Create one task"}]

        reply, events = run_tool_chat(client, messages, registry, max_rounds=4)

        self.assertEqual(reply, "Completed.")
        registry.execute.assert_called_once_with("task_create", {"title": "one-time action"})
        self.assertEqual([event["status"] for event in events], ["completed", "deduplicated"])

    def test_identical_failed_tool_call_is_not_retried(self):
        registry = self.make_registry()
        registry.execute.side_effect = ValueError("unsupported file type")
        client = Mock()
        client.chat_response.side_effect = [
            {"message": {"content": "", "tool_calls": [self.tool_call("create_text_draft", {
                "path": "index.html", "content": "<h1>Hello</h1>"
            })]}},
            {"message": {"content": "", "tool_calls": [self.tool_call("create_text_draft", {
                "path": "index.html", "content": "<h1>Hello</h1>"
            })]}},
            {"message": {"content": "Blocked; no file was created.", "tool_calls": []}},
        ]
        messages = [{"role": "user", "content": "Create index.html"}]

        reply, events = run_tool_chat(client, messages, registry, max_rounds=4)

        self.assertIn("no file was created", reply)
        registry.execute.assert_called_once()
        self.assertEqual([event["status"] for event in events], ["failed", "deduplicated"])


if __name__ == "__main__":
    unittest.main()
