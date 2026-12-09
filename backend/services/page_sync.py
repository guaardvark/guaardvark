"""Keeps the page store (page_store) in step with Postgres.

Pages are built from the row at the moment it is written (SQLAlchemy mapper events), queued on the
database session, and written to the store by one background thread after the transaction commits; a
rollback drops them. A bulk ``query.delete()`` fires no row events, so it marks its kind for a sweep
instead, which drops pages whose source row is gone. ``rebuild()`` writes every page from its source and
``sweep()`` does the same, skipping unchanged pages by content hash and dropping orphans; a nightly beat
entry runs the sweep. Nothing here runs while the ``context_page_store`` setting is off.

Kinds synced: chat messages and sessions (with their memory summaries), memories, rules, projects, clients,
documents (text pages) and generated outputs (registered documents under the output folders, with the
prompt their metadata holds). Outputs never registered as documents are written by the tools that make
them, through record_tool_output.
"""
from __future__ import annotations

import json
import logging
import queue
import re
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional

from backend.services import page_store

logger = logging.getLogger(__name__)

OPS_KEY = "page_store_ops"
SWEEP_KEY = "page_store_sweep"
# A path starting with one of these is a generated output, not a document someone added. Anchored at the
# start: an indexed copy of this repository has folders of the same names (plugins/audio_foundry,
# components/audio) whose files are documents.
OUTPUT_PATH = re.compile(
    r"^(data/)?(outputs/|Images/(Image|Infographic)Batch_|Videos/|generated_|varkvid|narrations|long_shots|"
    r"music_videos?|audio_foundry|Audio/)", re.I)
OUTPUT_SOURCES = ("batch_generation", "audio_foundry", "comfyui", "chat", "infographic", "music_video",
                  "upscale", "video_pipeline", "varkvid")
PROMPT_KEYS = ("prompt", "original_prompt", "rewritten_prompt", "style_prompt", "positive_prompt", "lyrics",
               "text", "caption", "description", "title", "display_name", "model", "model_used", "backend",
               "voice", "style")


def _get(obj, key, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    mapping = getattr(obj, "_mapping", None)
    if mapping is not None:
        return mapping.get(key, default)
    return getattr(obj, key, default)


def _date(value) -> Optional[str]:
    if value is None:
        return None
    try:
        return value.isoformat(timespec="seconds")
    except (AttributeError, TypeError):
        return str(value)[:19] or None


def _json(value) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str) and value[:1] in "{[":
        try:
            return json.loads(value)
        except ValueError:
            return None
    return None


def _tags(value) -> str:
    parsed = _json(value)
    if isinstance(parsed, list):
        return " ".join(str(t) for t in parsed)
    return str(value or "")


# --- pages per source --------------------------------------------------------------------------------------


def message_pages(m) -> list:
    sid, mid = _get(m, "session_id"), _get(m, "id")
    text = _get(m, "content") or ""
    role = _get(m, "role") or ""
    base = {"title": f"{role} message", "date": _date(_get(m, "timestamp")), "session_id": sid,
            "project_id": _get(m, "project_id")}
    parts = page_store.split_text(text)
    return [dict(base, ref=f"chat:{sid}:{mid}" + (f":p{i}" if i > 1 else ""), body=part)
            for i, part in enumerate(parts, 1)]


def session_pages(s, first_message: str = "") -> list:
    sid = _get(s, "id")
    created = _date(_get(s, "created_at"))
    title = "chat " + (created or "")[:10] + (f": {first_message[:80]}" if first_message else "")
    return [{"ref": f"session:{sid}", "title": title, "body": first_message[:page_store.PAGE_CHARS],
             "date": created, "session_id": sid, "project_id": _get(s, "project_id"),
             "tags": f"{_get(s, 'mode') or 'chat'} session"}]


def summary_pages(row) -> list:
    sid = _get(row, "session_id")
    return [{"ref": f"session:{sid}:summary:{_get(row, 'id')}", "title": "chat summary",
             "body": _get(row, "summary") or "", "date": _date(_get(row, "created_at")), "session_id": sid}]


def memory_pages(a) -> list:
    status = _get(a, "status") or "active"
    return [{"ref": f"memory:{_get(a, 'id')}", "title": f"{_get(a, 'type') or 'note'} memory",
             "tags": " ".join(x for x in (_tags(_get(a, "tags")), status if status != "active" else "") if x),
             "body": _get(a, "content") or "", "date": _date(_get(a, "created_at")),
             "session_id": _get(a, "session_id"), "project_id": _get(a, "project_id"),
             "valid_to": _date(_get(a, "updated_at")) if status in ("archived", "superseded", "deleted") else None}]


