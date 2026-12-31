import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from jarvis import learning
from jarvis.memory import MemoryStore
from jarvis.memory.store import MemoryValidationError


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "memory.sqlite3"
        self.store = MemoryStore(self.path, owner_id="one")
        self.page = SimpleNamespace(title="Документация", url="https://example.com/docs",
                                    content="Сцена загружается асинхронно в фоновом режиме.",
                                    retrieved_at="2026-12-30T10:00:00+00:00")

    def tearDown(self):
        self.temp.cleanup()

    def test_review_creates_source_backed_knowledge_once(self):
        entry = learning.propose_page(self.store, self.page)
        self.assertEqual(learning.propose_page(self.store, self.page)["id"], entry["id"])
        self.assertEqual(list(self.store.iter_memories()), [])
        with self.assertRaises(MemoryValidationError):
            learning.review(self.store, entry["id"], "accept")
        result = learning.review(self.store, entry["id"], "accept", confirmed=True,
                                 content="Загрузка сцены выполняется асинхронно.")
        memory = self.store.get_memory(result["memory_id"])
        self.assertEqual(memory.kind, "knowledge")
        self.assertEqual(memory.source, self.page.url)
        with self.assertRaises(MemoryValidationError):
            learning.review(self.store, entry["id"], "accept", confirmed=True)

    def test_task_experience_requires_completion(self):
        task = self.store.create_task("Проверить загрузку", "Замерить время")
        with self.assertRaises(MemoryValidationError):
            learning.propose_task(self.store, task)
        task = self.store.update_task(task.id, status="completed")
        entry = learning.propose_task(self.store, task)
        result = learning.review(self.store, entry["id"], "accept", confirmed=True,
                                 content="Загрузка заняла 2 секунды.")
        memory = self.store.get_memory(result["memory_id"])
        self.assertEqual(memory.kind, "experience")
        self.assertEqual(memory.source, "task:" + task.id)

    def test_page_candidates_keep_separate_evidence(self):
        self.page.content = "Коротко. Сцена загружается в фоне. Звук воспроизводится отдельно."
        entries = learning.propose_page_candidates(self.store, self.page)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries, learning.propose_page_candidates(self.store, self.page))
        drafts = learning.list_entries(self.store, "pending")
        self.assertEqual({row["evidence"] for row in drafts},
                         {"Сцена загружается в фоне.", "Звук воспроизводится отдельно."})

    def test_reject_reopen_and_profile_scope(self):
        entry = learning.propose_page(self.store, self.page)
        other = MemoryStore(self.path, owner_id="two")
        self.assertEqual(learning.list_entries(other), [])
        self.assertIsNone(learning.review(other, entry["id"], "reject"))
        learning.review(self.store, entry["id"], "reject")
        self.assertEqual(len(learning.list_entries(self.store, "rejected")), 1)
        learning.review(self.store, entry["id"], "reopen")
        self.assertEqual(len(learning.list_entries(self.store, "pending")), 1)
