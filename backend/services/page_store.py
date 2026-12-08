"""The page store: one searchable page per thing Guaardvark keeps, in a local keyword index.

Every chat message, chat session, memory, rule, project, client, document text page and generated output
becomes a page with its kind, title, date, scope (project, client, session) and text, in one SQLite FTS5
index (BM25) under ``data/pages/index.sqlite``. A keyword question over all of it answers in milliseconds
with no model, no GPU and no Ollama call. The store is derived: Postgres and the files on disk stay the
source, the store is kept in step by page_sync and can always be rebuilt (``python -m
backend.services.page_store rebuild``).

Off unless the ``context_page_store`` setting is on (GUAARDVARK_CONTEXT_PAGE_STORE): nothing is written and
searches return nothing.

Refs name a page and its source: ``chat:<session>:<message id>``, ``session:<id>``, ``memory:<id>``,
``rule:<id>``, ``project:<id>``, ``client:<id>``, ``doc:<document id>:p<n>``, ``output:<document id>``,
``outfile:<path under the output folder>``, ``job:<id>``.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

SETTING = "context_page_store"
SETTING_TTL_S = 30.0
PAGE_CHARS = 3000
KINDS = ("chat", "session", "memory", "rule", "project", "client", "doc", "output", "job")
# BM25 column weights: title, tags, body. A word in the title or tags says more about a page than one in
# its text.
WEIGHTS = (2.0, 1.5, 1.0)
SNIPPET_CHARS = 240
# Reciprocal rank fusion constant for merging the two indexes' lists.
RRF_K = 60
STOP_WORDS = frozenset("""a about after again all am an and any are as at be been before being both but by can
could did do does doing down during each few for from further had has have having he her here hers him his how
i if in into is it its itself just me more most my no nor not now of off on once only or other our out over own
same she should so some such than that the their them then there these they this those through to too under
until up very was we were what when where which while who whom why will with would you your yours yourself
please thanks thank tell said say show find give get got make made""".split())

_local = threading.local()
_setting_cache: dict = {}
_write_lock = threading.Lock()


# --- setting and connection --------------------------------------------------------------------------------


def enabled() -> bool:
    """Whether the page store is on (the ``context_page_store`` setting, off by default). Never raises."""
    now = time.monotonic()
    hit = _setting_cache.get("on")
    if hit is not None and now - hit[1] < SETTING_TTL_S:
        return hit[0]
    value = None
    try:
        # A raw read on its own engine: this is called from inside database flushes, where the app's session
        # must not be used.
        from backend.celery_beat_gates import _read_setting

        value = _read_setting(SETTING, None)
    except Exception as e:  # noqa: BLE001 - an unreadable setting is off
        logger.debug("page store setting unreadable: %s", e)
    if value is None:
        value = os.environ.get("GUAARDVARK_CONTEXT_PAGE_STORE")
    on = str(value).strip().lower() in ("true", "1", "yes", "on") if value is not None else False
    _setting_cache["on"] = (on, now)
    return on


def db_path() -> Path:
    from backend.config import STORAGE_DIR

    return Path(STORAGE_DIR) / "pages" / "index.sqlite"


SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    id INTEGER PRIMARY KEY,
    ref TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    date TEXT,
    project_id INTEGER,
    client_id INTEGER,
    session_id TEXT,
    source_id TEXT,
    valid_to TEXT,
    content_hash TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS pages_kind_date ON pages(kind, date);
CREATE INDEX IF NOT EXISTS pages_project ON pages(project_id);
CREATE INDEX IF NOT EXISTS pages_client ON pages(client_id);
CREATE INDEX IF NOT EXISTS pages_session ON pages(session_id);
CREATE INDEX IF NOT EXISTS pages_source ON pages(kind, source_id);
CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(
    title, tags, body, content='pages', content_rowid='id', tokenize='porter unicode61'
);
CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
    title, tags, body, content='pages', content_rowid='id', tokenize='porter unicode61'
);
CREATE TRIGGER IF NOT EXISTS pages_ai AFTER INSERT ON pages BEGIN
    INSERT INTO pages_fts(rowid, title, tags, body) SELECT new.id, new.title, new.tags, new.body WHERE new.kind <> 'doc';
    INSERT INTO docs_fts(rowid, title, tags, body) SELECT new.id, new.title, new.tags, new.body WHERE new.kind = 'doc';
END;
CREATE TRIGGER IF NOT EXISTS pages_ad AFTER DELETE ON pages BEGIN
    INSERT INTO pages_fts(pages_fts, rowid, title, tags, body) SELECT 'delete', old.id, old.title, old.tags, old.body WHERE old.kind <> 'doc';
    INSERT INTO docs_fts(docs_fts, rowid, title, tags, body) SELECT 'delete', old.id, old.title, old.tags, old.body WHERE old.kind = 'doc';
END;
CREATE TRIGGER IF NOT EXISTS pages_au AFTER UPDATE ON pages BEGIN
    INSERT INTO pages_fts(pages_fts, rowid, title, tags, body) SELECT 'delete', old.id, old.title, old.tags, old.body WHERE old.kind <> 'doc';
    INSERT INTO docs_fts(docs_fts, rowid, title, tags, body) SELECT 'delete', old.id, old.title, old.tags, old.body WHERE old.kind = 'doc';
    INSERT INTO pages_fts(rowid, title, tags, body) SELECT new.id, new.title, new.tags, new.body WHERE new.kind <> 'doc';
    INSERT INTO docs_fts(rowid, title, tags, body) SELECT new.id, new.title, new.tags, new.body WHERE new.kind = 'doc';
END;
"""


