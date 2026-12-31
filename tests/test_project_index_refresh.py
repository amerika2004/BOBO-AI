import os
import tempfile
import unittest
from pathlib import Path

from jarvis.memory.project_index import refresh, search


class ProjectIndexRefreshTests(unittest.TestCase):
    def test_same_size_and_timestamp_still_refreshes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "README.md"
            index = root / "index.sqlite3"
            source.write_text("alpha example", encoding="utf-8")
            refresh(root, index, force=True)
            stamp = source.stat()
            source.write_text("bravo example", encoding="utf-8")
            os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            refresh(root, index, force=True)
            self.assertTrue(search(root, index, "bravo"))
            self.assertFalse(search(root, index, "alpha"))
