"""Runtime settings for the local JARVIS brain."""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True, slots=True)
class Settings:
    ollama_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3:8b"
    timeout_seconds: float = 120.0
    host: str = "127.0.0.1"
    port: int = 8765
    developer_code: str | None = None
    embedding_model: str = "bge-m3"
    context_tokens: int = 4096
    response_tokens: int = 4096

    @classmethod
    def from_env(cls) -> Settings:
        defaults = cls()
        settings = cls(
            ollama_url=os.getenv("JARVIS_OLLAMA_URL", defaults.ollama_url).rstrip("/"),
            model=os.getenv("JARVIS_MODEL", defaults.model).strip(),
            timeout_seconds=float(os.getenv("JARVIS_TIMEOUT_SECONDS", "120")),
            host=os.getenv("JARVIS_HOST", defaults.host),
            port=int(os.getenv("JARVIS_PORT", str(defaults.port))),
            developer_code=os.getenv("JARVIS_DEVELOPER_CODE") or None,
            embedding_model=os.getenv("JARVIS_EMBED_MODEL", defaults.embedding_model).strip(),
            context_tokens=int(os.getenv("JARVIS_CONTEXT_TOKENS", defaults.context_tokens)),
            response_tokens=int(os.getenv("JARVIS_RESPONSE_TOKENS", defaults.response_tokens)),
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        if self.context_tokens < 960 or not 1 <= self.response_tokens <= self.context_tokens:
            raise ValueError("Token limits must satisfy 1 <= response <= context and context >= 960")
        parsed = urlsplit(self.ollama_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("JARVIS_OLLAMA_URL must be an HTTP(S) URL")
        if parsed.hostname.lower() not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("Ollama must be bound to this computer")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("JARVIS_OLLAMA_URL must not contain credentials or query data")
        try:
            ipaddress.ip_address(self.host)
        except ValueError:
            if self.host.lower() != "localhost":
                raise ValueError("JARVIS_HOST must be localhost or an IP address") from None
        if self.developer_code is not None and (
            len(self.developer_code) != 6 or not self.developer_code.isascii() or not self.developer_code.isdigit()
        ):
            raise ValueError("JARVIS_DEVELOPER_CODE must contain exactly six digits")
        if not self.model:
            raise ValueError("JARVIS_MODEL must not be empty")
        if not 0.1 <= self.timeout_seconds <= 600:
            raise ValueError("JARVIS_TIMEOUT_SECONDS must be between 0.1 and 600")
        if not 1 <= self.port <= 65535:
            raise ValueError("JARVIS_PORT must be between 1 and 65535")
