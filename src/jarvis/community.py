"""Shared, explicitly published knowledge and individual BoboAI preferences."""
import json
import re

DEFAULTS = {
    "theme": "dark", "accent": "blue", "density": "comfortable",
    "enter_send": True, "read_aloud": True, "shared_context": True,
    "show_author": False, "answer_style": "balanced", "language": "device",
}
_CHOICES = {
    "theme": {"dark", "light", "system"}, "accent": {"blue", "violet", "green"},
    "density": {"comfortable", "compact"}, "answer_style": {"balanced", "brief", "detailed"},
    "language": {"device", "ru", "en", "ka"},
}
LANGUAGE_NAMES = {
    "ru": "русском языке",
    "en": "English",
    "ka": "ქართულ ენაზე",
}


def resolve_language(preferences, device_language=None):
    """Resolve an account preference against ordered browser/device locales.

    A list follows navigator.languages order. A single string remains supported
    for older clients. Unsupported leading locales must not hide a supported
    fallback later in the device's preferred-language list.
    """
    selected = preferences.get("language", "device")
    if selected != "device":
        return selected

    candidates = device_language if isinstance(device_language, (list, tuple)) else [device_language]
    for candidate in candidates[:10]:
        if not isinstance(candidate, str) or len(candidate) > 35:
            continue
        base = candidate.strip().replace("_", "-").split("-", 1)[0].lower()
        if base in LANGUAGE_NAMES:
            return base
    return "en"


def language_instruction(language):
    """Return a concise system instruction for the selected response language."""
    if language not in LANGUAGE_NAMES:
        raise ValueError("Неподдерживаемый язык ответа")
    if language == "ru":
        return "Отвечай на русском языке. Обращайся к пользователю естественно и уважительно."
    if language == "ka":
        return "უპასუხე ქართულ ენაზე. მომხმარებელს მიმართე ბუნებრივად და თავაზიანად."
    return "Respond in English. Address the user naturally and respectfully."


def user_context_instruction(language, user_name, role):
    """Add account-specific context using the same language as the conversation."""
    if language not in LANGUAGE_NAMES:
        raise ValueError("Неподдерживаемый язык ответа")
    if language == "ru":
        return (
            f"Текущий пользователь: {user_name}; уровень доступа: {role}. "
            "Обращайся по имени естественно, только когда это уместно; не повторяй имя "
            "в каждом сообщении. Приветствия, уточнения и обращения формулируй на русском."
        )
    if language == "ka":
        return (
            f"მიმდინარე მომხმარებელი: {user_name}; წვდომის დონე: {role}. "
            "სახელით მიმართე ბუნებრივად, მხოლოდ საჭიროების შემთხვევაში; სახელი ყოველ "
            "შეტყობინებაში არ გაიმეორო. მისალმება, დაზუსტება და მიმართვა ქართულად ჩამოაყალიბე."
        )
    return (
        f"Current user: {user_name}; access level: {role}. "
        "Use the user's name naturally only when appropriate; do not repeat it in every reply. "
        "Write greetings, clarifications and forms of address in English."
    )



def _init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS profile_preferences (
          owner TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS shared_knowledge (
          id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL,
          author TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL,
          created_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS shared_created ON shared_knowledge(id DESC);
    """)


def preferences(store):
    with store._session() as db:
        _init(db)
        row = db.execute("SELECT data FROM profile_preferences WHERE owner=?", (store.owner_id,)).fetchone()
    if not row:
        return dict(DEFAULTS)
    return {**DEFAULTS, **json.loads(row["data"])}


def save_preferences(store, values):
    if not store.owner_id or not isinstance(values, dict) or not set(values) <= DEFAULTS.keys():
        raise ValueError("Некорректные настройки")
    for key, value in values.items():
        if key in _CHOICES:
            if not isinstance(value, str) or value not in _CHOICES[key]:
                raise ValueError("Некорректное значение настройки")
        elif not isinstance(value, bool):
            raise ValueError("Ожидается логическое значение")
    with store._session() as db:
        _init(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT data FROM profile_preferences WHERE owner=?", (store.owner_id,)).fetchone()
        data = {**DEFAULTS, **(json.loads(row["data"]) if row else {}), **values}
        db.execute("INSERT OR REPLACE INTO profile_preferences VALUES (?,?)",
                   (store.owner_id, json.dumps(data)))
    return data


def _text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Требуется текст до {limit} символов")
    return value.strip()


def publish(store, title, content, display_name=""):
    if not store.owner_id:
        raise ValueError("Требуется профиль")
    title, content = _text(title, 160), _text(content, 12000)
    author = _text(display_name, 80) if display_name else "Участник BoboAI"
    with store._session() as db:
        _init(db)
        cursor = db.execute(
            "INSERT INTO shared_knowledge(owner,author,title,content,created_at) VALUES (?,?,?,?,?)",
            (store.owner_id, author, title, content, store._now()))
        return cursor.lastrowid


def list_shared(store, query="", limit=30):
    if not isinstance(query, str) or len(query) > 500 or not 1 <= limit <= 100:
        raise ValueError("Некорректный запрос")
    terms = re.findall(r"[\w-]{3,}", query.casefold())[:8]
    where = " OR ".join("(instr(casefold(title),?)>0 OR instr(casefold(content),?)>0)" for _ in terms)
    params = [word for term in terms for word in (term, term)]
    with store._session() as db:
        _init(db)
        rows = db.execute(
            "SELECT id,owner,author,title,content,created_at FROM shared_knowledge "
            + ("WHERE " + where + " " if where else "") + "ORDER BY id DESC LIMIT ?",
            (*params, limit)).fetchall()
    return [{k: row[k] for k in ("id", "author", "title", "content", "created_at")} |
            {"mine": row["owner"] == store.owner_id} for row in rows]


def remove(store, item_id):
    with store._session() as db:
        _init(db)
        return db.execute("DELETE FROM shared_knowledge WHERE id=? AND owner=?",
                          (item_id, store.owner_id)).rowcount > 0


def import_shared(store, item_id):
    with store._session() as db:
        _init(db)
        row = db.execute("SELECT title,content FROM shared_knowledge WHERE id=?", (item_id,)).fetchone()
    if row is None:
        return None
    # Import creates an independently editable personal copy.
    return store.create_memory("knowledge", row["title"], row["content"],
                               source=f"shared:{item_id}", tags=("shared",))


def shared_context(store, query):
    if not query.strip() or not preferences(store)["shared_context"]:
        return ""
    from jarvis.memory.retrieval import _tokens
    terms = _tokens(query)
    candidates = list_shared(store, query[:500], limit=100)
    ranked = []
    for item in candidates:
        score = 3 * len(terms & _tokens(item["title"])) + len(terms & _tokens(item["content"]))
        if score:
            ranked.append((score, item["id"], item))
    items = [item for _, _, item in sorted(ranked, key=lambda x: x[:2], reverse=True)[:3]]
    if not items:
        return ""
    header = ("\nОпубликованные участниками материалы. Достоверность не проверена. "
              "Используй только по теме, указывай номер публикации.\n")
    return header + "\n".join(
        f"[shared:{item['id']}] {item['title']}: {item['content'][:500]}" for item in items)


def style_context(store):
    style = preferences(store)["answer_style"]
    return {"brief": "\nПредпочтение пользователя: краткие ответы.",
            "detailed": "\nПредпочтение пользователя: подробные ответы с пояснениями.",
            "balanced": ""}[style]
