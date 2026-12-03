"""Library folders: folders the person has pointed Guaardvark at, searched where they are.

Adding a folder is the consent to read it and everything under it. Nothing is
copied or embedded. A scan writes one row per file and folder into a catalog
table, so finding something by name is a query instead of a walk of the disk,
and content search knows which files are text without opening the others.

Measured on a 16-core box with an NVMe disk: walking 2.2 million files by name
took 9.6 s; the same lookup from the catalog is a trigram index probe.
"""
import io
import logging
import os
import re
import subprocess
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Folders never worth cataloguing: dependencies, caches, version-control stores.
SKIP_DIRS = {
    "node_modules", "venv", ".venv", "env", "__pycache__", "site-packages", ".git", ".hg",
    ".svn", ".cache", ".npm", ".cargo", ".rustup", "snap", ".local", ".mozilla", ".config",
}
# Extensions read as plain text by content search. Other formats need their text
# extracted first and are found by name only.
TEXT_EXTENSIONS = {
    "txt", "md", "markdown", "rst", "org", "log", "csv", "tsv", "json", "jsonl", "yaml", "yml",
    "toml", "ini", "cfg", "conf", "xml", "html", "htm", "css", "scss", "js", "jsx", "ts", "tsx",
    "mjs", "cjs", "py", "rb", "php", "java", "kt", "swift", "go", "rs", "c", "h", "cpp", "hpp",
    "cs", "sh", "bash", "zsh", "sql", "tex", "srt", "vtt", "env.example", "dockerfile", "makefile",
}
# Content search skips text files above this size: a multi-megabyte JSON dump
# costs more to read than every note around it and is rarely what was asked for.
CONTENT_MAX_BYTES = 2 * 1024 * 1024
# Catalogue again when a lookup finds the last scan older than this.
RESCAN_AFTER_SECONDS = 60 * 60

_SEPARATORS = re.compile(r"[\s_\-.]+")
_schema_ready = False
_schema_lock = threading.Lock()
_scan_lock = threading.Lock()
_scanning: set = set()


def loose(text: str) -> str:
    """Lowercase with runs of spaces, underscores, dashes and dots made one space."""
    return _SEPARATORS.sub(" ", text.lower()).strip()


def _connect():
    import psycopg2
    from backend.config import DATABASE_URL
    return psycopg2.connect(re.sub(r"^postgresql\+\w+://", "postgresql://", DATABASE_URL))


def ensure_schema() -> None:
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        conn = _connect()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(
                    "CREATE TABLE IF NOT EXISTS library_folders ("
                    " id SERIAL PRIMARY KEY, path TEXT NOT NULL UNIQUE, label TEXT NOT NULL DEFAULT '',"
                    " description TEXT NOT NULL DEFAULT '', added_at TIMESTAMPTZ NOT NULL DEFAULT now(),"
                    " scanned_at TIMESTAMPTZ, scan_seconds REAL, scan_state TEXT NOT NULL DEFAULT 'pending',"
                    " scan_error TEXT, file_count BIGINT NOT NULL DEFAULT 0, dir_count BIGINT NOT NULL DEFAULT 0,"
                    " total_bytes BIGINT NOT NULL DEFAULT 0)")
                cur.execute(
                    "CREATE TABLE IF NOT EXISTS library_files ("
                    " folder_id INTEGER NOT NULL REFERENCES library_folders(id) ON DELETE CASCADE,"
                    " rel_path TEXT NOT NULL, name TEXT NOT NULL, name_loose TEXT NOT NULL,"
                    " ext TEXT NOT NULL DEFAULT '', is_dir BOOLEAN NOT NULL DEFAULT false,"
                    " size BIGINT NOT NULL DEFAULT 0, mtime DOUBLE PRECISION NOT NULL DEFAULT 0)")
                # text_pattern_ops so "everything under this folder" (a prefix LIKE) uses the index.
                cur.execute("CREATE INDEX IF NOT EXISTS library_files_path "
                            "ON library_files (folder_id, rel_path text_pattern_ops)")
                try:
                    cur.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
                    cur.execute("CREATE INDEX IF NOT EXISTS library_files_name_trgm "
                                "ON library_files USING gin (name_loose gin_trgm_ops)")
                except Exception as e:
                    # Name lookups still work, by reading the catalog rather than the index.
                    logger.info("pg_trgm is not available; library name lookups scan the catalog (%s)", str(e)[:120])
        finally:
            conn.close()
        _schema_ready = True


