import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

try:
    from jarvis.voice.manager import (
        DeviceSwitchRequested,
        VoiceManager,
        contains_wake_word,
        explicit_forget_text,
        explicit_memory_text,
        explicit_preference_delete_number,
        explicit_preference_statement,
        is_forget_recall_query,
        is_interrupt_phrase,
        is_memory_recall_query,
        is_preference_query,
        is_stop_command,
        strip_wake_prefix,
    )
except ImportError as exc:
    _VOICE_IMPORT_ERROR = exc
else:
    _VOICE_IMPORT_ERROR = None

from jarvis.memory import MemoryStore


@unittest.skipIf(_VOICE_IMPORT_ERROR is not None, f"optional voice stack unavailable: {_VOICE_IMPORT_ERROR}")
class WakePrefixTests(unittest.TestCase):
    def test_wake_word_matches_as_a_separate_word(self):
        self.assertTrue(contains_wake_word("да, Бобо"))
        self.assertTrue(contains_wake_word("да, Бобоай"))
        self.assertFalse(contains_wake_word("unrelated transcription"))
        self.assertTrue(contains_wake_word("hello BoboAI"))

    def test_removes_wake_word_and_punctuation(self):
        self.assertEqual(strip_wake_prefix("Бобо, привет!"), "привет!")
        self.assertEqual(strip_wake_prefix("Бобоай, привет!"), "привет!")

    def test_removes_another_common_russian_transcription(self):
        self.assertEqual(strip_wake_prefix("Бобо аи, привет!"), "привет!")

    def test_leaves_non_wake_text_unchanged(self):
        self.assertEqual(strip_wake_prefix("Привет, Бобоай"), "Привет, Бобоай")

    def test_all_wake_word_alone_becomes_empty(self):
        self.assertEqual(strip_wake_prefix("Бобо."), "")
        self.assertEqual(strip_wake_prefix("Бобоай."), "")


@unittest.skipIf(_VOICE_IMPORT_ERROR is not None, f"optional voice stack unavailable: {_VOICE_IMPORT_ERROR}")
class InterruptTests(unittest.TestCase):
    def test_non_stop_words_interrupt_speech(self):
        self.assertTrue(is_interrupt_phrase("хватит"))
        self.assertTrue(is_interrupt_phrase("прерви ответ"))

    def test_regular_speech_does_not_interrupt(self):
        self.assertFalse(is_interrupt_phrase("Продолжай, пожалуйста"))


@unittest.skipIf(_VOICE_IMPORT_ERROR is not None, f"optional voice stack unavailable: {_VOICE_IMPORT_ERROR}")
class StopCommandTests(unittest.TestCase):
    def test_stop_commands_are_recognized(self):
        for text in ("стоп", "Остановись!", "выключи микрофон", "прекрати слушать"):
            with self.subTest(text=text):
                self.assertTrue(is_stop_command(text))

    def test_other_phrases_are_not_stop_commands(self):
        self.assertFalse(is_stop_command("стопни музыку"))
        self.assertFalse(is_stop_command("хватит говорить"))


