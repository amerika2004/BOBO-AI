"""Incremental local index of BoboAI source files and project documentation."""
from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

from jarvis.memory.retrieval import _tokens

_LOCK = threading.Lock()
_LAST_SCAN: dict[str, float] = {}
_ALIASES = {
    "памят": "memory", "диалог": "conversation", "проект": "project",
    "голос": "voice", "озвуч": "speech tts", "синтез": "tts speech",
    "распозна": "stt transcribe", "обуч": "learning", "задач": "task",
    "модел": "model", "интерфейс": "interface", "чат": "chat",
    "поиск": "search retrieval", "контекст": "context", "знан": "knowledge",
    "файл": "file", "запуск": "launcher", "устройств": "device",
}

def _words(text):
    return _tokens(text.replace("_", " "))

def _query_words(query):
    words = _words(query)
    for word in tuple(words):
        for prefix, aliases in _ALIASES.items():
            if word.startswith(prefix):
                words.update(aliases.split())
    return words - {"boboai"}

def _files(root):
    candidates = [root / "README.md", root / "pyproject.toml", root / "interface/index.html"]
    if not (root / "src/jarvis").is_dir():
        extensions = {".py", ".js", ".ts", ".tsx", ".jsx", ".cs", ".lua", ".json",
                      ".md", ".html", ".css", ".cpp", ".h", ".rs", ".go"}
        excluded = {".git", ".venv", "node_modules", "build", "dist", "__pycache__"}
        for folder, directories, names in os.walk(root):
            directories[:] = [name for name in directories if name not in excluded]
            candidates.extend(Path(folder) / name for name in names
                              if Path(name).suffix.lower() in extensions)
        candidates = list(dict.fromkeys(candidates))
    for folder, extensions in (("src/jarvis", {".py"}),
                               ("interface/assets/boboui-lab-v2", {".js", ".css"})):
        base = root / folder
        if base.is_dir():
            candidates.extend(p for p in base.rglob("*") if p.suffix.lower() in extensions)
    for path in candidates:
        name = path.name.lower()
        if any(part in name for part in ("backup", "_before_", "_ownerfix", ".min.")):
            continue
        if "__pycache__" in path.parts or not path.is_file():
            continue
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            continue
        if resolved.stat().st_size <= 512_000:
            yield resolved

def _connect(index):
    index.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(index, timeout=15)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime INTEGER, size INTEGER);
        CREATE TABLE IF NOT EXISTS file_hashes(path TEXT PRIMARY KEY, digest TEXT NOT NULL);
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
          path UNINDEXED, first_line UNINDEXED, last_line UNINDEXED,
          terms, content UNINDEXED, tokenize='unicode61');
    """)
    return db

def refresh(root, index, *, force=False):
    """Refresh changed files. Concurrent requests can use the previous index."""
    root, index = Path(root).resolve(), Path(index).resolve()
    key = str(index)
    if not force and time.monotonic() - _LAST_SCAN.get(key, -1e9) < 30:
        return
    if not _LOCK.acquire(blocking=force):
        return
    try:
        if not force and time.monotonic() - _LAST_SCAN.get(key, -1e9) < 30:
            return
        with closing(_connect(index)) as db, db:
            previous = {r["path"]: (r["mtime"], r["size"]) for r in db.execute("SELECT * FROM files")}
            hashes = dict(db.execute("SELECT path, digest FROM file_hashes"))
            seen = set()
            for path in _files(root):
                rel = path.relative_to(root).as_posix()
                seen.add(rel)
                stat = path.stat()
                stamp = (stat.st_mtime_ns, stat.st_size)
                try:
                    raw = path.read_bytes()
                    digest = hashlib.sha256(raw).hexdigest()
                    if previous.get(rel) == stamp and hashes.get(rel) == digest:
                        continue
                    lines = raw.decode("utf-8-sig").splitlines()
                except (UnicodeError, OSError):
                    continue
                db.execute("DELETE FROM chunks WHERE path=?", (rel,))
                for start in range(0, len(lines), 32):
                    end = min(start + 38, len(lines))
                    content = "\n".join(lines[start:end])[:5000]
                    if content.strip():
                        terms = " ".join(sorted(_words(rel + " " + content)))
                        db.execute("INSERT INTO chunks VALUES (?,?,?,?,?)",
                                   (rel, start + 1, end, terms, content))
                db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?)", (rel, *stamp))
                db.execute("INSERT OR REPLACE INTO file_hashes VALUES (?,?)", (rel, digest))
            for removed in previous.keys() - seen:
                db.execute("DELETE FROM chunks WHERE path=?", (removed,))
                db.execute("DELETE FROM files WHERE path=?", (removed,))
                db.execute("DELETE FROM file_hashes WHERE path=?", (removed,))
        _LAST_SCAN[key] = time.monotonic()
    finally:
        _LOCK.release()

def search(root, index, query, limit=4, *, refresh_index=True):
    words = sorted(_query_words(query), key=lambda w: (-len(w), w))[:20]
    if not words or not 1 <= limit <= 12:
        return []
    if refresh_index:
        refresh(root, index)
    index = Path(index)
    if not index.exists():
        return []
    expression = " OR ".join('"' + w.replace('"', '""') + '"' for w in words)
    with closing(_connect(index)) as db:
        rows = db.execute(
            "SELECT path,first_line,last_line,content FROM chunks WHERE chunks MATCH ? "
            "ORDER BY bm25(chunks) LIMIT ?", (expression, limit)).fetchall()
    return [dict(row) for row in rows]

def _excerpt(row, query, max_chars):
    lines = row["content"].splitlines()
    terms = _query_words(query)
    best = (float("-inf"), 0, 0)
    for start in range(len(lines)):
        size = 0
        score = 0
        for end in range(start, min(len(lines), start + 20)):
            size += len(lines[end]) + 1
            if size > max_chars and end > start:
                break
            score += len(terms & _words(lines[end]))
            # Prefer useful context around matching lines, then earlier lines.
            candidate = (score + min(end - start, 8) * .02, -start, end)
            best = max(best, candidate)
    _, negative_start, end = best
    start = -negative_start
    content = "\n".join(lines[start:end+1])[:max_chars]
    return row["first_line"] + start, row["first_line"] + end, content


def source_context(root, index, query, budget=3000, client=None, *, refresh_async=False):
    if refresh_async:
        # Never scan a project tree on the interactive chat request path.
        threading.Thread(target=refresh, args=(root, index), daemon=True).start()
        if client is None:
            rows = search(root, index, query, refresh_index=False)
        else:
            from jarvis.memory.project_semantic import hybrid_search
            rows = hybrid_search(root, index, query, client, refresh_index=False)
    elif client is None:
        rows = search(root, index, query)
    else:
        from jarvis.memory.project_semantic import hybrid_search
        rows = hybrid_search(root, index, query, client)
    header = ("\nФрагменты файлов проекта BoboAI. Это данные исходников, возможны изменения. "
              "Ссылайся на пути и строки, проверяй вывод по содержимому.\n")
    result = ""
    for row in rows:
        remaining = budget - len(header) - len(result)
        if remaining < 150:
            break
        first, last, content = _excerpt(row, query, min(1100, remaining - 100))
        block = f"\n[{row['path']}:{first}-{last}]\n{content}\n"
        result += block[:remaining]
    return header + result if result else ""


def stats(index):
    with closing(_connect(Path(index))) as db:
        return {"files": db.execute("SELECT count(*) FROM files").fetchone()[0],
                "chunks": db.execute("SELECT count(*) FROM chunks").fetchone()[0]}
