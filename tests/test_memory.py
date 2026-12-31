import tempfile
import unittest
from pathlib import Path

from jarvis.memory import MemoryStore
from jarvis.memory.store import MemoryValidationError


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = MemoryStore(Path(self.temp_dir.name) / "memory.sqlite3")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_conversation_resumes_and_keeps_recent_messages_in_order(self):
        conversation_id = self.store.open_conversation(project="LinkoArts")
        self.store.add_message(conversation_id, "user", "Первый вопрос")
        self.store.add_message(conversation_id, "assistant", "Первый ответ")

        resumed_id = self.store.open_conversation(project="LinkoArts")

        self.assertEqual(resumed_id, conversation_id)
        self.assertEqual(
            self.store.get_messages(resumed_id),
            [
                {"role": "user", "content": "Первый вопрос"},
                {"role": "assistant", "content": "Первый ответ"},
            ],
        )

    def test_closed_conversation_is_not_resumed(self):
        conversation_id = self.store.open_conversation()
        self.assertTrue(self.store.close_conversation(conversation_id))
        self.assertFalse(self.store.close_conversation(conversation_id))
        self.assertNotEqual(self.store.open_conversation(), conversation_id)

    def test_fresh_conversation_is_separate_and_listed_by_latest_activity(self):
        first_id = self.store.create_conversation()
        second_id = self.store.create_conversation()
        self.assertNotEqual(first_id, second_id)
        self.assertTrue(self.store.conversation_exists(first_id))
        self.store.add_message(first_id, "user", "Старый разговор")
        conversations = {item["id"]: item for item in self.store.list_conversations()}
        self.assertEqual(conversations[first_id]["title"], "Старый разговор")

    def test_messages_reject_invalid_roles_and_empty_content(self):
        conversation_id = self.store.open_conversation()
        with self.assertRaises(MemoryValidationError):
            self.store.add_message(conversation_id, "system", "No")
        with self.assertRaises(MemoryValidationError):
            self.store.add_message(conversation_id, "user", "  ")

    def test_knowledge_requires_source(self):
        with self.assertRaises(MemoryValidationError):
            self.store.create_memory("knowledge", "Название", "Факт")

    def test_memory_crud_and_search(self):
        item = self.store.create_memory(
            "project",
            "Скорость LinkoArts",
            "Проверить время загрузки сцены",
            project="LinkoArts",
            confidence=0.8,
            tags=["performance", "performance"],
        )
        self.assertEqual(item.tags, ("performance",))
        self.assertEqual(len(self.store.search_memories("загрузки", project="LinkoArts")), 1)
        self.assertEqual(self.store.search_memories("загрузки", project="Other"), [])

        updated = self.store.update_memory(
            item.id,
            title="Проверка загрузки",
            source="Пользователь",
            confidence=0.9,
        )
        self.assertEqual(updated.title, "Проверка загрузки")
        self.assertEqual(updated.source, "Пользователь")
        self.assertEqual(updated.confidence, 0.9)
        self.assertTrue(self.store.delete_memory(item.id))
        self.assertFalse(self.store.delete_memory(item.id))
        self.assertIsNone(self.store.get_memory(item.id))

    def test_update_can_clear_optional_metadata(self):
        item = self.store.create_memory(
            "long_term", "Предпочтение", "Отвечать кратко", project="LinkoArts", source="Пользователь"
        )
        updated = self.store.update_memory(item.id, project=None, source=None)
        self.assertIsNone(updated.project)
        self.assertIsNone(updated.source)

    def test_tasks_can_be_created_updated_searched_and_deleted(self):
        task = self.store.create_task("Проверить сборку", project="LinkoArts")
        self.assertEqual(task.status, "pending")

        updated = self.store.update_task(task.id, status="completed")
        self.assertEqual(updated.status, "completed")
        self.assertIsNotNone(updated.completed_at)
        self.assertEqual(len(self.store.list_tasks(status="completed", project="LinkoArts")), 1)
        self.assertTrue(self.store.delete_task(task.id))
        self.assertIsNone(self.store.get_task(task.id))

    def test_invalid_confidence_and_status_are_rejected(self):
        with self.assertRaises(MemoryValidationError):
            self.store.create_memory("experience", "Заголовок", "Факт", confidence=2)
        task = self.store.create_task("Тест")
        with self.assertRaises(MemoryValidationError):
            self.store.update_task(task.id, status="unknown")


class AccountConversationIsolationTests(unittest.TestCase):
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
