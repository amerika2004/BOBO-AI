"""Russian voice loop with local XTTS-v2 speech synthesis."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections import deque
from datetime import datetime
from pathlib import Path

VOICE_MODEL_ROOT = Path(
    os.getenv("JARVIS_VOICE_MODELS_DIR", r"D:\JARVIS\models\voice")
)
os.environ.setdefault("TTS_HOME", str(VOICE_MODEL_ROOT / "xtts"))
os.environ.setdefault("HF_HOME", str(VOICE_MODEL_ROOT / "xtts"))

import numpy as np
import sounddevice as sd
import soundfile as sf
import torch
from faster_whisper import WhisperModel
from TTS.api import TTS
from vosk import KaldiRecognizer, Model, SetLogLevel

from jarvis.accounts import AccountStore
from jarvis.config import Settings
from jarvis.memory import MemoryStore
from jarvis.memory.commands import (
    explicit_forget_text,
    explicit_memory_text,
    explicit_preference_delete_number,
    explicit_preference_statement,
    is_forget_recall_query,
    is_memory_recall_query,
    is_preference_query,
)
from jarvis.ollama import OllamaClient, OllamaError
from jarvis.researcher import ResearchError, WebResearcher
from jarvis.tool_registry import ToolRegistry, run_tool_chat
from jarvis.tools import WindowsToolError, WindowsTools
from jarvis.tools.windows import WindowsRequest, parse_voice_request
from jarvis.voice.quality import finish_audio, prepare_text

SAMPLE_RATE = 16_000
CHUNK_SAMPLES = 1_600  # 100 ms
RMS_THRESHOLD = 0.012
END_SILENCE_SECONDS = 0.4
ACTIVE_IDLE_SECONDS = 15
MAX_UTTERANCE_SECONDS = 20
END_PHRASES = {"пока", "до свидания", "заверши разговор", "закончи разговор"}
INTERRUPT_WORDS = ("хватит", "прерви", "молчи")
STOP_COMMANDS = {"стоп", "остановись", "выключи микрофон", "прекрати слушать"}
WAKE_WORDS = {"бобо", "бобоай", "бобоаи", "бобоэй", "бобоа"}
WAKE_PREFIX = re.compile(
    r"^\s*(?:bobo(?:\s*ai)?|бобо(?:\s*(?:ай|аи|эй|а))?)[,\s.!?:;-]*", re.IGNORECASE
)


class DeviceSwitchRequested(Exception):
    """Raised to close and reopen the microphone stream on a new device."""


class MicrophoneMuted(Exception):
    """Raised to close the input stream until the user unmutes it."""


def strip_wake_prefix(text: str) -> str:
    """Remove common Russian Whisper spellings of the activation word."""
    return WAKE_PREFIX.sub("", text, count=1).strip()


def is_interrupt_phrase(text: str) -> bool:
    words = set(re.findall(r"[а-яё]+", text.casefold()))
    return bool(words.intersection(INTERRUPT_WORDS))


def is_stop_command(text: str) -> bool:
    normalized = re.sub(r"[^а-яё]+", " ", text.casefold()).strip()
    return normalized in STOP_COMMANDS


def contains_wake_word(text: str) -> bool:
    if re.search(r"\bbobo(?:\s*ai)?\b|бобо(?:\s*(?:ай|аи|эй|а))?", text.casefold()):
        return True
    words = set(re.findall(r"[a-zа-яё]+", text.casefold().replace("ё", "е")))
    return bool(words.intersection(WAKE_WORDS))


class VoiceManager:
    def __init__(self) -> None:
        self.root = Path(__file__).resolve().parents[3]
        self.wake_dir = self._path(
            "JARVIS_WAKE_MODEL_DIR", str(VOICE_MODEL_ROOT / "wake-ru")
        )
        self.whisper_dir = self._path(
            "JARVIS_WHISPER_MODEL_DIR", str(VOICE_MODEL_ROOT / "whisper")
        )
        self.tts_speaker = os.getenv("JARVIS_TTS_SPEAKER", "Viktor Eka").strip()
        requested_tts_device = os.getenv("JARVIS_TTS_DEVICE", "auto").strip().casefold()
        if requested_tts_device not in {"auto", "cpu", "cuda"}:
            raise ValueError("JARVIS_TTS_DEVICE must be auto, cpu, or cuda")
        if requested_tts_device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("JARVIS_TTS_DEVICE=cuda but PyTorch cannot access CUDA")
        self.tts_device = (
            "cuda"
            if requested_tts_device == "cuda"
            or (requested_tts_device == "auto" and torch.cuda.is_available())
            else "cpu"
        )
        voice_device = ""
        configured_device_index = None
        try:
            voice_config = json.loads((self.root / "config" / "voice.json").read_text(encoding="utf-8"))
            voice_device = str(voice_config.get("input_device", ""))
            configured_device_index = voice_config.get("input_device_index")
        except (OSError, json.JSONDecodeError, AttributeError):
            pass
        env_device = os.getenv("JARVIS_VOICE_DEVICE", "").strip()
        self.device_name = env_device or voice_device.strip() or None
        self.device_index: int | None = (
            configured_device_index if not env_device and isinstance(configured_device_index, int) else None
        )
        self.rms_threshold = float(os.getenv("JARVIS_VOICE_THRESHOLD", str(RMS_THRESHOLD)))
        self.end_silence_seconds = float(
            os.getenv("JARVIS_VOICE_END_SILENCE", str(END_SILENCE_SECONDS))
        )
        self.active_idle_seconds = float(
            os.getenv("JARVIS_VOICE_IDLE_SECONDS", str(ACTIVE_IDLE_SECONDS))
        )
        self.muted = False
        if not 0.001 <= self.rms_threshold <= 0.2:
            raise ValueError("JARVIS_VOICE_THRESHOLD must be between 0.001 and 0.2")
        if not 0.2 <= self.end_silence_seconds <= 3:
            raise ValueError("JARVIS_VOICE_END_SILENCE must be between 0.2 and 3")
        if not 2 <= self.active_idle_seconds <= 120:
            raise ValueError("JARVIS_VOICE_IDLE_SECONDS must be between 2 and 120")
        self.settings = Settings.from_env()
        memory_path = os.getenv(
            "JARVIS_MEMORY_DB", str(self.root / "data" / "jarvis.sqlite3")
        )
        primary_user = AccountStore(memory_path).primary_user()
        self.memory = MemoryStore(
            memory_path, owner_id=primary_user["id"] if primary_user else None
        )
        self.windows = WindowsTools()
        self.researcher = WebResearcher()
        self.tool_registry = ToolRegistry(self.windows, self.researcher, self.memory)
        self.preference_snapshot: list[int] = []
        self.pending_close: tuple[int, int, str, float] | None = None
        self.pending_edit: tuple[str, str, float] | None = None
        self.pending_delete: tuple[str, int, int, float] | None = None

        required = [
            self.wake_dir / "am",
            self.wake_dir / "conf",
            self.wake_dir / "graph",
        ]
        missing = [
            str(path)
            for path in required
            if not (path.is_dir() if path.name in {"am", "conf", "graph"} else path.is_file())
        ]
        if missing:
            raise FileNotFoundError(
                "Voice models are missing. Run scripts/setup_voice_models.ps1 first:\n"
                + "\n".join(missing)
            )

        SetLogLevel(-1)
        print(f"[VOICE 1/3] Loading local wake-word model from {self.wake_dir}...", flush=True)
        self.wake_model = Model(str(self.wake_dir))
        print("[VOICE 1/3] Wake-word model is ready.", flush=True)
        whisper_name = os.getenv("JARVIS_VOICE_MODEL", "base")
        print(
            f"[VOICE 2/3] Loading Russian Whisper {whisper_name} on CPU (int8); "
            "first run may need to download the model...",
            flush=True,
        )
        self.whisper = WhisperModel(
            whisper_name,
            device="cpu",
            compute_type="int8",
            cpu_threads=3,
            num_workers=1,
            download_root=str(self.whisper_dir),
        )
        print("[VOICE 2/3] Russian speech recognition is ready.", flush=True)
        print(f"[VOICE 3/3] Loading XTTS-v2 on {self.tts_device}...", flush=True)
        self.tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(self.tts_device)
        print("[VOICE 3/3] Speech output is ready.", flush=True)
        self.client = OllamaClient(self.settings)
        self.history: list[dict[str, str]] = []
        self.conversation_id: str | None = None
        self.pending_chunks: list[np.ndarray] | None = None
        self.speech_interrupted = False
        self.greeted = False

    def _path(self, env_name: str, default: str) -> Path:
        value = Path(os.getenv(env_name, default))
        return value if value.is_absolute() else self.root / value

    def _device(self) -> int | str | None:
        if self.device_index is not None:
            devices = sd.query_devices()
            if self.device_index >= len(devices) or not devices[self.device_index]["max_input_channels"]:
                raise RuntimeError(f"Input device index {self.device_index} is no longer available")
            return self.device_index
        if not self.device_name:
            return None
        devices = sd.query_devices()
        for index, device in enumerate(devices):
            if device["max_input_channels"] > 0 and self.device_name.casefold() in device["name"].casefold():
                return index
        raise RuntimeError(f"No input device matches JARVIS_VOICE_DEVICE={self.device_name!r}")

    def _wait_for_wake(self, microphone: sd.InputStream) -> list[np.ndarray]:
        recognizer = KaldiRecognizer(self.wake_model, SAMPLE_RATE)
        pre_roll: deque[np.ndarray] = deque(maxlen=30)
        while True:
            if self.muted:
                raise MicrophoneMuted
            samples, _ = microphone.read(CHUNK_SAMPLES)
            chunk = samples.reshape(-1).astype(np.float32, copy=False)
            if self._poll_mute_hotkey():
                recognizer.Reset()
                pre_roll.clear()
            if self.muted:
                raise MicrophoneMuted
            pre_roll.append(chunk.copy())
            pcm = np.clip(chunk * 32767, -32768, 32767).astype(np.int16).tobytes()
            result = recognizer.Result() if recognizer.AcceptWaveform(pcm) else recognizer.PartialResult()
            text = json.loads(result).get("text", "") or json.loads(result).get("partial", "")
            if contains_wake_word(text):
                return list(pre_roll)

    def _listen(self, microphone: sd.InputStream, initial: list[np.ndarray] | None) -> np.ndarray | None:
        chunks = list(initial or [])
        speech_started = any(float(np.sqrt(np.mean(chunk * chunk))) >= RMS_THRESHOLD for chunk in chunks)
        silence = 0.0
        idle = 0.0
        started_at = time.monotonic()
        while time.monotonic() - started_at < MAX_UTTERANCE_SECONDS:
            samples, _ = microphone.read(CHUNK_SAMPLES)
            self._poll_mute_hotkey()
            if self.muted:
                raise MicrophoneMuted
            chunk = samples.reshape(-1).astype(np.float32, copy=False)
            voiced = float(np.sqrt(np.mean(chunk * chunk))) >= self.rms_threshold
            if voiced:
                speech_started = True
                silence = 0.0
            elif speech_started:
                silence += CHUNK_SAMPLES / SAMPLE_RATE
            else:
                idle += CHUNK_SAMPLES / SAMPLE_RATE
                if idle >= self.active_idle_seconds:
                    return None
            if speech_started:
                chunks.append(chunk.copy())
                if silence >= self.end_silence_seconds:
                    break
        if not speech_started or not chunks:
            return None
        audio = np.concatenate(chunks)
        return audio if audio.size >= SAMPLE_RATE // 3 else None

    def _transcribe(self, audio: np.ndarray) -> str:
        segments, _ = self.whisper.transcribe(
            audio,
            language="ru",
            beam_size=1,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        return " ".join(segment.text.strip() for segment in segments).strip()

    def _startup_status(self) -> tuple[bool, str]:
        try:
            model_ready = self.settings.model in self.client.list_models()
        except OllamaError:
            model_ready = False
        device = self._device()
        info = (
            sd.query_devices(kind="input")
            if device is None
            else sd.query_devices(device, kind="input")
        )
        return model_ready, str(info["name"])

    def _speak(self, text: str, microphone: sd.InputStream) -> None:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as temp_audio:
            audio_path = Path(temp_audio.name)
        try:
            self.tts.tts_to_file(
                text=prepare_text(text),
                speaker=self.tts_speaker,
                language="ru",
                file_path=str(audio_path),
                split_sentences=True,
            )
            audio, rate = sf.read(audio_path, dtype="float32")
        finally:
            audio_path.unlink(missing_ok=True)
        sd.play(finish_audio(audio, rate), rate, blocking=False)
        stop_recognizer = KaldiRecognizer(self.wake_model, SAMPLE_RATE)
        pre_roll: deque[np.ndarray] = deque(maxlen=30)
        try:
            output = sd.get_stream()
            while output is not None and output.active:
                samples, _ = microphone.read(CHUNK_SAMPLES)
                self._poll_mute_hotkey()
                if self.muted:
                    sd.stop()
                    self.pending_chunks = None
                    raise MicrophoneMuted
                chunk = samples.reshape(-1).astype(np.float32, copy=False)
                pre_roll.append(chunk.copy())
                pcm = np.clip(chunk * 32767, -32768, 32767).astype(np.int16).tobytes()
                result = (
                    stop_recognizer.Result()
                    if stop_recognizer.AcceptWaveform(pcm)
                    else stop_recognizer.PartialResult()
                )
                decoded = json.loads(result)
                spoken = decoded.get("text", "") or decoded.get("partial", "")
                if is_stop_command(spoken):
                    self.muted = True
                    self.pending_chunks = None
                    print("\n[МИКРОФОН ВЫКЛЮЧЕН: команда «стоп»]")
                    sd.stop()
                    raise MicrophoneMuted
                if is_interrupt_phrase(spoken):
                    sd.stop()
                    self.pending_chunks = None
                    self.speech_interrupted = True
                    return
        finally:
            if sd.get_stream() is not None and sd.get_stream().active:
                sd.stop()

    def _reply(self, text: str) -> str:
        self._open_conversation()
        self.memory.add_message(self.conversation_id, "user", text)
        from jarvis.memory.suggestions import suggest_from_dialogue

        suggest_from_dialogue(self.memory, self.client, text)
        self.history.append({"role": "user", "content": text})
        if getattr(self, "pending_close", None) is not None:
            hwnd, pid, _, expires_at = self.pending_close
            self.pending_close = None
            normalized = re.sub(r"[^а-яё]+", " ", text.casefold().replace("ё", "е")).strip()
            if time.monotonic() > expires_at:
                return self._record_reply("Подтверждение истекло; окно не закрывал.")
            if normalized in {"да", "подтверждаю", "да закрой", "подтверждаю закрытие"}:
                try:
                    self.windows.close_window(hwnd, pid)
                    self._audit_action("window_close", ["window"], "Окно закрыто после подтверждения.")
                    return self._record_reply("Закрываю.")
                except (WindowsToolError, OSError) as exc:
                    self._audit_action("window_close", ["window"], str(exc), failed=True)
                    return self._record_reply(f"Не получилось: {str(exc)[:120]}")
            if normalized in {"нет", "отмена", "не закрывай", "отменяю"}:
                self._audit_action("window_close", [], "Запрос закрытия отменён пользователем.")
                return self._record_reply("Отменил.")
            # Any other reply cancels the pending action before handling the new request.
        if getattr(self, "pending_edit", None) is not None:
            path, content, expires_at = self.pending_edit
            self.pending_edit = None
            normalized = re.sub(r"[^а-яё]+", " ", text.casefold().replace("ё", "е")).strip()
            if time.monotonic() > expires_at:
                return self._record_reply("Подтверждение истекло; файл не изменён.")
            if normalized in {"да", "подтверждаю", "да измени", "подтверждаю изменение"}:
                try:
                    self.windows.replace_text_file(path, content)
                    self._audit_action("file_edit", ["path"], "Файл изменён после подтверждения.")
                    return self._record_reply("Файл изменён.")
                except (WindowsToolError, OSError) as exc:
                    self._audit_action("file_edit", ["path"], str(exc), failed=True)
                    return self._record_reply(f"Не получилось: {str(exc)[:120]}")
            if normalized in {"нет", "отмена", "не изменяй", "отменяю"}:
                self._audit_action("file_edit", [], "Изменение файла отменено пользователем.")
                return self._record_reply("Отменил. Файл не изменён.")
        if getattr(self, "pending_delete", None) is not None:
            path, size, modified_ns, expires_at = self.pending_delete
            self.pending_delete = None
            normalized = re.sub(r"[^а-яё]+", " ", text.casefold().replace("ё", "е")).strip()
            if time.monotonic() > expires_at:
                return self._record_reply("Подтверждение истекло; файл не удалён.")
            if normalized in {"да", "подтверждаю", "да удали", "подтверждаю удаление"}:
                try:
                    self.windows.delete_text_file(path, size, modified_ns)
                    self._audit_action("file_delete", ["path"], "Файл удалён после подтверждения.")
                    return self._record_reply("Удалил.")
                except (WindowsToolError, OSError) as exc:
                    self._audit_action("file_delete", ["path"], str(exc), failed=True)
                    return self._record_reply(f"Не получилось: {str(exc)[:120]}")
            if normalized in {"нет", "отмена", "не удаляй", "отменяю"}:
                self._audit_action("file_delete", [], "Удаление файла отменено пользователем.")
                return self._record_reply("Отменил. Файл не удалён.")
        if is_forget_recall_query(text):
            reply = "Удалённое содержание не хранится, поэтому я не могу его восстановить."
            return self._record_reply(reply)
        if is_memory_recall_query(text):
            self._audit_action("memory_search", ["query"], "Прочитаны сохранённые записи.")
            items = self.memory.search_memories("", limit=500)
            if items:
                reply = "Сохранённые записи памяти: " + "; ".join(
                    f"{index}. [{item.kind}] {item.content}"
                    for index, item in enumerate(items, start=1)
                )
            else:
                reply = "В SQLite нет сохранённых записей памяти."
            return self._record_reply(reply)
        if is_preference_query(text):
            self._audit_action("memory_search", ["query", "kind"], "Прочитаны сохранённые предпочтения.")
            items = self.memory.search_memories("предпоч", kind="long_term", limit=500)
            if items:
                self.preference_snapshot = [item.id for item in items]
                reply = "Сохранённые предпочтения: " + "; ".join(
                    f"{index}. {item.content}" for index, item in enumerate(items, start=1)
                )
            else:
                self.preference_snapshot = []
                reply = "У меня нет сохранённых данных о ваших предпочтениях."
            return self._record_reply(reply)
        windows_request = parse_voice_request(text)
        if windows_request is not None:
            if windows_request.kind == "research":
                reply = self._research_answer(windows_request.argument)
                self._audit_action(
                    "web_research",
                    ["query"],
                    "Поиск завершён." if not reply.startswith("Не получилось") else reply,
                    failed=reply.startswith("Не получилось"),
                )
                return self._record_reply(reply)
            reply = self._run_windows_request(windows_request)
            self._audit_action(
                f"windows_{windows_request.kind}",
                [key for key, value in (("argument", windows_request.argument), ("content", windows_request.content)) if value],
                "Запрос обработан." if not reply.startswith("Не получилось") else reply,
                failed=reply.startswith("Не получилось"),
            )
            return self._record_reply(reply)
        local_time = datetime.now().astimezone().isoformat(timespec="seconds")
        messages = [
            {
                "role": "system",
                "content": (
                    "Ты Бобо, голосовой ассистент BoboAI. Отвечай по-русски, начинай с сути. Обычно отвечай "
                    "одним или двумя короткими предложениями; подробно — только по запросу. "
                    "Не выдумывай факты, источники, действия или детали инфраструктуры. "
                    "Не выдавай догадки за подтверждённое. Если точных данных нет, "
                    "прямо скажи, что не знаешь, и уточни, что нужно проверить. "
                    "Для актуальной информации и задач на компьютере используй доступные "
                    "инструменты. Для статуса, diff и истории репозитория вызывай git-инструменты. "
                    "Не утверждай результат без ответа инструмента. "
                    f"Текущие дата и время компьютера: {local_time}. "
                    "Если спрашивают время или дату, отвечай по этому значению и не угадывай. "
                    f"Подключение: локальный Ollama API {self.settings.ollama_url}, "
                    f"модель {self.settings.model}. Не называй облачный сервер без оснований."
                ),
            }
        ]
        from jarvis.memory.context import chat_context
        messages[0]["content"] += chat_context(
            self.memory, text, self.conversation_id, client=self.client,
            project_root=Path(__file__).resolve().parents[3])
        messages.extend(self.history[-12:])
        registry = getattr(self, "tool_registry", None)
        if registry is None:
            reply = self.client.chat(messages)
        else:
            reply, _tool_events = run_tool_chat(
                self.client, messages, registry, conversation_id=self.conversation_id
            )
        return self._record_reply(reply)

    def _record_reply(self, reply: str) -> str:
        self.memory.add_message(self.conversation_id, "assistant", reply)
        self.history.append({"role": "assistant", "content": reply})
        self.history = self.history[-12:]
        return reply

    def _audit_action(
        self, name: str, keys: list[str], summary: str, *, failed: bool = False
    ) -> None:
        logger = getattr(getattr(self, "memory", None), "log_tool_action", None)
        if not callable(logger):
            return
        try:
            logger(
                name,
                "failed" if failed else "completed",
                keys,
                summary,
                getattr(self, "conversation_id", None),
            )
        except (OSError, TypeError, ValueError, RuntimeError) as exc:
            print(f"[AUDIT ERROR] {exc}")

    def _run_windows_request(self, request: WindowsRequest) -> str:
        try:
            if request.kind == "status":
                status = self.windows.system_status()
                memory = status.get("memory")
                parts = [
                    f"Система: {status['os']}",
                    f"логических процессоров: {status['cpu_logical_cores']}",
                ]
                if isinstance(memory, dict):
                    total = memory["total_bytes"] / 1024**3
                    free = memory["available_bytes"] / 1024**3
                    parts.append(f"оперативная память: свободно {free:.1f} из {total:.1f} ГБ")
                for drive in status.get("drives", []):
                    free_gb = drive["free_bytes"] / 1024**3
                    total_gb = drive["total_bytes"] / 1024**3
                    parts.append(f"диск {drive['drive']}: свободно {free_gb:.1f} из {total_gb:.1f} ГБ")
                return ". ".join(parts) + "."
            if request.kind == "ram":
                memory = self.windows.system_status().get("memory")
                if not isinstance(memory, dict):
                    return "Windows не предоставила данные об оперативной памяти."
                total_gib = memory["total_bytes"] / 1024**3
                available_gib = memory["available_bytes"] / 1024**3
                used_gib = total_gib - available_gib
                return (
                    f"По текущим данным Windows установлено около {total_gib:.0f} ГБ ОЗУ. "
                    f"Сейчас занято около {used_gib:.1f} ГБ, доступно {available_gib:.1f} ГБ."
                )
            if request.kind == "drives":
                drives = self.windows.system_status().get("drives", [])
                if not drives:
                    return "Windows не предоставила данные о дисках."
                parts = [
                    f"диск {drive['drive']} свободно {drive['free_bytes'] / 1024**3:.1f} ГБ "
                    f"из {drive['total_bytes'] / 1024**3:.1f} ГБ"
                    for drive in drives
                ]
                return "По текущим данным Windows: " + "; ".join(parts) + "."
            if request.kind == "unsupported_verification":
                return (
                    "Не могу подтвердить это актуальными данными: сейчас подключены только "
                    "проверки состояния Windows, дисков, оперативной памяти и процессов. "
                    "Для остальных тем нужен источник или инструмент проверки."
                )
            if request.kind == "processes":
                processes = self.windows.list_processes(limit=12)
                if not processes:
                    return "Список процессов пуст."
                names = ", ".join(f"{item.name} (PID {item.pid})" for item in processes)
                return f"Сейчас запущены процессы: {names}."
            if request.kind == "event_errors":
                events = self.windows.recent_event_errors("System", limit=5)
                if not events:
                    return "В журнале System не найдено недавних ошибок или критических событий."
                summaries = "; ".join(
                    f"ID {event.event_id}, {event.provider}: {event.message or 'описание отсутствует'}"
                    for event in events
                )
                return f"Последние события ошибок из журнала System: {summaries}."
            if request.kind == "service_status":
                result = self.windows.service_status(request.argument)
                names = {
                    "audio": "аудиослужба Windows",
                    "time": "служба времени Windows",
                    "defender": "Защитник Windows",
                }
                status = {
                    "Running": "работает",
                    "Stopped": "остановлена",
                    "StartPending": "запускается",
                    "StopPending": "останавливается",
                }.get(result["status"], result["status"])
                return f"{names[request.argument]}: {status}."
            if request.kind == "jarvis_health":
                status = self.windows.jarvis_health()
                ollama = status["ollama"]
                microphone = status["microphone"]
                voice_models = status["voice_models"]
                parts = [
                    "Ollama доступна" if ollama["reachable"] else "Ollama недоступна",
                    f"модель {ollama['model']} загружена" if ollama["loaded"] else (
                        f"модель {ollama['model']} установлена" if ollama["installed"]
                        else f"модель {ollama['model']} не найдена"
                    ),
                    "микрофон доступен" if microphone["available"] else "микрофон не найден",
                    "память доступна" if status["memory_database"] else "файл памяти не найден",
                ]
                missing = [name for name, ready in voice_models.items() if not ready]
                if missing:
                    parts.append("отсутствуют голосовые модели: " + ", ".join(missing))
                return "Проверка Бобо: " + "; ".join(parts) + "."
            if request.kind == "file_edit":
                if request.argument is None or request.content is None:
                    raise WindowsToolError("Не указан файл или новое содержимое")
                details = self.windows.validate_text_edit(request.argument, request.content)
                self.pending_close = None
                self.pending_edit = (
                    details["path"],
                    request.content,
                    time.monotonic() + 30,
                )
                return f"Изменить файл {Path(details['path']).name}? Скажи «подтверждаю» или «отмена»."
            if request.kind == "file_delete":
                details = self.windows.inspect_text_file_for_delete(request.argument)
                self.pending_close = None
                self.pending_edit = None
                self.pending_delete = (
                    details["path"],
                    details["size_bytes"],
                    details["modified_ns"],
                    time.monotonic() + 30,
                )
                return f"Удалить файл {Path(details['path']).name}? Скажи «подтверждаю» или «отмена»."
            if request.kind == "list_directory":
                entries = self.windows.list_directory(request.argument, limit=30)
                if not entries:
                    return "Папка пуста."
                names = ", ".join(
                    f"{entry.name}{' (папка)' if entry.kind == 'directory' else ''}"
                    for entry in entries
                )
                return f"В папке: {names}."
            if request.kind == "read_file":
                result = self.windows.read_text_file(request.argument)
                content = result["content"]
                if len(content) > 1000:
                    content = content[:1000] + " … Остальное содержимое не озвучено."
                return f"Начало файла {result['path']}: {content}"
            if request.kind == "open_application":
                self.windows.open_application(request.argument)
                return "Открыл."
            if request.kind == "open_url":
                self.windows.open_url(request.argument)
                return "Открыл."
            if request.kind == "open_target":
                self.windows.open_target(request.argument)
                return "Открыл."
            if request.kind == "close_application":
                windows = self.windows.find_windows(request.argument)
                if not windows:
                    raise WindowsToolError(f"Окно «{request.argument}» не найдено")
                if len(windows) != 1:
                    return "Нашёл несколько окон; уточни заголовок."
                window = windows[0]
                self.pending_close = (
                    window.hwnd,
                    window.pid,
                    window.title,
                    time.monotonic() + 30,
                )
                return f"Закрыть окно «{window.title}»? Скажи «подтверждаю» или «отмена»."
            if request.kind == "window_state":
                operation, name = request.argument.split("|", 1)
                windows = self.windows.find_windows(name)
                if not windows:
                    raise WindowsToolError(f"Окно «{name}» не найдено")
                if len(windows) != 1:
                    return "Нашёл несколько окон; уточни заголовок."
                window = windows[0]
                self.windows.set_window_state(window.hwnd, window.pid, operation)
                return "Свернул." if operation == "minimize" else "Развернул."
        except (WindowsToolError, OSError) as exc:
            detail = str(exc).split(";", 1)[0].strip()
            return f"Не получилось: {detail[:140]}"
        return "Не получилось: команда не поддерживается."

    def _research_answer(self, query: str | None) -> str:
        if not query:
            return "Не получилось: запрос для поиска пустой."
        try:
            results, pages = self.researcher.research(query, limit=5)
        except ResearchError as exc:
            return f"Не получилось выполнить поиск: {str(exc)[:120]}"
        if not results:
            return "Поиск не вернул источников; подтверждённого ответа нет."
        if not pages:
            links = " ".join(f"{item.title}: {item.url}" for item in results[:3])
            return f"Источники найдены, но страницы прочитать не удалось. Вывод не делаю. {links}"
        source_text = "\n\n".join(
            f"[{index}] {page.title}\nURL: {page.url}\n"
            f"Получено: {page.retrieved_at}\nТекст страницы:\n{page.content}"
            for index, page in enumerate(pages, start=1)
        )
        messages = [
            {
                "role": "system",
                "content": (
                    "Ты Бобо, голосовой ассистент BoboAI. Отвечай по-русски. Используй только факты из переданных "
                    "текстов страниц. Не используй собственные знания и не дополняй "
                    "пробелы догадками. Если источники не подтверждают ответ, прямо скажи "
                    "что данных недостаточно. После каждого ключевого утверждения ставь "
                    "номер источника в квадратных скобках, например [1]. Кратко отделяй "
                    "факты источника от оценки."
                ),
            },
            {
                "role": "user",
                "content": f"Запрос: {query}\n\nМатериалы поиска:\n{source_text}",
            },
        ]
        answer = self.client.chat(messages).strip()
        citations = "\nИсточники: " + "; ".join(
            f"[{index}] {page.title} — {page.url} (получено {page.retrieved_at})"
            for index, page in enumerate(pages, start=1)
        )
        return answer + citations

    def _open_conversation(self) -> None:
        if self.conversation_id is not None:
            return
        self.conversation_id = self.memory.open_conversation()
        self.history = self.memory.get_messages(self.conversation_id, limit=12)

    def _close_conversation(self) -> None:
        if self.conversation_id is not None:
            self.memory.close_conversation(self.conversation_id)
        self.conversation_id = None
        self.history.clear()

    def _poll_mute_hotkey(self) -> bool:
        """Handle M mute and D input-device selection in a Windows console."""
        try:
            import msvcrt
        except ImportError:
            return False
        changed = False
        while msvcrt.kbhit():
            key = msvcrt.getwch()
            if key in ("\x00", "\xe0"):
                if msvcrt.kbhit():
                    msvcrt.getwch()
                continue
            if key.casefold() == "m":
                self.muted = not self.muted
                state = "МИКРОФОН ВЫКЛЮЧЕН" if self.muted else "МИКРОФОН ВКЛЮЧЕН"
                print(f"\n[{state}]")
                changed = True
            elif key.casefold() == "d":
                self._select_device()
        return changed

    def _select_device(self) -> None:
        devices = [
            (index, device["name"])
            for index, device in enumerate(sd.query_devices())
            if device["max_input_channels"] > 0
        ]
        print("\nДоступные микрофоны:")
        for index, name in devices:
            print(f"  {index}: {name}")
        try:
            selection = input("Введите номер устройства (Enter — отмена): ").strip()
        except EOFError:
            print("Выбор устройства недоступен в этом терминале.")
            return
        if not selection:
            print("Устройство не изменено.")
            return
        try:
            selected = int(selection)
        except ValueError:
            print("Нужен номер устройства из списка.")
            return
        if selected not in {index for index, _ in devices}:
            print("Такого входного устройства нет.")
            return
        self.device_index = selected
        self.device_name = None
        raise DeviceSwitchRequested

    def run(self) -> None:
        print("BoboAI Voice is active. M — mute; D — change microphone; Ctrl+C — exit.", flush=True)
        try:
            while True:
                try:
                    print("[VOICE] Opening microphone input...", flush=True)
                    with sd.InputStream(
                        device=self._device(),
                        samplerate=SAMPLE_RATE,
                        channels=1,
                        dtype="float32",
                        blocksize=CHUNK_SAMPLES,
                    ) as microphone:
                        print("[VOICE] Microphone is ready.", flush=True)
                        self._run_session(microphone)
                except DeviceSwitchRequested:
                    self.pending_chunks = None
                    print(f"[УСТРОЙСТВО] Подключаю микрофон #{self.device_index}…")
                except MicrophoneMuted:
                    self.pending_chunks = None
                    self._close_conversation()
                    self._wait_until_unmuted()
        except KeyboardInterrupt:
            print("\nГолосовой режим остановлен.")

    def _run_session(self, microphone: sd.InputStream) -> None:
        if not self.greeted:
            self.greeted = True
            model_ready, device_name = self._startup_status()
            model_state = "готова" if model_ready else "недоступна"
            print(
                f"[ГОТОВНОСТЬ] Модель {self.settings.model}: {model_state}; "
                f"микрофон: {device_name}."
            )
            greeting = (
                "Добро пожаловать. Я на связи. Чем займёмся?"
                if model_ready
                else "Добро пожаловать. Локальная модель пока недоступна. Проверьте Ollama."
            )
            print(f"BoboAI: {greeting}")
            self._speak(greeting, microphone)
            self._reset_after_interruption()
        active = False
        just_activated = False
        while True:
            if not active:
                print("[ОЖИДАНИЕ] Скажите «Бобо»…")
                initial = self._wait_for_wake(microphone)
                self._open_conversation()
                active = True
                just_activated = True
                print("[СЛУШАЮ] Говорите…")
            else:
                print("[ДИАЛОГ] Слушаю следующую реплику…")
                initial = self.pending_chunks
                self.pending_chunks = None
            audio = self._listen(microphone, initial)
            if audio is None:
                active = False
                continue
            print("[РАСПОЗНАЮ]")
            try:
                text = self._transcribe(audio)
            except (RuntimeError, ValueError, OSError) as exc:
                print(f"[ОШИБКА STT] {exc}")
                active = False
                continue
            if just_activated:
                cleaned = strip_wake_prefix(text)
                if cleaned:
                    text = cleaned
                just_activated = False
            if not text:
                continue
            print(f"Вы: {text}")
            if is_stop_command(text):
                self.muted = True
                self.pending_chunks = None
                self._close_conversation()
                self._audit_action("microphone_mute", [], "Микрофон выключен голосовой командой.")
                print("[МИКРОФОН ВЫКЛЮЧЕН: команда «стоп»]")
                raise MicrophoneMuted
            if is_interrupt_phrase(text):
                self.pending_chunks = None
                self._close_conversation()
                self._audit_action("dialogue_interrupt", [], "Текущая реплика прервана.")
                active = False
                continue
            if re.sub(r"[.!?,\s]+", " ", text.casefold()).strip() in END_PHRASES:
                self._close_conversation()
                active = False
                print("[ОЖИДАНИЕ] Разговор завершён.")
                continue
            memory_text = explicit_memory_text(text)
            if memory_text is not None:
                reply = self._save_explicit_memory(text, memory_text)
                print(f"BoboAI: {reply}")
                print("[ГОВОРЮ] Mute: M, прервать: «стоп» / «хватит».")
                self._speak(reply, microphone)
                if self._reset_after_interruption():
                    active = False
                continue
            preference_text = explicit_preference_statement(text)
            if preference_text is not None:
                reply = self._save_preference_statement(text, preference_text)
                print(f"BoboAI: {reply}")
                print("[ГОВОРЮ] Mute: M, прервать: «стоп» / «хватит».")
                self._speak(reply, microphone)
                if self._reset_after_interruption():
                    active = False
                continue
            forget_text = explicit_forget_text(text)
            if forget_text is not None:
                reply = self._forget_explicit_memory(text, forget_text)
                print(f"BoboAI: {reply}")
                print("[ГОВОРЮ] Mute: M, прервать: «стоп» / «хватит».")
                self._speak(reply, microphone)
                if self._reset_after_interruption():
                    active = False
                continue
            preference_number = explicit_preference_delete_number(text)
            if preference_number is not None:
                reply = self._delete_preference_number(text, preference_number)
                print(f"BoboAI: {reply}")
                print("[ГОВОРЮ] Mute: M, прервать: «стоп» / «хватит».")
                self._speak(reply, microphone)
                if self._reset_after_interruption():
                    active = False
                continue
            print("[ДУМАЮ]")
            try:
                reply = self._reply(text)
            except OllamaError as exc:
                print(f"[ОШИБКА OLLAMA] {exc}")
                reply = "Не получилось связаться с локальной моделью. Попробую снова после следующей реплики."
                if self.conversation_id is not None:
                    self.memory.add_message(self.conversation_id, "assistant", reply)
                    self.history.append({"role": "assistant", "content": reply})
            print(f"BoboAI: {reply}")
            print("[ГОВОРЮ] Mute: M, прервать: «стоп» / «хватит».")
            spoken_reply = reply.partition("\nИсточники:")[0]
            self._speak(spoken_reply, microphone)
            if self._reset_after_interruption():
                active = False

    def _reset_after_interruption(self) -> bool:
        if not self.speech_interrupted:
            return False
        self.speech_interrupted = False
        self.pending_chunks = None
        self._close_conversation()
        return True

    def _save_explicit_memory(self, request: str, content: str) -> str:
        self._open_conversation()
        self.memory.add_message(self.conversation_id, "user", request)
        item = self.memory.create_memory(
            kind="long_term",
            title=content[:80].rstrip(),
            content=content,
            source="explicit user voice instruction",
            confidence=1.0,
        )
        reply = f"Запомнил: {item.content}"
        self.memory.add_message(self.conversation_id, "assistant", reply)
        self.history.extend(
            [
                {"role": "user", "content": request},
                {"role": "assistant", "content": reply},
            ]
        )
        self.history = self.history[-12:]
        self._audit_action("memory_create", ["content"], "Сохранена явная запись пользователя.")
        return reply

    def _save_preference_statement(self, request: str, preference: str) -> str:
        self._open_conversation()
        self.memory.add_message(self.conversation_id, "user", request)
        content = f"Я предпочитаю {preference}."
        existing = self.memory.search_memories(preference, kind="long_term", limit=500)
        if any(item.content.casefold() == content.casefold() for item in existing):
            reply = f"Это предпочтение уже сохранено: {content}"
        else:
            item = self.memory.create_memory(
                kind="long_term",
                title=f"Предпочтение: {preference[:70]}",
                content=content,
                source="explicit user preference statement",
                confidence=1.0,
                tags=("preference",),
            )
            reply = f"Сохранил ваше предпочтение: {item.content}"
        self.memory.add_message(self.conversation_id, "assistant", reply)
        self.history.extend(
            [
                {"role": "user", "content": request},
                {"role": "assistant", "content": reply},
            ]
        )
        self.history = self.history[-12:]
        self._audit_action("memory_preference", ["content"], "Сохранено явное предпочтение пользователя.")
        return reply

    def _forget_explicit_memory(self, request: str, content: str) -> str:
        self._open_conversation()
        self.memory.add_message(self.conversation_id, "user", request)
        candidates = self.memory.search_memories(content, kind="long_term", limit=500)
        exact = [item for item in candidates if item.content.casefold() == content.casefold()]
        for item in exact:
            self.memory.delete_memory(item.id)
        if exact:
            reply = "Удалил точную запись из памяти."
        else:
            reply = "Точной сохранённой записи не нашёл; ничего не удалял."
        self.memory.add_message(self.conversation_id, "assistant", reply)
        self._close_conversation()
        self._audit_action("memory_delete", ["query"], "Обработан запрос на точное удаление записи.")
        return reply

    def _delete_preference_number(self, request: str, number: int) -> str:
        self._open_conversation()
        self.memory.add_message(self.conversation_id, "user", request)
        items = self.memory.search_memories("предпоч", kind="long_term", limit=500)
        self.preference_snapshot = [item.id for item in items]
        if number < 1 or number > len(items):
            reply = f"Предпочтение №{number} не найдено; ничего не удалял."
        else:
            item = items[number - 1]
            self.memory.delete_memory(item.id)
            reply = f"Удалил предпочтение №{number}: {item.content}"
        self.memory.add_message(self.conversation_id, "assistant", reply)
        self._close_conversation()
        self.preference_snapshot = []
        self._audit_action("memory_delete", ["preference_number"], "Обработано удаление предпочтения по номеру.")
        return reply

    def _wait_until_unmuted(self) -> None:
        """Wait with the audio device closed; M reopens it in the outer loop."""
        print("[БЕЗЗВУЧНЫЙ РЕЖИМ] Микрофон отключён. Нажмите M, чтобы включить.")
        try:
            import msvcrt
        except ImportError:
            print("На этой платформе нажмите Ctrl+C, чтобы завершить голосовой режим.")
            raise KeyboardInterrupt
        while self.muted:
            if msvcrt.kbhit():
                key = msvcrt.getwch()
                if key.casefold() == "m":
                    self.muted = False
                    print("[МИКРОФОН ВКЛЮЧЁН]")
                    return
                if key in ("\x00", "\xe0") and msvcrt.kbhit():
                    msvcrt.getwch()
            time.sleep(0.05)


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Local Russian BoboAI voice loop")
    parser.add_argument("--list-devices", action="store_true", help="list microphone inputs")
    parser.add_argument("--device", help="select microphone by a case-insensitive name fragment")
    args = parser.parse_args()
    if args.list_devices:
        for index, device in enumerate(sd.query_devices()):
            if device["max_input_channels"]:
                print(f"{index}: {device['name']}")
        return
    if args.device:
        os.environ["JARVIS_VOICE_DEVICE"] = args.device
    VoiceManager().run()
