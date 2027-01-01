import tempfile
import unittest
from pathlib import Path

from jarvis import community
from jarvis.api import conversation_messages
from jarvis.memory import MemoryStore


class LanguagePreferenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        database = Path(self.tmp.name) / "memory.sqlite3"
        self.alice = MemoryStore(database, owner_id="alice")
        self.bob = MemoryStore(database, owner_id="bob")

    def test_language_preference_is_per_profile_and_persistent(self):
        community.save_preferences(self.alice, {"language": "ka"})
        self.assertEqual(community.preferences(self.alice)["language"], "ka")
        self.assertEqual(community.preferences(self.bob)["language"], "device")

        reopened = MemoryStore(self.alice.path, owner_id="alice")
        self.assertEqual(community.preferences(reopened)["language"], "ka")

    def test_device_language_is_detected_and_normalized(self):
        preferences = {"language": "device"}
        self.assertEqual(community.resolve_language(preferences, "ka-GE"), "ka")
        self.assertEqual(community.resolve_language(preferences, "en_US"), "en")
        self.assertEqual(community.resolve_language(preferences, "ru-RU"), "ru")
        self.assertEqual(community.resolve_language(preferences, "de-DE"), "en")
        self.assertEqual(community.resolve_language(preferences, None), "en")
        self.assertEqual(community.resolve_language(preferences, ["de-DE", "ka-GE", "en-US"]), "ka")
        self.assertEqual(community.resolve_language(preferences, ["fr-FR", "en-GB"]), "en")
        self.assertEqual(community.resolve_language(preferences, ["", None, "ru-RU"]), "ru")

    def test_manual_language_overrides_device_locale(self):
        self.assertEqual(community.resolve_language({"language": "ru"}, "ka-GE"), "ru")
        self.assertEqual(community.resolve_language({"language": "en"}, "ru-RU"), "en")
        self.assertEqual(community.resolve_language({"language": "ka"}, ["ru-RU", "en-US"]), "ka")

    def test_invalid_language_is_rejected(self):
        with self.assertRaises(ValueError):
            community.save_preferences(self.alice, {"language": "de"})
        with self.assertRaises(ValueError):
            community.language_instruction("de")

    def test_response_instruction_matches_selected_language(self):
        self.assertIn("русском", community.language_instruction("ru"))
        self.assertIn("English", community.language_instruction("en"))
        self.assertIn("ქართულ", community.language_instruction("ka"))

    def test_chat_system_prompt_uses_profile_language(self):
        messages = conversation_messages({"message": "Hello"}, response_language="en")
        self.assertIn("Respond in English", messages[0]["content"])
        self.assertNotIn("Отвечай на русском языке", messages[0]["content"])
        georgian = conversation_messages({"message": "გამარჯობა"}, response_language="ka")
        self.assertIn("ქართულ ენაზე", georgian[0]["content"])

    def test_account_address_instructions_follow_selected_language(self):
        russian = community.user_context_instruction("ru", "Алексей", "user")
        english = community.user_context_instruction("en", "Alex", "user")
        georgian = community.user_context_instruction("ka", "გიორგი", "user")
        self.assertIn("Приветствия", russian)
        self.assertIn("greetings", english)
        self.assertIn("მისალმება", georgian)
        self.assertNotIn("Текущий пользователь", english)
        self.assertNotIn("Текущий пользователь", georgian)


if __name__ == "__main__":
    unittest.main()
