"""Local full-text retrieval over official programming documentation."""
from __future__ import annotations

import html
import json
import re
import sqlite3
from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "data" / "code-docs"
ALIASES = {
    "kotlin": r"kotlin|котлин|\.kt\b",
    "cpp": r"c\+\+|\.cpp\b|\.hpp\b|си шарп плюс",
    "python": r"python|питон|\.py\b",
    "javascript": r"javascript|java script|\bjs\b|джаваскрипт|\.jsx?\b",
    "typescript": r"typescript|\bts\b|тайпскрипт|\.tsx?\b",
    "rust": r"\brust\b|раст|\.rs\b",
    "csharp": r"c#|csharp|\.net\b|\.cs\b|си шарп",
    "go": r"\bgolang\b|\bgo\b|голанг|\.go\b",
}


class TextParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "nav", "header", "footer"}:
            self.skip += 1
        elif tag in {"p", "h1", "h2", "h3", "pre", "li", "br"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "nav", "header", "footer"} and self.skip:
            self.skip -= 1
        elif tag in {"p", "h1", "h2", "h3", "pre", "li"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def chunks(text, size=1600):
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    for start in range(0, len(text), size - 200):
        part = text[start:start + size].strip()
        if part:
            yield part
        if start + size >= len(text):
            break


def build_index(root=ROOT):
    root = Path(root)
    records = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    temporary = root / "index.new.sqlite3"
    with closing(sqlite3.connect(temporary)) as db, db:
        db.execute("DROP TABLE IF EXISTS docs")
        db.execute("CREATE VIRTUAL TABLE docs USING fts5(language, source UNINDEXED, title, content)")
        for record in records:
            path = root / record["file"]
            text = path.read_text(encoding="utf-8", errors="replace")
            if path.suffix == ".html":
                parser = TextParser()
                parser.feed(text)
                text = html.unescape("".join(parser.parts))
            for part in chunks(text):
                db.execute("INSERT INTO docs VALUES (?,?,?,?)",
                           (record["language"], record["source"], path.name, part))
    temporary.replace(root / "index.sqlite3")


TOPICS = {
    "функц": ("function", "functions"), "класс": ("class", "classes"),
    "генератор": ("generator", "yield"), "список": ("list", "lists"),
    "массив": ("array", "arrays"), "словар": ("dict", "dictionary"),
    "асинхрон": ("async", "await"), "исключен": ("exception", "exceptions"),
    "тип": ("types", "typing"), "модул": ("module", "modules"),
    "обобщен": ("generics", "generic"), "замыкан": ("closure", "closures"),
}


def retrieve(query, root=ROOT, limit=4):
    index = Path(root) / "index.sqlite3"
    if not index.exists():
        return []
    languages = [name for name, pattern in ALIASES.items() if re.search(pattern, query, re.IGNORECASE)]
    terms = list(dict.fromkeys(re.findall(r"[\w]{3,}", query.lower())))[:16]
    translated = [word for stem, words in TOPICS.items() if stem in query.lower() for word in words]
    terms = list(dict.fromkeys([*translated, *terms]))
    if languages:
        terms = [*languages, *[t for t in terms if t not in languages]]
    if not terms:
        return []
    match = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
    with closing(sqlite3.connect(f"file:{index.as_posix()}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        clause = " AND language IN (" + ",".join("?" for _ in languages) + ")" if languages else ""
        rows = db.execute("SELECT language,source,title,content FROM docs WHERE docs MATCH ?" + clause
                          + " ORDER BY bm25(docs, 5.0, 0.0, 2.0, 1.0) LIMIT ?",
                          (match, *languages, limit * 8)).fetchall()
    ranked, deferred, seen = [], [], set()
    for row in rows:
        item = dict(row)
        if item["title"] in seen:
            deferred.append(item)
        else:
            ranked.append(item)
            seen.add(item["title"])
    return (ranked + deferred)[:limit]


def context(query):
    records = retrieve(query)
    if not records:
        return ""
    return "\n\nОфициальные справочные материалы. Используй как справку, указывай ссылки при необходимости.\n" + "\n".join(
        f"[{r['language']}: {r['source']}]\n{r['content']}" for r in records)