def rule_pages(r) -> list:
    name = _get(r, "name") or _get(r, "command_label") or "rule"
    active = bool(_get(r, "is_active"))
    body = "\n".join(x for x in (_get(r, "description") or "", _get(r, "rule_text") or "") if x)
    return [{"ref": f"rule:{_get(r, 'id')}", "title": f"rule {name}",
             "tags": " ".join(x for x in (_get(r, "level") or "", _get(r, "type") or "", "" if active else "inactive") if x),
             "body": body, "date": _date(_get(r, "updated_at") or _get(r, "created_at")),
             "project_id": _get(r, "project_id")}]


def project_pages(p) -> list:
    fields = ("description", "project_type", "target_keywords", "content_strategy", "deliverables", "seo_strategy")
    body = "\n".join(str(_get(p, f)) for f in fields if _get(p, f))
    return [{"ref": f"project:{_get(p, 'id')}", "title": f"project {_get(p, 'name')}", "body": body,
             "date": _date(_get(p, "updated_at") or _get(p, "created_at")), "project_id": _get(p, "id"),
             "client_id": _get(p, "client_id")}]


def client_pages(c) -> list:
    fields = ("description", "notes", "location", "primary_service", "secondary_service", "contact_url")
    body = "\n".join(str(_get(c, f)) for f in fields if _get(c, f))
    return [{"ref": f"client:{_get(c, 'id')}", "title": f"client {_get(c, 'name')}", "body": body,
             "client_id": _get(c, "id")}]


def is_output(path: str, metadata) -> bool:
    meta = _json(metadata) or {}
    return bool(OUTPUT_PATH.search(path or "")) or (isinstance(meta, dict) and meta.get("source") in OUTPUT_SOURCES)


# Words a person uses for an output of each file type, so "the video from Sunday" finds a .mp4.
OUTPUT_KIND_WORDS = {
    (".png", ".jpg", ".jpeg", ".webp"): "image picture",
    (".gif",): "gif animation",
    (".mp4", ".webm", ".mov", ".mkv"): "video clip",
    (".wav", ".mp3", ".flac", ".ogg", ".m4a"): "audio song music sound",
    (".glb", ".gltf", ".obj", ".ply"): "3d model",
    (".safetensors",): "lora model",
}


def output_words(path: str) -> str:
    low = (path or "").lower()
    return next((words for exts, words in OUTPUT_KIND_WORDS.items() if low.endswith(exts)), "")


def _prompt_text(meta) -> str:
    """The words a person would describe an output by, from its stored metadata (nested one level)."""
    meta = _json(meta)
    if not isinstance(meta, dict):
        return ""
    found = []
    for scope in (meta, *(v for v in meta.values() if isinstance(v, dict))):
        for key in PROMPT_KEYS:
            value = scope.get(key)
            if isinstance(value, str) and value.strip() and value.strip() not in found:
                found.append(value.strip())
    return "\n".join(found)


def document_pages(d, extra_prompt: str = "") -> tuple:
    """(kind, pages) for a documents row: an output gets one page with its prompt; a document one page per
    ~3,000 characters of its stored text, or one page of its name and path when it has none."""
    did, path = _get(d, "id"), _get(d, "path") or ""
    filename = _get(d, "filename") or path.rsplit("/", 1)[-1]
    date = _date(_get(d, "uploaded_at") or _get(d, "indexed_at"))
    scope = {"project_id": _get(d, "project_id"), "client_id": _get(d, "client_id"), "date": date,
             "tags": " ".join(x for x in (_tags(_get(d, "tags")), _get(d, "content_category") or "") if x)}
    meta = _get(d, "file_metadata")
    if is_output(path, meta):
        prompt = "\n".join(x for x in (_prompt_text(meta), extra_prompt) if x)
        body = "\n".join(x for x in (prompt, path, (_get(d, "content") or "")[:page_store.PAGE_CHARS]) if x)
        scope["tags"] = " ".join(x for x in (scope["tags"], output_words(path)) if x)
        return "output", [dict(scope, ref=f"output:{did}", title=filename, body=body)]
    notes = "\n".join(x for x in (_get(d, "summary") or "", _get(d, "notes") or "") if x)
    content = _get(d, "content") or ""
    if not content:
        return "doc", [dict(scope, ref=f"doc:{did}:p1", title=filename, body="\n".join(x for x in (path, notes) if x))]
    pages = []
    for i, part in enumerate(page_store.split_text(content), 1):
        body = part if i > 1 or not notes else notes + "\n" + part
        pages.append(dict(scope, ref=f"doc:{did}:p{i}", title=f"{filename} {path}" if i == 1 else filename, body=body))
    return "doc", pages


