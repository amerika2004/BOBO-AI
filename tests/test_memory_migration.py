"""Tests for the read-only legacy memory migration inventory."""
from __future__ import annotations

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from jarvis.memory.migration import MemoryMigrationError, inspect_legacy_database, main


class MemoryMigrationDryRunTests(unittest.TestCase):
    def test_inventory_is_owner_scoped_and_never_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.sqlite3"
            db = sqlite3.connect(path)
            db.executescript(
                """
                CREATE TABLE memories(id INTEGER PRIMARY KEY, owner_id TEXT, kind TEXT);
                CREATE TABLE learning_entries(
                    id INTEGER PRIMARY KEY, owner TEXT, kind TEXT, status TEXT
                );
                CREATE TABLE memory_suggestions(owner TEXT, kind TEXT, status TEXT);
                CREATE TABLE tasks(owner_id TEXT, status TEXT);
                CREATE TABLE tool_actions(owner_id TEXT, status TEXT);
                CREATE TABLE conversations(owner_id TEXT);
                CREATE TABLE conversation_records(owner_id TEXT, role TEXT);
                CREATE TABLE memory_vectors(
                    memory_id INTEGER, model TEXT, fingerprint TEXT, vector TEXT
                );
                CREATE TABLE learning_decisions(entry_id INTEGER, reason TEXT, decided_at TEXT);
                INSERT INTO memories VALUES (1,'alice','knowledge'),(2,'bob','project');
                INSERT INTO learning_entries VALUES (1,'alice','knowledge','pending');
                INSERT INTO memory_suggestions VALUES ('bob','long_term','pending');
                INSERT INTO tasks VALUES ('alice','completed');
                INSERT INTO tool_actions VALUES ('alice','failed');
                INSERT INTO conversations VALUES ('alice');
                INSERT INTO conversation_records VALUES ('alice','user');
                INSERT INTO memory_vectors VALUES (1,'embed-v1','hash','[0.1,0.2]');
                INSERT INTO learning_decisions VALUES (1,'source_excerpt','2027-01-02');
                """
            )
            db.commit()
            db.close()

            before = path.read_bytes()
            report = inspect_legacy_database(path)
            after = path.read_bytes()

            self.assertEqual(before, after)
            self.assertEqual(report.total_rows, 10)
            self.assertIn("memories", report.tables)
            self.assertEqual(
                sum(item.count for item in report.counts
                    if item.table == "memories" and item.owner_id == "alice"),
                1,
            )
            self.assertEqual(
                sum(item.count for item in report.counts
                    if item.table == "memory_vectors" and item.owner_id == "alice"),
                1,
            )
            self.assertEqual(
                sum(item.count for item in report.counts
                    if item.table == "learning_decisions" and item.owner_id == "alice"),
                1,
            )
            self.assertEqual(report.to_dict()["writes_performed"], 0)

    def test_older_schema_without_owner_columns_is_reported_not_mutated(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "older.sqlite3"
            db = sqlite3.connect(path)
            db.executescript(
                """
                CREATE TABLE memories(kind TEXT, title TEXT, content TEXT);
                CREATE TABLE tasks(status TEXT);
                CREATE TABLE conversations(id TEXT);
                CREATE TABLE tool_actions(conversation_id TEXT, status TEXT);
                CREATE TABLE messages(conversation_id TEXT, role TEXT);
                INSERT INTO memories VALUES ('knowledge','Title','Body');
                INSERT INTO tasks VALUES ('completed');
                INSERT INTO conversations VALUES ('c1');
                INSERT INTO tool_actions VALUES ('c1','completed');
                INSERT INTO messages VALUES ('c1','user');
                """
            )
            db.commit()
            db.close()

            before = path.read_bytes()
            report = inspect_legacy_database(path)
            self.assertEqual(before, path.read_bytes())
            self.assertTrue(any(
                "owner column is missing" in warning for warning in report.warnings
            ))
            self.assertTrue(any(
                "owner attribution is unavailable" in warning for warning in report.warnings
            ))
            self.assertEqual(report.total_rows, 5)

    def test_cli_emits_read_only_json_report(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.sqlite3"
            sqlite3.connect(path).close()
            output = io.StringIO()
            with redirect_stdout(output):
                result = main([str(path)])
            self.assertEqual(result, 0)
            self.assertEqual(json.loads(output.getvalue())["writes_performed"], 0)

    def test_missing_database_is_rejected(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            self.assertRaises(MemoryMigrationError),
        ):
            inspect_legacy_database(Path(directory) / "missing.sqlite3")


if __name__ == "__main__":
    unittest.main()
