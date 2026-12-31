import unittest
from unittest.mock import patch

from jarvis.config import Settings
from jarvis.ollama import OllamaClient, OllamaError


class OllamaOptionsTests(unittest.TestCase):
    def test_structured_response_uses_configured_limits(self):
        client = OllamaClient(Settings(context_tokens=8192, response_tokens=512))
        schema = {"type": "object"}
        with patch.object(client, "_request", return_value={"message": {"content": '{"ok": true}'}}) as request:
            self.assertEqual(client.structured_chat([], schema), {"ok": True})
        payload = request.call_args.args[1]
        self.assertEqual(payload["format"], schema)
        self.assertEqual(payload["options"], {"num_ctx": 8192, "num_predict": 512})

    def test_invalid_structured_response(self):
        client = OllamaClient(Settings())
        with (patch.object(client, "_request", return_value={"message": {"content": "[]"}}),
              self.assertRaises(OllamaError)):
            client.structured_chat([], {"type": "object"})

    def test_invalid_limits(self):
        with self.assertRaises(ValueError):
            Settings(context_tokens=256, response_tokens=257).validate()