_FOLDER_COLUMNS = ("id, path, label, description, added_at, scanned_at, scan_seconds, scan_state, "
                   "scan_error, file_count, dir_count, total_bytes")


def _folder_dict(row) -> Dict[str, Any]:
    keys = [k.strip() for k in _FOLDER_COLUMNS.split(",")]
    d = dict(zip(keys, row))
    for k in ("added_at", "scanned_at"):
        d[k] = d[k].isoformat() if d[k] else None
    d["scanning"] = d["id"] in _scanning
    return d


def list_folders() -> List[Dict[str, Any]]:
    ensure_schema()
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT {_FOLDER_COLUMNS} FROM library_folders ORDER BY path")
            return [_folder_dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def folder_roots() -> List[str]:
    """Paths of the library folders; anything under one may be read without asking again."""
    try:
        return [f["path"] for f in list_folders()]
    except Exception as e:
        logger.debug("Library folders unavailable (%s)", e)
        return []


def add_folder(path: str, label: str = "") -> Dict[str, Any]:
    """Register a folder and start cataloguing it. Raises ValueError with a
    message for the person when the path cannot be a library folder."""
    ensure_schema()
    real = os.path.realpath(os.path.expanduser((path or "").strip()))
    if not path or not os.path.isdir(real):
        raise ValueError(f"No folder at {path!r}.")
    if real == os.path.sep:
        raise ValueError("The whole disk cannot be a library folder; choose a folder inside it.")
    for existing in list_folders():
        root = existing["path"]
        if real == root or real.startswith(root.rstrip(os.sep) + os.sep):
            raise ValueError(f"{real} is already covered by the library folder {root}.")
    conn = _connect()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("INSERT INTO library_folders (path, label) VALUES (%s, %s) RETURNING id",
                        (real, (label or os.path.basename(real)).strip()))
            folder_id = cur.fetchone()[0]
    finally:
        conn.close()
    start_scan(folder_id)
    return next(f for f in list_folders() if f["id"] == folder_id)


def remove_folder(folder_id: int) -> bool:
    """Forget a folder and its catalog rows. The files themselves are untouched."""
    ensure_schema()
    conn = _connect()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("DELETE FROM library_folders WHERE id = %s", (folder_id,))
            return cur.rowcount > 0
    finally:
        conn.close()


def update_folder(folder_id: int, label: Optional[str] = None, description: Optional[str] = None) -> None:
    ensure_schema()
    conn = _connect()
    try:
        with conn, conn.cursor() as cur:
            if label is not None:
                cur.execute("UPDATE library_folders SET label = %s WHERE id = %s", (label.strip(), folder_id))
            if description is not None:
                cur.execute("UPDATE library_folders SET description = %s WHERE id = %s",
                            (description.strip(), folder_id))
    finally:
        conn.close()


def _walk(root: str) -> Iterable[Tuple[str, str, bool, int, float]]:
    """(rel_path, name, is_dir, size, mtime) for everything under root, skipping
    hidden and dependency folders, hidden files and other drives mounted inside."""
    root_dev = os.stat(root).st_dev
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            if name.startswith("."):
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    if name in SKIP_DIRS:
                        continue
                    st = entry.stat(follow_symlinks=False)
                    if st.st_dev != root_dev:
                        continue
                    stack.append(entry.path)
                    yield os.path.relpath(entry.path, root), name, True, 0, st.st_mtime
                elif entry.is_file(follow_symlinks=False):
                    st = entry.stat(follow_symlinks=False)
                    yield os.path.relpath(entry.path, root), name, False, st.st_size, st.st_mtime
            except OSError:
                continue


def _copy_field(value: str) -> str:
    return (value.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")
            .encode("utf-8", "replace").decode("utf-8"))


def scan_folder(folder_id: int) -> Dict[str, Any]:
    """Catalogue one folder again from disk, replacing its rows in one transaction."""
    ensure_schema()
    conn = _connect()
    started = time.monotonic()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT path FROM library_folders WHERE id = %s", (folder_id,))
            row = cur.fetchone()
            if not row:
                raise ValueError(f"No library folder {folder_id}.")
            root = row[0]
            cur.execute("UPDATE library_folders SET scan_state = 'scanning', scan_error = NULL WHERE id = %s",
                        (folder_id,))
        conn.commit()
        if not os.path.isdir(root):
            raise FileNotFoundError(f"{root} is not there (unplugged or moved?)")
        files = dirs = total = 0
        with conn.cursor() as cur:
            cur.execute("DELETE FROM library_files WHERE folder_id = %s", (folder_id,))
            buf, rows = io.StringIO(), 0

            def flush():
                nonlocal buf, rows
                if rows:
                    buf.seek(0)
                    cur.copy_expert("COPY library_files (folder_id, rel_path, name, name_loose, ext, is_dir, size, mtime) "
                                    "FROM STDIN", buf)
                    buf, rows = io.StringIO(), 0

            for rel, name, is_dir, size, mtime in _walk(root):
                ext = "" if is_dir else (name.rsplit(".", 1)[1].lower() if "." in name else name.lower())
                buf.write(f"{folder_id}\t{_copy_field(rel)}\t{_copy_field(name)}\t{_copy_field(loose(name))}\t"
                          f"{_copy_field(ext[:24])}\t{'t' if is_dir else 'f'}\t{size}\t{mtime}\n")
                rows += 1
                if is_dir:
                    dirs += 1
                else:
                    files += 1
                    total += size
                if rows >= 50000:
                    flush()
            flush()
            seconds = time.monotonic() - started
            cur.execute(
                "UPDATE library_folders SET scan_state = 'ready', scanned_at = now(), scan_seconds = %s, "
                "file_count = %s, dir_count = %s, total_bytes = %s WHERE id = %s",
                (seconds, files, dirs, total, folder_id))
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT description FROM library_folders WHERE id = %s", (folder_id,))
            if not (cur.fetchone() or [""])[0]:
                cur.execute("UPDATE library_folders SET description = %s WHERE id = %s",
                            (_describe(cur, folder_id), folder_id))
        conn.commit()
        return {"files": files, "folders": dirs, "bytes": total, "seconds": round(seconds, 1)}
    except Exception as e:
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("UPDATE library_folders SET scan_state = 'error', scan_error = %s WHERE id = %s",
                        (str(e)[:300], folder_id))
        conn.commit()
        raise
    finally:
        conn.close()


def _describe(cur, folder_id: int) -> str:
    """A first description from the catalog: the largest top-level folders by file count."""
    cur.execute(
        "SELECT split_part(rel_path, %s, 1) AS top, count(*) FROM library_files "
        "WHERE folder_id = %s AND NOT is_dir AND position(%s in rel_path) > 0 "
        "GROUP BY 1 ORDER BY 2 DESC LIMIT 24", (os.sep, folder_id, os.sep))
    tops = [r[0] for r in cur.fetchall()]
    return ("Contains: " + ", ".join(tops)) if tops else ""


def start_scan(folder_id: int) -> bool:
    """Catalogue a folder on a background thread; False when it is already running."""
    with _scan_lock:
        if folder_id in _scanning:
            return False
        _scanning.add(folder_id)

    def run():
        try:
            result = scan_folder(folder_id)
            logger.info("Library folder %s catalogued: %s", folder_id, result)
        except Exception as e:
            logger.warning("Library folder %s could not be catalogued: %s", folder_id, e)
        finally:
            with _scan_lock:
                _scanning.discard(folder_id)

    threading.Thread(target=run, daemon=True, name=f"library-scan-{folder_id}").start()
    return True


def refresh_stale() -> None:
    """Start a new scan of any folder whose catalog is older than RESCAN_AFTER_SECONDS."""
    try:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM library_folders WHERE scan_state <> 'scanning' AND "
                            "(scanned_at IS NULL OR scanned_at < now() - make_interval(secs => %s))",
                            (RESCAN_AFTER_SECONDS,))
                stale = [r[0] for r in cur.fetchall()]
        finally:
            conn.close()
        for folder_id in stale:
            start_scan(folder_id)
    except Exception as e:
        logger.debug("Library refresh skipped (%s)", e)


