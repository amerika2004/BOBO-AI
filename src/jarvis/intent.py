"""Structured interpretation of a requested task goal."""
from dataclasses import dataclass

SCHEMA = {
    "type": "object", "properties": {
        "goal": {"type": "string"},
        "objects": {"type": "array", "items": {"type": "string"}},
        "fields": {"type": "array", "items": {"type": "string"}},
        "clarification": {"type": "string"},
    }, "required": ["goal", "objects", "fields", "clarification"],
    "additionalProperties": False,
}


@dataclass(frozen=True, slots=True)
class Intent:
    goal: str
    objects: tuple[str, ...]
    fields: tuple[str, ...]
    clarification: str


def parse_intent(client, text):
    data = client.structured_chat([
        {"role": "system", "content": "Разбери цель запроса, объекты и требуемые поля. "
         "Если без уточнения нельзя определить цель, сформулируй один вопрос в clarification. "
         "Для обычных творческих задач уточнение не требуется. "
         "Иначе оставь clarification пустым. Верни JSON по схеме."},
        {"role": "user", "content": text}], SCHEMA, response_tokens=512)
    if not isinstance(data, dict) or set(data) != set(SCHEMA["required"]):
        raise ValueError("Invalid intent fields")
    if (not isinstance(data["goal"], str) or not data["goal"].strip()
            or not isinstance(data["clarification"], str)):
        raise ValueError("Invalid intent text")
    for key in ("objects", "fields"):
        if not isinstance(data[key], list) or any(not isinstance(x, str) for x in data[key]):
            raise ValueError("Invalid intent list")
    return Intent(data["goal"].strip(), tuple(data["objects"]), tuple(data["fields"]),
                  data["clarification"].strip())
