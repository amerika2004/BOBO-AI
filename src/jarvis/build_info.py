"""Identify the backend revision loaded by this process."""
from hashlib import sha256
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
_FILES = (
    "api.py", "community.py", "config.py", "ollama.py", "tool_registry.py", "accounts.py",
    "coding.py", "coding_docs.py", "launcher.py", "vision/progress.py",
    "device_specs.py", "learning.py", "lifecycle.py", "windows_job.py", "memory/store.py", "memory/retrieval.py", "memory/semantic.py",
    "memory/context.py", "memory/project_index.py", "memory/project_semantic.py", "memory/suggestions.py", "memory/commands.py", "voice/web_service.py", "voice/quality.py",
)


def _revision():
    digest = sha256()
    for name in _FILES:
        digest.update(name.encode("utf-8"))
        digest.update((_ROOT / name).read_bytes())
    return digest.hexdigest()[:16]


REVISION = _revision()
