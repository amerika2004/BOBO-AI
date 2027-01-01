"""Lazy local speech services for the web interface."""
from __future__ import annotations

import io
import os
import threading
import wave
from pathlib import Path

from jarvis.voice.quality import finish_audio, prepare_text

_ROOT = Path(os.getenv("JARVIS_VOICE_MODELS_DIR", r"D:\JARVIS\models\voice"))
_LOCK = threading.Lock()
_LOAD_LOCKS = {"stt": threading.Lock(), "tts": threading.Lock()}
_TTS_LOCK = threading.Lock()
_STT_LOCK = threading.Lock()
_MODELS = {"stt": None, "tts": None}
_STATE = {"stt": "cold", "tts": "cold"}
_ERRORS = {}
STT_LANGUAGES = frozenset({'ru', 'en', 'ka'})
TTS_LANGUAGES = frozenset({'ru', 'en'})


def status():
    with _LOCK:
        return {"state": dict(_STATE), "errors": dict(_ERRORS)}


def _load(kind):
    with _LOAD_LOCKS[kind]:
        if _MODELS[kind] is not None:
            return _MODELS[kind]
        _STATE[kind] = "loading"
        try:
            if kind == "stt":
                from faster_whisper import WhisperModel
                model = WhisperModel(
                    os.getenv("JARVIS_VOICE_MODEL", "base"), device="cpu", compute_type="int8",
                    cpu_threads=max(1, min(6, (os.cpu_count() or 4) - 1)), num_workers=1,
                    download_root=str(_ROOT / "whisper"), local_files_only=True)
            else:
                os.environ.setdefault("TTS_HOME", str(_ROOT / "xtts"))
                os.environ.setdefault("HF_HOME", str(_ROOT / "xtts"))
                import torch
                from TTS.api import TTS
                device = os.getenv("JARVIS_TTS_DEVICE", "auto")
                if device == "auto":
                    device = "cuda" if torch.cuda.is_available() else "cpu"
                model = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(device)
            _MODELS[kind] = model
            _STATE[kind] = "ready"
            _ERRORS.pop(kind, None)
            return model
        except Exception as exc:
            _STATE[kind] = "error"
            _ERRORS[kind] = str(exc)[:250]
            raise RuntimeError(f"Не удалось загрузить голосовую модель {kind}") from exc


def warmup():
    def load():
        for kind in ("stt", "tts"):
            try:
                _load(kind)
            except RuntimeError:
                pass
    threading.Thread(target=load, daemon=True).start()


def transcribe(data, language='ru'):
    if not isinstance(language, str) or language not in STT_LANGUAGES:
        raise ValueError('unsupported_speech_language')
    import numpy as np
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 16000):
                raise ValueError("Ожидается WAV mono PCM16 16 kHz")
            if not 1600 <= wav.getnframes() <= 16000 * 60:
                raise ValueError("Недопустимая длительность записи")
            samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype("float32") / 32768
    except (wave.Error, EOFError) as exc:
        raise ValueError("Некорректная аудиозапись") from exc
    with _STT_LOCK:
        model = _load("stt")
        segments, _ = model.transcribe(
            samples, language=language, beam_size=3, vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 700, "speech_pad_ms": 300},
            condition_on_previous_text=False)
        return " ".join(segment.text.strip() for segment in segments).strip()


def synthesize(text, language='ru'):
    if not isinstance(language, str) or language not in TTS_LANGUAGES:
        raise ValueError('tts_language_unsupported')
    if not isinstance(text, str) or not text.strip() or len(text) > 600:
        raise ValueError("Текст озвучки должен содержать до 600 символов")
    import soundfile as sf
    with _TTS_LOCK:
        model = _load("tts")
        audio = model.tts(text=prepare_text(text), speaker=os.getenv("JARVIS_TTS_SPEAKER", "Viktor Eka"),
                          language=language, split_sentences=True)
        out = io.BytesIO()
        rate = model.synthesizer.output_sample_rate
        sf.write(out, finish_audio(audio, rate), rate, format="WAV", subtype="PCM_16")
        return out.getvalue()
