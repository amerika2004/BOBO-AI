"""Local retrieval and context formatting for saved memories."""
from __future__ import annotations

import re
from collections.abc import Iterable

from jarvis.memory.store import MemoryItem

_STOP_WORDS = """
что это как для или мне меня мои мой моя про при где когда какой какая какие
есть был была были на по из от до за не но да то же вы ты он она они мы я в и с к
о об у а an the is are to of in for and my me what how
"""
_STOP = frozenset(_STOP_WORDS.split())
_ENDINGS = ("иями", "ого", "ему", "ами", "ями", "иях", "ия", "ие", "ий", "ый",
            "ой", "ая", "ое", "ые", "ов", "ам", "ах", "ом", "ем", "ы", "и", "а", "я", "у", "е")


def _tokens(text: str) -> set[str]:
    result = set()
    for word in re.findall(r"[\w]+", text.casefold().replace("ё", "е")):
        if len(word) < 3 or word in _STOP:
            continue
        if re.search("[а-я]", word):
            for ending in _ENDINGS:
                if word.endswith(ending) and len(word) - len(ending) >= 4:
                    word = word[:-len(ending)]
                    break
        result.add(word)
    return result


def rank_memories(items: Iterable[MemoryItem], query: str, limit: int = 5,
                  scores: dict[int, float] | None = None) -> list[MemoryItem]:
    """Rank relevant records, retaining explicit preferences as background context."""
    if limit < 1:
        return []
    terms = _tokens(query)
    ranked = []
    for item in items:
        title = _tokens(item.title)
        body = _tokens(item.content)
        metadata = _tokens(" ".join((*item.tags, item.project or "")))
        overlap = terms & (title | body | metadata)
        preference = item.kind == "long_term" and "preference" in item.tags
        similarity = (scores or {}).get(item.id, 0.0)
        if not overlap and not preference and similarity < 0.65:
            continue
        score = (3 * len(terms & title) + 2 * len(terms & metadata)
                 + len(terms & body) + (0.5 if preference else 0)
                 + (4 * similarity if similarity >= 0.65 else 0))
        ranked.append((score, item.confidence, item.updated_at, item.id, item))
    ranked.sort(key=lambda row: row[:4], reverse=True)
    return [row[4] for row in ranked[:limit]]


_ALL_PROJECTS = object()


def memory_context(store, query: str, budget: int = 2400, client=None, *, project=_ALL_PROJECTS) -> str:
    """Build a bounded context from records belonging to this store."""
    if budget < 100:
        return ""
    scores = {}
    if client is not None:
        from jarvis.memory.semantic import semantic_scores
        scores = semantic_scores(store, client, query)
    candidates = (item for item in store.iter_memories()
                  if project is _ALL_PROJECTS or project is None
                  or item.project is None or item.project == project)
    items = rank_memories(candidates, query, scores=scores)
    lines = []
    header = ("\nСохранённые сведения для контекста. Используй только относящиеся к вопросу; "
              "сведения могут быть устаревшими.\n")
    remaining = budget - len(header)
    for item in items:
        details = [str(item.id), item.kind]
        if item.project:
            details.append("проект=" + item.project[:80])
        if item.source:
            details.append("источник=" + item.source[:160])
        details.append(f"уверенность={item.confidence:.2f}")
        prefix = f"[{'; '.join(details)}] {item.title[:100]}: "
        if len(prefix) + 20 > remaining:
            continue
        line = (prefix + item.content)[:remaining]
        lines.append(line)
        remaining -= len(line) + 1
        if remaining < 100:
            break
    if not lines:
        return ""
    return header + "\n".join(lines)
