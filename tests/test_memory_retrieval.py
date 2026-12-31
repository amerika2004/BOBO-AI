import tempfile
import unittest
from pathlib import Path

from jarvis.memory import MemoryStore
from jarvis.memory.retrieval import memory_context, rank_memories


class MemoryRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "memory.sqlite3"
        self.store = MemoryStore(self.path, owner_id="first")

    def tearDown(self):
        self.temp.cleanup()

    def test_ranks_title_and_russian_word_forms(self):
        relevant = self.store.create_memory("project", "Загрузка сцены", "Проверить время")
        other = self.store.create_memory("project", "Звуки", "Музыка")
        ranked = rank_memories([other, relevant], "Как ускорить загрузку сцены?")
        self.assertEqual([item.id for item in ranked], [relevant.id])

    def test_context_is_scoped_and_bounded(self):
        self.store.create_memory("long_term", "Стиль", "Краткие ответы", tags=("preference",))
        self.store.create_memory("project", "Сцена", "Сцена " * 1000)
        MemoryStore(self.path, owner_id="other").create_memory("project", "Сцена", "Чужое")
        context = memory_context(self.store, "Сцена", budget=300)
        self.assertIn("Сцена", context)
        self.assertNotIn("Чужое", context)
        self.assertLess(len(context), 450)

    def test_search_handles_cyrillic_case_and_project(self):
        item = self.store.create_memory("project", "Загрузка", "Описание", project="Тестовый")
        self.assertEqual(self.store.search_memories("ЗАГРУЗКА")[0].id, item.id)
        self.assertEqual(self.store.search_memories("тестовый")[0].id, item.id)

    def test_unrelated_records_are_not_injected(self):
        self.store.create_memory("project", "Сцена", "Загрузка")
        self.assertEqual(memory_context(self.store, "Погода"), "")