@unittest.skipIf(_VOICE_IMPORT_ERROR is not None, f"optional voice stack unavailable: {_VOICE_IMPORT_ERROR}")
class ExplicitMemoryCommandTests(unittest.TestCase):
    def test_requires_explicit_remember_prefix_and_returns_literal_content(self):
        self.assertEqual(
            explicit_memory_text("Запомни, что я предпочитаю короткие ответы."),
            "я предпочитаю короткие ответы",
        )
        self.assertEqual(
            explicit_memory_text("Запомни, я предпочитаю короткие ответы."),
            "я предпочитаю короткие ответы",
        )
        self.assertEqual(
            explicit_memory_text("Запомни что я предпочитаю короткие ответы."),
            "я предпочитаю короткие ответы",
        )
        self.assertEqual(
            explicit_memory_text("Запомню, у меня есть брат, его зовут Алекс."),
            "у меня есть брат, его зовут Алекс",
        )
        self.assertIsNone(explicit_memory_text("Я предпочитаю короткие ответы"))

    def test_empty_remember_command_is_ignored(self):
        self.assertIsNone(explicit_memory_text("Запомни, что."))

    def test_explicit_forget_command_extracts_exact_content(self):
        self.assertEqual(
            explicit_forget_text("Забудь, что я предпочитаю короткие ответы."),
            "я предпочитаю короткие ответы",
        )
        self.assertIsNone(explicit_forget_text("Я предпочитаю короткие ответы"))

    def test_sensitive_memory_questions_are_detected_for_grounded_answers(self):
        self.assertTrue(is_preference_query("Что я предпочитаю?"))
        self.assertFalse(is_preference_query("Запомни, я предпочитаю короткие ответы"))
        self.assertTrue(is_forget_recall_query("Вспомни, что я попросил забыть"))
        self.assertFalse(is_forget_recall_query("Что я попросил сделать?"))
        self.assertTrue(is_memory_recall_query("Что ты помнишь?"))
        self.assertTrue(is_memory_recall_query("Что ты знаешь обо мне?"))
        self.assertFalse(is_memory_recall_query("Что я предпочитаю?"))

    def test_numbered_preference_delete_command(self):
        self.assertEqual(explicit_preference_delete_number("Удали предпочтение 2"), 2)
        self.assertEqual(
            explicit_preference_delete_number("Забудь моё предпочтение номер 3."), 3
        )
        self.assertIsNone(explicit_preference_delete_number("Удали предпочтение два"))

    def test_explicit_preference_statement_is_extracted_without_guessing(self):
        self.assertEqual(
            explicit_preference_statement("Я предпочитаю короткие ответы."),
            "короткие ответы",
        )
        self.assertEqual(
            explicit_preference_statement("Сейчас я предпочитаю подробные ответы"),
            "подробные ответы",
        )
        self.assertEqual(
            explicit_preference_statement("Предпочитаю русский язык"),
            "русский язык",
        )
        self.assertIsNone(explicit_preference_statement("Я предпочитаю."))
        self.assertIsNone(explicit_preference_statement("Мне нравятся короткие ответы"))

    def test_explicit_save_preserves_source_and_does_not_need_model(self):
        class Memory:
            def __init__(self):
                self.messages = []
                self.saved = None

            def open_conversation(self):
                return "conversation-1"

            def get_messages(self, conversation_id, limit):
                return []

            def add_message(self, conversation_id, role, content):
                self.messages.append((role, content))

            def create_memory(self, **fields):
                self.saved = fields
                return SimpleNamespace(content=fields["content"])

        manager = object.__new__(VoiceManager)
        manager.memory = Memory()
        manager.conversation_id = None
        manager.history = []
        request = "Запомни, что я предпочитаю короткие ответы."
        reply = manager._save_explicit_memory(request, "я предпочитаю короткие ответы")

        self.assertEqual(reply, "Запомнил: я предпочитаю короткие ответы")
        self.assertEqual(manager.memory.saved["kind"], "long_term")
        self.assertEqual(manager.memory.saved["source"], "explicit user voice instruction")
        self.assertEqual(
            manager.memory.messages,
            [("user", request), ("assistant", reply)],
        )

    def test_preferences_are_numbered_from_sqlite_and_delete_by_number(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryStore(Path(directory) / "memory.sqlite3")
            first = memory.create_memory(
                "long_term", "Предпочтение A", "я предпочитаю короткие ответы"
            )
            second = memory.create_memory(
                "long_term", "Предпочтение B", "я предпочитаю русский язык"
            )
            manager = object.__new__(VoiceManager)
            manager.memory = memory
            manager.client = SimpleNamespace(
                chat=lambda messages: self.fail("preference answers must not call the LLM")
            )
            manager.conversation_id = None
            manager.history = []
            manager.preference_snapshot = []

            answer = manager._reply("Расскажи мне все мои предпочтения")
            self.assertIn("1. я предпочитаю русский язык", answer)
            self.assertIn("2. я предпочитаю короткие ответы", answer)
            deleted = manager._delete_preference_number("Удали предпочтение 2", 2)

            self.assertIn("я предпочитаю короткие ответы", deleted)
            remaining = memory.search_memories("предпоч", kind="long_term", limit=20)
            self.assertEqual([item.id for item in remaining], [second.id])
            self.assertNotIn(first.id, [item.id for item in remaining])

    def test_memory_recall_answers_from_sqlite_without_calling_model(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryStore(Path(directory) / "memory.sqlite3")
            memory.create_memory(
                "long_term", "Семья", "у меня есть брат, его зовут Алекс"
            )
            manager = object.__new__(VoiceManager)
            manager.memory = memory
            manager.client = SimpleNamespace(
                chat=lambda messages: self.fail("memory recall must not call the LLM")
            )
            manager.conversation_id = None
            manager.history = []
            manager.preference_snapshot = []

            answer = manager._reply("Что ты помнишь?")

            self.assertIn("у меня есть брат, его зовут Алекс", answer)

    def test_preference_statement_is_saved_as_a_user_sourced_record(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryStore(Path(directory) / "memory.sqlite3")
            manager = object.__new__(VoiceManager)
            manager.memory = memory
            manager.conversation_id = None
            manager.history = []
            request = "Я предпочитаю короткие ответы."

            first = manager._save_preference_statement(request, "короткие ответы")
            second = manager._save_preference_statement(request, "короткие ответы")
            items = memory.search_memories("предпоч", kind="long_term", limit=20)

            self.assertIn("Сохранил ваше предпочтение", first)
            self.assertIn("уже сохранено", second)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].source, "explicit user preference statement")
            self.assertEqual(items[0].content, "Я предпочитаю короткие ответы.")


@unittest.skipIf(_VOICE_IMPORT_ERROR is not None, f"optional voice stack unavailable: {_VOICE_IMPORT_ERROR}")
class StartupStatusTests(unittest.TestCase):
    def test_status_reports_model_and_default_microphone_for_console(self):
        manager = object.__new__(VoiceManager)
        manager.settings = SimpleNamespace(model="qwen3:8b")
        manager.client = SimpleNamespace(list_models=lambda: ["qwen3:8b"])
        manager._device = lambda: None
        with patch(
            "jarvis.voice.manager.sd.query_devices",
            return_value={"name": "Test Microphone"},
        ):
            status = manager._startup_status()
        self.assertEqual(status, (True, "Test Microphone"))


@unittest.skipIf(_VOICE_IMPORT_ERROR is not None, f"optional voice stack unavailable: {_VOICE_IMPORT_ERROR}")
class ConversationPersistenceTests(unittest.TestCase):
    def test_reply_saves_user_and_assistant_messages_and_runtime_context(self):
        class Memory:
            def __init__(self):
                self.messages = []

            def open_conversation(self):
                return "conversation-1"

            def get_messages(self, conversation_id, limit):
                self.asserted_conversation = conversation_id
                self.asserted_limit = limit
                return []

            def search_memories(self, query, limit):
                self.asserted_query = query
                self.asserted_memory_limit = limit
                return []

            def add_message(self, conversation_id, role, content):
                self.messages.append((conversation_id, role, content))

        class Client:
            def chat(self, messages):
                self.messages = messages
                return "Ответ"

        manager = object.__new__(VoiceManager)
        manager.memory = Memory()
        manager.client = Client()
        manager.settings = SimpleNamespace(
            model="qwen3:8b", ollama_url="http://127.0.0.1:11434"
        )
        manager.conversation_id = None
        manager.history = []

        self.assertEqual(manager._reply("Который час?"), "Ответ")
        self.assertEqual(
            [(role, content) for _, role, content in manager.memory.messages],
            [("user", "Который час?"), ("assistant", "Ответ")],
        )
        self.assertIn("127.0.0.1:11434", manager.client.messages[0]["content"])
        self.assertIn("Текущие дата и время компьютера:", manager.client.messages[0]["content"])
        self.assertIn("Не выдумывай факты", manager.client.messages[0]["content"])


@unittest.skipIf(_VOICE_IMPORT_ERROR is not None, f"optional voice stack unavailable: {_VOICE_IMPORT_ERROR}")
class DeviceSwitchTests(unittest.TestCase):
    def test_selecting_device_requests_stream_reopen(self):
        manager = object.__new__(VoiceManager)
        manager.device_index = None
        manager.device_name = "M590i"
        devices = [
            {"name": "Default input", "max_input_channels": 1},
            {"name": "Microphone (M590i)", "max_input_channels": 1},
        ]
        with (
            patch("jarvis.voice.manager.sd.query_devices", return_value=devices),
            patch("builtins.input", return_value="1"),
            self.assertRaises(DeviceSwitchRequested),
        ):
            manager._select_device()
        self.assertEqual(manager.device_index, 1)
        self.assertIsNone(manager.device_name)

    def test_cancel_keeps_current_device(self):
        manager = object.__new__(VoiceManager)
        manager.device_index = None
        manager.device_name = "M590i"
        with (
            patch("jarvis.voice.manager.sd.query_devices", return_value=[]),
            patch("builtins.input", return_value=""),
        ):
            manager._select_device()
        self.assertEqual(manager.device_name, "M590i")


if __name__ == "__main__":
    unittest.main()
