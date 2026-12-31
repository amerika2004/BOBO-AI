import tempfile
import unittest
from pathlib import Path

from jarvis import community
from jarvis.memory import MemoryStore


class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / "memory.sqlite3"
        self.alice = MemoryStore(path, owner_id="alice")
        self.bob = MemoryStore(path, owner_id="bob")

    def test_preferences_are_individual_and_validated(self):
        community.save_preferences(self.alice, {"theme": "light", "shared_context": True})
        self.assertEqual(community.preferences(self.alice)["theme"], "light")
        self.assertEqual(community.preferences(self.bob)["theme"], "dark")
        self.assertTrue(community.preferences(self.bob)["shared_context"])
        with self.assertRaises(ValueError):
            community.save_preferences(self.alice, {"theme": "invalid"})
        with self.assertRaises(ValueError):
            community.save_preferences(self.alice, {"shared_context": "yes"})

    def test_publish_import_and_remove(self):
        item = community.publish(self.alice, "SQLite", "SQLite хранит данные")
        listing = community.list_shared(self.bob, "SQLite")
        self.assertEqual(listing[0]["author"], "Участник BoboAI")
        self.assertFalse(listing[0]["mine"])
        self.assertFalse(community.remove(self.bob, item))
        imported = community.import_shared(self.bob, item)
        self.assertEqual(imported.source, f"shared:{item}")
        self.assertTrue(community.remove(self.alice, item))
        self.assertEqual(community.list_shared(self.bob), [])
        self.assertIsNotNone(self.bob.get_memory(imported.id))

    def test_shared_context_is_relevant_and_can_be_disabled(self):
        community.publish(self.alice, "Архитектура", "Архитектура использует SQLite")
        self.assertIn("shared:", community.shared_context(self.bob, "SQLite"))
        community.save_preferences(self.bob, {"shared_context": False})
        self.assertEqual(community.shared_context(self.bob, "SQLite"), "")
        community.save_preferences(self.bob, {"shared_context": True})
        self.assertIn("shared:", community.shared_context(self.bob, "SQLite"))
        self.assertEqual(community.shared_context(self.bob, "Погода"), "")
