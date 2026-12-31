"""Reviewable memory suggestions extracted from user dialogue."""
from __future__ import annotations

import hashlib
import json
import re
import threading

from jarvis.memory.commands import is_memory_recall_query, is_preference_query
from jarvis.memory.retrieval import _tokens


def _initialize(store):
    with store._session() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS memory_suggestions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL,
            fingerprint TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL,
            kind TEXT NOT NULL, quote TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL, UNIQUE(owner, fingerprint))""")


def suggest_from_dialogue(store, client, user_text):
    """Extract only facts explicitly supported by a quote from the user."""
    if is_memory_recall_query(user_text) or is_preference_query(user_text):
        return
    if len(user_text.strip()) < 15 or not re.search(
        r"\b(я|мне|меня|мой|моя|моё|мои|мы|наш|наша|проект|решили|договорились)\b",
        user_text, re.IGNORECASE,
    ):
        return

    def work():
        try:
            prompt = (
                "Извлеки устойчивые полезные факты о пользователе или проекте только из текста "
                "пользователя. Игнорируй просьбы, вопросы и временные детали. Верни JSON-массив "
                "до трёх объектов с полями title, content, kind (long_term или project), "
                "quote (точная цитата из текста). Если фактов нет, верни []."
            )
            entries = []
            for sentence in re.split(r"(?<=[.!])\s+", user_text.strip()):
                if not 15 <= len(sentence) <= 300 or "?" in sentence:
                    continue
                if re.match(r"^(я (люблю|предпочитаю|работаю|использую|изучаю|хочу)|"
                            r"мне (нравится|нравятся|удобнее|важно)|мы (решили|договорились)|"
                            r"наш проект)\b", sentence, re.IGNORECASE):
                    entries.append({"title": sentence[:70], "content": sentence,
                                    "kind": "project" if sentence.lower().startswith(("мы ", "наш проект")) else "long_term",
                                    "quote": sentence})
            if not entries:
                raw = client.chat([{"role": "system", "content": prompt},
                                   {"role": "user", "content": user_text[:4000]}])
                raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
                entries = json.loads(raw)
            if not isinstance(entries, list):
                return
            _initialize(store)
            with store._session() as db:
                for entry in entries[:3]:
                    if not isinstance(entry, dict):
                        continue
                    title, content, kind, quote = (entry.get(k) for k in ("title", "content", "kind", "quote"))
                    if not all(isinstance(v, str) and v.strip() for v in (title, content, kind, quote)):
                        continue
                    if kind not in {"long_term", "project"} or quote.strip() not in user_text:
                        continue
                    digest = hashlib.sha256(content.strip().casefold().encode()).hexdigest()
                    db.execute(
                        "INSERT OR IGNORE INTO memory_suggestions "
                        "(owner,fingerprint,title,content,kind,quote,created_at) VALUES (?,?,?,?,?,?,?)",
                        (store.owner_id or "", digest, title.strip()[:120], content.strip()[:1000],
                         kind, quote.strip()[:1000], store._now()))
        except (ValueError, RuntimeError, OSError):
            return

    threading.Thread(target=work, daemon=True).start()


def list_suggestions(store):
    _initialize(store)
    with store._session() as db:
        rows = db.execute(
            "SELECT id,title,content,kind,quote,created_at FROM memory_suggestions "
            "WHERE owner=? AND status='pending' ORDER BY id DESC LIMIT 100",
            (store.owner_id or "",)).fetchall()
    existing = list(store.iter_memories())
    results = []
    for row in rows:
        item = dict(row)
        terms = _tokens(item["title"] + " " + item["content"])
        related = []
        for memory in existing:
            other = _tokens(memory.title + " " + memory.content)
            overlap = len(terms & other) / max(1, len(terms | other))
            if overlap >= 0.35:
                related.append((overlap, memory))
        related.sort(key=lambda pair: pair[0], reverse=True)
        item["related"] = [{"id": m.id, "title": m.title, "content": m.content}
                           for _, m in related[:3]]
        results.append(item)
    return results


def review_suggestion(store, suggestion_id, action, replace_id=None):
    _initialize(store)
    if action not in {"accept", "reject"}:
        raise ValueError("Unknown review action")
    with store._session() as db:
        row = db.execute(
            "SELECT * FROM memory_suggestions WHERE id=? AND owner=? AND status='pending'",
            (suggestion_id, store.owner_id or "")).fetchone()
    if row is None:
        return False
    if action == "accept":
        if replace_id is not None:
            existing = store.get_memory(int(replace_id))
            if existing is None or existing.kind != row["kind"]:
                raise ValueError("Related memory not found or has a different type")
            store.update_memory(existing.id, title=row["title"], content=row["content"],
                                source="Диалог пользователя: " + row["quote"])
        else:
            store.create_memory(row["kind"], row["title"], row["content"],
                                source="Диалог пользователя: " + row["quote"])
    with store._session() as db:
        db.execute("UPDATE memory_suggestions SET status=? WHERE id=? AND owner=?",
                   (action, suggestion_id, store.owner_id or ""))
    return True
