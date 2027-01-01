"""Local vector cache and hybrid memory retrieval using the configured Ollama model."""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import threading
import time

_LOCK = threading.Lock()
_RUNNING = set()
_RETRY_AFTER = {}


def _fingerprint(item):
    text = f"{item.title}\n{item.content}\n{item.project or ''}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest(), text[:6000]


def _valid(vector):
    return isinstance(vector, list) and 0 < len(vector) <= 8192 and all(
        isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
        for x in vector
    )


def _cosine(a, b):
    if len(a) != len(b):
        return 0.0
    denom = math.sqrt(sum(x*x for x in a) * sum(x*x for x in b))
    return sum(x*y for x, y in zip(a, b, strict=True)) / denom if denom else 0.0


def _cognitive_fingerprint(item):
    text = chr(10).join((
        item["title"], item["content"], item.get("project") or "",
    ))
    return hashlib.sha256(text.encode("utf-8")).hexdigest(), text[:6000]


def _index_cognitive(memory, client, model, key, pending):
    indexed = 0
    try:
        for start in range(0, len(pending), 8):
            batch = pending[start:start + 8]
            vectors = client.embed([text for _, _, text in batch], timeout=15)
            dimensions = {len(vector) for vector in vectors if _valid(vector)}
            if (
                len(vectors) != len(batch)
                or not all(_valid(vector) for vector in vectors)
                or len(dimensions) != 1
            ):
                raise ValueError("Invalid cognitive embedding response")
            with memory._session() as db:
                for (candidate_id, fingerprint, _), vector in zip(
                    batch, vectors, strict=True
                ):
                    current = db.execute(
                        "SELECT title,content,project FROM cognitive_candidates "
                        "WHERE id=? AND owner_id=? AND state='promoted'",
                        (candidate_id, memory.owner_id),
                    ).fetchone()
                    if current is None or _cognitive_fingerprint(dict(current))[0] != fingerprint:
                        continue
                    db.execute(
                        "INSERT OR REPLACE INTO cognitive_candidate_vectors("
                        "owner_id,candidate_id,model,fingerprint,vector_json,dimension,updated_at"
                        ") VALUES (?,?,?,?,?,?,?)",
                        (memory.owner_id, candidate_id, model, fingerprint,
                         json.dumps(vector, separators=(",", ":"), allow_nan=False),
                         len(vector), memory._now()),
                    )
                    indexed += 1
    except (
        OSError, ValueError, RuntimeError, sqlite3.Error,
        TypeError, AttributeError, KeyError,
    ):
        with _LOCK:
            _RETRY_AFTER[key] = time.monotonic() + 300
        return 0
    finally:
        with _LOCK:
            _RUNNING.discard(key)
    return indexed


def index_cognitive_candidates(memory, client, *, project=None):
    """Synchronously build missing promoted-candidate vectors for offline use."""
    if not hasattr(client, "embed"):
        return 0
    model = getattr(getattr(client, "settings", None), "embedding_model", None)
    if not isinstance(model, str) or not model.strip():
        return 0
    with memory._session() as db:
        rows = db.execute(
            "SELECT id,title,content,project FROM cognitive_candidates "
            "WHERE owner_id=? AND state='promoted' "
            "AND (? IS NULL OR project IS NULL OR project=?) "
            "AND (valid_from IS NULL OR valid_from <= ?) "
            "AND (valid_until IS NULL OR valid_until > ?)",
            (memory.owner_id, project, project, memory._now(), memory._now()),
        ).fetchall()
        cached = {row["candidate_id"]: row["fingerprint"] for row in db.execute(
            "SELECT candidate_id,fingerprint FROM cognitive_candidate_vectors "
            "WHERE owner_id=? AND model=?", (memory.owner_id, model),
        )}
    pending = []
    for row in rows:
        item = dict(row)
        fingerprint, text = _cognitive_fingerprint(item)
        if cached.get(item["id"]) != fingerprint:
            pending.append((item["id"], fingerprint, text))
    key = ("cognitive", str(memory.path), memory.owner_id, model, project)
    with _LOCK:
        if key in _RUNNING:
            return 0
        _RUNNING.add(key)
    return _index_cognitive(memory, client, model, key, pending)


