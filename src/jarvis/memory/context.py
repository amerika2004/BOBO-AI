"""Build chat context from saved records and current project files."""
import hashlib
import json
from pathlib import Path

from jarvis.memory.retrieval import memory_context


def project_location(root, name):
    root = Path(root).resolve()
    if name is None:
        return None
    if name.casefold() == "boboai":
        return root
    try:
        projects = json.loads((root / "config" / "projects.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    for project, location in projects.items() if isinstance(projects, dict) else ():
        if project.casefold() == name.casefold() and isinstance(location, str):
            path = Path(location).expanduser()
            path = (root / path).resolve() if not path.is_absolute() else path.resolve()
            return path if path.is_dir() else None
    return None


def chat_context(store, query, conversation_id, client=None, *, embedding_client=None, project_root=None):
    """Use durable records and optional local project sources, never past dialogue excerpts."""
    session = getattr(store, "_session", None)
    if not callable(session):
        return ""
    with session() as db:
        row = db.execute("SELECT project FROM conversations WHERE id=? AND owner_id IS ?",
                         (conversation_id, getattr(store, "owner_id", None))).fetchone()
    if row is None:
        return ""
    project = row["project"]
    from jarvis.community import shared_context, style_context
    retrieval_client = embedding_client if embedding_client is not None else client
    context = (memory_context(store, query, client=retrieval_client, project=project)
               + style_context(store) + shared_context(store, query))
    location = project_location(project_root, project) if project_root is not None else None
    if location is not None:
        from jarvis.memory.project_index import source_context
        if location == Path(project_root).resolve():
            index = store.path.with_name("boboai_project_index.sqlite3")
        else:
            key = hashlib.sha256(str(location).encode()).hexdigest()[:16]
            index = store.path.with_name(f"project_{key}_index.sqlite3")
        try:
            context += source_context(location, index, query, client=retrieval_client, refresh_async=True)
        except (OSError, ValueError, __import__("sqlite3").Error):
            # Conversation remains available if project files cannot be indexed.
            pass
    return context
