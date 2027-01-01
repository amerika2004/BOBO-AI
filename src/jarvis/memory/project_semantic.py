"""Background embeddings and hybrid retrieval for local project files."""
from __future__ import annotations

import hashlib
import math
import sqlite3
import struct
import threading
import time
from collections import OrderedDict
from contextlib import closing
from pathlib import Path

from jarvis.memory.project_index import _connect, search
from jarvis.memory.semantic import _cosine, _valid

_LOCK = threading.Lock()
_RUNNING = set()
_RETRY = {}
_QUERIES = OrderedDict()


def _fingerprint(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _pack(vector):
    return struct.pack(f"<{len(vector)}f", *vector)


def _unpack(blob):
    if not blob or len(blob) % 4 or len(blob) > 32768:
        return []
    vector = list(struct.unpack(f"<{len(blob)//4}f", blob))
    return vector if _valid(vector) else []


def _database(index):
    db = _connect(Path(index))
    db.execute("""CREATE TABLE IF NOT EXISTS chunk_vectors (
        path TEXT NOT NULL, first_line INTEGER NOT NULL, model TEXT NOT NULL,
        fingerprint TEXT NOT NULL, vector BLOB NOT NULL,
        PRIMARY KEY(path, first_line, model))""")
    return db


def _build(index, client, model, key):
    try:
        with closing(_database(index)) as db:
            rows = db.execute("SELECT path,first_line,content FROM chunks").fetchall()
            cached = {(r["path"], r["first_line"]): r["fingerprint"] for r in db.execute(
                "SELECT path,first_line,fingerprint FROM chunk_vectors WHERE model=?", (model,))}
        pending = []
        for row in rows:
            text = row["path"] + "\n" + row["content"]
            fingerprint = _fingerprint(text)
            if cached.get((row["path"], row["first_line"])) != fingerprint:
                pending.append((row["path"], row["first_line"], fingerprint, text[:6000]))
        for start in range(0, len(pending), 8):
            batch = pending[start:start+8]
            vectors = client.embed([r[3] for r in batch], timeout=60)
            if len(vectors) != len(batch) or not all(_valid(v) and len(v) <= 8192 for v in vectors):
                raise ValueError("Invalid project embeddings")
            with closing(_database(index)) as db, db:
                db.executemany("INSERT OR REPLACE INTO chunk_vectors VALUES (?,?,?,?,?)",
                    [(path, line, model, fingerprint, _pack(vector))
                     for (path, line, fingerprint, _), vector in zip(batch, vectors, strict=True)])
            time.sleep(.05)
        with closing(_database(index)) as db, db:
            db.execute("DELETE FROM chunk_vectors WHERE model=? AND NOT EXISTS "
                       "(SELECT 1 FROM chunks c WHERE c.path=chunk_vectors.path "
                       "AND c.first_line=chunk_vectors.first_line)", (model,))
    except (OSError, ValueError, RuntimeError, sqlite3.Error, OverflowError, struct.error):
        with _LOCK:
            _RETRY[key] = time.monotonic() + 120
    finally:
        with _LOCK:
            _RUNNING.discard(key)


def schedule(index, client):
    if client is None or not hasattr(client, "embed") or not Path(index).exists():
        return
    model = getattr(getattr(client, "settings", None), "embedding_model", None)
    if not model:
        return
    key = (str(Path(index).resolve()), model)
    with _LOCK:
        if key in _RUNNING or time.monotonic() < _RETRY.get(key, 0):
            return
        # Avoid launching a worker when the index is already current.
        with closing(_database(index)) as db:
            rows = db.execute("SELECT path,first_line,content FROM chunks").fetchall()
            cached = {(r["path"], r["first_line"]): r["fingerprint"] for r in db.execute(
                "SELECT path,first_line,fingerprint FROM chunk_vectors WHERE model=?", (model,))}
        if all(cached.get((r["path"], r["first_line"])) ==
               _fingerprint(r["path"] + "\n" + r["content"]) for r in rows):
            return
        _RUNNING.add(key)
    threading.Thread(target=_build, args=(index, client, model, key), daemon=True).start()


def _query_vector(client, model, query):
    key = (model, query[:2000])
    now = time.monotonic()
    with _LOCK:
        cached = _QUERIES.get(key)
        if cached and now - cached[0] < 300:
            _QUERIES.move_to_end(key)
            return cached[1]
    vectors = client.embed([key[1]], timeout=3)
    if not vectors or not _valid(vectors[0]):
        return []
    with _LOCK:
        _QUERIES[key] = (now, vectors[0])
        _QUERIES.move_to_end(key)
        while len(_QUERIES) > 128:
            _QUERIES.popitem(last=False)
    return vectors[0]


def hybrid_search(root, index, query, client=None, limit=4, *, refresh_index=True):
    lexical = search(root, index, query, max(limit, 8), refresh_index=refresh_index) if 1 <= limit <= 12 else []
    if not 1 <= limit <= 12:
        return []
    if client is None or not hasattr(client, "embed") or not Path(index).exists():
        return lexical[:limit]
    model = getattr(getattr(client, "settings", None), "embedding_model", None)
    if not model:
        return lexical[:limit]
    try:
        schedule(index, client)
        with closing(_database(index)) as db:
            rows = db.execute(
                "SELECT c.path,c.first_line,c.last_line,c.content,v.fingerprint,v.vector "
                "FROM chunks c JOIN chunk_vectors v ON c.path=v.path "
                "AND c.first_line=v.first_line WHERE v.model=?", (model,)).fetchall()
        if not rows:
            return lexical[:limit]
        vector = _query_vector(client, model, query)
        if not vector:
            return lexical[:limit]
        semantic = []
        for row in rows:
            if row["fingerprint"] != _fingerprint(row["path"] + "\n" + row["content"]):
                continue
            candidate = _unpack(row["vector"])
            if not candidate:
                continue
            score = _cosine(vector, candidate)
            if math.isfinite(score) and score >= .5:
                semantic.append((score, dict(row)))
        semantic.sort(key=lambda pair: pair[0], reverse=True)
        # Reciprocal rank fusion keeps exact identifiers useful alongside meaning.
        scores, results = {}, {}
        for ranking in (lexical, [r for _, r in semantic[:12]]):
            for rank, row in enumerate(ranking, 1):
                key = (row["path"], row["first_line"])
                scores[key] = scores.get(key, 0) + 1 / (60 + rank)
                results[key] = {k: row[k] for k in ("path", "first_line", "last_line", "content")}
        return [results[key] for key in sorted(scores, key=scores.get, reverse=True)[:limit]]
    except (OSError, ValueError, RuntimeError, sqlite3.Error, OverflowError, struct.error):
        return lexical[:limit]


def semantic_stats(index, model):
    key = (str(Path(index).resolve()), model)
    with closing(_database(index)) as db:
        rows = db.execute("SELECT path,first_line,content FROM chunks").fetchall()
        cached = {(r["path"], r["first_line"]): r["fingerprint"] for r in db.execute(
            "SELECT path,first_line,fingerprint FROM chunk_vectors WHERE model=?", (model,))}
    count = sum(cached.get((r["path"], r["first_line"])) ==
                _fingerprint(r["path"] + "\n" + r["content"]) for r in rows)
    with _LOCK:
        state = ("ready" if count == len(rows) else "indexing" if key in _RUNNING else
                 "unavailable" if time.monotonic() < _RETRY.get(key, 0) else "pending")
    return {"embedded": count, "total": len(rows), "state": state, "model": model}
