"""Read-only Windows inspection and narrowly scoped application launch tools."""

from __future__ import annotations

import csv
import ctypes
import json
import os
import platform
import re
import shutil
import subprocess
import time
import webbrowser
import xml.etree.ElementTree as ET
from ctypes import wintypes
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

MAX_TEXT_FILE_BYTES = 65_536
MAX_DIRECTORY_ITEMS = 200
EDITABLE_TEXT_SUFFIXES = {
    ".bat", ".cfg", ".css", ".csv", ".html", ".ini", ".js", ".json", ".jsx",
    ".md", ".ps1", ".py", ".pyi", ".rst", ".sh", ".sql", ".toml", ".ts",
    ".tsx", ".txt", ".xml", ".yaml", ".yml",
}
APP_ALIASES = {
    "блокнот": "notepad.exe",
    "notepad": "notepad.exe",
    "калькулятор": "calc.exe",
    "calculator": "calc.exe",
    "проводник": "explorer.exe",
    "explorer": "explorer.exe",
}
ALLOWED_SERVICES = {
    "audio": "Audiosrv",
    "time": "W32Time",
    "defender": "WinDefend",
}


class WindowsToolError(ValueError):
    """A requested local operation is invalid or outside its configured scope."""


@dataclass(frozen=True, slots=True)
class ProcessInfo:
    name: str
    pid: int
    memory: str


@dataclass(frozen=True, slots=True)
class DirectoryEntry:
    name: str
    path: str
    kind: str
    size_bytes: int | None
    modified_at: str


@dataclass(frozen=True, slots=True)
class WindowsRequest:
    kind: str
    argument: str | None = None
    content: str | None = None


@dataclass(frozen=True, slots=True)
class WindowsEventError:
    log: str
    event_id: str
    provider: str
    time: str
    message: str


@dataclass(frozen=True, slots=True)
class WindowInfo:
    hwnd: int
    pid: int
    title: str