# --- live sync from the database session -------------------------------------------------------------------

_queue: "queue.Queue" = queue.Queue()
_worker: Optional[threading.Thread] = None
_worker_lock = threading.Lock()
_installed = False


def _ops_for(target, deleted: bool = False) -> list:
    """The page operations one changed row calls for."""
    name = type(target).__name__
    sid = _get(target, "id")
    if name == "Document":
        if deleted:
            return [("remove", "doc", sid), ("remove", "output", sid)]
        kind, pages = document_pages(target)
        other = "doc" if kind == "output" else "output"
        return [("remove", other, sid), ("write", kind, sid, pages)]
    builders: Dict[str, tuple] = {
        "LLMMessage": ("chat", message_pages), "LLMSession": ("session", session_pages),
        "LLMSessionSummary": ("session", summary_pages), "AgentMemory": ("memory", memory_pages),
        "Rule": ("rule", rule_pages), "Project": ("project", project_pages), "Client": ("client", client_pages),
    }
    kind, build = builders[name]
    source = f"summary:{sid}" if name == "LLMSessionSummary" else sid
    if deleted:
        return [("remove", kind, source)]
    return [("write", kind, source, build(target))]


TRACKED = ("Document", "LLMMessage", "LLMSession", "LLMSessionSummary", "AgentMemory", "Rule", "Project", "Client")
KIND_OF = {"Document": "doc", "LLMMessage": "chat", "LLMSession": "session", "LLMSessionSummary": "session",
           "AgentMemory": "memory", "Rule": "rule", "Project": "project", "Client": "client"}


def _queue_row(mapper, connection, target, deleted=False):
    try:
        if not page_store.enabled():
            return
        from sqlalchemy.orm import object_session

        session = object_session(target)
        if session is None:
            return
        session.info.setdefault(OPS_KEY, []).extend(_ops_for(target, deleted))
    except Exception as e:  # noqa: BLE001 - the store is derived; the sweep repairs what is missed here
        logger.debug("page op for %s not queued: %s", type(target).__name__, e)


def _after_commit(session):
    ops = session.info.pop(OPS_KEY, None)
    sweeps = session.info.pop(SWEEP_KEY, None)
    if ops:
        _submit(("ops", ops))
    if sweeps:
        _submit(("sweep", sorted(sweeps)))


def _after_rollback(session):
    session.info.pop(OPS_KEY, None)
    session.info.pop(SWEEP_KEY, None)


def _bulk_statement(orm_execute_state):
    """A bulk delete or update of a synced table fires no row events: sweep that kind after the commit."""
    try:
        if not (orm_execute_state.is_delete or orm_execute_state.is_update):
            return
        mapper = orm_execute_state.bind_mapper
        name = getattr(getattr(mapper, "class_", None), "__name__", None)
        if name in TRACKED and page_store.enabled():
            orm_execute_state.session.info.setdefault(SWEEP_KEY, set()).add(KIND_OF[name])
    except Exception as e:  # noqa: BLE001
        logger.debug("bulk statement not tracked: %s", e)


BOOTSTRAP_DELAY_S = 60.0
BUILT_KEY = "full_build_finished"
REBUILT_KINDS = ("chat", "session", "memory", "rule", "project", "client", "doc", "output")


def _bootstrap() -> None:
    """Build the store once the app has started, so turning the setting on does not wait for the nightly
    sweep. Checked every few minutes, so it also runs when the setting is turned on later. The test is
    whether a full build ever finished, not whether the store is empty: pages written live by the first
    messages after the setting is turned on would otherwise stop the backfill."""
    time.sleep(BOOTSTRAP_DELAY_S)
    while True:
        try:
            if page_store.enabled() and not page_store.get_meta(BUILT_KEY):
                logger.info("page store has never been built: building it from the database")
                result = rebuild()
                logger.info("page store built: %s pages in %s s", result.get("stats", {}).get("total"),
                            result.get("seconds"))
        except Exception as e:  # noqa: BLE001
            logger.warning("page store bootstrap failed: %s", e)
        time.sleep(300.0)