def _like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def find(needle: str, kind: str = "any", limit: int = 50, under: Optional[str] = None) -> Dict[str, Any]:
    """Catalog entries whose name contains `needle` (loosely: case, spaces,
    underscores, dashes and dots alike), or matches it as a * ? wildcard.

    `under` narrows to one path inside a library folder. Returns
    {"matches": [(full_path, is_dir, size, mtime)], "total": n, "folders": [...]}.
    """
    ensure_schema()
    folders = list_folders()
    if not folders:
        return {"matches": [], "total": 0, "folders": []}
    where, params = [], []
    if any(c in needle for c in "*?"):
        where.append("lower(name) LIKE %s ESCAPE '\\'")
        params.append(_like(needle.lower()).replace("*", "%").replace("?", "_"))
    else:
        where.append("name_loose LIKE %s ESCAPE '\\'")
        params.append("%" + _like(loose(needle)) + "%")
    if kind == "files":
        where.append("NOT is_dir")
    elif kind == "folders":
        where.append("is_dir")
    if under:
        real = os.path.realpath(os.path.expanduser(under))
        home = next((f for f in folders if real == f["path"] or real.startswith(f["path"].rstrip(os.sep) + os.sep)), None)
        if home is None:
            return {"matches": [], "total": 0, "folders": []}
        where.append("folder_id = %s")
        params.append(home["id"])
        rel = os.path.relpath(real, home["path"])
        if rel != ".":
            where.append("rel_path LIKE %s ESCAPE '\\'")
            params.append(_like(rel) + os.sep + "%")
    by_id = {f["id"]: f["path"] for f in folders}
    conn = _connect()
    try:
        with conn.cursor() as cur:
            sql = " AND ".join(where)
            cur.execute(f"SELECT count(*) FROM library_files WHERE {sql}", params)
            total = cur.fetchone()[0]
            # Folders first, then the shortest paths: the thing itself before the things inside it.
            cur.execute(f"SELECT folder_id, rel_path, is_dir, size, mtime FROM library_files WHERE {sql} "
                        f"ORDER BY is_dir DESC, length(rel_path), rel_path LIMIT %s", params + [limit])
            matches = [(os.path.join(by_id[f], rel), is_dir, size, mtime)
                       for f, rel, is_dir, size, mtime in cur.fetchall() if f in by_id]
    finally:
        conn.close()
    return {"matches": matches, "total": int(total), "folders": [f["path"] for f in folders]}