def parse_voice_request(text: str) -> WindowsRequest | None:
    """Recognize a small allowlist of literal, low-risk voice tool requests."""
    edit_match = re.fullmatch(
        r"\s*(?:замени|перезапиши|обнови)\s+(?:содержимое\s+)?файл\s+(.+?)\s+(?:на|текстом)\s+(.+?)\s*",
        text,
        flags=re.IGNORECASE,
    )
    if edit_match:
        return WindowsRequest("file_edit", edit_match.group(1).strip(' "'), edit_match.group(2).strip())
    normalized = re.sub(r"\s+", " ", text.casefold()).strip(" .,!?:;")
    normalized = re.sub(r"[, ]+(?:boboai|бобоай|бобоаи|бобоэй)$", "", normalized)
    words = set(re.findall(r"[а-яёa-z0-9.:-]+", normalized))
    if "сколько" in words and any(word.startswith(("памят", "оперативн")) for word in words):
        return WindowsRequest("ram")
    if "сколько" in words and any(word.startswith(("диск", "мест")) for word in words):
        return WindowsRequest("drives")
    if any(
        phrase in normalized
        for phrase in (
            "список процессов",
            "покажи процессы",
            "какие процессы",
            "какие программы запущены",
            "что запущено на компьютере",
        )
    ):
        return WindowsRequest("processes")
    is_assistant_status_request = bool(
        re.search(r"(?:boboai|бобоай|бобоаи|бобоэй)", normalized)
        and re.search(r"(?:проверь|проверка|состояние)", normalized)
    )
    if is_assistant_status_request:
        return WindowsRequest("jarvis_health")
    if any(
        phrase in normalized
        for phrase in ("ошибки в журналах", "последние ошибки windows", "ошибки системы windows")
    ):
        return WindowsRequest("event_errors")
    if any(phrase in normalized for phrase in ("статус службы аудио", "состояние службы аудио")):
        return WindowsRequest("service_status", "audio")
    if any(phrase in normalized for phrase in ("статус службы времени", "служба синхронизации времени")):
        return WindowsRequest("service_status", "time")
    if any(phrase in normalized for phrase in ("статус защитника windows", "служба защитника windows")):
        return WindowsRequest("service_status", "defender")
    close_match = re.fullmatch(
        r"(?:закрой|закрыть|закрывай)\s+(?:(?:приложение|окно)\s+)?(.+)", normalized
    )
    if close_match:
        target = close_match.group(1).strip(' "')
        if target in {"все программы", "все приложения", "все окна", "всё", "все"}:
            return None
        return WindowsRequest("close_application", target)
    delete_match = re.fullmatch(
        r"\s*удали\s+(?:текстовый\s+)?файл\s+(.+?)\s*",
        text,
        flags=re.IGNORECASE,
    )
    if delete_match:
        return WindowsRequest("file_delete", delete_match.group(1).strip(' "'))
    window_match = re.fullmatch(
        r"(сверни|минимизируй|разверни|увеличь)\s+(?:(?:окно|приложение)\s+)?(.+)",
        normalized,
    )
    if window_match:
        operation = "minimize" if window_match.group(1) in {"сверни", "минимизируй"} else "maximize"
        return WindowsRequest("window_state", f"{operation}|{window_match.group(2).strip(' \"')}")
    if any(
        phrase in normalized
        for phrase in (
            "состояние компьютера",
            "ресурсы компьютера",
            "состояние системы",
            "сколько свободно на дисках",
        )
    ):
        return WindowsRequest("status")
    if any(phrase in normalized for phrase in ("оперативная память", "оперативной памяти", "озу")):
        return WindowsRequest("ram")
    if any(phrase in normalized for phrase in ("свободно на диске", "свободное место на диске")):
        return WindowsRequest("drives")
    if any(
        word in normalized
        for word in ("погода", "новости", "курс", "цена", "последние", "свежее", "актуальные")
    ):
        return WindowsRequest("research", normalized)
    research_match = re.match(
        r"^(?:найди|поищи|исследуй|проверь|проверьте|узнай|узнать|посмотри)\s+(.+)$",
        normalized,
    )
    if research_match:
        return WindowsRequest("research", research_match.group(1))
    if is_verification_request(normalized):
        return WindowsRequest("unsupported_verification")
    match = re.fullmatch(r"(?:покажи|список файлов) (?:файлы )?в (.+)", normalized)
    if match:
        return WindowsRequest("list_directory", match.group(1).strip(' "'))
    match = re.fullmatch(r"(?:прочитай|прочти) (?:содержимое )?файла? (.+)", normalized)
    if match:
        return WindowsRequest("read_file", match.group(1).strip(' "'))
    open_match = re.fullmatch(
        r"(?:открой|открою|запусти|запустим|запустить)\s+(?:(?:приложение|сайт|страницу|вкладку|файл|папку)\s+)?(.+)",
        normalized,
    )
    if open_match:
        target = re.sub(r"\s+в\s+(?:открытом\s+)?браузере$", "", open_match.group(1)).strip(' "')
        aliases = {
            "браузер по умолчанию": "браузер",
            "браузер": "браузер",
            "browser": "браузер",
            "microsoft edge": "edge",
            "майкрософт эдж": "edge",
            "эдж": "edge",
            "edge": "edge",
            "папку мой компьютер": "мой компьютер",
            "мой компьютер": "мой компьютер",
            "этот компьютер": "мой компьютер",
            "this pc": "мой компьютер",
            "папку документы": "shell:Personal",
            "мои документы": "shell:Personal",
            "документы": "shell:Personal",
            "папку загрузки": "shell:Downloads",
            "загрузки": "shell:Downloads",
            "downloads": "shell:Downloads",
            "рабочий стол": "shell:Desktop",
            "desktop": "shell:Desktop",
            "youtube": "https://www.youtube.com",
            "ютуб": "https://www.youtube.com",
            "ютуба": "https://www.youtube.com",
            "туп": "https://www.youtube.com",
            "туб": "https://www.youtube.com",
            "ю туб": "https://www.youtube.com",
            "google": "https://www.google.com",
            "гугл": "https://www.google.com",
            **APP_ALIASES,
        }
        if target in aliases:
            value = aliases[target]
            if value.startswith("https://"):
                return WindowsRequest("open_url", value)
            return WindowsRequest("open_application", value)
        if re.fullmatch(r"https?://[^\s]+", target):
            return WindowsRequest("open_url", target)
        if re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s]*)?", target):
            return WindowsRequest("open_url", "https://" + target)
        return WindowsRequest("open_target", target)
    return None


def is_verification_request(text: str) -> bool:
    words = set(re.findall(r"[а-яё]+", text.casefold().replace("ё", "е")))
    explicit_check = words.intersection(
        {"проверь", "проверьте", "проверить", "узнай", "узнать", "посмотри"}
    )
    current_data = words.intersection(
        {
            "актуальный",
            "актуальная",
            "актуальное",
            "сейчас",
            "текущий",
            "текущая",
            "текущее",
            "последние",
            "сегодня",
            "свежие",
            "погода",
            "новости",
            "курс",
            "цена",
        }
    )
    quantity_check = "сколько" in words and words.intersection({"у", "на", "осталось"})
    return bool(explicit_check or current_data or quantity_check)


