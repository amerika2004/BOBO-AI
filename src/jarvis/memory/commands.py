"""Deterministic memory command recognition shared by chat and voice."""

from __future__ import annotations

import re
from typing import Any


def explicit_memory_text(text: str) -> str | None:
    match = re.fullmatch(
        r"\s*(?:запомни|запомню)\s*,?\s*(.+?)\s*[.!?]*\s*",
        text,
        flags=re.IGNORECASE,
    )
    if match is None:
        return None
    content = match.group(1).strip()
    if content.casefold() == "что":
        return None
    content = re.sub(r"^что\s+", "", content, flags=re.IGNORECASE).strip()
    return content or None


def explicit_forget_text(text: str) -> str | None:
    match = re.fullmatch(r"\s*забудь\s*,?\s*(.+?)\s*[.!?]*\s*", text, re.IGNORECASE)
    if match is None:
        return None
    content = re.sub(r"^что\s+", "", match.group(1).strip(), flags=re.IGNORECASE)
    return content or None


def is_preference_query(text: str) -> bool:
    words = set(re.findall(r"[а-яё]+", text.casefold().replace("ё", "е")))
    return bool(any(word.startswith("предпоч") for word in words) and words.intersection(
        {"что", "какой", "какая", "какие", "мои", "сейчас"}
    ))


def is_forget_recall_query(text: str) -> bool:
    words = set(re.findall(r"[а-яё]+", text.casefold().replace("ё", "е")))
    return "вспомни" in words and bool(words.intersection({"забыл", "забыла", "забыть", "забудь"}))


def is_memory_recall_query(text: str) -> bool:
    words = set(re.findall(r"[а-яё]+", text.casefold().replace("ё", "е")))
    recall = any(word.startswith(("помн", "запомн")) for word in words)
    about_user = bool(words.intersection({"мне", "меня", "мои", "обо", "про"}))
    return (recall and bool(words.intersection({"что", "расскажи", "помнишь"}))) or (
        "знаешь" in words and about_user
    )


def explicit_preference_delete_number(text: str) -> int | None:
    match = re.fullmatch(
        r"\s*(?:удали|удалить|забудь)\s+(?:мое\s+)?предпочтение\s+(?:номер\s+)?(\d+)\s*[.!?]*\s*",
        text.replace("ё", "е").replace("Ё", "Е"),
        flags=re.IGNORECASE,
    )
    return int(match.group(1)) if match else None


def explicit_preference_statement(text: str) -> str | None:
    match = re.fullmatch(
        r"\s*(?:сейчас\s+)?(?:я\s+)?предпочитаю\s+(.+?)\s*[.!?]*\s*",
        text,
        flags=re.IGNORECASE,
    )
    if match is None:
        return None
    preference = match.group(1).strip(" ,.!?;:")
    return preference or None


def resolve_memory_command(store: Any, text: str) -> tuple[str, str] | None:
    """Handle only explicit, deterministic memory statements and recall commands."""
    if is_forget_recall_query(text):
        store.log_tool_action("memory_recall_deleted", "completed", ["query"], "Удалённый текст не восстанавливался.")
        return "Удалённое содержание не хранится, поэтому я не могу его восстановить.", "memory_recall_deleted"

    content = explicit_memory_text(text)
    if content is not None:
        store.create_memory(
            kind="long_term",
            title=content[:80].rstrip(),
            content=content,
            source="explicit user instruction",
            confidence=1.0,
        )
        store.log_tool_action("memory_create", "completed", ["content"], "Сохранена явная запись пользователя.")
        return f"Запомнил: {content}", "memory_create"

    preference = explicit_preference_statement(text)
    if preference is not None:
        content = f"Я предпочитаю {preference}."
        existing = store.search_memories(preference, kind="long_term", limit=500)
        if any(item.content.casefold() == content.casefold() for item in existing):
            reply = f"Это предпочтение уже сохранено: {content}"
        else:
            store.create_memory(
                kind="long_term",
                title=f"Предпочтение: {preference[:70]}",
                content=content,
                source="explicit user preference statement",
                confidence=1.0,
                tags=("preference",),
            )
            reply = f"Сохранил ваше предпочтение: {content}"
        store.log_tool_action("memory_preference", "completed", ["content"], "Обработано явное предпочтение.")
        return reply, "memory_preference"

    forget = explicit_forget_text(text)
    if forget is not None:
        exact = [
            item
            for item in store.search_memories(forget, kind="long_term", limit=500)
            if item.content.casefold() == forget.casefold()
        ]
        for item in exact:
            store.delete_memory(item.id)
        reply = "Удалил точную запись из памяти." if exact else "Точной записи не нашёл; ничего не удалял."
        store.log_tool_action("memory_delete", "completed", ["content"], reply)
        return reply, "memory_delete"

    preference_number = explicit_preference_delete_number(text)
    if preference_number is not None:
        items = store.search_memories("предпоч", kind="long_term", limit=500)
        if preference_number < 1 or preference_number > len(items):
            reply = f"Предпочтение №{preference_number} не найдено; ничего не удалял."
        else:
            item = items[preference_number - 1]
            store.delete_memory(item.id)
            reply = f"Удалил предпочтение №{preference_number}: {item.content}"
        store.log_tool_action("memory_delete", "completed", ["preference_number"], "Обработана команда удаления предпочтения.")
        return reply, "memory_delete"

    if is_preference_query(text):
        store.log_tool_action("memory_search", "completed", ["query", "kind"], "Прочитаны сохранённые предпочтения.")
        items = store.search_memories("предпоч", kind="long_term", limit=500)
        if not items:
            return "У меня нет сохранённых данных о ваших предпочтениях.", "memory_search"
        return "Сохранённые предпочтения: " + "; ".join(
            f"{index}. {item.content}" for index, item in enumerate(items, start=1)
        ), "memory_search"

    if is_memory_recall_query(text):
        store.log_tool_action("memory_search", "completed", ["query"], "Прочитаны сохранённые записи.")
        items = []
        cursor = None
        while True:
            page, cursor = store.memory_page(before_id=cursor, limit=500)
            items.extend(page)
            if cursor is None:
                break
        if not items:
            return "В SQLite нет сохранённых записей памяти.", "memory_search"
        return "Сохранённые записи памяти: " + "; ".join(
            f"{index}. [{item.kind}] {item.content}" for index, item in enumerate(items, start=1)
        ), "memory_search"
    return None
