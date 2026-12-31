import unittest
from unittest.mock import Mock

from jarvis.tool_registry import ToolRegistry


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

    def test_developer_scope_keeps_extensions(self):
        developer = self.registry.for_scope(Mock(), None, owner_id="developer")
        names = {item["function"]["name"] for item in developer.definitions}
        self.assertIn("developer_only", names)
        self.assertEqual(developer.execute("developer_only", {}), {"ok": True})


if __name__ == "__main__":
    unittest.main()
