import io
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import patch

from jarvis.voice.web_service import synthesize, transcribe


def sample_wav(rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(b"\x00\x00" * 8000)
    return buf.getvalue()


class WebVoiceTests(unittest.TestCase):
    def test_transcribes_pcm_with_selected_language(self):
        class Model:
            def transcribe(self, audio, **options):
                self.options = options
                return iter([SimpleNamespace(text=" Hello "), SimpleNamespace(text="world")]), None

        model = Model()
        with patch("jarvis.voice.web_service._load", return_value=model):
            self.assertEqual(transcribe(sample_wav(), "en"), "Hello world")
        self.assertEqual(model.options["language"], "en")
        self.assertTrue(model.options["vad_filter"])

    def test_rejects_unsupported_speech_language(self):
        with self.assertRaisesRegex(ValueError, "unsupported_speech_language"):
            transcribe(sample_wav(), "fr")

    def test_browser_fallback_is_required_for_unsupported_tts_locale(self):
        with self.assertRaisesRegex(ValueError, "tts_language_unsupported"):
            synthesize("გამარჯობა", "ka")

    def test_rejects_wrong_sample_rate(self):
        with self.assertRaises(ValueError):
            transcribe(sample_wav(22050))

    def test_synthesis_requires_text(self):
        with self.assertRaises(ValueError):
            synthesize("")
        with self.assertRaises(ValueError):
            synthesize("а" * 601)