def connect() -> sqlite3.Connection:
    """This thread's connection (WAL, so readers never wait on the writer)."""
    path = db_path()
    conn = getattr(_local, "conn", None)
    if conn is not None and getattr(_local, "path", None) == str(path):
        return conn
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.executescript(SCHEMA)
    _local.conn, _local.path = conn, str(path)
    return conn


def get_meta(key: str) -> Optional[str]:
    row = connect().execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(key: str, value: str) -> None:
    conn = connect()
    conn.execute("INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (key, value))
    conn.commit()


# --- writing -----------------------------------------------------------------------------------------------


def _hash(*parts) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(str(part if part is not None else "").encode("utf-8", "replace"))
        h.update(b"\x00")
    return h.hexdigest()[:16]


def split_text(text: str, size: int = PAGE_CHARS) -> list:
    """Text cut into pages of about ``size`` characters, at a line break when one is near."""
    text = text or ""
    if len(text) <= size:
        return [text]
    pages, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            cut = text.rfind("\n", start + size // 2, end)
            end = cut if cut > start else end
        pages.append(text[start:end])
        start = end
    return pages


def upsert(ref: str, kind: str, *, title: str = "", body: str = "", date: Optional[str] = None,
           tags: str = "", project_id=None, client_id=None, session_id=None, source_id=None,
           valid_to: Optional[str] = None, conn: Optional[sqlite3.Connection] = None) -> bool:
    """Write one page; True when it changed. Unchanged content is not rewritten."""
    if kind not in KINDS:
        raise ValueError(f"unknown page kind {kind!r}")
    digest = _hash(kind, title, tags, body, date, project_id, client_id, session_id, valid_to)
    conn = conn or connect()
    row = conn.execute("SELECT content_hash FROM pages WHERE ref = ?", (ref,)).fetchone()
    if row and row[0] == digest:
        return False
    values = (ref, kind, title or "", tags or "", body or "", date, _int(project_id), _int(client_id),
              str(session_id) if session_id else None, str(source_id) if source_id is not None else None,
              valid_to, digest, time.time())
    if row:
        conn.execute("""UPDATE pages SET kind=?, title=?, tags=?, body=?, date=?, project_id=?, client_id=?,
                        session_id=?, source_id=?, valid_to=?, content_hash=?, updated_at=? WHERE ref=?""",
                     values[1:] + (ref,))
    else:
        conn.execute("""INSERT INTO pages (ref, kind, title, tags, body, date, project_id, client_id, session_id,
                        source_id, valid_to, content_hash, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", values)
    return True


def _int(value):
    try:
        return int(value) if value is not None and value != "" else None
    except (TypeError, ValueError):
        return None


def remove(ref: str, conn: Optional[sqlite3.Connection] = None) -> int:
    conn = conn or connect()
    return conn.execute("DELETE FROM pages WHERE ref = ?", (ref,)).rowcount


def remove_source(kind: str, source_id, conn: Optional[sqlite3.Connection] = None) -> int:
    """Every page of one source (all text pages of a document, one message, one memory...)."""
    conn = conn or connect()
    return conn.execute("DELETE FROM pages WHERE kind = ? AND source_id = ?", (kind, str(source_id))).rowcount


def write_source(kind: str, source_id, pages: list, conn: Optional[sqlite3.Connection] = None) -> int:
    """Replace every page of one source with ``pages`` (dicts of upsert's arguments, each with a ``ref``).
    Returns how many pages changed or were removed."""
    conn = conn or connect()
    keep = {p["ref"] for p in pages}
    changed = 0
    for (ref,) in conn.execute("SELECT ref FROM pages WHERE kind = ? AND source_id = ?", (kind, str(source_id))).fetchall():
        if ref not in keep:
            changed += remove(ref, conn)
    for page in pages:
        page = dict(page)
        ref = page.pop("ref")
        changed += upsert(ref, kind, source_id=source_id, conn=conn, **page)
    return changed


def apply(ops: Iterable[tuple]) -> int:
    """Apply queued page operations in one transaction: ("write", kind, source_id, pages) or
    ("remove", kind, source_id). Returns how many pages changed. Never raises."""
    if not enabled():
        return 0
    changed = 0
    try:
        with _write_lock:
            conn = connect()
            with conn:
                for op in ops:
                    if op[0] == "write":
                        changed += write_source(op[1], op[2], op[3], conn)
                    elif op[0] == "remove":
                        changed += remove_source(op[1], op[2], conn)
    except Exception as e:  # noqa: BLE001 - the store is derived; a failed write is repaired by the sweep
        logger.warning("page store write failed: %s", e)
    return changed


# --- searching ---------------------------------------------------------------------------------------------


def match_query(text: str) -> str:
    """An FTS5 query from plain words: quoted phrases kept, every other content word OR-ed."""
    phrases = re.findall(r'"([^"]{2,})"', text or "")
    rest = re.sub(r'"[^"]*"', " ", text or "")
    words = [w for w in re.findall(r"[\w][\w'-]*", rest.lower()) if w not in STOP_WORDS and len(w) > 1]
    parts = [f'"{p.strip()}"' for p in phrases if p.strip()]
    parts += ['"' + w.replace('"', "") + '"' for w in dict.fromkeys(words)]
    return " OR ".join(parts)


def search(query: str, *, kinds: Optional[Iterable[str]] = None, since: Optional[str] = None,
           until: Optional[str] = None, project_id=None, client_id=None, session_id=None,
           include_unscoped: bool = True, limit: int = 10) -> list:
    """Pages for ``query``, best first: dicts with ref, kind, title, date, scope, score and a snippet.

    Filters are exact, never a model's choice: ``kinds``; ``since``/``until`` (ISO dates, inclusive); a
    project or client scope keeps that scope's pages plus pages with no scope (``include_unscoped``), never
    another project's or client's. Documents' text pages have their own index (they are most of the pages);
    when both indexes are searched the two ranked lists are merged by reciprocal rank, since BM25 scores of
    two indexes are not comparable. Returns [] when the store is off.
    """
    if not enabled():
        return []
    fts = match_query(query)
    if not fts:
        return []
    limit = max(1, min(int(limit), 100))
    kinds = [k for k in (kinds or KINDS) if k in KINDS]
    where, args = [], []
    small = [k for k in kinds if k != "doc"]
    if since:
        where.append("p.date >= ?")
        args.append(since)
    if until:
        where.append("p.date <= ?")
        args.append(until + "\uffff")
    for column, value in (("project_id", project_id), ("client_id", client_id)):
        if value is not None:
            where.append(f"(p.{column} = ?{f' OR p.{column} IS NULL' if include_unscoped else ''})")
            args.append(_int(value))
    if session_id is not None:
        where.append("p.session_id = ?")
        args.append(str(session_id))
    lists = []
    try:
        conn = connect()
        if small:
            sql = (f"SELECT p.id, bm25(pages_fts, {WEIGHTS[0]}, {WEIGHTS[1]}, {WEIGHTS[2]}) AS s "
                   f"FROM pages_fts CROSS JOIN pages p ON p.id = pages_fts.rowid WHERE pages_fts MATCH ? "
                   f"AND p.kind IN ({','.join('?' * len(small))})"
                   + "".join(" AND " + w for w in where) + " ORDER BY s LIMIT ?")
            lists.append(conn.execute(sql, [fts, *small, *args, limit]).fetchall())
        if "doc" in kinds:
            # Rank on the index alone (a join here costs more than the ranking), then apply the filters
            # to an over-fetched list.
            fetch = limit if not where else limit * 10
            ranked = conn.execute(f"SELECT rowid, bm25(docs_fts, {WEIGHTS[0]}, {WEIGHTS[1]}, {WEIGHTS[2]}) AS s "
                                  f"FROM docs_fts WHERE docs_fts MATCH ? ORDER BY s LIMIT ?", (fts, fetch)).fetchall()
            if where and ranked:
                ids = [r[0] for r in ranked]
                keep = {r[0] for r in conn.execute(
                    f"SELECT p.id FROM pages p WHERE p.id IN ({','.join('?' * len(ids))})"
                    + "".join(" AND " + w for w in where), [*ids, *args])}
                ranked = [r for r in ranked if r[0] in keep]
            lists.append(ranked[:limit])
        scores = {}
        if len(lists) == 1:
            order = [(r[0], -r[1]) for r in lists[0]]
        else:
            fused: dict = {}
            for ranked in lists:
                top = -ranked[0][1] if ranked else 0.0
                for rank, (pid, s) in enumerate(ranked, 1):
                    # Equal ranks tie in RRF; the page that leads its own list by more comes first.
                    rel = (-s / top) if top > 0 else 0.0
                    fused[pid] = fused.get(pid, 0.0) + 1.0 / (RRF_K + rank) + 1e-6 * rel
                    scores[pid] = -s
            order = sorted(fused.items(), key=lambda x: -x[1])
        order = order[:limit]
        if not order:
            return []
        ids = [pid for pid, _ in order]
        rows = {r[0]: r for r in conn.execute(
            f"SELECT id, ref, kind, title, date, project_id, client_id, session_id, body FROM pages "
            f"WHERE id IN ({','.join('?' * len(ids))})", ids)}
    except sqlite3.Error as e:
        logger.warning("page search failed for %r: %s", query[:80], e)
        return []
    words = [w.strip('"').lower() for w in fts.split(" OR ")]
    out = []
    for pid, score in order:
        r = rows.get(pid)
        if not r:
            continue
        out.append({"ref": r[1], "kind": r[2], "title": r[3], "date": r[4], "project_id": r[5], "client_id": r[6],
                    "session_id": r[7], "score": round(scores.get(pid, score), 3), "snippet": snippet(r[8], words)})
    return out


def snippet(body: str, words: list, size: int = SNIPPET_CHARS) -> str:
    """The stretch of ``body`` around the first query word it holds, on one line."""
    text = re.sub(r"\s+", " ", body or "").strip()
    low = text.lower()
    hits = [i for i in (low.find(w) for w in words if w) if i >= 0]
    start = max(0, min(hits) - size // 4) if hits else 0
    piece = text[start:start + size]
    return ("… " if start else "") + piece + (" …" if start + size < len(text) else "")


def read(ref: str) -> Optional[dict]:
    """One whole page by ref, or None."""
    if not enabled():
        return None
    row = connect().execute("SELECT ref, kind, title, date, body, project_id, client_id, session_id, tags "
                            "FROM pages WHERE ref = ?", (ref,)).fetchone()
    if not row:
        return None
    keys = ("ref", "kind", "title", "date", "body", "project_id", "client_id", "session_id", "tags")
    return dict(zip(keys, row))


def stats() -> dict:
    """Pages per kind and the index size on disk."""
    conn = connect()
    counts = dict(conn.execute("SELECT kind, COUNT(*) FROM pages GROUP BY kind").fetchall())
    path = db_path()
    size = sum(f.stat().st_size for f in path.parent.glob(path.name + "*") if f.is_file())
    return {"pages": counts, "total": sum(counts.values()), "bytes": size, "path": str(path)}


def main(argv=None) -> int:
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Guaardvark page store")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("rebuild", help="write every page from its source, then drop pages whose source is gone")
    sub.add_parser("sweep", help="drop pages whose source is gone and rewrite changed ones")
    sub.add_parser("stats", help="pages per kind and size")
    q = sub.add_parser("search", help="search the pages")
    q.add_argument("query")
    q.add_argument("--kind", action="append")
    q.add_argument("--since")
    q.add_argument("--until")
    q.add_argument("--project", type=int)
    q.add_argument("--limit", type=int, default=10)
    args = parser.parse_args(argv)
    os.environ.setdefault("GUAARDVARK_CONTEXT_PAGE_STORE", "true")
    if args.cmd == "stats":
        print(json.dumps(stats(), indent=1))
        return 0
    if args.cmd == "search":
        started = time.perf_counter()
        hits = search(args.query, kinds=args.kind, since=args.since, until=args.until, project_id=args.project,
                      limit=args.limit)
        for h in hits:
            print(f"{h['score']:7.2f}  {h['kind']:<8} {h['date'] or '':<10}  {h['ref']}  {h['title'][:60]}")
            print(f"          {h['snippet']}")
        print(f"{len(hits)} pages in {(time.perf_counter() - started) * 1000:.1f} ms")
        return 0
    from backend.services import page_sync

    result = page_sync.rebuild() if args.cmd == "rebuild" else page_sync.sweep()
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
