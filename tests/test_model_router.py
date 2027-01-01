import unittest
from unittest.mock import Mock, patch

from jarvis.config import Settings
from jarvis.model_router import ModelProvider, ModelRouter, OllamaProvider


class ModelRouterTests(unittest.TestCase):
    @patch("jarvis.model_router.OllamaClient")
    def test_primary_route_uses_default_model_and_caches_provider(self, client_type):
        settings = Settings()
        client = Mock()
        client.settings = settings
        client_type.return_value = client

        router = ModelRouter(settings)
        first = router.primary
        second = router.provider("primary")

        self.assertIs(first, second)
        self.assertEqual(first.model, "qwen3:8b")
        client_type.assert_called_once_with(router.settings, keep_alive=-1)
        self.assertIsInstance(first, ModelProvider)

    @patch.dict("os.environ", {"JARVIS_CODING_MODEL": "coder:test", "JARVIS_CODING_TIMEOUT": "321"})
    @patch("jarvis.model_router.OllamaClient")
    def test_coding_route_has_separate_model_settings(self, client_type):
        settings = Settings()
        client = Mock()

        def make_client(configured, **kwargs):
            client.settings = configured
            return client

        client_type.side_effect = make_client
        router = ModelRouter(settings)

        provider = router.coding

        self.assertEqual(provider.model, "coder:test")
        self.assertEqual(provider.settings.timeout_seconds, 321)
        self.assertEqual(provider.settings.context_tokens, 8192)
        self.assertEqual(provider.settings.response_tokens, 2048)
        self.assertEqual(settings.model, "qwen3:8b")
        client_type.assert_called_once()
        self.assertEqual(client_type.call_args.kwargs["keep_alive"], "60s")


    @patch("jarvis.model_router.OllamaClient")
    def test_all_model_roles_share_one_inference_resource_manager(self, client_type):
        settings = Settings()
        primary_client = Mock()
        primary_client.settings = settings
        coding_client = Mock()
        coding_client.settings = settings
        client_type.return_value = coding_client
        router = ModelRouter(settings, primary_client=primary_client)

        primary = router.primary
        coding = router.coding
        embeddings = router.embeddings

        self.assertIs(primary.resource_manager, router.resources)
        self.assertIs(coding.resource_manager, router.resources)
        self.assertIs(embeddings.resource_manager, router.resources)
        self.assertIs(router.provider('reviewer').resource_manager, router.resources)

    def test_primary_route_reuses_injected_runtime_client(self):
        settings = Settings()
        client = Mock()
        client.settings = settings

        router = ModelRouter(settings, primary_client=client)

        self.assertIs(router.primary.client, client)
        self.assertIs(router.primary, router.provider("primary"))


    def test_primary_route_accepts_legacy_client_without_settings_attribute(self):
        settings = Settings()
        client = Mock(spec=["chat", "chat_response", "chat_stream", "structured_chat", "embed", "list_models"])

        router = ModelRouter(settings, primary_client=client)

        self.assertIs(router.primary.client, client)
        self.assertEqual(router.primary.settings, settings)
        self.assertEqual(router.primary.model, settings.model)

    def test_legacy_client_without_optional_methods_keeps_chat_working(self):
        settings = Settings()
        client = Mock(spec=["chat"])
        client.chat.return_value = "legacy reply"

        provider = ModelRouter(settings, primary_client=client).primary

        self.assertEqual(provider.chat_response([{"role": "user", "content": "hi"}], tools=[{"type": "function"}])["message"]["content"], "legacy reply")
        self.assertEqual(next(iter(provider.chat_stream([{"role": "user", "content": "hi"}])))["content"], "legacy reply")
        with self.assertRaises(RuntimeError):
            provider.embed(["text"])
        self.assertEqual(provider.list_models(), [])

    def test_legacy_client_tool_calls_use_optional_method_when_added(self):
        settings = Settings()
        client = Mock(spec=["chat"])
        client.chat_response = Mock(return_value={"message": {"content": "tool-aware"}})

        provider = ModelRouter(settings, primary_client=client).primary

        result = provider.chat_response([], tools=[{"type": "function"}])
        self.assertEqual(result["message"]["content"], "tool-aware")
        client.chat_response.assert_called_once_with([], tools=[{"type": "function"}])


    @patch.dict("os.environ", {"JARVIS_REVIEWER_MODEL": ""})
    def test_reviewer_route_defaults_to_primary_model(self):
        settings = Settings()
        client = Mock()
        client.settings = settings
        router = ModelRouter(settings, primary_client=client)

        self.assertIs(router.provider("reviewer"), router.primary)

    @patch.dict("os.environ", {
        "JARVIS_REVIEWER_MODEL": "reviewer:test",
        "JARVIS_REVIEWER_TIMEOUT": "456",
    })
    @patch("jarvis.model_router.OllamaClient")
    def test_reviewer_route_uses_dedicated_model_when_configured(self, client_type):
        settings = Settings()
        client = Mock()

        def make_client(configured, **kwargs):
            client.settings = configured
            return client

        client_type.side_effect = make_client
        router = ModelRouter(settings)

        reviewer = router.provider("reviewer")

        self.assertEqual(reviewer.model, "reviewer:test")
        self.assertEqual(reviewer.settings.timeout_seconds, 456)
        self.assertEqual(reviewer.settings.context_tokens, 8192)
        self.assertEqual(reviewer.settings.response_tokens, 2048)
        self.assertIs(reviewer.resource_manager, router.resources)
        client_type.assert_called_once()
        self.assertEqual(client_type.call_args.kwargs["keep_alive"], "60s")

    @patch("jarvis.model_router.OllamaClient")
    def test_embeddings_route_uses_configured_embedding_model_and_is_cached(self, client_type):
        settings = Settings(model="qwen3:8b", embedding_model="bge-m3")
        client = Mock()

        def make_client(configured, **kwargs):
            client.settings = configured
            return client

        client_type.side_effect = make_client
        router = ModelRouter(settings)

        first = router.embeddings
        second = router.provider("embeddings")

        self.assertIs(first, second)
        self.assertEqual(first.model, "bge-m3")
        self.assertEqual(first.settings.embedding_model, "bge-m3")
        self.assertEqual(settings.model, "qwen3:8b")
        client_type.assert_called_once()
        self.assertEqual(client_type.call_args.kwargs["keep_alive"], -1)

    @patch.dict("os.environ", {"JARVIS_REVIEWER_MODEL": ""})
    @patch("jarvis.model_router.OllamaClient")
    def test_status_matches_ollama_latest_tag_to_untagged_model(self, client_type):
        settings = Settings(model="qwen3:8b", embedding_model="bge-m3")
        client = Mock()
        client.settings = settings
        client.list_models.return_value = [
            "qwen3:8b",
            "qwen3-coder:30b",
            "bge-m3:latest",
        ]
        client_type.return_value = client
        router = ModelRouter(settings, primary_client=client)

        status = router.status()

        self.assertTrue(status["ollama"])
        self.assertTrue(status["models"]["primary"]["installed"])
        self.assertTrue(status["models"]["coding"]["installed"])
        self.assertTrue(status["models"]["embeddings"]["installed"])
        self.assertTrue(status["models"]["reviewer"]["installed"])

    def test_embeddings_route_rejects_empty_embedding_model(self):
        settings = Settings(embedding_model="")

        with self.assertRaises(ValueError):
            _ = ModelRouter(settings).embeddings

    def test_unknown_role_is_rejected(self):
        with self.assertRaises(ValueError):
            ModelRouter(Settings()).provider("vision")

    @patch("jarvis.model_router.OllamaClient")
    def test_provider_adapter_delegates_client_methods(self, client_type):
        client = Mock()
        client.settings = Settings()
        client.chat.return_value = "hello"
        client_type.return_value = client

        provider = OllamaProvider(client)

        self.assertEqual(provider.chat([]), "hello")
        client.chat.assert_called_once_with([])


if __name__ == "__main__":
    unittest.main()