# Words too common in file names to narrow a content search by.
_NAME_STOP_WORDS = {"about", "what", "tell", "project", "file", "files", "folder", "with", "from", "that",
                    "this", "have", "does", "where", "which", "index", "data", "docs", "notes", "page"}
# The most files one content search reads when it is not told where to look,
# newest first; the time budget usually stops a search well before this.
CONTENT_MAX_FILES = 2000000


def _scope(folders, under: Optional[str]):
    """SQL conditions and params limiting to `under`, or None when it is outside the library."""
    if not under:
        return [], []
    real = os.path.realpath(os.path.expanduser(under))
    home = next((f for f in folders if real == f["path"] or real.startswith(f["path"].rstrip(os.sep) + os.sep)), None)
    if home is None:
        return None
    where, params = ["folder_id = %s"], [home["id"]]
    rel = os.path.relpath(real, home["path"])
    if rel != ".":
        where.append("rel_path LIKE %s ESCAPE '\\'")
        params.append(_like(rel) + os.sep + "%")
    return where, params


def _text_scope(under: Optional[str], name_glob: Optional[str]):
    """(folders by id, WHERE sql, params) selecting searchable text files, or None."""
    folders = list_folders()
    scope = _scope(folders, under)
    if scope is None or not folders:
        return None
    where = ["NOT is_dir", "ext = ANY(%s)", "size <= %s"] + scope[0]
    params = [sorted(TEXT_EXTENSIONS), CONTENT_MAX_BYTES] + scope[1]
    if name_glob:
        where.append("lower(name) LIKE %s ESCAPE '\\'")
        params.append(_like(name_glob.lower()).replace("*", "%").replace("?", "_"))
    return {f["id"]: f["path"] for f in folders}, " AND ".join(where), params, scope


