"""Small synchronous client for a local Ollama server."""

from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from jarvis.config import Settings


class OllamaError(RuntimeError):
    """An Ollama request failed or returned an invalid response."""


class OllamaClient:
    def __init__(self, settings: Settings, *, keep_alive=-1):
        settings.validate()
        self.settings = settings
        self.keep_alive = keep_alive

    def _options(self):
        return {"num_ctx": self.settings.context_tokens,
                "num_predict": self.settings.response_tokens}

    def _request(self, path: str, payload: dict | None = None) -> dict:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = Request(f"{self.settings.ollama_url}{path}", data=data, headers=headers)
        try:
            with urlopen(request, timeout=self.settings.timeout_seconds) as response:
                result = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise OllamaError(f"Ollama returned HTTP {exc.code}") from exc
        except (TimeoutError, URLError, OSError) as exc:
            raise OllamaError("Ollama is unavailable on this computer") from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OllamaError("Ollama returned invalid JSON") from exc
        if not isinstance(result, dict):
            raise OllamaError("Ollama returned an unexpected response")
        return result

    def chat_stream(self, messages: list[dict], tools: list[dict] | None = None):
        """Yield Ollama chat messages as newline-delimited chunks."""
        payload = {"model": self.settings.model, "messages": messages, "stream": True,
                   "think": False, "keep_alive": self.keep_alive, "options": self._options()}
        if tools:
            payload["tools"] = tools
        request = Request(f"{self.settings.ollama_url}/api/chat",
                          data=json.dumps(payload).encode("utf-8"),
                          headers={"Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=self.settings.timeout_seconds) as response:
                for line in response:
                    if line.strip():
                        chunk = json.loads(line)
                        if chunk.get("error"):
                            raise OllamaError(str(chunk["error"]))
                        message = chunk.get("message")
                        if isinstance(message, dict):
                            yield message
        except HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8")).get("error", "")
            except (ValueError, OSError, AttributeError):
                detail = ""
            raise OllamaError(f"Ollama HTTP {exc.code}: {str(detail)[:300]}") from exc
        except (TimeoutError, URLError) as exc:
            if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
                raise OllamaError(f"Модель не ответила за {self.settings.timeout_seconds:g} с.") from exc
            raise OllamaError("Ollama недоступна.") from exc
        except (OSError, ValueError) as exc:
            raise OllamaError("Не удалось прочитать ответ Ollama.") from exc

    def embed(self, texts: list[str], timeout: float | None = None) -> list[list[float]]:
        """Request local embeddings without installing an additional model."""
        import json

        request = Request(
            f"{self.settings.ollama_url}/api/embed",
            data=json.dumps({"model": self.settings.embedding_model, "input": texts, "keep_alive": "2m"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=timeout or self.settings.timeout_seconds) as response:
                data = json.loads(response.read().decode("utf-8"))
            vectors = data.get("embeddings")
            if not isinstance(vectors, list):
                raise OllamaError("Ollama returned no embeddings")
            return vectors
        except (OSError, URLError, ValueError) as exc:
            raise OllamaError("Local embeddings unavailable") from exc

    def list_models(self) -> list[str]:
        result = self._request("/api/tags")
        models = result.get("models", [])
        if not isinstance(models, list):
            raise OllamaError("Ollama returned an invalid model list")
        return [
            model["name"]
            for model in models
            if isinstance(model, dict) and isinstance(model.get("name"), str)
        ]

    def chat(self, messages: list[dict[str, str]], *, response_tokens=None) -> str:
        result = (self.chat_response(messages) if response_tokens is None
                  else self.chat_response(messages, response_tokens=response_tokens))
        message = result.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise OllamaError("Ollama returned no assistant message")
        return message["content"].strip()

    def chat_response(
        self, messages: list[dict], tools: list[dict] | None = None, *, response_tokens=None
    ) -> dict:
        payload = {
            "model": self.settings.model,
            "messages": messages,
            "stream": False,
            "think": False,
            "keep_alive": self.keep_alive,
            "options": self._options(),
        }
        if tools:
            payload["tools"] = tools
        if response_tokens is not None:
            payload["options"]["num_predict"] = response_tokens
        result = self._request("/api/chat", payload)
        message = result.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise OllamaError("Ollama returned no assistant message")
        return result

    def structured_chat(self, messages: list[dict], schema: dict, *, response_tokens=None) -> dict:
        """Request a JSON object using Ollama's schema output format."""
        options = self._options()
        if response_tokens is not None:
            options["num_predict"] = response_tokens
        result = self._request("/api/chat", {
            "model": self.settings.model, "messages": messages, "stream": False,
            "think": False, "format": schema, "options": options,
        })
        try:
            value = json.loads(result["message"]["content"])
        except (KeyError, TypeError, ValueError) as exc:
            raise OllamaError("Ollama returned invalid structured content") from exc
        if not isinstance(value, dict):
            raise OllamaError("Ollama returned no structured object")
        return value
