"""Local, on-demand image description with an Ollama vision model."""
from __future__ import annotations

import base64

from jarvis.ollama import OllamaError

MAX_IMAGE_BYTES = 8_000_000


def describe_image(client, image: bytes, model: str, question: str = "Опиши изображение", *, context: str = "") -> str:
    if not model.strip():
        raise ValueError("A local vision model name is required")
    if not image or len(image) > MAX_IMAGE_BYTES:
        raise ValueError("Image must contain between 1 and 8000000 bytes")
    if not image.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
        raise ValueError("Only PNG and JPEG images are supported")
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 2000:
        raise ValueError("Invalid question")
    result = client._request("/api/chat", {
        "model": model, "stream": False,
        "messages": [{"role": "user", "content": question + ("\n" + context if context else ""),
                      "images": [base64.b64encode(image).decode("ascii")]}],
        "options": {"num_predict": 512},
    })
    content = result.get("message", {}).get("content")
    if not isinstance(content, str):
        raise OllamaError("Vision model returned no description")
    return content.strip()