def install(bootstrap: bool = False) -> bool:
    """Hook the listeners once per process (Flask app and Celery workers both write rows). ``bootstrap``
    (the app process only) also fills the store when it is on and empty."""
    global _installed
    if _installed:
        return False
    if bootstrap:
        threading.Thread(target=_bootstrap, name="page-store-bootstrap", daemon=True).start()
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    from backend import models

    for name in TRACKED:
        cls = getattr(models, name, None)
        if cls is None:
            continue
        event.listen(cls, "after_insert", _queue_row)
        event.listen(cls, "after_update", _queue_row)
        event.listen(cls, "after_delete", lambda m, c, t: _queue_row(m, c, t, deleted=True))
    event.listen(Session, "after_commit", _after_commit)
    event.listen(Session, "after_rollback", _after_rollback)
    event.listen(Session, "do_orm_execute", _bulk_statement)
    _installed = True
    return True


def _submit(job) -> None:
    global _worker
    _queue.put(job)
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, name="page-store", daemon=True)
            _worker.start()


def _work() -> None:
    while True:
        try:
            job = _queue.get(timeout=60)
        except queue.Empty:
            return
        try:
            if job[0] == "ops":
                page_store.apply(_with_clients(job[1]))
            elif job[0] == "sweep":
                sweep(kinds=job[1])
        except Exception as e:  # noqa: BLE001
            logger.warning("page store job failed: %s", e)


# --- reading sources without a Flask app -------------------------------------------------------------------

_engine = None
_client_cache: dict = {}


def _db():
    global _engine
    if _engine is None:
        from sqlalchemy import create_engine

        from backend import config

        _engine = create_engine(config.DATABASE_URL, pool_pre_ping=True, pool_size=2, max_overflow=2)
    return _engine


def _client_of(project_id) -> Optional[int]:
    """The client a project belongs to (cached a minute)."""
    if project_id is None:
        return None
    hit = _client_cache.get(project_id)
    if hit and time.monotonic() - hit[1] < 60:
        return hit[0]
    from sqlalchemy import text

    try:
        with _db().connect() as conn:
            row = conn.execute(text("SELECT client_id FROM projects WHERE id = :id"), {"id": project_id}).fetchone()
        value = row[0] if row else None
    except Exception:  # noqa: BLE001
        value = None
    _client_cache[project_id] = (value, time.monotonic())
    return value


def _with_clients(ops: list) -> list:
    """Fill each page's client from its project when the row did not carry one."""
    for op in ops:
        if op[0] == "write":
            for page in op[3]:
                if page.get("client_id") is None and page.get("project_id") is not None:
                    page["client_id"] = _client_of(page["project_id"])
    return ops


SOURCES: Dict[str, tuple] = {
    # kind: (SQL, how a row becomes (source_id, pages))
    "chat": ("SELECT id, session_id, project_id, role, content, timestamp FROM llm_messages",
             lambda r: (r.id, message_pages(r))),
    "memory": ("SELECT id, content, session_id, project_id, tags, type, status, created_at, updated_at "
               "FROM agent_memories", lambda r: (r.id, memory_pages(r))),
    "rule": ("SELECT id, name, command_label, level, type, rule_text, description, is_active, project_id, "
             "created_at, updated_at FROM rules", lambda r: (r.id, rule_pages(r))),
    "project": ("SELECT * FROM projects", lambda r: (r.id, project_pages(r))),
    "client": ("SELECT * FROM clients", lambda r: (r.id, client_pages(r))),
}


def _session_rows(conn) -> Iterable[tuple]:
    from sqlalchemy import text

    first = dict(conn.execute(text(
        "SELECT DISTINCT ON (session_id) session_id, content FROM llm_messages WHERE role = 'user' "
        "ORDER BY session_id, id")).fetchall())
    for r in conn.execute(text("SELECT id, project_id, mode, created_at FROM llm_sessions")):
        yield r.id, session_pages(r, first.get(r.id, ""))
    for r in conn.execute(text("SELECT id, session_id, summary, created_at FROM llm_session_summaries")):
        yield f"summary:{r.id}", summary_pages(r)


