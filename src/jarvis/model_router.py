"""Model provider contracts and role-based routing for BoboAI."""

from __future__ import annotations

import os
from dataclasses import replace
from typing import Protocol, runtime_checkable

from jarvis.config import Settings
from jarvis.ollama import OllamaClient, OllamaError
from jarvis.resource_manager import ResourceManager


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

    def __init__(
        self,
        client: OllamaClient,
        settings: Settings | None = None,
        resource_manager: ResourceManager | None = None,
    ):
        self.client = client
        self.resource_manager = resource_manager or ResourceManager()
        self.settings = getattr(client, "settings", None) or settings
        if self.settings is None:
            raise ValueError("Provider requires model settings")

    @property
    def model(self) -> str:
        return self.settings.model

    def chat(self, messages: list[dict], **kwargs):
        priority = kwargs.pop("_resource_priority", 10)
        with self.resource_manager.inference_slot(priority=priority):
            return self.client.chat(messages, **kwargs)

    def chat_response(self, messages: list[dict], tools: list[dict] | None = None, **kwargs):
        priority = kwargs.pop("_resource_priority", 10)
        method = getattr(self.client, "chat_response", None)
        with self.resource_manager.inference_slot(priority=priority):
            if callable(method):
                return method(messages, tools=tools, **kwargs)
            # Preserve support for legacy injected clients that only implement chat().
            return {"message": {"role": "assistant", "content": self.client.chat(messages, **kwargs)}}

    def chat_stream(
        self, messages: list[dict], tools: list[dict] | None = None, *, priority: int = 10
    ):
        method = getattr(self.client, "chat_stream", None)
        with self.resource_manager.inference_slot(priority=priority):
            if callable(method):
                yield from method(messages, tools=tools)
                return
            yield {"role": "assistant", "content": self.client.chat(messages)}

    def structured_chat(self, messages: list[dict], schema: dict, **kwargs):
        method = getattr(self.client, "structured_chat", None)
        if not callable(method):
            raise OllamaError("Injected model client does not support structured responses")
        priority = kwargs.pop("_resource_priority", 10)
        with self.resource_manager.inference_slot(priority=priority):
            return method(messages, schema, **kwargs)

    def embed(self, texts: list[str], timeout: float | None = None, *, priority: int = 50):
        method = getattr(self.client, "embed", None)
        if not callable(method):
            raise OllamaError("Injected model client does not support embeddings")
        with self.resource_manager.inference_slot(priority=priority):
            return method(texts, timeout=timeout)

    def list_models(self):
        method = getattr(self.client, "list_models", None)
        if not callable(method):
            return []
        return method()

    def __getattr__(self, name):
        # Preserve access to Ollama-specific extensions during migration.
        return getattr(self.client, name)


class ModelRouter:
    """Build and cache providers for named model roles."""

    def __init__(self, settings: Settings, *, primary_client: OllamaClient | None = None):
        self.settings = settings
        self.resources = ResourceManager()
        self._providers: dict[str, OllamaProvider] = {}
        if primary_client is not None:
            self._providers["primary"] = OllamaProvider(
                primary_client, settings, self.resources
            )

    def provider(self, role: str = "primary") -> OllamaProvider:
        if role not in {"primary", "coding", "embeddings", "reviewer"}:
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
            elif role == "embeddings":
                model = self.settings.embedding_model.strip()
                if not model:
                    raise ValueError("Не задана embedding-модель.")
                configured = replace(self.settings, model=model)
            elif role == "reviewer":
                model = os.getenv("JARVIS_REVIEWER_MODEL", "").strip()
                if not model or model == self.settings.model:
                    return self.provider("primary")
                timeout = float(os.getenv("JARVIS_REVIEWER_TIMEOUT", "600"))
                configured = replace(
                    self.settings,
                    model=model,
                    timeout_seconds=timeout,
                    context_tokens=8192,
                    response_tokens=2048,
                )
                keep_alive = "60s"
            self._providers[role] = OllamaProvider(
                OllamaClient(configured, keep_alive=keep_alive),
                resource_manager=self.resources,
            )
        return self._providers[role]

    @property
    def primary(self) -> OllamaProvider:
        return self.provider("primary")

    @property
    def coding(self) -> OllamaProvider:
        return self.provider("coding")

    @property
    def embeddings(self) -> OllamaProvider:
        """Dedicated Ollama route for bge-m3 vector generation."""
        return self.provider("embeddings")

    def status(self) -> dict:
        """Report configured model roles against one live Ollama inventory read."""
        try:
            installed = {
            name.removesuffix(":latest")
            for name in self.primary.list_models()
        }
        except (OllamaError, OSError, TimeoutError):
            return {
                "ollama": False,
                "models": {
                    "primary": {"model": self.settings.model, "installed": None},
                    "coding": {"model": os.getenv("JARVIS_CODING_MODEL", "qwen3-coder:30b").strip(), "installed": None},
                    "embeddings": {"model": self.settings.embedding_model, "installed": None},
                    "reviewer": {
                        "model": os.getenv("JARVIS_REVIEWER_MODEL", "").strip() or self.settings.model,
                        "installed": None,
                    },
                },
            }
        roles = {
            "primary": self.settings.model,
            "coding": os.getenv("JARVIS_CODING_MODEL", "qwen3-coder:30b").strip(),
            "embeddings": self.settings.embedding_model,
            "reviewer": os.getenv("JARVIS_REVIEWER_MODEL", "").strip() or self.settings.model,
        }
        return {
            "ollama": True,
            "models": {
                role: {"model": model, "installed": bool(model) and model in installed}
                for role, model in roles.items()
            },
        }