class WindowsTools:
    """Local Windows tools with no shell execution and bounded filesystem access."""

    def __init__(self, allowed_roots: list[str | Path] | None = None) -> None:
        project_root = Path(__file__).resolve().parents[3]
        if allowed_roots is None:
            configured = os.getenv("JARVIS_ALLOWED_FILE_ROOTS", "")
            roots = [Path(value) for value in configured.split(os.pathsep) if value.strip()]
            if not roots:
                roots = [
                    project_root,
                    Path.home() / "Documents",
                    Path.home() / "Desktop",
                    Path.home() / "Downloads",
                ]
        else:
            roots = [Path(value) for value in allowed_roots]
        self.allowed_roots = tuple(root.expanduser().resolve() for root in roots if root.exists())

    def system_status(self) -> dict[str, object]:
        return {
            "os": platform.platform(),
            "hostname": platform.node(),
            "cpu_logical_cores": os.cpu_count(),
            "memory": self._memory_status(),
            "drives": self._drive_status(),
            "observed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }

    @staticmethod
    def _memory_status() -> dict[str, int] | None:
        if os.name != "nt":
            return None

        class MemoryStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", wintypes.DWORD),
                ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        value = MemoryStatusEx()
        value.dwLength = ctypes.sizeof(value)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(value)):
            raise WindowsToolError("Windows could not report memory status")
        return {
            "total_bytes": int(value.ullTotalPhys),
            "available_bytes": int(value.ullAvailPhys),
            "used_percent": int(value.dwMemoryLoad),
        }

    @staticmethod
    def _drive_status() -> list[dict[str, int | str]]:
        if os.name != "nt":
            return []
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        drives: list[dict[str, int | str]] = []
        for index, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
            if not bitmask & (1 << index):
                continue
            path = f"{letter}:\\"
            try:
                usage = shutil.disk_usage(path)
            except OSError:
                continue
            drives.append(
                {
                    "drive": f"{letter}:",
                    "total_bytes": usage.total,
                    "free_bytes": usage.free,
                    "used_percent": round((usage.total - usage.free) / usage.total * 100)
                    if usage.total
                    else 0,
                }
            )
        return drives

    @staticmethod
    def list_processes(limit: int = 30) -> list[ProcessInfo]:
        if os.name != "nt":
            raise WindowsToolError("Process listing is only supported on Windows")
        if not 1 <= limit <= 200:
            raise WindowsToolError("limit must be between 1 and 200")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            result = subprocess.run(
                ["tasklist.exe", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                encoding="cp866",
                errors="replace",
                timeout=10,
                check=False,
                creationflags=creationflags,
                shell=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise WindowsToolError(f"Could not list Windows processes: {exc}") from exc
        if result.returncode != 0:
            raise WindowsToolError("tasklist.exe returned an error")
        processes: list[ProcessInfo] = []
        for row in csv.reader(StringIO(result.stdout)):
            if len(row) < 5:
                continue
            try:
                pid = int(row[1])
            except ValueError:
                continue
            raw_memory = row[4].casefold()
            digits = re.sub(r"\D", "", raw_memory)
            amount = int(digits) if digits else 0
            if "m" in raw_memory or "мб" in raw_memory:
                amount *= 1024
            normalized_memory = f"{amount / 1024:.0f} МБ" if amount >= 1024 else f"{amount} КБ"
            processes.append(ProcessInfo(name=row[0], pid=pid, memory=normalized_memory))
        processes.sort(
            key=lambda process: int(re.sub(r"\D", "", process.memory) or 0)
            * (1024 if "МБ" in process.memory else 1),
            reverse=True,
        )
        return processes[:limit]

    @staticmethod
    def recent_event_errors(log: str = "System", limit: int = 10) -> list[WindowsEventError]:
        if os.name != "nt":
            raise WindowsToolError("Windows Event Log is only available on Windows")
        if log not in {"System", "Application"}:
            raise WindowsToolError("Only System and Application logs can be read")
        if not 1 <= limit <= 30:
            raise WindowsToolError("limit must be between 1 and 30")
        query = "*[System[(Level=1 or Level=2)]]"
        command = [
            "wevtutil.exe",
            "qe",
            log,
            f"/q:{query}",
            f"/c:{limit}",
            "/rd:true",
            "/f:xml",
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                timeout=20,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                shell=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise WindowsToolError(f"Could not read Windows event log: {exc}") from exc
        if result.returncode != 0:
            details = result.stderr.decode("cp866", errors="replace").strip()
            raise WindowsToolError(details or "wevtutil.exe returned an error")
        raw_xml = result.stdout
        if not raw_xml.strip():
            return []
        try:
            root = ET.fromstring(raw_xml)
        except ET.ParseError:
            try:
                root = ET.fromstring(b"<Events>" + raw_xml + b"</Events>")
            except ET.ParseError as exc:
                raise WindowsToolError("Windows returned malformed event-log XML") from exc
        result_items: list[WindowsEventError] = []
        events = [root] if root.tag.endswith("Event") else list(root.iter())
        for event in events:
            if not event.tag.endswith("Event"):
                continue
            event_id = provider = event_time = "unknown"
            message_parts: list[str] = []
            for node in event.iter():
                tag = node.tag.rsplit("}", 1)[-1]
                if tag == "EventID" and node.text:
                    event_id = node.text
                elif tag == "Provider":
                    provider = node.attrib.get("Name", provider)
                elif tag == "TimeCreated":
                    event_time = node.attrib.get("SystemTime", event_time)
                elif tag in {"Data", "Message"} and node.text:
                    message_parts.append(node.text.strip())
            result_items.append(
                WindowsEventError(
                    log=log,
                    event_id=event_id,
                    provider=provider,
                    time=event_time,
                    message="; ".join(message_parts)[:1000],
                )
            )
        return result_items[:limit]

    @staticmethod
    def service_status(name: str) -> dict[str, str]:
        service = ALLOWED_SERVICES.get(name)
        if service is None:
            raise WindowsToolError("Only allowlisted Windows services can be inspected")
        if os.name != "nt":
            raise WindowsToolError("Service inspection is only supported on Windows")
        powershell = Path(os.environ.get("WINDIR", r"C:\Windows")) / (
            "System32/WindowsPowerShell/v1.0/powershell.exe"
        )
        script = (
            f"$s=Get-Service -Name '{service}' -ErrorAction Stop; "
            "Write-Output ($s.Name + '|' + $s.Status)"
        )
        try:
            result = subprocess.run(
                [
                    str(powershell),
                    "-NoLogo",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    script,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                shell=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise WindowsToolError(f"Could not inspect service {service}") from exc
        if result.returncode != 0:
            details = result.stderr.strip().splitlines()
            raise WindowsToolError(details[-1][:180] if details else "PowerShell service query failed")
        parts = result.stdout.strip().split("|", 1)
        if len(parts) != 2:
            raise WindowsToolError("PowerShell returned an invalid service status")
        return {"name": parts[0].strip(), "status": parts[1].strip()}

    @staticmethod
    def jarvis_health() -> dict[str, object]:
        ollama_url = os.getenv("JARVIS_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
        model = os.getenv("JARVIS_MODEL", "qwen3:8b")
        if not re.fullmatch(r"https?://(?:127\.0\.0\.1|localhost)(?::\d+)?", ollama_url):
            raise WindowsToolError("Ollama health check is restricted to localhost")
        result: dict[str, object] = {
            "ollama": {"reachable": False, "model": model, "installed": False, "loaded": False},
            "microphone": {"available": False, "name": None},
            "voice_models": {},
            "memory_database": False,
        }
        try:
            with urlopen(f"{ollama_url}/api/tags", timeout=2) as response:
                tags = json.loads(response.read().decode("utf-8"))
            models = {item.get("name") for item in tags.get("models", [])}
            ollama_info = result["ollama"]
            ollama_info.update(  # type: ignore[union-attr]
                reachable=True,
                installed=model in models or any(
                    isinstance(item, str) and item.split(":", 1)[0] == model.split(":", 1)[0]
                    for item in models
                ),
            )
            with urlopen(f"{ollama_url}/api/ps", timeout=2) as response:
                running = json.loads(response.read().decode("utf-8"))
            loaded_names = {item.get("name") for item in running.get("models", [])}
            ollama_info["loaded"] = model in loaded_names  # type: ignore[index]
        except (OSError, URLError, ValueError, json.JSONDecodeError):
            pass

        voice_root = Path(os.getenv("JARVIS_VOICE_MODELS_DIR", r"D:\JARVIS\models\voice"))
        result["voice_models"] = {
            "wake_word": (voice_root / "wake-ru" / "am").is_dir(),
            "whisper": (voice_root / "whisper").exists(),
            "xtts": (voice_root / "xtts").exists(),
        }
        database_path = Path(
            os.getenv("JARVIS_MEMORY_DB", str(Path(__file__).resolve().parents[3] / "data" / "jarvis.sqlite3"))
        )
        result["memory_database"] = database_path.is_file()
        try:
            import sounddevice as sd

            selected = os.getenv("JARVIS_VOICE_DEVICE", "").strip()
            inputs = [
                (index, device["name"])
                for index, device in enumerate(sd.query_devices())
                if device["max_input_channels"] > 0
            ]
            match = next(
                ((index, name) for index, name in inputs if selected.casefold() in name.casefold()),
                None,
            ) if selected else None
            if match is None:
                default_index = sd.default.device[0]
                match = next(((index, name) for index, name in inputs if index == default_index), None)
            result["microphone"] = {
                "available": match is not None,
                "name": match[1] if match else None,
            }
        except (ImportError, OSError, RuntimeError):
            pass
        return result

    @staticmethod
    def find_windows(name: str) -> list[WindowInfo]:
        if os.name != "nt":
            raise WindowsToolError("Window inspection is only supported on Windows")
        needle = re.sub(r"[^a-zа-яё0-9]", "", name.casefold())
        if not needle:
            raise WindowsToolError("window name must not be empty")
        matches: list[WindowInfo] = []
        user32 = ctypes.windll.user32
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def visit(hwnd: int, _: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            buffer = ctypes.create_unicode_buffer(512)
            length = user32.GetWindowTextW(hwnd, buffer, len(buffer))
            if length <= 0:
                return True
            normalized_title = re.sub(r"[^a-zа-яё0-9]", "", buffer.value.casefold())
            if needle in normalized_title:
                process_id = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
                matches.append(WindowInfo(hwnd=int(hwnd), pid=int(process_id.value), title=buffer.value))
            return True

        callback = callback_type(visit)
        user32.EnumWindows(callback, 0)
        return matches

    @staticmethod
    def close_window(hwnd: int, expected_pid: int) -> None:
        if os.name != "nt":
            raise WindowsToolError("Window closing is only supported on Windows")
        user32 = ctypes.windll.user32
        if not user32.IsWindow(hwnd):
            raise WindowsToolError("The window is no longer open")
        process_id = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
        if process_id.value != expected_pid:
            raise WindowsToolError("The window changed before confirmation; nothing was closed")
        if not user32.PostMessageW(hwnd, 0x0010, 0, 0):  # WM_CLOSE
            raise WindowsToolError("Windows did not accept the close request")

    @staticmethod
    def set_window_state(hwnd: int, expected_pid: int, state: str) -> None:
        if os.name != "nt":
            raise WindowsToolError("Window management is only supported on Windows")
        show_command = {"minimize": 6, "maximize": 3, "restore": 9}.get(state)
        if show_command is None:
            raise WindowsToolError("Unsupported window state")
        user32 = ctypes.windll.user32
        if not user32.IsWindow(hwnd):
            raise WindowsToolError("The window is no longer open")
        process_id = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
        if process_id.value != expected_pid:
            raise WindowsToolError("The window changed; no action was taken")
        user32.ShowWindow(hwnd, show_command)

    def list_directory(self, path: str, limit: int = 100) -> list[DirectoryEntry]:
        if not 1 <= limit <= MAX_DIRECTORY_ITEMS:
            raise WindowsToolError(f"limit must be between 1 and {MAX_DIRECTORY_ITEMS}")
        directory = self._resolve_allowed(path)
        if not directory.is_dir():
            raise WindowsToolError("The requested path is not a directory")
        try:
            children = sorted(directory.iterdir(), key=lambda child: (not child.is_dir(), child.name.casefold()))
            result = []
            for child in children[:limit]:
                stat = child.stat()
                result.append(
                    DirectoryEntry(
                        name=child.name,
                        path=str(child),
                        kind="directory" if child.is_dir() else "file",
                        size_bytes=None if child.is_dir() else stat.st_size,
                        modified_at=datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(
                            timespec="seconds"
                        ),
                    )
                )
            return result
        except OSError as exc:
            raise WindowsToolError(f"Could not list directory: {exc}") from exc

    def read_text_file(self, path: str) -> dict[str, str | int]:
        file_path = self._resolve_allowed(path)
        if not file_path.is_file():
            raise WindowsToolError("The requested path is not a file")
        try:
            size = file_path.stat().st_size
            if size > MAX_TEXT_FILE_BYTES:
                raise WindowsToolError(
                    f"File is larger than the {MAX_TEXT_FILE_BYTES}-byte read limit"
                )
            raw = file_path.read_bytes()
        except OSError as exc:
            raise WindowsToolError(f"Could not read file: {exc}") from exc
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                content = raw.decode("cp1251")
            except UnicodeDecodeError as exc:
                raise WindowsToolError("File is not readable UTF-8 or Windows-1251 text") from exc
        return {"path": str(file_path), "size_bytes": size, "content": content}

    def validate_new_text_file(self, path: str, content: str) -> dict[str, str | int]:
        """Validate a new source/document file without creating or overwriting it."""
        if not isinstance(content, str):
            raise WindowsToolError("content must be a string")
        requested = Path(path).expanduser()
        if requested.name in {"", ".", ".."} or requested.suffix.casefold() not in EDITABLE_TEXT_SUFFIXES:
            raise WindowsToolError("This file extension or name is not supported for project file creation")
        parent = self._resolve_allowed(str(requested.parent))
        if not parent.is_dir():
            raise WindowsToolError("The parent path is not a directory")
        target = parent / requested.name
        if target.exists():
            raise WindowsToolError("The file already exists; it was not changed")
        new_size = len(content.encode("utf-8"))
        if new_size > MAX_TEXT_FILE_BYTES:
            raise WindowsToolError(f"New files are limited to {MAX_TEXT_FILE_BYTES} bytes")
        return {"path": str(target), "new_size_bytes": new_size}

    def create_text_file(self, path: str, content: str) -> dict[str, str | int]:
        """Atomically create a new allowed source/document file without overwriting."""
        details = self.validate_new_text_file(path, content)
        target = Path(details["path"])
        created = False
        try:
            with target.open("x", encoding="utf-8", newline="") as stream:
                created = True
                stream.write(content)
        except FileExistsError as exc:
            raise WindowsToolError("The file already exists; it was not changed") from exc
        except OSError as exc:
            if created:
                target.unlink(missing_ok=True)
            raise WindowsToolError(f"Could not create project file: {exc}") from exc
        return {"path": str(target), "size_bytes": details["new_size_bytes"]}

    def create_text_draft(self, path: str, content: str) -> dict[str, str | int]:
        """Create a new Markdown/text draft without replacing any existing file."""
        if not isinstance(content, str):
            raise WindowsToolError("content must be a string")
        encoded = content.encode("utf-8")
        if len(encoded) > MAX_TEXT_FILE_BYTES:
            raise WindowsToolError(
                f"Draft is larger than the {MAX_TEXT_FILE_BYTES}-byte write limit"
            )
        requested = Path(path).expanduser()
        if requested.suffix.casefold() not in {".txt", ".md"}:
            raise WindowsToolError("Only new .txt and .md drafts can be created")
        parent = self._resolve_allowed(str(requested.parent))
        if not parent.is_dir():
            raise WindowsToolError("The parent path is not a directory")
        target = parent / requested.name
        try:
            with target.open("x", encoding="utf-8", newline="") as stream:
                stream.write(content)
        except FileExistsError as exc:
            raise WindowsToolError("The file already exists; it was not changed") from exc
        except OSError as exc:
            raise WindowsToolError(f"Could not create draft: {exc}") from exc
        return {"path": str(target), "size_bytes": len(encoded)}

    def validate_text_edit(self, path: str, content: str) -> dict[str, str | int]:
        target = self._resolve_allowed(path)
        if not target.is_file() or target.suffix.casefold() not in EDITABLE_TEXT_SUFFIXES:
            raise WindowsToolError("This file type is not supported for text editing")
        try:
            old_size = target.stat().st_size
        except OSError as exc:
            raise WindowsToolError(f"Could not inspect file: {exc}") from exc
        new_size = len(content.encode("utf-8"))
        if old_size > MAX_TEXT_FILE_BYTES or new_size > MAX_TEXT_FILE_BYTES:
            raise WindowsToolError(f"Edited files are limited to {MAX_TEXT_FILE_BYTES} bytes")
        return {"path": str(target), "old_size_bytes": old_size, "new_size_bytes": new_size}

    def replace_text_file(
        self,
        path: str,
        content: str,
        expected_size: int | None = None,
        expected_modified_ns: int | None = None,
    ) -> dict[str, str | int]:
        details = self.validate_text_edit(path, content)
        target = Path(details["path"])
        if expected_size is not None or expected_modified_ns is not None:
            stat = target.stat()
            if stat.st_size != expected_size or stat.st_mtime_ns != expected_modified_ns:
                raise WindowsToolError("The file changed after confirmation was requested; nothing was written")
        temporary = target.with_name(f".{target.name}.jarvis-tmp")
        try:
            with temporary.open("x", encoding="utf-8", newline="") as stream:
                stream.write(content)
            os.replace(temporary, target)
        except FileExistsError as exc:
            raise WindowsToolError("A temporary edit file already exists") from exc
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            raise WindowsToolError(f"Could not replace file: {exc}") from exc
        return {"path": str(target), "size_bytes": details["new_size_bytes"]}

    def inspect_text_file_for_delete(self, path: str) -> dict[str, str | int]:
        target = self._resolve_allowed(path)
        if not target.is_file() or target.suffix.casefold() not in {".txt", ".md"}:
            raise WindowsToolError("Only one existing .txt or .md file can be deleted")
        try:
            stat = target.stat()
        except OSError as exc:
            raise WindowsToolError(f"Could not inspect file: {exc}") from exc
        return {"path": str(target), "size_bytes": stat.st_size, "modified_ns": stat.st_mtime_ns}

    def delete_text_file(self, path: str, expected_size: int, expected_modified_ns: int) -> None:
        details = self.inspect_text_file_for_delete(path)
        if details["size_bytes"] != expected_size or details["modified_ns"] != expected_modified_ns:
            raise WindowsToolError("The file changed after the request; nothing was deleted")
        try:
            Path(details["path"]).unlink()
        except OSError as exc:
            raise WindowsToolError(f"Could not delete file: {exc}") from exc

    def open_application(self, name: str) -> dict[str, str | int | None]:
        normalized = name.strip().casefold()
        if normalized == "браузер":
            if not webbrowser.open("about:blank", new=2):
                raise WindowsToolError("Windows did not confirm the default browser launch")
            return {"application": "default browser", "pid": None}
        if normalized == "мой компьютер":
            resolved = shutil.which("explorer.exe") or str(
                Path(os.environ.get("WINDIR", r"C:\Windows")) / "explorer.exe"
            )
            try:
                process = subprocess.Popen(
                    [resolved, "shell:MyComputerFolder"],
                    shell=False,
                    close_fds=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except OSError as exc:
                raise WindowsToolError(f"Could not open This PC: {exc}") from exc
            return {"application": "This PC", "pid": process.pid}
        if normalized == "edge":
            candidates = [
                Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
                / "Microsoft/Edge/Application/msedge.exe",
                Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
                / "Microsoft/Edge/Application/msedge.exe",
                Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
                / "Microsoft/Edge/Application/msedge.exe",
            ]
            resolved = shutil.which("msedge.exe") or next(
                (str(candidate) for candidate in candidates if candidate.is_file()), None
            )
            if not resolved:
                raise WindowsToolError("Microsoft Edge was not found in its standard locations")
            try:
                process = subprocess.Popen(
                    [resolved],
                    shell=False,
                    close_fds=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except OSError as exc:
                raise WindowsToolError(f"Could not start Microsoft Edge: {exc}") from exc
            return {"application": "Microsoft Edge", "pid": process.pid}
        executable = APP_ALIASES.get(normalized)
        if executable is None:
            return self.open_target(name)
        resolved = shutil.which(executable)
        if not resolved:
            raise WindowsToolError(f"Application was not found: {executable}")
        try:
            process = subprocess.Popen(
                [resolved],
                shell=False,
                close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            raise WindowsToolError(f"Could not start {executable}: {exc}") from exc
        return {"application": executable, "pid": process.pid}

    @staticmethod
    def open_url(address: str) -> dict[str, str | None]:
        from urllib.parse import urlsplit

        parsed = urlsplit(address)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise WindowsToolError("Only explicit HTTP(S) addresses can be opened")
        if parsed.username or parsed.password or parsed.fragment:
            raise WindowsToolError("Address credentials and fragments are not accepted")
        WindowsTools._shell_open(address)
        return {"url": address}

    def open_target(self, target: str) -> dict[str, str | int | None]:
        """Open an explicitly requested app, file, folder, or URL through Windows Shell."""
        normalized = target.strip().strip('"')
        if not normalized:
            raise WindowsToolError("No application, file, folder, or address was specified")
        if normalized.casefold() in {"shell:personal", "shell:downloads", "shell:desktop"}:
            self._shell_open(normalized)
            return {"target": normalized, "kind": "directory", "pid": None}
        if re.fullmatch(r"https?://[^\s]+", normalized, re.IGNORECASE):
            result = self.open_url(normalized)
            return {"target": result["url"], "kind": "url", "pid": None}
        if re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s]*)?", normalized, re.IGNORECASE):
            result = self.open_url("https://" + normalized)
            return {"target": result["url"], "kind": "url", "pid": None}

        path = Path(normalized).expanduser()
        if path.exists():
            resolved = self._resolve_allowed(str(path))
            self._shell_open(str(resolved))
            return {
                "target": str(resolved),
                "kind": "directory" if resolved.is_dir() else "file",
                "pid": None,
            }

        app_shortcut = self._find_start_menu_shortcut(normalized)
        if app_shortcut is None:
            raise WindowsToolError(f"No installed application or allowed file found for: {normalized}")
        self._shell_open(str(app_shortcut))
        return {"target": str(app_shortcut.stem), "kind": "application", "pid": None}

    @staticmethod
    def _shell_open(target: str) -> None:
        if os.name != "nt":
            raise WindowsToolError("Windows Shell launch is only available on Windows")
        try:
            result = ctypes.windll.shell32.ShellExecuteW(
                None, "open", target, None, None, 1
            )
        except OSError as exc:
            raise WindowsToolError(f"Windows could not open {target}: {exc}") from exc
        if result <= 32:
            raise WindowsToolError(f"Windows rejected the open request for {target} (code {result})")

    @staticmethod
    def _find_start_menu_shortcut(target: str) -> Path | None:
        normalize = lambda value: re.sub(r"[^a-zа-яё0-9]", "", value.casefold())
        wanted = normalize(target.removesuffix(".lnk"))
        variants = {wanted}
        for prefix in ("microsoft", "google", "adobe"):
            if wanted.startswith(prefix) and len(wanted) > len(prefix):
                variants.add(wanted[len(prefix) :])
        roots = [
            Path(os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming")))
            / "Microsoft/Windows/Start Menu/Programs",
            Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
            / "Microsoft/Windows/Start Menu/Programs",
        ]
        matches: list[Path] = []
        for root in roots:
            if not root.is_dir():
                continue
            try:
                for shortcut in root.rglob("*.lnk"):
                    if normalize(shortcut.stem) in variants:
                        matches.append(shortcut)
            except OSError:
                continue
        return matches[0] if len(matches) == 1 else None

    def _resolve_allowed(self, value: str) -> Path:
        if not isinstance(value, str) or not value.strip():
            raise WindowsToolError("path must be a non-empty string")
        try:
            target = Path(value).expanduser().resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise WindowsToolError("The requested path does not exist") from exc
        if not any(target == root or root in target.parents for root in self.allowed_roots):
            raise WindowsToolError("The requested path is outside configured allowed roots")
        return target

    def run_project_check(self, path: str, check: str, timeout: int = 180) -> dict[str, object]:
        """Run one fixed, read-only quality check inside an allowed Python project."""
        commands = {
            "ruff": [os.sys.executable, "-m", "ruff", "check", "src", "tests"],
            "unittest": [os.sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
            "pytest": [os.sys.executable, "-m", "pytest", "-q"],
        }
        if check not in commands:
            raise WindowsToolError("Unsupported project check")
        if not isinstance(timeout, int) or isinstance(timeout, bool) or not 1 <= timeout <= 300:
            raise WindowsToolError("timeout must be between 1 and 300 seconds")
        root = self._resolve_allowed(path)
        if not root.is_dir() or not (root / "pyproject.toml").is_file() or not (
            root / "src" / "jarvis"
        ).is_dir():
            raise WindowsToolError("The path is not a recognized BoboAI Python project root")
        started = time.perf_counter()
        command = subprocess.list2cmdline(commands[check])
        try:
            result = subprocess.run(
                commands[check],
                cwd=root,
                shell=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout or ""
            stderr = exc.stderr or ""
            if isinstance(stdout, bytes):
                stdout = stdout.decode("utf-8", errors="replace")
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", errors="replace")
            return {
                "check": check, "status": "timeout", "return_code": None,
                "stdout": stdout[-12000:], "stderr": stderr[-12000:],
                "timeout_seconds": timeout, "path": str(root),
                "command": command,
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        except OSError as exc:
            raise WindowsToolError(f"Could not start project check: {exc}") from exc
        return {
            "check": check,
            "status": "passed" if result.returncode == 0 else "failed",
            "return_code": result.returncode,
            "stdout": result.stdout[-12000:],
            "stderr": result.stderr[-12000:],
            "timeout_seconds": timeout,
            "path": str(root),
            "command": command,
            "duration_ms": int((time.perf_counter() - started) * 1000),
        }

    def resolve_allowed_path(self, value: str) -> Path:
        """Resolve one existing path within the configured user roots."""
        return self._resolve_allowed(value)


def as_json(value: ProcessInfo | DirectoryEntry) -> dict[str, object]:
    return asdict(value)
