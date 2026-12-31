"""CMD lifecycle for BoboAI. Shared, pre-existing services are left running."""
from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "data" / "runtime"
MODULES = {"jarvis", "jarvis.launcher", "jarvis.voice", "jarvis.web_preview"}


def _same_path(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _module(args):
    try:
        index = args.index("-m")
        return args[index + 1], args[index + 2:]
    except (ValueError, IndexError):
        return "", []


def _is_app(args):
    name, rest = _module(args)
    return name in MODULES or (name == "jarvis.lifecycle" and rest[:1] == ["supervise"])


def _flag(pid, created):
    return RUNTIME / f"stop-{pid}-{int(created * 1000)}.flag"


def find_apps():
    current = psutil.Process()
    excluded = {current.pid, *(p.pid for p in current.parents())}
    found = []
    for proc in psutil.process_iter(["pid", "name", "cmdline", "cwd", "exe"]):
        try:
            info = proc.info
            if proc.pid in excluded or not info["name"] or not info["cwd"]:
                continue
            if info["name"].lower() not in {"python.exe", "pythonw.exe", "python", "python3"}:
                continue
            if not _same_path(info["cwd"], ROOT) or not _is_app(info["cmdline"] or []):
                continue
            exe = info["exe"] or ""
            if _same_path(exe, ROOT / ".venv/Scripts/python.exe") or _same_path(exe, sys._base_executable):
                found.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
    return found


def stop_all(dry_run=False):
    apps = find_apps()
    if dry_run:
        for proc in apps:
            print(f"BoboAI PID {proc.pid}")
        if not apps:
            print("No BoboAI processes found.")
        return True
    RUNTIME.mkdir(parents=True, exist_ok=True)
    flags = []
    for proc in apps:
        try:
            flag = _flag(proc.pid, proc.create_time())
            flag.touch()
            flags.append(flag)
        except (psutil.Error, OSError):
            pass
    _, remaining = psutil.wait_procs(apps, timeout=3)
    for proc in remaining:
        try:
            proc.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    _, alive = psutil.wait_procs(remaining, timeout=2)
    for proc in alive:
        try:
            proc.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    _, alive = psutil.wait_procs(alive, timeout=2)
    for flag in flags:
        flag.unlink(missing_ok=True)
    if alive:
        print("Still running: " + ", ".join(str(p.pid) for p in alive), flush=True)
        return False
    print("BoboAI stopped. Shared services were left untouched.", flush=True)
    return True


def watch_shutdown(server):
    RUNTIME.mkdir(parents=True, exist_ok=True)
    flag = _flag(os.getpid(), psutil.Process().create_time())
    import threading
    done = threading.Event()

    def watch():
        while not done.wait(0.25):
            if flag.exists():
                server.shutdown()
                return

    threading.Thread(target=watch, daemon=True).start()
    return done


def _service_running(name):
    for proc in psutil.process_iter(["name"]):
        try:
            if (proc.info["name"] or "").casefold() == name.casefold():
                return True
        except psutil.Error:
            pass
    return False


def _matching_caddy_pid(config: str) -> int | None:
    expected = os.path.normcase(os.path.normpath(config))
    found = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if (proc.info["name"] or "").casefold() != "caddy.exe":
                continue
            command = " ".join(proc.info["cmdline"] or [])
            normalized = os.path.normcase(os.path.normpath(command))
            if expected in normalized:
                found.append(proc.pid)
            else:
                raise RuntimeError("Обнаружен другой процесс Caddy с другой конфигурацией.")
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
    return found[0] if found else None


def _wait_for_caddy_ports(ports=(80, 443), timeout=30, process=None) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            return False
        ready = True
        for port in ports:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                    pass
            except OSError:
                ready = False
                break
        if ready:
            return True
        time.sleep(1)
    return False


def _start_caddy(job, logs: Path) -> None:
    executable = os.getenv("CADDY_EXE", r"C:\Caddy\caddy.exe")
    config = os.getenv("CADDY_CONFIG", r"C:\Caddy\Caddyfile")
    if not (Path(executable).is_file() and Path(config).is_file()):
        print("caddy.exe or Caddyfile unavailable; continuing without public reverse proxy.", flush=True)
        return
    existing_pid = _matching_caddy_pid(config)
    caddy_process = None
    if existing_pid is not None:
        print(f"caddy.exe: using existing matching process PID {existing_pid}.", flush=True)
    else:
        validation = subprocess.run(
            [executable, "validate", "--config", config, "--adapter", "caddyfile"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=20, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if validation.returncode != 0:
            details = (validation.stdout + "\n" + validation.stderr).strip()[-2000:]
            raise RuntimeError("Caddy configuration validation failed: " + details)
        with (logs / "caddy-launcher.log").open("ab") as log:
            caddy_process = job.spawn(
                [executable, "run", "--config", config],
                cwd=str(Path(executable).parent), stdin=subprocess.DEVNULL,
                stdout=log, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        print(f"caddy.exe: started for this session (PID {caddy_process.pid}).", flush=True)
    if not _wait_for_caddy_ports(process=caddy_process):
        raise RuntimeError("Caddy did not open both HTTP/HTTPS ports 80 and 443 within 30 seconds.")
    print("CADDY READY: HTTP 80 / HTTPS 443", flush=True)


def supervise(args):
    from jarvis.windows_job import WindowsJob
    if not stop_all():
        return 1
    RUNTIME.mkdir(parents=True, exist_ok=True)
    own_flag = _flag(os.getpid(), psutil.Process().create_time())
    job = WindowsJob()
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    try:
        ollama = shutil.which("ollama.exe")
        if _service_running("ollama.exe"):
            print("ollama.exe: using existing shared process.", flush=True)
        elif ollama:
            service_env = os.environ.copy()
            service_env.setdefault("OLLAMA_LOAD_TIMEOUT", "10m")
            with (logs / "ollama.exe-launcher.log").open("ab") as log:
                job.spawn([ollama, "serve"], cwd=ROOT, env=service_env,
                          stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            print("ollama.exe: started for this session.", flush=True)
        else:
            print("ollama.exe: unavailable; continuing.", flush=True)
        _start_caddy(job, logs)
        child = job.spawn([sys.executable, "-m", "jarvis.launcher", *args], cwd=ROOT)
        interrupted = False
        try:
            while child.poll() is None and not own_flag.exists():
                time.sleep(0.2)
        except KeyboardInterrupt:
            interrupted = True
        if child.poll() is None:
            # Request graceful shutdown of this session's API before closing the job.
            for proc in psutil.Process().children(recursive=True):
                try:
                    if _is_app(proc.cmdline()):
                        _flag(proc.pid, proc.create_time()).touch()
                except (psutil.Error, OSError):
                    pass
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        return 0 if interrupted or own_flag.exists() else (child.returncode or 0)
    finally:
        job.close()
        own_flag.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("stop", "status"):
        sub.add_parser(name)
    start = sub.add_parser("supervise")
    start.add_argument("--no-voice", action="store_true")
    args = parser.parse_args()
    if args.action == "supervise":
        raise SystemExit(supervise(["--no-voice"] if args.no_voice else []))
    if not stop_all(dry_run=args.action == "status"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
