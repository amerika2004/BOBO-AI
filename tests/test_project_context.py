import json
import tempfile
import unittest
from pathlib import Path

from jarvis.memory.context import project_location
from jarvis.memory.project_index import refresh, search


class ProjectContextTests(unittest.TestCase):
    def test_unselected_project_does_not_default_to_boboai(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertIsNone(project_location(root, None))
            self.assertEqual(project_location(root, "BoboAI"), root.resolve())

    def test_registered_project_is_indexed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "game"
            project.mkdir()
            (project / "scene.lua").write_text("function renderScene() end", encoding="utf-8")
            (root / "config").mkdir()
            (root / "config/projects.json").write_text(json.dumps({"LinkoArts": "game"}),
                                                        encoding="utf-8")
            self.assertEqual(project_location(root, "linkoarts"), project.resolve())
            index = root / "index.db"
            refresh(project, index, force=True)
            self.assertTrue(search(project, index, "renderScene"))
