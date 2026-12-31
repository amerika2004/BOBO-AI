"""Summarize retrieved pages with quotations that occur in the source text."""
from dataclasses import dataclass

SCHEMA = {"type": "object", "properties": {"findings": {
    "type": "array", "items": {"type": "object", "properties": {
        "claim": {"type": "string"}, "source": {"type": "integer"},
        "quote": {"type": "string"}}, "required": ["claim", "source", "quote"],
        "additionalProperties": False}}}, "required": ["findings"], "additionalProperties": False}


@dataclass(frozen=True, slots=True)
class Finding:
    claim: str
    url: str
    quote: str


def analyze(client, query, pages):
    if not pages:
        return []
    sources = [{"id": i, "title": p.title, "text": p.content[:4000]}
               for i, p in enumerate(pages)]
    import json

    data = client.structured_chat([
        {"role": "system", "content": "Выдели до пяти утверждений по вопросу. "
         "Для каждого укажи номер источника и точную цитату из его текста. "
         "Не добавляй утверждений без цитаты."},
        {"role": "user", "content": json.dumps({"query": query, "sources": sources},
                                                   ensure_ascii=False)}], SCHEMA, response_tokens=1024)
    findings = []
    for item in data.get("findings", [])[:5]:
        if not isinstance(item, dict):
            continue
        index, claim, quote = item.get("source"), item.get("claim"), item.get("quote")
        if (type(index) is int and 0 <= index < len(pages) and isinstance(claim, str)
                and claim.strip() and isinstance(quote, str) and quote.strip()
                and quote in sources[index]["text"]):
            findings.append(Finding(claim.strip(), pages[index].url, quote))
    return findings