def cognitive_semantic_scores(memory, client, query, *, project=None):
    """Return owner/project-scoped cosine scores and refresh missing vectors asynchronously."""
    if not isinstance(query, str) or not query.strip() or not hasattr(client, "embed"):
        return {}
    model = getattr(getattr(client, "settings", None), "embedding_model", None)
    if not isinstance(model, str) or not model.strip():
        return {}
    try:
        with memory._session() as db:
            candidates = db.execute(
                "SELECT id,title,content,project FROM cognitive_candidates "
                "WHERE owner_id=? AND state='promoted' "
                "AND (? IS NULL OR project IS NULL OR project=?) "
                "AND (valid_from IS NULL OR valid_from <= ?) "
                "AND (valid_until IS NULL OR valid_until > ?)",
                (memory.owner_id, project, project, memory._now(), memory._now()),
            ).fetchall()
            cached_rows = db.execute(
                "SELECT candidate_id,fingerprint,vector_json,dimension "
                "FROM cognitive_candidate_vectors WHERE owner_id=? AND model=?",
                (memory.owner_id, model),
            ).fetchall()
    except sqlite3.Error:
        return {}
    fingerprints = {}
    texts = {}
    for row in candidates:
        fingerprint, text = _cognitive_fingerprint(dict(row))
        fingerprints[row["id"]] = fingerprint
        texts[row["id"]] = text
    valid = {}
    for row in cached_rows:
        if fingerprints.get(row["candidate_id"]) != row['fingerprint']:
            continue
        try:
            vector = json.loads(row['vector_json'])
        except (TypeError, json.JSONDecodeError):
            continue
        if _valid(vector) and len(vector) == row['dimension']:
            valid[row["candidate_id"]] = vector
    pending = [
        (candidate_id, fingerprint, texts[candidate_id])
        for candidate_id, fingerprint in fingerprints.items()
        if candidate_id not in valid
    ]
    key = ("cognitive", str(memory.path), memory.owner_id, model, project)
    start_index = False
    with _LOCK:
        if (pending and key not in _RUNNING
                and time.monotonic() >= _RETRY_AFTER.get(key, 0)):
            _RUNNING.add(key)
            start_index = True
    if start_index:
        threading.Thread(
            target=_index_cognitive,
            args=(memory, client, model, key, pending),
            daemon=True,
        ).start()
    if not valid:
        return {}
    try:
        query_vectors = client.embed([query[:2000]], timeout=15)
        if not query_vectors or not _valid(query_vectors[0]):
            return {}
        query_vector = query_vectors[0]
        return {
            candidate_id: _cosine(query_vector, vector)
            for candidate_id, vector in valid.items()
            if len(vector) == len(query_vector)
        }
    except (
        OSError, ValueError, RuntimeError, TypeError, AttributeError, KeyError,
    ):
        return {}


def _cache(store):
    with store._session() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS memory_vectors (
            memory_id INTEGER NOT NULL, model TEXT NOT NULL, fingerprint TEXT NOT NULL,
            vector TEXT NOT NULL, PRIMARY KEY(memory_id, model),
            FOREIGN KEY(memory_id) REFERENCES memories(id) ON DELETE CASCADE)""")
    return store


def _index(store, client, model, key):
    try:
        items = list(store.iter_memories())
        with store._session() as db:
            cached = {r["memory_id"]: r["fingerprint"] for r in db.execute(
                "SELECT v.memory_id, v.fingerprint FROM memory_vectors v "
                "JOIN memories m ON m.id=v.memory_id WHERE m.owner_id IS ? AND v.model=?",
                (store.owner_id, model))}
        pending = [(i, *_fingerprint(i)) for i in items
                   if cached.get(i.id) != _fingerprint(i)[0]]
        for start in range(0, len(pending), 8):
            batch = pending[start:start+8]
            vectors = client.embed([text for _, _, text in batch])
            if len(vectors) != len(batch) or not all(_valid(v) for v in vectors):
                raise ValueError("Invalid embedding response")
            with store._session() as db:
                for (item, fingerprint, _), vector in zip(batch, vectors, strict=True):
                    db.execute(
                        "INSERT OR REPLACE INTO memory_vectors(memory_id,model,fingerprint,vector) "
                        "SELECT id,?,?,? FROM memories WHERE id=? AND owner_id IS ?",
                        (model, fingerprint, json.dumps(vector), item.id, store.owner_id))
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        with _LOCK:
            _RETRY_AFTER[key] = time.monotonic() + 300
    finally:
        with _LOCK:
            _RUNNING.discard(key)


def semantic_scores(store, client, query):
    """Return available cosine scores and refresh missing vectors in the background."""
    if not query.strip() or not hasattr(client, "embed"):
        return {}
    model = client.settings.embedding_model
    key = (str(store.path), store.owner_id, model)
    _cache(store)
    items = {item.id: item for item in store.iter_memories()}
    if not items:
        return {}
    with store._session() as db:
        rows = db.execute(
            "SELECT v.memory_id,v.fingerprint,v.vector FROM memory_vectors v "
            "JOIN memories m ON m.id=v.memory_id WHERE m.owner_id IS ? AND v.model=?",
            (store.owner_id, model)).fetchall()
    valid = {}
    for row in rows:
        item = items.get(row["memory_id"])
        if item and _fingerprint(item)[0] == row["fingerprint"]:
            vector = json.loads(row["vector"])
            if _valid(vector):
                valid[item.id] = vector
    start_index = False
    with _LOCK:
        if len(valid) < len(items) and key not in _RUNNING and time.monotonic() >= _RETRY_AFTER.get(key, 0):
            _RUNNING.add(key)
            start_index = True
    if start_index:
        threading.Thread(target=_index, args=(store, client, model, key), daemon=True).start()
    if not valid:
        return {}
    try:
        query_vectors = client.embed([query[:2000]], timeout=15)
        if not query_vectors or not _valid(query_vectors[0]):
            return {}
        return {i: _cosine(query_vectors[0], v) for i, v in valid.items()}
    except (OSError, ValueError, RuntimeError):
        return {}
