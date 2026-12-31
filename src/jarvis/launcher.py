"""Single-console Windows launcher for the BoboAI voice app and local chat API."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from jarvis.build_info import REVISION
from jarvis.config import Settings
from jarvis.ollama import OllamaClient, OllamaError


def _configure(project_root: Path) -> Settings:
    model_root = Path(r"D:\JARVIS\models")
    os.environ["PYTHONPATH"] = str(project_root / "src")
    os.environ["OLLAMA_MODELS"] = str(model_root / "ollama")
    os.environ["JARVIS_VOICE_MODELS_DIR"] = str(model_root / "voice")
    os.environ["JARVIS_WAKE_MODEL_DIR"] = str(model_root / "voice" / "wake-ru")
    os.environ["JARVIS_WHISPER_MODEL_DIR"] = str(model_root / "voice" / "whisper")
    os.environ["TTS_HOME"] = str(model_root / "voice" / "xtts")
    os.environ["HF_HOME"] = os.environ["TTS_HOME"]

    config_path = project_root / "config" / "lan.json"
    if config_path.exists():
        config = json.loads(config_path.read_text(encoding="utf-8-sig"))
        code = str(config.get("developer_code") or config.get("token") or "")
        if len(code) != 6 or not code.isascii() or not code.isdigit():
            raise RuntimeError(f"Invalid developer code in {config_path}")
        os.environ["JARVIS_HOST"] = "127.0.0.1"
        os.environ["JARVIS_DEVELOPER_CODE"] = code
    else:
        os.environ["JARVIS_HOST"] = "127.0.0.1"
        os.environ.pop("JARVIS_DEVELOPER_CODE", None)
    os.environ["JARVIS_PORT"] = "8765"
    os.environ["PYTHONUTF8"] = "1"
    os.chdir(project_root)
    return Settings.from_env()


def _wait_for_model(client: OllamaClient, model: str) -> None:
    deadline = time.monotonic() + 180
    attempts = 0
    while time.monotonic() < deadline:
        try:
            models = client.list_models()
            if model in models:
                break
            raise RuntimeError(
                f"Ollama is ready, but {model} is not installed. Run: ollama pull {model}"
            )
        except OllamaError:
            attempts += 1
            print(
                f"[2/5] Ollama пока недоступна. Проверка {attempts}/36; следующая через 5 секунд.",
                flush=True,
            )
            time.sleep(5)
    else:
        raise RuntimeError(f"Ollama model {model} did not become available in 3 minutes")

    print(f"[2/5] Ollama доступна. Модель {model} уже установлена; скачивание не требуется.", flush=True)
    print(f"[3/5] Загружаю {model} в память и проверяю генерацию...", flush=True)
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "Reply with one word: ready."}],
        "stream": True,
        "think": False,
        "keep_alive": -1,
        "options": {"num_ctx": 4096, "num_predict": 16},
    }
    request = Request(
        f"{client.settings.ollama_url}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/x-ndjson"},
    )
    fragments = 0
    final: dict = {}
    try:
        with urlopen(request, timeout=client.settings.timeout_seconds) as response:
            for raw_line in response:
                if not raw_line.strip():
                    continue
                chunk = json.loads(raw_line.decode("utf-8"))
                content = chunk.get("message", {}).get("content", "")
                if content:
                    fragments += 1
                    print(f"[3/5] Модель генерирует ответ: получен фрагмент {fragments}.", flush=True)
                if chunk.get("done"):
                    final = chunk
    except (HTTPError, URLError, OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Model warm-up failed: {exc}") from exc

    eval_count = int(final.get("eval_count", fragments) or fragments)
    elapsed_ns = int(final.get("total_duration", 0) or 0)
    elapsed = elapsed_ns / 1_000_000_000 if elapsed_ns else 0
    print(f"[3/5] Прогрев завершён: {eval_count} токенов за {elapsed:.1f} с.", flush=True)
    try:
        running = client._request("/api/ps").get("models", [])
        loaded = next((item for item in running if item.get("name") == model), None)
        if loaded:
            vram_gb = int(loaded.get("size_vram", 0)) / 1_073_741_824
            if vram_gb:
                print(f"[3/5] {model} загружена в видеопамять: {vram_gb:.1f} ГиБ.", flush=True)
            else:
                print(f"[3/5] {model} загружена в память Ollama.", flush=True)
    except OllamaError:
        print("[3/5] Модель прогрета; сведения о видеопамяти недоступны.", flush=True)


def _report_coding_model(client: OllamaClient) -> None:
    model = os.getenv("JARVIS_CODING_MODEL", "qwen3-coder:30b").strip()
    if not model:
        print("[3/5] Режим «Код»: модель не задана.", flush=True)
        return
    try:
        installed = model in client.list_models()
    except OllamaError:
        print(f"[3/5] Режим «Код»: не удалось проверить {model}.", flush=True)
        return
    if installed:
        print(f"[3/5] Режим «Код»: {model} установлена. "
              "Модель загрузится при первом запросе в режиме «Код».", flush=True)
    else:
        print(f"[3/5] Режим «Код»: {model} не установлена. "
              f"Команда установки: ollama pull {model}", flush=True)


def _check_coding_runtime(settings: Settings) -> None:
    from jarvis.coding import client_for

    configured = client_for(settings)
    model = configured.settings.model
    client = OllamaClient(configured.settings, keep_alive=0)
    print(f"Проверка запускатора BoboAI: {model}", flush=True)
    if model not in client.list_models():
        raise RuntimeError(f"Модель {model} не установлена. Выполните ollama pull {model}")
    print("Модель установлена. Загружаю и проверяю генерацию...", flush=True)
    parts = []
    for message in client.chat_stream([{"role": "user", "content": "Reply with the word READY."}]):
        content = message.get("content", "")
        if content:
            if not parts:
                print("Получен первый фрагмент ответа.", flush=True)
            parts.append(content)
    if not "".join(parts).strip():
        raise RuntimeError("Модель не вернула текст.")
    print("Проверка режима «Код» завершена. Ответ получен.", flush=True)


def _api_ready(url: str) -> bool:
    try:
        with urlopen(f"{url}/auth/status", timeout=2) as response:
            result = json.loads(response.read().decode("utf-8"))
        return isinstance(result, dict) and "registration_required" in result
    except (OSError, URLError, json.JSONDecodeError):
        return False


def _require_current_api(url: str) -> None:
    try:
        with urlopen(f"{url}/app/version", timeout=3) as response:
            revision = json.loads(response.read().decode("utf-8")).get("revision")
    except (OSError, URLError, ValueError, AttributeError):
        revision = None
    if revision != REVISION:
        print("ОШИБКА: запущена другая версия веб-API BoboAI.", flush=True)
        print("Закройте старый веб-процесс BoboAI и повторите запуск CMD.", flush=True)
        raise SystemExit(2)


def _start_api(project_root: Path, settings: Settings) -> None:
    url = f"http://127.0.0.1:{settings.port}"
    if _api_ready(url):
        _require_current_api(url)
        print(f"BoboAI web chat is ready at {url}/", flush=True)
        return

    logs = project_root / "logs"
    logs.mkdir(exist_ok=True)
    stdout = (logs / "api.stdout.log").open("a", encoding="utf-8")
    stderr = (logs / "api.stderr.log").open("a", encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.Popen(
        [sys.executable, "-m", "jarvis"],
        cwd=project_root,
        env=os.environ.copy(),
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        creationflags=flags,
    )
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if _api_ready(url):
            _require_current_api(url)
            print(f"BoboAI web chat is ready at {url}/", flush=True)
            return
        if process.poll() is not None:
            break
        time.sleep(1)
    raise RuntimeError("BoboAI API did not start; check logs\\api.stderr.log")


def main() -> None:
    parser = argparse.ArgumentParser(description="Start BoboAI web and optional voice interface")
    parser.add_argument(
        "--no-voice",
        action="store_true",
        help="start only the web API and leave microphone/STT/TTS stopped",
    )
    parser.add_argument(
        "--check-coding", action="store_true",
        help="проверить генерацию модели программирования без перезапуска BoboAI",
    )
    args = parser.parse_args()
    project_root = Path(__file__).resolve().parents[2]
    print("[1/5] Читаю настройки BoboAI и пути хранения...", flush=True)
    settings = _configure(project_root)
    if args.check_coding:
        _check_coding_runtime(settings)
        return
    client = OllamaClient(settings)
    print(f"[2/5] Проверяю Ollama по адресу {settings.ollama_url} и наличие {settings.model}...", flush=True)
    _wait_for_model(client, settings.model)
    _report_coding_model(client)
    print("[4/5] Проверяю веб-интерфейс и запускаю API при необходимости...", flush=True)
    if args.no_voice and not _api_ready(f"http://127.0.0.1:{settings.port}"):
        print("[5/5] Голос отключён. API запускается в этом процессе; микрофон и голосовые модели не загружаются.", flush=True)
        from jarvis.api import serve

        serve(settings)
        return
    _start_api(project_root, settings)
    if args.no_voice:
        print("[5/5] Голос отключён настройкой запуска. Веб-интерфейс и API доступны; микрофон не используется.", flush=True)
        return
    print("[5/5] Запускаю микрофон, распознавание русской речи и голосовой ответ...", flush=True)
    from jarvis.voice.manager import main as voice_main

    voice_main()


if __name__ == "__main__":
    main()
