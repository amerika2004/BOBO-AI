"""SQLite-backed accounts and expiring browser sessions for JARVIS."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

_PBKDF2_ROUNDS = 310_000
_NAME_PATTERN = re.compile(r"^[\w .'-]{1,80}$", re.UNICODE)


class AccountError(ValueError):
    """Account data is invalid or conflicts with an existing account."""


def _derive(value: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", value.encode("utf-8"), salt, _PBKDF2_ROUNDS)


class AccountStore:
    """Store profiles and hashed credentials in the existing JARVIS SQLite DB."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._session() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS jarvis_users (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    name_key TEXT NOT NULL UNIQUE,
                    birth_salt BLOB NOT NULL,
                    birth_hash BLOB NOT NULL,
                    pin_salt BLOB NOT NULL,
                    pin_hash BLOB NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('user', 'developer')),
                    created_at TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1))
                );
                CREATE TABLE IF NOT EXISTS jarvis_sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES jarvis_users(id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_jarvis_sessions_expiry
                    ON jarvis_sessions(expires_at);
                """
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @contextmanager
    def _session(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat(timespec="seconds")

    def count_users(self) -> int:
        with self._session() as connection:
            return int(connection.execute("SELECT COUNT(*) FROM jarvis_users WHERE active=1").fetchone()[0])

    def primary_user(self) -> dict[str, Any] | None:
        with self._session() as connection:
            row = connection.execute(
                "SELECT id,name,role FROM jarvis_users WHERE active=1 ORDER BY created_at,id LIMIT 1"
            ).fetchone()
        return None if row is None else self._public_user(row)

    def register(self, name: str, birth_date: str, pin: str, *, role: str = "user") -> dict[str, Any]:
        display_name = name.strip() if isinstance(name, str) else ""
        if not _NAME_PATTERN.fullmatch(display_name):
            raise AccountError("Имя должно содержать от 1 до 80 букв или знаков имени.")
        try:
            parsed_birth = datetime.strptime(birth_date, "%Y-%m-%d").date()
            if parsed_birth.isoformat() != birth_date:
                raise ValueError
        except (TypeError, ValueError):
            raise AccountError("Укажите дату рождения в формате ГГГГ-ММ-ДД.") from None
        if parsed_birth > datetime.now(UTC).date() or parsed_birth.year < 1900:
            raise AccountError("Дата рождения вне допустимого диапазона.")
        if not isinstance(pin, str) or not re.fullmatch(r"\d{4}", pin):
            raise AccountError("PIN должен состоять ровно из четырёх цифр.")
        if role not in {"user", "developer"}:
            raise AccountError("Неизвестный тип учётной записи.")

        user_id = str(uuid.uuid4())
        birth_salt, pin_salt = secrets.token_bytes(16), secrets.token_bytes(16)
        name_key = " ".join(display_name.casefold().split())
        with self._session() as connection:
            was_first_user = connection.execute(
                "SELECT COUNT(*) FROM jarvis_users WHERE active=1"
            ).fetchone()[0] == 0
            try:
                connection.execute(
                    "INSERT INTO jarvis_users(id,name,name_key,birth_salt,birth_hash,pin_salt,pin_hash,role,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        user_id,
                        display_name,
                        name_key,
                        birth_salt,
                        _derive(birth_date, birth_salt),
                        pin_salt,
                        _derive(pin, pin_salt),
                        role,
                        self._now(),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise AccountError("Учётная запись с таким именем уже существует.") from exc
            if was_first_user:
                for table in ("conversations", "memories", "tasks"):
                    connection.execute(
                        f"UPDATE {table} SET owner_id=? WHERE owner_id IS NULL", (user_id,)
                    )
        return {"id": user_id, "name": display_name, "role": role}

    def authenticate(self, name: str, pin: str) -> dict[str, Any] | None:
        display_name = name.strip() if isinstance(name, str) else ""
        name_key = " ".join(display_name.casefold().split())
        with self._session() as connection:
            row = connection.execute(
                "SELECT * FROM jarvis_users WHERE name_key=? AND active=1", (name_key,)
            ).fetchone()
        if row is None:
            _derive(str(pin), b"jarvis-dummy-salt")
            return None
        pin_ok = hmac.compare_digest(_derive(str(pin), row["pin_salt"]), row["pin_hash"])
        if not pin_ok:
            return None
        return self._public_user(row)

    @staticmethod
    def _public_user(row: sqlite3.Row) -> dict[str, Any]:
        return {"id": str(row["id"]), "name": str(row["name"]), "role": str(row["role"])}

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._session() as connection:
            row = connection.execute(
                "SELECT id,name,role FROM jarvis_users WHERE id=? AND active=1", (user_id,)
            ).fetchone()
        return None if row is None else self._public_user(row)

    def make_session(self, user_id: str, *, lifetime_hours: int = 12) -> str:
        token = secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        expires = now + timedelta(hours=lifetime_hours)
        with self._session() as connection:
            connection.execute(
                "INSERT INTO jarvis_sessions(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)",
                (
                    hashlib.sha256(token.encode()).hexdigest(),
                    user_id,
                    now.isoformat(timespec="seconds"),
                    expires.isoformat(timespec="seconds"),
                ),
            )
            connection.execute("DELETE FROM jarvis_sessions WHERE expires_at < ?", (now.isoformat(),))
        return token

    def session_user(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        now = self._now()
        with self._session() as connection:
            row = connection.execute(
                "SELECT u.id,u.name,u.role FROM jarvis_sessions s "
                "JOIN jarvis_users u ON u.id=s.user_id "
                "WHERE s.token_hash=? AND s.expires_at>? AND u.active=1",
                (token_hash, now),
            ).fetchone()
        return None if row is None else self._public_user(row)

    def revoke_session(self, token: str) -> None:
        if not token:
            return
        with self._session() as connection:
            connection.execute(
                "DELETE FROM jarvis_sessions WHERE token_hash=?",
                (hashlib.sha256(token.encode()).hexdigest(),),
            )

    def set_role(self, user_id: str, role: str) -> bool:
        if role not in {"user", "developer"}:
            raise AccountError("Неизвестный тип учётной записи.")
        with self._session() as connection:
            cursor = connection.execute(
                "UPDATE jarvis_users SET role=? WHERE id=? AND active=1", (role, user_id)
            )
        return cursor.rowcount > 0