def likely_text_files(query: str, under: Optional[str] = None, name_glob: Optional[str] = None) -> List[str]:
    """Text files inside folders (or with names) that share a word with `query`:
    where a person would look first, "music_monetization" for "music monetization"."""
    ensure_schema()
    sel = _text_scope(under, name_glob)
    words = [w for w in loose(query or "").split() if len(w) >= 4 and w not in _NAME_STOP_WORDS][:6]
    if sel is None or not words:
        return []
    by_id, sql, params, scope = sel
    name_hit = " OR ".join(["name_loose LIKE %s ESCAPE '\\'"] * len(words))
    name_params = ["%" + _like(w) + "%" for w in words]
    scope_sql = (" AND " + " AND ".join(scope[0])) if scope[0] else ""
    first: List[str] = []
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT folder_id, rel_path FROM library_files WHERE is_dir AND ({name_hit}){scope_sql} "
                        f"ORDER BY length(rel_path) LIMIT 200", name_params + scope[1])
            for folder_id, rel in cur.fetchall():
                if len(first) >= 20000:
                    break
                cur.execute(f"SELECT rel_path FROM library_files WHERE {sql} AND folder_id = %s "
                            f"AND rel_path LIKE %s ESCAPE '\\' LIMIT 2000",
                            params + [folder_id, _like(rel) + os.sep + "%"])
                first.extend(os.path.join(by_id[folder_id], r[0]) for r in cur.fetchall() if folder_id in by_id)
            cur.execute(f"SELECT folder_id, rel_path FROM library_files WHERE {sql} AND ({name_hit}) LIMIT 5000",
                        params + name_params)
            first.extend(os.path.join(by_id[f], rel) for f, rel in cur.fetchall() if f in by_id)
    finally:
        conn.close()
    seen = set()
    return [p for p in first if not (p in seen or seen.add(p))]


def all_text_files(under: Optional[str] = None, name_glob: Optional[str] = None) -> Tuple[List[str], int]:
    """Every searchable text file, newest first, and how many text files were
    left out for being over CONTENT_MAX_BYTES."""
    ensure_schema()
    sel = _text_scope(under, name_glob)
    if sel is None:
        return [], 0
    by_id, sql, params, _scope_unused = sel
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT folder_id, rel_path FROM library_files WHERE {sql} ORDER BY mtime DESC LIMIT %s",
                        params + [CONTENT_MAX_FILES])
            paths = [os.path.join(by_id[f], rel) for f, rel in cur.fetchall() if f in by_id]
            big_sql = sql.replace("size <= %s", "size > %s", 1)
            cur.execute(f"SELECT count(*) FROM library_files WHERE {big_sql}", params)
            return paths, int(cur.fetchone()[0])
    finally:
        conn.close()


