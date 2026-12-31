import unittest

import numpy as np

from jarvis.voice.quality import finish_audio, prepare_text


class VoiceQualityTests(unittest.TestCase):
    def test_russian_units_and_abbreviations(self):
        text = prepare_text("CPU: 21 ГБ, 2 минуты, 5%, 3,5 ГГц. BoboAI")
        self.assertIn("си пи ю", text)
        self.assertIn("двадцать один гигабайт", text)
        self.assertIn("пять процентов", text)
        self.assertIn("три целых пять десятых гигагерца", text)
        self.assertIn("Бобо эй ай", text)

    def test_feminine_and_markdown(self):
        text = prepare_text("**1 с** и [2 мин](https://example.com).")
        self.assertIn("одна секунда", text)
        self.assertIn("две минуты", text)
        self.assertNotIn("https", text)

    def test_audio_is_finite_bounded_and_trimmed(self):
        rate = 24000
        t = np.arange(rate, dtype=np.float32) / rate
        signal = np.concatenate((np.zeros(rate), .3 * np.sin(2*np.pi*220*t), np.zeros(rate)))
        result = finish_audio(signal, rate)
        self.assertLess(len(result), len(signal))
        self.assertTrue(np.isfinite(result).all())
        self.assertLessEqual(float(np.max(np.abs(result))), .921)
        self.assertEqual(float(result[0]), 0)
        self.assertEqual(float(result[-1]), 0)

    def test_silence_and_invalid_samples(self):
        result = finish_audio([0, float("nan"), float("inf")], 24000)
        self.assertTrue(np.isfinite(result).all())
