"""Measure retrieval on a small, reproducible set of Russian memory scenarios."""
import json
import tempfile
import time
from pathlib import Path

from jarvis.memory import MemoryStore
from jarvis.memory.retrieval import rank_memories

RECORDS = [
    ("Загрузка сцены", "Сцена загружается в фоне."),
    ("Озвучка", "Русская речь синтезируется локально."),
    ("Память", "Записи хранятся в SQLite."),
]
CASES = [
    ("Как загружается сцена?", 0),
    ("Как работает озвучка?", 1),
    ("Где хранятся записи памяти?", 2),
]


def main():
    results = []
    with tempfile.TemporaryDirectory() as directory:
        store = MemoryStore(Path(directory) / "evaluation.sqlite3")
        records = [store.create_memory("project", title, content) for title, content in RECORDS]
        for query, expected in CASES:
            start = time.perf_counter()
            ranked = rank_memories(records, query)
            elapsed = (time.perf_counter() - start) * 1000
            results.append({"query": query, "correct": bool(ranked and ranked[0].id == records[expected].id),
                            "milliseconds": round(elapsed, 3)})
    print(json.dumps({"cases": results, "accuracy": sum(r["correct"] for r in results) / len(results)},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
