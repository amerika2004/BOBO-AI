import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from jarvis.memory.context import chat_context
from jarvis.memory.project_index import refresh, search, source_context
from jarvis.memory.store import MemoryStore


class ProjectIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "project"
        self.root.mkdir()
        self.source = self.root / "src/jarvis/memory/store.py"
        self.source.parent.mkdir(parents=True)
        self.source.write_text("class MemoryStore:\n    def save_memory(self): pass\n", encoding="utf-8")
        self.index = Path(self.tmp.name) / "index.sqlite3"

    def test_source_is_attributed_and_updates(self):
        result = search(self.root, self.index, "memory")
        self.assertEqual(result[0]["path"], "src/jarvis/memory/store.py")
        self.assertEqual(result[0]["first_line"], 1)
        self.source.write_text("def retrieve_context(): pass\n", encoding="utf-8")
        refresh(self.root, self.index, force=True)
        self.assertTrue(search(self.root, self.index, "retrieve_context"))
        self.source.unlink()
        refresh(self.root, self.index, force=True)
        self.assertEqual(search(self.root, self.index, "retrieve_context"), [])

    def test_chat_uses_files_not_old_dialogue(self):
        store = MemoryStore(Path(self.tmp.name) / "memory.sqlite3", owner_id="one")
        old = store.create_conversation()
        store.add_message(old, "user", "memory secret dialogue")
        store.add_message(old, "assistant", "invented answer")
        current = store.create_conversation("BoboAI")
        project_index = store.path.with_name("boboai_project_index.sqlite3")
        refresh(self.root, project_index, force=True)
        context = chat_context(store, "memory", current, project_root=self.root)
        self.assertIn("store.py:", context)
        self.assertNotIn("invented answer", context)
        other = store.create_conversation("Other")
        self.assertNotIn("store.py:", chat_context(store, "memory", other, project_root=self.root))
        self.assertNotIn("store.py:", chat_context(store, "memory", current))

    def test_chat_project_refresh_runs_in_background(self):
        started = threading.Event()
        release = threading.Event()

        def slow_refresh(*args, **kwargs):
            started.set()
            release.wait(1)

        with patch("jarvis.memory.project_index.refresh", side_effect=slow_refresh):
            result = source_context(
                self.root, self.index, "memory", refresh_async=True
            )
            self.assertEqual(result, "")
            self.assertTrue(started.wait(0.5))
            release.set()

    def test_context_bounded(self):
        self.assertLessEqual(len(source_context(self.root, self.index, "memory", 400)), 400)