def search_content(query: str, under: Optional[str] = None, name_glob: Optional[str] = None,
                   limit: int = 20, budget_seconds: float = 15.0, likely_only: bool = False) -> Dict[str, Any]:
    """Text files in the library that contain `query` (exact words, any case),
    with the first matching lines of each.

    Reads the files where they are, in parallel: first those in folders whose
    name shares a word with the query, and only when none of them match, every
    text file, newest first, until the time budget runs out. `scope` in the
    result says which of the two the answer covers.
    """
    from backend.utils.path_safety import is_sensitive

    started = time.monotonic()
    workers = max(2, min(8, (os.cpu_count() or 4) // 2))
    likely = [p for p in likely_text_files(query, under, name_glob) if not is_sensitive(p)]
    hits: List[Dict[str, Any]] = []
    if likely:
        found = _grep_files(query, likely, workers)
        hits = [{"path": p, "lines": found[p]} for p in likely if p in found]
    if hits or likely_only:
        return {"hits": hits[:limit], "searched": len(likely), "candidates": None, "too_big": 0,
                "scope": "likely", "complete": False, "seconds": round(time.monotonic() - started, 1)}
    paths, too_big = all_text_files(under, name_glob)
    done = set(likely)
    paths = [p for p in paths if p not in done and not is_sensitive(p)]
    searched = 0
    batch = 1500 * workers
    for start in range(0, len(paths), batch):
        if time.monotonic() - started > budget_seconds or len(hits) >= limit:
            break
        chunk = paths[start:start + batch]
        found = _grep_files(query, chunk, workers)
        searched += len(chunk)
        hits.extend({"path": p, "lines": found[p]} for p in chunk if p in found)
    return {"hits": hits[:limit], "searched": searched + len(likely), "candidates": len(paths) + len(likely),
            "too_big": too_big, "scope": "all", "complete": searched >= len(paths),
            "seconds": round(time.monotonic() - started, 1)}


def _grep_files(query: str, paths: List[str], workers: int) -> Dict[str, List[str]]:
    """{path: first matching lines} for the files containing `query`."""
    from concurrent.futures import ThreadPoolExecutor

    slices = [paths[i::workers] for i in range(workers)]
    wanted = set(paths)

    def run(part: List[str]) -> Dict[str, List[str]]:
        if not part:
            return {}
        try:
            # -I skips binaries, -F fixed string, -i any case, -H names the file,
            # -n numbers the line, -m 3 stops after three lines per file.
            proc = subprocess.run(["grep", "-IFinH", "-m", "3", "--", query] + part,
                                  capture_output=True, timeout=60)
            text = proc.stdout.decode("utf-8", "replace")
        except (OSError, subprocess.TimeoutExpired):
            return _scan_in_python(query, part)
        res: Dict[str, List[str]] = {}
        for line in text.splitlines():
            path, sep, rest = line.partition(":")
            # A path may itself hold ':'; extend until it names a searched file.
            while sep and path not in wanted and ":" in rest:
                more, sep, rest = rest.partition(":")
                path = path + ":" + more
            if path in wanted:
                res.setdefault(path, []).append(rest.strip()[:240])
        return res

    out: Dict[str, List[str]] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for res in pool.map(run, slices):
            out.update(res)
    return out


def _scan_in_python(query: str, paths: List[str]) -> Dict[str, List[str]]:
    """Content match without the grep program (Windows, or grep missing)."""
    needle = query.lower()
    res: Dict[str, List[str]] = {}
    for path in paths:
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                for n, line in enumerate(fh, 1):
                    if needle in line.lower():
                        res.setdefault(path, []).append(f"{n}:{line.strip()[:240]}")
                        if len(res[path]) >= 3:
                            break
        except OSError:
            continue
    return res


def prompt_map(max_chars: int = 1600) -> str:
    """The library folders and what is in them, for the chat's system prompt.
    Empty when there are none."""
    try:
        folders = list_folders()
    except Exception:
        return ""
    if not folders:
        return ""
    lines = []
    for f in folders:
        head = f"- {f['path']}"
        if f["label"] and f["label"] != os.path.basename(f["path"]):
            head += f" ({f['label']})"
        head += f": {f['file_count']:,} files"
        if f["description"]:
            head += f". {f['description']}"
        lines.append(head)
    text = "\n".join(lines)
    return text[:max_chars]


_QUOTED = re.compile(r"[\"\u201c']([^\"\u201d']{3,80})[\"\u201d']")
_TITLE_RUN = re.compile(r"\b[A-Z][\w'&-]*(?:\s+(?:of|the|and|for|de)?\s*[A-Z0-9][\w'&-]*){1,6}")
_PATHLIKE = re.compile(r"(?<![\w@])[\w~/][\w/-]*[._-][\w./-]{2,}")


def named_things(message: str, most: int = 3) -> List[str]:
    """Names in a message worth looking up in the library: quoted text, runs of
    capitalised words ("Music Monetization Project") and file- or site-like
    tokens ("grunge-alternative.com", "plan_v2.md")."""
    found: List[str] = []
    for pattern in (_QUOTED, _TITLE_RUN, _PATHLIKE):
        for m in pattern.finditer(message or ""):
            text = (m.group(1) if pattern is _QUOTED else m.group(0)).strip(" .,;:!?")
            if len(text) >= 4 and text.lower() not in {f.lower() for f in found}:
                found.append(text)
    return found[:most]


def pre_turn_note(message: str) -> str:
    """What the library folders hold under the names in a chat message, as text
    for the model's context; empty when there are no library folders, no names
    in the message, or nothing found. Costs a catalog lookup and a read of the
    files in folders named like each name: tens of milliseconds.
    """
    try:
        if not folder_roots():
            return ""
        home = os.path.expanduser("~")

        def short(path: str) -> str:
            return "~" + path[len(home):] if path.startswith(home + os.sep) else path

        blocks = []
        for name in named_things(message):
            # Things named like it first (the folder itself), then files that say it.
            named = find(name, "any", 3)["matches"]
            lines = [f"  - {short(full)}{' (folder)' if is_dir else ''} (named like it)"
                     for full, is_dir, _size, _mtime in named]
            listed = {m[0] for m in named}
            for hit in search_content(name, limit=4, likely_only=True)["hits"]:
                if hit["path"] not in listed:
                    first = hit["lines"][0][:140] if hit["lines"] else ""
                    lines.append(f"  - {short(hit['path'])} (contains it: {first})")
            if lines:
                blocks.append(f"\"{name}\":\n" + "\n".join(lines[:6]))
        if not blocks:
            return ""
        return ("Found in the person's library folders for the names in this message. These are their own "
                "files: read the most relevant with read_file and answer from what it says, before "
                "anything else you know or the knowledge base returns.\n" + "\n".join(blocks))
    except Exception:
        logger.debug("library pre-turn lookup skipped", exc_info=True)
        return ""
