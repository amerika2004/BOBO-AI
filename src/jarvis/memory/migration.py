"""Read-only inventory and dry-run reporting for legacy memory migration.

This module intentionally performs no schema creation or data writes. It only
counts rows by owner and category so a later migration can be planned safely.
"""
from __future__ import annotations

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

    uri = database.as_uri() + "?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=10)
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
            "tool_actions", "conversations", "conversation_records",
        )
        present = tuple(table for table in known if table in tables)
        counts: list[MigrationCount] = []
        warnings: list[str] = []

        queries = {
            "memories": (
                "SELECT owner_id, kind, COUNT(*) FROM memories "
                "GROUP BY owner_id, kind ORDER BY owner_id, kind"
            ),
            "learning_entries": (
                "SELECT owner, kind || ':' || status, COUNT(*) FROM learning_entries "
                "GROUP BY owner, kind, status ORDER BY owner, kind, status"
            ),
            "memory_suggestions": (
                "SELECT owner, kind || ':' || status, COUNT(*) FROM memory_suggestions "
                "GROUP BY owner, kind, status ORDER BY owner, kind, status"
            ),
            "tasks": (
                "SELECT owner_id, status, COUNT(*) FROM tasks "
                "GROUP BY owner_id, status ORDER BY owner_id, status"
            ),
            "tool_actions": (
                "SELECT owner_id, status, COUNT(*) FROM tool_actions "
                "GROUP BY owner_id, status ORDER BY owner_id, status"
            ),
            "conversations": (
                "SELECT owner_id, 'conversation', COUNT(*) FROM conversations "
                "GROUP BY owner_id ORDER BY owner_id"
            ),
            "conversation_records": (
                "SELECT owner_id, role, COUNT(*) FROM conversation_records "
                "GROUP BY owner_id, role ORDER BY owner_id, role"
            ),
        }
        for table in present:
            try:
                rows = connection.execute(queries[table]).fetchall()
            except sqlite3.Error as exc:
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
                warnings.append(f"{table}: rows without an owner require explicit quarantine/review")

        missing = [table for table in known if table not in tables]
        if missing:
            warnings.append("missing optional legacy tables: " + ", ".join(missing))
        return MigrationDryRun(present, tuple(counts), tuple(warnings))
    finally:
        connection.close()
