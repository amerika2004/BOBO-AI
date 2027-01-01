"""Read-only inventory and dry-run reporting for legacy memory migration.

This module intentionally performs no schema creation or data writes. It only
counts rows by owner and category so a later migration can be planned safely.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


class MemoryMigrationError(ValueError):
    """The legacy memory database cannot be inspected safely."""


@dataclass(frozen=True, slots=True)
class MigrationCount:
    table: str
    owner_id: str | None
    category: str
    count: int


@dataclass(frozen=True, slots=True)
class MigrationDryRun:
    tables: tuple[str, ...]
    counts: tuple[MigrationCount, ...]
    warnings: tuple[str, ...]

    @property
    def total_rows(self) -> int:
        return sum(item.count for item in self.counts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tables": list(self.tables),
            "counts": [asdict(item) for item in self.counts],
            "warnings": list(self.warnings),
            "total_rows": self.total_rows,
            "writes_performed": 0,
        }


def inspect_legacy_database(path: str | Path) -> MigrationDryRun:
    """Return a privacy-preserving, read-only inventory of known legacy tables."""
    database = Path(path).expanduser().resolve()
    if not database.is_file():
        raise MemoryMigrationError("legacy memory database does not exist")

    try:
        connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=10)
    except sqlite3.Error as exc:
        raise MemoryMigrationError("legacy memory database could not be opened read-only") from exc

    try:
        connection.execute("PRAGMA query_only=ON")
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        known = (
            "memories", "learning_entries", "memory_suggestions", "tasks",
            "tool_actions", "conversations", "conversation_records", "messages",
            "memory_vectors", "learning_decisions",
        )
        present = tuple(table for table in known if table in tables)
        columns = {
            table: {
                row[1] for row in connection.execute(f"PRAGMA table_info({table})")
            }
            for table in present
        }
        counts: list[MigrationCount] = []
        warnings: list[str] = []
        queries: dict[str, str] = {}

        for table in ("memories", "tasks", "conversations"):
            if table not in columns:
                continue
            owner = "owner_id" if "owner_id" in columns[table] else "NULL"
            if owner == "NULL":
                warnings.append(f"{table}: owner column is missing; attribution is unavailable")
            category = "kind" if table == "memories" else (
                "status" if table == "tasks" else "'conversation'"
            )
            queries[table] = (
                f"SELECT {owner}, {category}, COUNT(*) FROM {table} "
                f"GROUP BY {owner}, {category} ORDER BY {owner}, {category}"
            )

        for table in ("learning_entries", "memory_suggestions"):
            if table in columns:
                queries[table] = (
                    f"SELECT owner, kind || ':' || status, COUNT(*) FROM {table} "
                    "GROUP BY owner, kind, status ORDER BY owner, kind, status"
                )

        if "tool_actions" in columns:
            if "owner_id" in columns["tool_actions"]:
                owner_expr = "owner_id"
                source = "tool_actions"
            elif ("conversation_id" in columns["tool_actions"]
                  and "conversations" in columns
                  and "owner_id" in columns["conversations"]):
                owner_expr = "c.owner_id"
                source = "tool_actions t LEFT JOIN conversations c ON c.id=t.conversation_id"
            else:
                owner_expr = "NULL"
                source = "tool_actions"
                warnings.append(
                    "tool_actions: owner attribution is unavailable without owner_id "
                    "or conversation link"
                )
            status_expr = "t.status" if source.startswith("tool_actions t") else "status"
            queries["tool_actions"] = (
                f"SELECT {owner_expr}, {status_expr}, COUNT(*) FROM {source} "
                f"GROUP BY {owner_expr}, {status_expr} ORDER BY {owner_expr}, {status_expr}"
            )

        if "conversation_records" in columns:
            if "owner_id" in columns["conversation_records"]:
                owner_expr = "owner_id"
                source = "conversation_records"
            elif ("conversation_id" in columns["conversation_records"]
                  and "conversations" in columns
                  and "owner_id" in columns["conversations"]):
                owner_expr = "c.owner_id"
                source = (
                    "conversation_records r LEFT JOIN conversations c "
                    "ON c.id=r.conversation_id"
                )
            else:
                owner_expr = "NULL"
                source = "conversation_records"
                warnings.append(
                    "conversation_records: owner attribution is unavailable"
                )
            role_expr = "r.role" if source.startswith("conversation_records r") else "role"
            queries["conversation_records"] = (
                f"SELECT {owner_expr}, {role_expr}, COUNT(*) FROM {source} "
                f"GROUP BY {owner_expr}, {role_expr} ORDER BY {owner_expr}, {role_expr}"
            )

        if "memory_vectors" in columns:
            if ("memory_id" in columns["memory_vectors"]
                    and "model" in columns["memory_vectors"]
                    and "memories" in columns and "id" in columns["memories"]
                    and "owner_id" in columns["memories"]):
                queries["memory_vectors"] = (
                    "SELECT m.owner_id, v.model, COUNT(*) FROM memory_vectors v "
                    "JOIN memories m ON m.id=v.memory_id "
                    "GROUP BY m.owner_id, v.model ORDER BY m.owner_id, v.model"
                )
            elif "model" in columns["memory_vectors"]:
                queries["memory_vectors"] = (
                    "SELECT NULL, model, COUNT(*) FROM memory_vectors "
                    "GROUP BY model ORDER BY model"
                )
                warnings.append("memory_vectors: owner attribution is unavailable")
            else:
                raise MemoryMigrationError("memory_vectors table is missing its model column")

        if "learning_decisions" in columns:
            if ("entry_id" in columns["learning_decisions"]
                    and "reason" in columns["learning_decisions"]
                    and "learning_entries" in columns
                    and "id" in columns["learning_entries"]):
                queries["learning_decisions"] = (
                    "SELECT le.owner, ld.reason, COUNT(*) FROM learning_decisions ld "
                    "LEFT JOIN learning_entries le ON le.id=ld.entry_id "
                    "GROUP BY le.owner, ld.reason ORDER BY le.owner, ld.reason"
                )
            else:
                queries["learning_decisions"] = (
                    "SELECT NULL, 'unattributed', COUNT(*) FROM learning_decisions"
                )
                warnings.append("learning_decisions: owner attribution is unavailable")

        if "messages" in columns:
            if ("conversation_id" in columns["messages"]
                    and "conversations" in columns
                    and "owner_id" in columns["conversations"]):
                queries["messages"] = (
                    "SELECT c.owner_id, m.role, COUNT(*) FROM messages m "
                    "LEFT JOIN conversations c ON c.id=m.conversation_id "
                    "GROUP BY c.owner_id, m.role ORDER BY c.owner_id, m.role"
                )
            else:
                queries["messages"] = (
                    "SELECT NULL, role, COUNT(*) FROM messages GROUP BY role ORDER BY role"
                )
                warnings.append("messages: owner attribution is unavailable through conversations")

        for table in present:
            try:
                rows = connection.execute(queries[table]).fetchall()
            except (KeyError, sqlite3.Error) as exc:
                raise MemoryMigrationError(
                    f"legacy table {table} does not match the inspected schema"
                ) from exc
            for owner, category, count in rows:
                counts.append(MigrationCount(
                    table=table,
                    owner_id=None if owner is None else str(owner),
                    category=str(category),
                    count=int(count),
                ))
            if any(owner is None for owner, _, _ in rows):
                warnings.append(
                    f"{table}: rows without an owner require explicit quarantine/review"
                )

        missing = [table for table in known if table not in tables]
        if missing:
            warnings.append("missing optional legacy tables: " + ", ".join(missing))
        return MigrationDryRun(present, tuple(counts), tuple(dict.fromkeys(warnings)))
    finally:
        connection.close()


def main(argv: list[str] | None = None) -> int:
    """Run the read-only migration inventory from the command line."""
    parser = argparse.ArgumentParser(description="Read-only BoboAI memory migration inventory")
    parser.add_argument("database", type=Path, help="Path to the existing BoboAI SQLite database")
    args = parser.parse_args(argv)
    try:
        report = inspect_legacy_database(args.database)
    except MemoryMigrationError as exc:
        parser.exit(2, f"Migration inventory failed: {exc}\\n")
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
