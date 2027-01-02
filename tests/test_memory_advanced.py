import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from jarvis.memory import MemoryStore
from jarvis.memory.retrieval import rank_memories
from jarvis.memory.semantic import _RETRY_AFTER, _RUNNING, _cache, _index, semantic_scores
from jarvis.memory.suggestions import list_suggestions, review_suggestion, suggest_from_dialogue
from jarvis.tool_registry import run_tool_chat_stream


class FakeModel:
    settings = SimpleNamespace(embedding_model="test")

    def embed(self, texts, timeout=None):
        return [[1.0, 0.0] if "сцена" in text.lower() else [0.0, 1.0] for text in texts]

    def chat(self, messages):
        return json.dumps([{"title": "Предпочтение", "content": "Любит короткие ответы",
                            "kind": "long_term", "quote": "Я люблю короткие ответы"}])

    def chat_stream(self, messages, tools):
        yield {"content": "Привет"}
        yield {"content": "!"}


class ImmediateThread:
    def __init__(self, target, args=(), **kwargs):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


class AdvancedMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = MemoryStore(Path(self.temp.name) / "test.sqlite3", owner_id="one")
        self.model = FakeModel()

    def tearDown(self):
        self.temp.cleanup()

    def test_vector_cache_and_invalidation(self):
        item = self.store.create_memory("project", "Сцена", "Загрузка")
        _cache(self.store)
        _index(self.store, self.model, "test", ("test",))
        scores = semantic_scores(self.store, self.model, "сцена")
        self.assertAlmostEqual(scores[item.id], 1.0)
        self.store.update_memory(item.id, content="Новая сцена")
        with patch("jarvis.memory.semantic.threading.Thread", ImmediateThread):
            self.assertEqual(semantic_scores(self.store, self.model, "сцена"), {})
        self.assertAlmostEqual(semantic_scores(self.store, self.model, "сцена")[item.id], 1.0)


    def test_background_index_handles_database_removed_during_shutdown(self):
        key = ("temporary-database", "one", "test")
        store = SimpleNamespace(iter_memories=Mock(side_effect=sqlite3.OperationalError(
            "unable to open database file"
        )))
        with patch("jarvis.memory.semantic.time.monotonic", return_value=100.0):
            _RUNNING.add(key)
            try:
                _index(store, self.model, "test", key)
                self.assertNotIn(key, _RUNNING)
                self.assertEqual(_RETRY_AFTER[key], 400.0)
            finally:
                _RUNNING.discard(key)
                _RETRY_AFTER.pop(key, None)

    def test_semantic_match_without_shared_words(self):
        item = self.store.create_memory("project", "Рендер", "Визуализация")
        self.assertEqual(rank_memories([item], "картинка", scores={item.id: 0.9}), [item])
        self.assertEqual(rank_memories([item], "картинка", scores={item.id: 0.2}), [])

    def test_suggestions_require_review(self):
        with patch("jarvis.memory.suggestions.threading.Thread", ImmediateThread):
            suggest_from_dialogue(self.store, self.model, "Я люблю короткие ответы")
        suggestions = list_suggestions(self.store)
        self.assertEqual(len(suggestions), 1)
        self.assertEqual(list(self.store.iter_memories()), [])
        self.assertTrue(review_suggestion(self.store, suggestions[0]["id"], "accept"))
        self.assertEqual(len(list(self.store.iter_memories())), 1)
        self.assertEqual(list_suggestions(self.store), [])
        self.assertFalse(review_suggestion(self.store, suggestions[0]["id"], "accept"))

    def test_suggestion_review_is_atomic_under_concurrent_accepts(self):
        from concurrent.futures import ThreadPoolExecutor

        with patch("jarvis.memory.suggestions.threading.Thread", ImmediateThread):
            suggest_from_dialogue(self.store, self.model, "Я люблю короткие ответы")
        suggestion_id = list_suggestions(self.store)[0]["id"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(
                lambda _: review_suggestion(self.store, suggestion_id, "accept"),
                range(2),
            ))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(len(list(self.store.iter_memories())), 1)

    def test_rejecting_suggestion_does_not_create_memory(self):
        with patch("jarvis.memory.suggestions.threading.Thread", ImmediateThread):
            suggest_from_dialogue(self.store, self.model, "Я люблю короткие ответы")
        suggestion_id = list_suggestions(self.store)[0]["id"]
        self.assertTrue(review_suggestion(self.store, suggestion_id, "reject"))
        self.assertEqual(list(self.store.iter_memories()), [])
        self.assertFalse(review_suggestion(self.store, suggestion_id, "reject"))

    def test_stream_yields_text_and_completion(self):
        registry = SimpleNamespace(definitions=[])
        events = list(run_tool_chat_stream(self.model, [], registry))
        self.assertEqual(events[:2], [("token", "Привет"), ("token", "!")])
        self.assertEqual(events[-1], ("done", ("Привет!", [])))

    def test_archive_excludes_memory_from_context(self):
        item = self.store.create_memory("project", "Сцена", "Описание")
        self.assertTrue(self.store.set_memory_archived(item.id, True))
        self.assertEqual(list(self.store.iter_memories()), [])
        self.assertEqual(self.store.search_memories(), [])
        self.assertEqual(len(self.store.search_memories(include_archived=True)), 1)
        self.assertTrue(self.store.set_memory_archived(item.id, False))
        self.assertEqual(len(list(self.store.iter_memories())), 1)
