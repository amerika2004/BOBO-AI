import sys, shutil, sqlite3, hashlib
from pathlib import Path

root = Path(r"D:\myLLM")
backup = Path(sys.argv[1])

files = [
    root / "src/jarvis/memory/store.py",
    root / "tests/test_memory.py",
]

db = root / "data/jarvis.sqlite3"

for p in files:
    if not p.is_file():
        raise RuntimeError(f"Не найден файл: {p}")

if not db.is_file():
    raise RuntimeError(f"Не найдена база: {db}")

# SQLite online backup: исходная база не изменяется.
src = sqlite3.connect(str(db), timeout=30)
dst = sqlite3.connect(str(backup / "jarvis.sqlite3"))
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()

for p in files:
    shutil.copy2(p, backup / p.name)

def read(p):
    return p.read_text(encoding="utf-8")

def replace_once(source, old, new, label):
    count = source.count(old)
    if count != 1:
        raise RuntimeError(
            f"{label}: ожидался один фрагмент, найдено {count}. "
            "Изменения не применены."
        )
    return source.replace(old, new, 1)

store_path = files[0]
test_path = files[1]

store = read(store_path)

store = replace_once(
    store,
'''                CREATE INDEX IF NOT EXISTS idx_tool_actions_created
                    ON tool_actions(created_at DESC, id DESC);
                """
            )
            for table in ("conversations", "memories", "tasks"):
                columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
                if "owner_id" not in columns:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN owner_id TEXT")
''',
'''                CREATE INDEX IF NOT EXISTS idx_tool_actions_created
                    ON tool_actions(created_at DESC, id DESC);
                """
            )
            for table in ("conversations", "memories", "tasks", "tool_actions"):
                columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
                if "owner_id" not in columns:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN owner_id TEXT")

            # Старые действия связываются только с владельцем известного разговора.
            connection.execute(
                """
                UPDATE tool_actions
                SET owner_id = (
                    SELECT c.owner_id
                    FROM conversations c
                    WHERE c.id = tool_actions.conversation_id
                )
                WHERE owner_id IS NULL
                  AND conversation_id IS NOT NULL
                  AND EXISTS (
                    SELECT 1 FROM conversations c
                    WHERE c.id = tool_actions.conversation_id
                  )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_tool_actions_owner_created "
                "ON tool_actions(owner_id, created_at DESC, id DESC)"
            )
''',
"Миграция схемы и owner_id"
)

store = replace_once(
    store,
'''            connection.execute(
                "UPDATE tool_actions SET conversation_id = NULL WHERE conversation_id = ?",
                (conversation_id,),
            )
''',
'''            connection.execute(
                "UPDATE tool_actions SET conversation_id = NULL "
                "WHERE conversation_id = ? AND owner_id IS ?",
                (conversation_id, self.owner_id),
            )
''',
"Изоляция удаления аудита"
)

store = replace_once(
    store,
'''            cursor = connection.execute(
                "INSERT INTO messages(conversation_id, role, content, created_at) "
                "VALUES (?, ?, ?, ?)",
                (conversation_id, role, cleaned, now),
            )
            connection.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
            return int(cursor.lastrowid)
''',
'''            cursor = connection.execute(
                """
                INSERT INTO messages(conversation_id, role, content, created_at)
                SELECT ?, ?, ?, ?
                WHERE EXISTS (
                    SELECT 1 FROM conversations
                    WHERE id = ? AND owner_id IS ?
                )
                """,
                (conversation_id, role, cleaned, now, conversation_id, self.owner_id),
            )
            if cursor.rowcount != 1:
                raise MemoryValidationError("conversation not found")

            connection.execute(
                "UPDATE conversations SET updated_at = ? "
                "WHERE id = ? AND owner_id IS ?",
                (now, conversation_id, self.owner_id),
            )
            return int(cursor.lastrowid)
''',
"Защита добавления сообщений"
)

store = replace_once(
    store,
'''            rows = connection.execute(
                "SELECT role, content FROM messages WHERE conversation_id = ? "
                "ORDER BY id DESC LIMIT ?",
                (conversation_id, limit),
            ).fetchall()
''',
'''            rows = connection.execute(
                """
                SELECT m.role, m.content
                FROM messages m
                JOIN conversations c ON c.id = m.conversation_id
                WHERE c.id = ? AND c.owner_id IS ?
                ORDER BY m.id DESC LIMIT ?
                """,
                (conversation_id, self.owner_id, limit),
            ).fetchall()
''',
"Защита чтения сообщений"
)