def _document_rows(conn) -> Iterable[tuple]:
    from sqlalchemy import text

    prompts = batch_prompts()
    result = conn.execution_options(stream_results=True, max_row_buffer=500).execute(text(
        "SELECT id, path, filename, content, file_metadata, summary, notes, tags, content_category, project_id, "
        "client_id, uploaded_at, indexed_at FROM documents WHERE index_status <> 'ERROR' OR path ~* :out"),
        {"out": OUTPUT_PATH.pattern.replace("(?i)", "")})
    for r in result:
        kind, pages = document_pages(r, prompts.get(r.path or "", ""))
        yield (kind, r.id, pages)


def batch_prompts() -> Dict[str, str]:
    """Prompts recorded in image and video batch folders (batch_metadata.json), by the path a documents row
    holds for each result. Outputs made before their prompt was kept in the row find it here."""
    import os

    from backend.config import UPLOAD_DIR
    from backend.services.output_registration import iter_batch_dirs

    found: Dict[str, str] = {}
    for top in ("Images", "Videos"):
        root = os.path.join(UPLOAD_DIR, top)
        if not os.path.isdir(root):
            continue
        try:
            dirs = list(iter_batch_dirs(root))
        except Exception as e:  # noqa: BLE001
            logger.debug("batch folders under %s unreadable: %s", root, e)
            continue
        for batch in dirs:
            try:
                meta = json.loads((batch / "batch_metadata.json").read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            batch_text = _prompt_text(meta)
            for res in meta.get("results") or []:
                if not isinstance(res, dict):
                    continue
                text_ = "\n".join(x for x in (_prompt_text(res), batch_text) if x)
                for key in ("image_path", "video_path", "output_path", "path", "file_path", "filename"):
                    value = res.get(key)
                    if isinstance(value, str) and value:
                        rel = os.path.relpath(value, UPLOAD_DIR) if os.path.isabs(value) else value
                        found[rel] = text_
                        found[os.path.join(os.path.relpath(str(batch), UPLOAD_DIR), value)] = text_
    return found


def _output_file_exists(rel: str) -> bool:
    import os

    from backend.config import OUTPUT_DIR

    return os.path.isfile(os.path.join(OUTPUT_DIR, rel))


def _chat_output_rows(conn) -> Iterable[tuple]:
    """Pages for files chat tools made with no documents row, from the tool calls saved with each reply
    (llm_messages.extra_data steps): the arguments the tool was given, which tool, when, and in which chat."""
    from sqlalchemy import text

    pattern = re.compile(r"/api/outputs/([^\s\"'<>)\]}]+)")
    rows = conn.execute(text(
        "SELECT id, session_id, project_id, timestamp, extra_data FROM llm_messages "
        "WHERE role = 'assistant' AND extra_data::text LIKE '%/api/outputs/%'"))
    for r in rows:
        data = _json(r.extra_data) or {}
        for step in data.get("steps") or []:
            for call in (step or {}).get("tool_calls") or []:
                if not isinstance(call, dict) or not call.get("success"):
                    continue
                params = call.get("params") or {}
                for rel in dict.fromkeys(pattern.findall(str(call.get("output_preview") or ""))):
                    if not _output_file_exists(rel):
                        continue
                    words = "\n".join(str(params[k]) for k in DESCRIBING_ARGS
                                      if isinstance(params.get(k), str) and params[k].strip())
                    page = {"ref": f"outfile:{rel}", "title": rel.rsplit("/", 1)[-1],
                            "body": "\n".join(x for x in (words, f"made by {call.get('tool_name')}",
                                                          str(params.get("model") or ""), rel) if x),
                            "date": _date(r.timestamp), "session_id": r.session_id, "project_id": r.project_id,
                            "tags": f"{call.get('tool_name') or ''} {output_words(rel)}".strip()}
                    yield ("output", f"file:{rel}", [page])


def rebuild(kinds: Optional[Iterable[str]] = None) -> dict:
    """Write every page of ``kinds`` (default all) from its source and drop pages whose source is gone.
    Unchanged pages are skipped by content hash, so a rebuild of an up-to-date store only reads."""
    if not page_store.enabled():
        return {"skipped": "the page store is off"}
    from sqlalchemy import text

    wanted = set(kinds or REBUILT_KINDS)
    started = time.time()
    report: Dict[str, Any] = {}
    store = page_store.connect()

    def run(kind_rows: Iterable[tuple], kinds_here: tuple):
        seen = {k: set() for k in kinds_here}
        changed = 0
        with page_store._write_lock:
            batch = 0
            store.execute("BEGIN")
            for kind, source_id, pages in kind_rows:
                seen[kind].add(str(source_id))
                for p in pages:
                    if p.get("client_id") is None and p.get("project_id") is not None:
                        p["client_id"] = _client_of(p["project_id"])
                changed += page_store.write_source(kind, source_id, pages, store)
                batch += 1
                if batch % 2000 == 0:
                    store.execute("COMMIT")
                    store.execute("BEGIN")
            store.execute("COMMIT")
            removed = 0
            for kind in kinds_here:
                have = {r[0] for r in store.execute("SELECT DISTINCT source_id FROM pages WHERE kind = ?", (kind,))}
                for orphan in have - seen[kind]:
                    # A page for a file with no documents row stays while its file is on disk.
                    if orphan.startswith("file:") and _output_file_exists(orphan[len("file:"):]):
                        continue
                    removed += page_store.remove_source(kind, orphan, store)
            store.commit()
        for kind in kinds_here:
            report[kind] = {"sources": len(seen[kind]), "changed": changed if len(kinds_here) == 1 else None,
                            "orphans_removed": removed}
        return changed, removed

    store.isolation_level = None
    try:
        with _db().connect() as conn:
            for kind, (sql, build) in SOURCES.items():
                if kind in wanted:
                    run(((kind, *build(r)) for r in conn.execute(text(sql))), (kind,))
            if "session" in wanted:
                run((("session", sid, pages) for sid, pages in _session_rows(conn)), ("session",))
            if wanted & {"doc", "output"}:
                import itertools

                changed, removed = run(itertools.chain(_document_rows(conn), _chat_output_rows(conn)), ("doc", "output"))
                report["documents"] = {"changed": changed, "orphans_removed": removed}
    finally:
        store.isolation_level = ""
    report["seconds"] = round(time.time() - started, 1)
    report["stats"] = page_store.stats()
    if wanted >= set(REBUILT_KINDS):
        page_store.set_meta(BUILT_KEY, time.strftime("%Y-%m-%dT%H:%M:%S"))
    return report


def sweep(kinds: Optional[Iterable[str]] = None) -> dict:
    """The nightly repair: the same as rebuild (unchanged pages are only compared, never rewritten)."""
    kinds = list(kinds or ())
    if "doc" in kinds and "output" not in kinds:
        kinds.append("output")
    return rebuild(kinds or None)


# Result metadata keys that hold the URL of a file a tool made, and the argument names that describe it.
OUTPUT_URL_KEYS = ("image_url", "glb_url", "video_url", "audio_url", "file_url", "output_url", "url")
DESCRIBING_ARGS = ("prompt", "instruction", "instructions", "description", "text", "lyrics", "style", "caption",
                   "subject", "scene")


def record_tool_output(tool_name: str, params: dict, metadata: dict, context: dict) -> None:
    """A page for a file a tool call made under the output folder: the words it was asked with, the tool,
    and the chat and project of the call. Files with a documents row get their page from that row; this
    covers the ones that never get one (chat image edits, cut-outs, 3D models, identity scenes). Never
    raises; nothing while the page store is off."""
    try:
        if not page_store.enabled():
            return
        url = next((metadata.get(k) for k in OUTPUT_URL_KEYS if isinstance(metadata.get(k), str)
                    and "/api/outputs/" in metadata.get(k)), None)
        if not url:
            return
        rel = url.split("/api/outputs/", 1)[1].split("?", 1)[0]
        words = "\n".join(str(params[k]) for k in DESCRIBING_ARGS if isinstance(params.get(k), str) and params[k].strip())
        model = metadata.get("backend") or metadata.get("model") or params.get("model") or ""
        page = {"ref": f"outfile:{rel}", "title": rel.rsplit("/", 1)[-1],
                "body": "\n".join(x for x in (words, f"made by {tool_name}", str(model), rel) if x),
                "date": time.strftime("%Y-%m-%dT%H:%M:%S"), "session_id": context.get("chat_session_id"),
                "project_id": context.get("project_id"), "tags": f"{tool_name} {output_words(rel)}"}
        _submit(("ops", _with_clients([("write", "output", f"file:{rel}", [page])])))
    except Exception as e:  # noqa: BLE001
        logger.debug("output page for %s not written: %s", tool_name, e)
