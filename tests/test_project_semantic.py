import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jarvis.memory.project_index import refresh
from jarvis.memory.project_semantic import _build, hybrid_search, semantic_stats


class FakeEmbedding:
    settings = SimpleNamespace(embedding_model="test")

    def embed(self, texts, timeout=None):
        return [[1.0, 0.0] if any(w in t.lower() for w in ("apple", "fruit"))
                else [0.0, 1.0] for t in texts]


class ProjectSemanticTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "project"
        self.root.mkdir()
        self.index = Path(self.tmp.name) / "index.sqlite3"
        self.file = self.root / "README.md"
        self.file.write_text("Apple harvesting guide", encoding="utf-8")
        refresh(self.root, self.index, force=True)
        self.client = FakeEmbedding()

    def build(self):
        _build(self.index, self.client, "test", (str(self.index.resolve()), "test"))

    def test_semantic_match_without_shared_words(self):
        self.build()
        with patch("jarvis.memory.project_semantic.schedule"):
            rows = hybrid_search(self.root, self.index, "fruit", self.client)
        self.assertEqual(rows[0]["path"], "README.md")
        self.assertEqual(semantic_stats(self.index, "test")["state"], "ready")

    def test_changed_content_invalidates_vectors(self):
        self.build()
        self.file.write_text("Computer architecture documentation", encoding="utf-8")
        refresh(self.root, self.index, force=True)
        self.assertEqual(semantic_stats(self.index, "test")["embedded"], 0)
        with patch("jarvis.memory.project_semantic.schedule"):
            self.assertEqual(hybrid_search(self.root, self.index, "fruit", self.client), [])

    def test_unavailable_model_uses_lexical_results(self):
        self.build()
        with patch("jarvis.memory.project_semantic.schedule"), patch.object(
            self.client, "embed", side_effect=RuntimeError("offline")
        ):
            rows = hybrid_search(self.root, self.index, "harvesting", self.client)
        self.assertEqual(rows[0]["path"], "README.md")

    def test_model_versions_are_separate(self):
        self.build()
        self.assertEqual(semantic_stats(self.index, "other")["embedded"], 0)

    def test_excerpt_has_real_newlines_and_line_numbers(self):
        from jarvis.memory.project_index import _excerpt
        first, last, content = _excerpt(
            {"first_line": 10, "content": "class Example:\n    def apple(self):\n        return 1"},
            "apple", 500)
        self.assertIn("\n", content)
        self.assertEqual(first, 10)
        self.assertEqual(last, 12)