store = replace_once(
    store,
'''        with self._session() as connection:
            cursor = connection.execute(
                "INSERT INTO tool_actions(conversation_id, tool_name, status, argument_keys, "
                "summary, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    conversation_id,
                    tool_name.strip(),
                    status,
                    json.dumps(keys, ensure_ascii=False),
                    clean_summary,
                    self._now(),
                ),
            )
            return int(cursor.lastrowid)
''',
'''        with self._session() as connection:
            if conversation_id is not None:
                allowed = connection.execute(
                    "SELECT 1 FROM conversations WHERE id = ? AND owner_id IS ?",
                    (conversation_id, self.owner_id),
                ).fetchone()
                if allowed is None:
                    raise MemoryValidationError("conversation not found")

            cursor = connection.execute(
                "INSERT INTO tool_actions(owner_id, conversation_id, tool_name, status, "
                "argument_keys, summary, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    self.owner_id,
                    conversation_id,
                    tool_name.strip(),
                    status,
                    json.dumps(keys, ensure_ascii=False),
                    clean_summary,
                    self._now(),
                ),
            )
            return int(cursor.lastrowid)
''',
"Запись аудита с владельцем"
)

store = replace_once(
    store,
'''            rows = connection.execute(
                "SELECT id, conversation_id, tool_name, status, argument_keys, summary, created_at "
                "FROM tool_actions ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
''',
'''            rows = connection.execute(
                "SELECT id, conversation_id, tool_name, status, argument_keys, summary, created_at "
                "FROM tool_actions WHERE owner_id IS ? ORDER BY id DESC LIMIT ?",
                (self.owner_id, limit),
            ).fetchall()
''',
"Изоляция чтения аудита"
)

# Добавляем регрессионные тесты.
tests = read(test_path)

tests = replace_once(
    tests,
'''if __name__ == "__main__":
    unittest.main()
''',
'''class AccountConversationIsolationTests(unittest.TestCase):
    def test_messages_and_tool_actions_are_isolated_between_accounts(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "memory.sqlite3"

            first = MemoryStore(path, owner_id="account-first")
            second = MemoryStore(path, owner_id="account-second")

            conversation_id = first.create_conversation()
            first.add_message(conversation_id, "user", "Секрет первого аккаунта")
            first.add_message(conversation_id, "assistant", "Ответ первого аккаунта")

            self.assertEqual(
                first.get_messages(conversation_id),
                [
                    {"role": "user", "content": "Секрет первого аккаунта"},
                    {"role": "assistant", "content": "Ответ первого аккаунта"},
                ],
            )

            self.assertEqual(second.get_messages(conversation_id), [])

            with self.assertRaises(MemoryValidationError):
                second.add_message(
                    conversation_id, "user", "Попытка записи в чужой чат"
                )

            with self.assertRaises(MemoryValidationError):
                second.log_tool_action(
                    "foreign_action",
                    "completed",
                    conversation_id=conversation_id,
                )

            first.log_tool_action(
                "first_action",
                "completed",
                summary="Действие первого аккаунта",
                conversation_id=conversation_id,
            )
            second.log_tool_action(
                "second_action",
                "completed",
                summary="Действие второго аккаунта",
            )

            first_actions = first.list_tool_actions()
            second_actions = second.list_tool_actions()

            self.assertEqual([x["tool_name"] for x in first_actions], ["first_action"])
            self.assertEqual([x["tool_name"] for x in second_actions], ["second_action"])

    def test_unowned_legacy_actions_are_not_assigned_to_accounts(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "memory.sqlite3"

            legacy = MemoryStore(path)
            legacy.log_tool_action(
                "legacy_action", "completed", summary="Старая запись"
            )

            first = MemoryStore(path, owner_id="account-first")
            second = MemoryStore(path, owner_id="account-second")

            self.assertEqual(first.list_tool_actions(), [])
            self.assertEqual(second.list_tool_actions(), [])
            self.assertEqual(len(legacy.list_tool_actions()), 1)


if __name__ == "__main__":
    unittest.main()
''',
"Добавление тестов изоляции"
)

# Сначала все проверки замен, затем запись.
store_path.write_text(store, encoding="utf-8")
test_path.write_text(tests, encoding="utf-8")

print("PATCH_APPLIED")
print("Backup:", backup)