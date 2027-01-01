"""Tests for the read-only legacy memory migration inventory."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from jarvis.memory.migration import MemoryMigrationError, inspect_legacy_database


class MemoryMigrationDryRunTests(unittest.TestCase):
    def test_inventory_is_owner_scoped_and_never_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.sqlite3"
            db = sqlite3.connect(path)
            db.executescript(
                """
                CREATE TABLE memories(owner_id TEXT, kind TEXT);
                CREATE TABLE learning_entries(owner TEXT, kind TEXT, status TEXT);
                CREATE TABLE memory_suggestions(owner TEXT, kind TEXT, status TEXT);
                CREATE TABLE tasks(owner_id TEXT, status TEXT);
                CREATE TABLE tool_actions(owner_id TEXT, status TEXT);
                CREATE TABLE conversations(owner_id TEXT);
                CREATE TABLE conversation_records(owner_id TEXT, role TEXT);
                INSERT INTO memories VALUES ('alice','knowledge'),('bob','project');
                INSERT INTO learning_entries VALUES ('alice','knowledge','pending');
                INSERT INTO memory_suggestions VALUES ('bob','long_term','pending');
                INSERT INTO tasks VALUES ('alice','completed');
                INSERT INTO tool_actions VALUES ('alice','failed');
                INSERT INTO conversations VALUES ('alice');
                INSERT INTO conversation_records VALUES ('alice','user');
                """
            )
            db.commit()
            db.close()

            before = path.read_bytes()
            report = inspect_legacy_database(path)
            after = path.read_bytes()

            self.assertEqual(before, after)
            self.assertEqual(report.total_rows, 7)
            self.assertIn("memories", report.tables)
            self.assertEqual(
                sum(item.count for item in report.counts
                    if item.table == "memories" and item.owner_id == "alice"),
                1,
            )
            self.assertEqual(report.to_dict()["writes_performed"], 0)

    def test_missing_database_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(MemoryMigrationError):
                inspect_legacy_database(Path(directory) / "missing.sqlite3")


if __name__ == "__main__":
    unittest.main()
