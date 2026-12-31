import tempfile
import unittest
from pathlib import Path

from jarvis.memory import MemoryStore
from jarvis.memory.store import MemoryValidationError


class MemoryPageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "memory.sqlite3"
        self.store = MemoryStore(self.path, owner_id="one")

    def tearDown(self):
        self.temp.cleanup()

    def test_pages_cover_all_active_matching_records(self):
        records = [self.store.create_memory("knowledge", str(i), "Факт", project="P", source="test")
                   for i in range(5)]
        self.store.set_memory_archived(records[2].id, True)
        MemoryStore(self.path, owner_id="two").create_memory("knowledge", "Другое", "Факт", source="test")
        first, cursor = self.store.memory_page(kind="knowledge", project="P", limit=2)
        second, end = self.store.memory_page(kind="knowledge", project="P", limit=2,
                                             before_id=cursor)
        self.assertEqual([item.id for item in first + second],
                         [records[i].id for i in (4, 3, 1, 0)])
        self.assertIsNone(end)

    def test_invalid_pagination(self):
        for kwargs in ({"limit": 0}, {"limit": 501}, {"before_id": 0}, {"kind": "unknown"}):
            with self.assertRaises(MemoryValidationError):
                self.store.memory_page(**kwargs)
