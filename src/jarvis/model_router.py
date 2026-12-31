"""Model provider contracts and role-based routing for BoboAI."""

from __future__ import annotations

import os
from dataclasses import replace
from typing import Protocol, runtime_checkable

from jarvis.config import Settings
from jarvis.ollama import OllamaClient


@runtime_checkable
class ModelProvider(Protocol):
    """Common interface consumed by the runtime and tool orchestrator."""

    settings: Settings

    @property
    def model(self) -> str: ...

    def chat(self, messages: list[dict], **kwargs) -> str: ...

    def chat_response(self, messages: list[dict], tools: list[dict] | None = None, **kwargs) -> dict: ...

    def chat_stream(self, messages: list[dict], tools: list[dict] | None = None): ...

    def structured_chat(self, messages: list[dict], schema: dict, **kwargs) -> dict: ...

    def embed(self, texts: list[str], timeout: float | None = None) -> list[list[float]]: ...

    def list_models(self) -> list[str]: ...


class OllamaProvider:
    """Provider adapter that preserves the existing Ollama client behavior."""

    def __init__(self, client: OllamaClient, settings: Settings | None = None):
        self.client = client
        self.settings = getattr(client, "settings", None) or settings
        if self.settings is None:
            raise ValueError("Provider requires model settings")

    @property
    def model(self) -> str:
        return self.settings.model

    def chat(self, messages: list[dict], **kwargs):
        return self.client.chat(messages, **kwargs)

    def chat_response(self, messages: list[dict], tools: list[dict] | None = None, **kwargs):
        return self.client.chat_response(messages, tools=tools, **kwargs)

    def chat_stream(self, messages: list[dict], tools: list[dict] | None = None):
        return self.client.chat_stream(messages, tools=tools)

    def structured_chat(self, messages: list[dict], schema: dict, **kwargs):
        return self.client.structured_chat(messages, schema, **kwargs)

    def embed(self, texts: list[str], timeout: float | None = None):
        return self.client.embed(texts, timeout=timeout)

    def list_models(self):
        return self.client.list_models()

    def __getattr__(self, name):
        # Preserve access to Ollama-specific extensions during migration.
        return getattr(self.client, name)


class ModelRouter:
    """Build and cache providers for named model roles."""

    def __init__(self, settings: Settings, *, primary_client: OllamaClient | None = None):
        self.settings = settings
        self._providers: dict[str, OllamaProvider] = {}
        if primary_client is not None:
            self._providers["primary"] = OllamaProvider(primary_client, settings)

    def provider(self, role: str = "primary") -> OllamaProvider:
        if role not in {"primary", "coding"}:
            raise ValueError(f"Unknown model role: {role}")
        if role not in self._providers:
            configured = self.settings
            keep_alive = -1
            if role == "coding":
                model = os.getenv("JARVIS_CODING_MODEL", "qwen3-coder:30b").strip()
                if not model:
                    raise ValueError("Не задана модель программирования.")
                timeout = float(os.getenv("JARVIS_CODING_TIMEOUT", "600"))
                configured = replace(
                    self.settings,
                    model=model,
                    timeout_seconds=timeout,
                    context_tokens=8192,
                    response_tokens=2048,
                )
                keep_alive = "60s"
            self._providers[role] = OllamaProvider(
                OllamaClient(configured, keep_alive=keep_alive)
            )
        return self._providers[role]

    @property
    def primary(self) -> OllamaProvider:
        return self.provider("primary")

    @property
    def coding(self) -> OllamaProvider:
        return self.provider("coding")
