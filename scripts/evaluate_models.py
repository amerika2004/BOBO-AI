"""Compare installed local chat models on a small Russian evaluation set."""
import argparse
import json
import time
from dataclasses import replace

from jarvis.config import Settings
from jarvis.intent import parse_intent
from jarvis.ollama import OllamaClient, OllamaError

CASES = [
    ("Сколько будет 17 + 25? Ответь только числом.", "42"),
    ("Назови столицу Франции одним словом.", "париж"),
    ("Переведи слово яблоко на английский. Ответь одним словом.", "apple"),
]


def evaluate(model):
    client = OllamaClient(replace(Settings.from_env(), model=model))
    results = []
    for prompt, expected in CASES:
        start = time.perf_counter()
        first = None
        chunks = []
        try:
            for message in client.chat_stream([{"role": "user", "content": prompt}]):
                text = message.get("content", "")
                if text and first is None:
                    first = time.perf_counter() - start
                chunks.append(text)
            answer = "".join(chunks).strip()
            results.append({"prompt": prompt, "answer": answer, "correct": expected in answer.casefold(),
                            "first_token_seconds": first, "seconds": time.perf_counter() - start})
        except OllamaError as exc:
            results.append({"prompt": prompt, "error": str(exc), "correct": False})
    try:
        intent = parse_intent(client, "Сравни два списка: яблоки и груши")
        structured = {"valid": bool(intent.goal), "clarification": intent.clarification}
    except (OllamaError, ValueError) as exc:
        structured = {"valid": False, "error": str(exc)}
    tool = {"type": "function", "function": {"name": "sum_numbers", "description": "Sum two numbers",
            "parameters": {"type": "object", "properties": {"a": {"type": "integer"},
            "b": {"type": "integer"}}, "required": ["a", "b"]}}}
    try:
        response = client.chat_response([{"role": "user", "content": "Вызови sum_numbers для 2 и 3."}], [tool])
        calls = response["message"].get("tool_calls", [])
        tool_result = {"valid": any(c.get("function", {}).get("name") == "sum_numbers" for c in calls)}
    except (OllamaError, KeyError, TypeError) as exc:
        tool_result = {"valid": False, "error": str(exc)}
    return {"model": model, "accuracy": sum(r["correct"] for r in results) / len(results),
            "cases": results, "structured": structured, "tool_call": tool_result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", action="append")
    args = parser.parse_args()
    print(json.dumps([evaluate(model) for model in (args.model or [Settings.from_env().model])],
                     ensure_ascii=False, indent=2))
