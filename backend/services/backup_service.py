# backend/services/backup_service.py
"""Backup and restore utilities for guaardvark.

This module provides a central place to create and restore backup
archives for the application. Both full and granular backups are
supported. Backup archives are standard ZIP files containing a
``guaardvark_backup.json`` manifest file and any referenced files.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Dict, List, Optional
from urllib.parse import parse_qs, unquote, urlparse
from zipfile import ZIP_DEFLATED, ZipFile

from flask import Flask, current_app, has_app_context
from sqlalchemy import text

from backend import config, models
from backend.utils.path_guard import PathEscapesRoot, contained, contained_path

logger = logging.getLogger(__name__)

# Minimum number of table entries a healthy pg_dump must contain.
#
# The app declares about 67 SQLAlchemy models. A real dump's pg_restore TOC lists
# at least one TABLE entry per persisted model (plus indexes/constraints/sequences,
# which we don't count). We set the floor comfortably below that to tolerate
# legitimate variance (association tables, models not yet migrated, abstract
# bases) while still catching the failure mode this guard exists for: an empty
# or near-empty dump shipped because pg_dump silently produced garbage. A dump
# listing < 30 tables is treated as a placebo backup and fails the task.
MIN_DUMP_TABLE_COUNT = 30


# Standard patterns to ignore in all backups (junk, temporary, or generated files).
#
# Virtualenv globs note: shutil.ignore_patterns uses fnmatch, so 'venv' is an
# EXACT match — it won't catch sibling venvs like audio_foundry/venv-music
# (which the music backend uses to isolate ACE-Step's transformers pin from
# Chatterbox's). We list both the bare name and the prefix-glob, plus the
# dotted variants, to cover every venv layout we ship.
GLOBAL_IGNORE_PATTERNS = [
    '__pycache__', '*.pyc', '*.pyo', 'node_modules', 'dist', 'build',
    # Keep .gitignore in releases (root + plugin ignores). Drop only VCS metadata.
    '.git',
    'venv', 'venv-*', '.venv', '.venv-*', 'env', 'env-*',
    '.DS_Store', 'Thumbs.db',
    '.pytest_cache', '.coverage', '*.egg-info',
    '.claud', '.claude', 'claude.*', 'gemini.*', '*.code-workspace',
    '.cursorignore', '*__review__*', '*.zip',
    'compare-folders-tmp', '*.db', '*.sqlite', '*.sqlite3',
    'whisper.cpp', 'piper', 'piper-models', 'whisper-models',
    # AI model files — never include in backups (re-downloadable)
    '*.safetensors', '*.ckpt', '*.pt', '*.pth', '*.bin', '*.onnx',
    '*.gguf', '*.ggml', 'models', 'checkpoints', 'ComfyUI',
    # Packet captures, GeoIP databases and OS packages are never code. A
    # 2026-08-29 code release came out at 451 MB; 475 MB of it (compressed)
    # was one plugin's pcaps, DB-IP .mmdb files and a google-chrome.deb.
    '*.pcap', '*.pcapng', '*.mmdb', '*.mmdb.gz', '*.deb', '*.rpm',
    # A plugin's previous install kept after an upgrade (half of a 98 MB code
    # release on 2026-10-22), plugin run caches (logs, request-state keys),
    # install stamps and the single-slot .backup copies edits leave beside a
    # file. No source file is named "cache".
    'ComfyUI.prev*', 'cache', '*.key', '*.backup',
    '.requirements_installed', '.custom_nodes_installed',
]

# Plugin folders a code release leaves behind, relative to the repo root: what an
# Install writes into the checkout (a tool fetched from upstream, downloaded
# programs) and a plugin's own runtime state, which holds the machine's keys
# and network identity. A release unpacked elsewhere must not carry those, and
# each plugin re-creates its folder there. On 2026-12-07 these two took a code
# release from 19 MB to 65 MB.
CODE_RELEASE_SKIP_PATHS = (
    "plugins/remote_access/data",
    "plugins/lora_trainer/ai-toolkit",
)


def _stays_out_of_release(rel: str) -> bool:
    """CODE_RELEASE_SKIP_PATHS, plus plugins/<id>/local, which one install adds to a plugin for itself."""
    parts = rel.split("/")
    return rel in CODE_RELEASE_SKIP_PATHS or (len(parts) == 3 and parts[0] == "plugins" and parts[2] == "local")


# Source trees where a folder called "models" (or another name the ignore list
# reserves for downloads and build output) is code: the weights rule dropped
# frontend/src/components/models, which three pages import, and backend/tests/models.
SOURCE_TREES = ("frontend/src", "backend/tests")
SOURCE_FOLDER_NAMES = frozenset({"models", "checkpoints", "cache", "build", "env"})

# Same as GLOBAL_IGNORE_PATTERNS but WITHOUT database file exclusions (*.db, *.sqlite, *.sqlite3)
# Used when copying data directories.
# pg_restore runs in one transaction, so a run stopped by either limit changes nothing.
RESTORE_LOCK_TIMEOUT = "60s"
RESTORE_TIMEOUT_S = 3600

DATA_IGNORE_PATTERNS = [
    '__pycache__', '*.pyc', '*.pyo', 'node_modules', 'dist', 'build',
    '.git',
    'venv', 'venv-*', '.venv', '.venv-*', 'env', 'env-*',
    '.DS_Store', 'Thumbs.db',
    '.pytest_cache', '.coverage', '*.egg-info',
    '.claud', '.claude', 'claude.*', 'gemini.*', '*.code-workspace',
    '.cursorignore', '*__review__*', '*.zip',
    'compare-folders-tmp',
    # AI model files — never include in backups
    '*.safetensors', '*.ckpt', '*.pt', '*.pth', '*.bin', '*.onnx',
    '*.gguf', '*.ggml',
    # The agent browser's profiles: saved sign-ins, cookies and their key.
    'firefox_profile', 'chromium_profile',
]

# Folders whose weight files a backup keeps even though weights are ignored
# everywhere else: these are the person's own work (LoRAs they trained), a
# few tens of MB each, not downloadable models.
KEEP_WEIGHTS_UNDER = ("data/training/loras",)
_WEIGHT_SUFFIXES = ('.safetensors', '.ckpt', '.pt', '.pth', '.bin')

# Backups a person pinned stay out of every automatic deletion. The list
# lives beside the zips so it travels with them.
PINNED_FILE = "pinned.json"


class BackupPinned(Exception):
    """Raised when a pinned backup would be deleted."""


def _data_ignore(project_root) -> callable:
    """shutil ignore function: DATA_IGNORE_PATTERNS, except weights under KEEP_WEIGHTS_UNDER."""
    base = shutil.ignore_patterns(*DATA_IGNORE_PATTERNS, '*.tmp')
    root = Path(project_root).resolve()
    keep_dirs = [(root / k).resolve() for k in KEEP_WEIGHTS_UNDER]

    def ignore(dirname, names):
        ignored = set(base(dirname, names))
        try:
            here = Path(dirname).resolve()
        except OSError:
            return ignored
        if any(here == k or k in here.parents for k in keep_dirs):
            for n in list(ignored):
                if n.lower().endswith(_WEIGHT_SUFFIXES):
                    ignored.discard(n)
        return ignored

    return ignore


def _keep_source_folders(ignore, project_root) -> callable:
    """Wrap a shutil ignore function so SOURCE_FOLDER_NAMES survive under SOURCE_TREES."""
    root = Path(project_root).resolve()

    def keep(dirname, names):
        ignored = set(ignore(dirname, names))
        try:
            rel = Path(dirname).resolve().relative_to(root).as_posix()
        except ValueError:
            return ignored
        if any(rel == tree or rel.startswith(tree + "/") for tree in SOURCE_TREES):
            ignored -= {n for n in names if n in SOURCE_FOLDER_NAMES and os.path.isdir(os.path.join(dirname, n))}
        return ignored

    return keep


def _staging_dir() -> str:
    """Where a backup is assembled before it is zipped.

    The system temp dir is a RAM disk on many Linux installs, so a multi-GB
    backup staged there costs that much memory; staging next to the zips
    keeps it on the same disk as the result."""
    path = os.path.join(config.BACKUP_DIR, ".staging")
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def _private_backup_dir() -> None:
    """Create BACKUP_DIR if needed and keep it to its owner."""
    os.makedirs(config.BACKUP_DIR, exist_ok=True)
    try:
        os.chmod(config.BACKUP_DIR, 0o700)
    except OSError as e:
        logger.warning("Could not restrict %s to its owner: %s", config.BACKUP_DIR, e)


def _private_zip(zip_path, mode: int = 0o600) -> ZipFile:
    """A new backup zip that only its owner can read, from the first byte."""
    os.close(os.open(zip_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode))
    try:
        os.chmod(zip_path, mode)
    except OSError as e:
        logger.warning("Could not set the permissions of %s: %s", zip_path, e)
    return ZipFile(zip_path, "w", ZIP_DEFLATED)


# A code release is made to be carried to another machine, often by another
# account or over a share, so whoever is handed the file can read it.
CODE_RELEASE_ZIP_MODE = 0o644


_ALL_COMPONENTS = [
    "clients",
    "documents",
    "projects",
    "tasks",
    "websites",
    "chats",
    "rules",
    "system_settings",
]


# .env sanitizer rules for code-release backups
# ──────────────────────────────────────────────────────────────────────────
# A code-release zip is meant to be unpacked on a new machine and booted
# with `./start.sh` — no manual config. So the sanitizer's job is:
#   - strip values the new machine MUST regenerate locally (Redis password,
#     DATABASE_URL, SECRET_KEY) so start.sh / start_redis.sh / start_postgres.sh
#     can provision them fresh;
#   - preserve account-level credentials the user wants to ride along
#     (ANTHROPIC_API_KEY, DISCORD_BOT_TOKEN, HF_TOKEN, etc.) so plugins work
#     out of the box;
#   - fence off any line whose value embeds a literal absolute path
#     (machine-specific, breaks portability).
#
# A loud header at the top reminds anyone reading the file that it still
# holds live credentials and must not be shared publicly.
_SANITIZE_HEADER_MARKER = "# Sanitized for code release"
_ENV_COMMENT_OUT_KEYS = frozenset({
    "DATABASE_URL",     # start_postgres.sh writes this on first launch
    "GUAARDVARK_ROOT",  # filesystem-specific
    "SECRET_KEY",       # start.sh generates a fresh one if missing
})
_ENV_REDIS_URL_KEYS = frozenset({
    "REDIS_URL",
    "CELERY_BROKER_URL",
    "CELERY_RESULT_BACKEND",
})
# Reset value for Redis-family keys — passwordless local URL. start_redis.sh
# detects no password, provisions a fresh one, and rewrites all three keys.
# If start_redis.sh can't get sudo for the requirepass config, the backend
# still works because the local Redis is unauthed and the URL matches.
_ENV_REDIS_URL_RESET = "redis://localhost:6379/0"


def sanitize_env_for_release(env_text: str, project_root: str, home_dir: str) -> str:
    """Return a copy of `env_text` safe to ship in a code-release backup.

    Stripping rules — see module-level comment above for rationale.
    Re-running the sanitizer on already-sanitized input is idempotent: the
    header is only prepended once.
    """
    machine_paths = [project_root, home_dir]
    out: list[str] = []

    # Skip prepending the header if input already starts with one (idempotent
    # re-sanitization, e.g. when someone makes a code release of a machine
    # that was itself bootstrapped from a code release).
    has_existing_header = any(
        line.lstrip().startswith(_SANITIZE_HEADER_MARKER)
        for line in env_text.splitlines()[:5]
    )
    if not has_existing_header:
        out.extend([
            f"{_SANITIZE_HEADER_MARKER} — machine-specific values stripped, regenerated by start.sh.",
            "# WARNING: this file may still contain account-level credentials",
            "# (API keys, bot tokens). Do NOT share publicly without first",
            "# scrubbing ANTHROPIC_API_KEY, DISCORD_BOT_TOKEN, HF_TOKEN, etc.",
            "",
        ])

    for line in env_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            out.append(stripped)
            continue
        if "=" not in stripped:
            out.append(stripped)
            continue
        key, _, value = stripped.partition("=")
        key = key.strip()
        if key in _ENV_COMMENT_OUT_KEYS:
            out.append(f"# {key}=  # auto-generated on first launch")
            continue
        if key in _ENV_REDIS_URL_KEYS:
            out.append(f"{key}={_ENV_REDIS_URL_RESET}")
            continue
        if any(p and p in value for p in machine_paths):
            out.append(f"# {key}=  # contained machine-specific path")
            continue
        out.append(stripped)

    return "\n".join(out) + "\n"


def _create_app() -> Flask:
    """Return a minimal Flask app with DB configured."""
    app = Flask("backup_service")
    app.config.from_object(config)
    app.config.setdefault("SQLALCHEMY_DATABASE_URI", config.DATABASE_URL)
    models.db.init_app(app)
    return app


def _ensure_document_folder_column() -> None:
    """Ensure the documents table has folder_id (legacy DB compatibility)."""
    try:
        result = models.db.session.execute(
            text("SELECT column_name FROM information_schema.columns "
                 "WHERE table_name = 'documents' AND column_name = 'folder_id'")
        )
        if result.fetchone() is None:
            logger.warning("Adding missing documents.folder_id column (legacy DB)")
            models.db.session.execute(text("ALTER TABLE documents ADD COLUMN folder_id INTEGER"))
            models.db.session.execute(
                text("CREATE INDEX IF NOT EXISTS idx_documents_folder_id ON documents(folder_id)")
            )
            models.db.session.commit()
    except Exception as exc:
        logger.warning("Failed to ensure documents.folder_id column: %s", exc)


def _rel_path(path: str, base: str) -> str:
    p = Path(path)
    if p.is_absolute():
        try:
            rel = p.relative_to(base)
        except ValueError:
            rel = p.name
    else:
        rel = Path(path)
    return str(rel).replace(os.sep, "/")


def _rel_to_root(path: Path) -> str:
    """Return a POSIX path relative to GUAARDVARK_ROOT, or basename fallback."""
    try:
        return path.resolve().relative_to(Path(config.GUAARDVARK_ROOT).resolve()).as_posix()
    except Exception:
        return path.name


def _gather_clients(session) -> tuple[list, dict[str, str]]:
    clients = []
    files: Dict[str, str] = {}
    base = Path(config.UPLOAD_FOLDER)
    for c in session.query(models.Client).all():
        data = c.to_dict()
        logo = data.get("logo_path")
        if logo:
            abs_logo = base / logo if not os.path.isabs(logo) else Path(logo)
            rel = _rel_to_root(abs_logo)
            data["logo_path"] = rel
            if abs_logo.is_file():
                files[rel] = str(abs_logo)
            else:
                logger.warning("Missing logo for client %s: %s", c.name, abs_logo)
        clients.append(data)
    return clients, files


def _gather_documents(session) -> tuple[list, dict[str, str]]:
    docs = []
    files: Dict[str, str] = {}
    base = Path(config.UPLOAD_FOLDER)
    for d in session.query(models.Document).all():
        data = d.to_dict()
        path = data.get("path")
        if path:
            abs_file = Path(path)
            if not abs_file.is_absolute():
                abs_file = base / path
            rel = _rel_to_root(abs_file)
            data["path"] = rel
            if abs_file.is_file():
                files[rel] = str(abs_file)
            else:
                logger.warning("Missing document file %s", abs_file)
        docs.append(data)
    return docs, files


def _gather_chats(session) -> list:
    sessions = []
    for s in session.query(models.LLMSession).all():
        sessions.append(
            {
                "id": s.id,
                "user": s.user,
                "created_at": s.created_at.isoformat() if s.created_at else None,
                "messages": [
                    m.to_dict()
                    for m in s.messages.order_by(models.LLMMessage.timestamp).all()
                ],
            }
        )
    return sessions


def _gather_system_settings(session) -> tuple[list, dict[str, str]]:
    settings = []
    files: Dict[str, str] = {}
    base = Path(config.UPLOAD_FOLDER)
    for s in session.query(models.SystemSetting).all():
        data = s.to_dict()
        if s.key == "logo_path" and s.value:
            logo_path = Path(s.value)
            if not logo_path.is_absolute():
                logo_path = base / s.value
            rel = _rel_to_root(logo_path)
            data["value"] = rel
            if logo_path.is_file():
                files[rel] = str(logo_path)
        settings.append(data)
    return settings, files


def _external_symlinks(dirname: str, names, project_root) -> set:
    """Return the entries in `names` that are symlinks resolving outside `project_root`.

    A plugin that lives elsewhere on disk and is symlinked into plugins/ is not
    part of this checkout, and a release cannot carry it usefully: on another
    machine the link would dangle. shutil.copytree follows symlinks by default,
    so without this an external plugin's whole tree lands in the archive.
    """
    if project_root is None:
        return set()
    root = Path(project_root).resolve()
    skipped = set()
    for name in names:
        full = os.path.join(dirname, name)
        if not os.path.islink(full):
            continue
        target = Path(full).resolve()
        if root != target and root not in target.parents:
            logger.info("Skipping symlink outside project: %s -> %s", full, target)
            skipped.add(name)
    return skipped


def _create_plugin_ignore_function(project_root=None):
    """Create an ignore function for plugins directory that excludes large data/training directories.

    Symlinks under plugins/ that point outside `project_root` are skipped too.
    """
    standard_ignore = shutil.ignore_patterns(
        *GLOBAL_IGNORE_PATTERNS,
        '*.bin',
        '*.onnx',
        '*.so',
        '*.so.*',
        '*.a',
        '*.o',
        'whisper-cli',
        'libwhisper*',
    )
    
    def ignore_plugins(dirname, names):
        """Ignore large plugin subdirectories (data/training) that shouldn't be in backups."""
        ignored = set()
        
        # Determine path relative to plugins root
        rel_dir = os.path.basename(dirname)
        
        # For the training plugin, ignore heavy data directories but KEEP scripts/ and documentation
        if rel_dir == 'training' or dirname.endswith('plugins/training'):
            for name in names:
                if name in ['datasets', 'processed', 'raw_transcripts', 'output', 'batch_input']:
                    ignored.add(name)
        
        # General plugin level exclusions
        if rel_dir == 'plugins' or dirname.endswith('plugins'):
            for name in names:
                if name in ['output', 'batch_input']:
                    ignored.add(name)
        
        # Apply standard ignore patterns
        standard_ignored = standard_ignore(dirname, names)
        
        return ignored | set(standard_ignored) | _external_symlinks(dirname, names, project_root)
    
    return ignore_plugins


def _parse_database_url(db_url: str) -> dict:
    """Parse a PostgreSQL DATABASE_URL into connection components."""
    parsed = urlparse(db_url)
    options = parse_qs(parsed.query)  # ?host= names a socket folder
    return {
        "host": options.get("host", [""])[0] or unquote(parsed.hostname or "") or "localhost",
        "port": options.get("port", [""])[0] or str(parsed.port or 5432),
        "user": unquote(parsed.username or "") or "guaardvark",
        "password": unquote(parsed.password or ""),
        "dbname": unquote(parsed.path.lstrip("/")) or "guaardvark",
    }


def _effective_db_url() -> str:
    """The database the running application is actually connected to.

    Inside an app context that is ``SQLALCHEMY_DATABASE_URI``; outside one it is
    ``config.DATABASE_URL``. The distinction is the whole safety story:
    2026-08-29 a unit test built its Flask app on sqlite while this module read
    ``config.DATABASE_URL`` (the real Postgres), took a pg_dump of the live
    database and then ran ``pg_restore --clean`` into it — every table dropped.
    Dumps and restores now target only the database the app itself uses."""
    if has_app_context():
        uri = current_app.config.get("SQLALCHEMY_DATABASE_URI")
        if uri:
            return str(uri)
    return config.DATABASE_URL or ""


def _dump_dbname(dump_path: Path) -> Optional[str]:
    """The ``dbname`` recorded in a custom-format dump's header, or None."""
    try:
        res = subprocess.run(
            ["pg_restore", "--list", str(dump_path)],
            capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    m = re.search(r"^;\s+dbname:\s*(\S+)", res.stdout, re.M)
    return m.group(1) if m else None


def _write_restore_toc(dump_path: Path, toc_path: Path) -> bool:
    """Write a pg_restore TOC that leaves extensions alone.

    Extensions (pgvector) are provisioned by the database setup, not by a
    restore, and the application role does not own them; with ``--clean`` the
    DROP EXTENSION line failed with "must be owner of extension vector" AFTER
    every table had already been dropped (2026-08-29). Skipping the EXTENSION
    entries keeps the restore to the objects the role owns."""
    try:
        res = subprocess.run(
            ["pg_restore", "--list", str(dump_path)],
            capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as e:
        logger.error("pg_restore --list failed: %s", e)
        return False
    if res.returncode != 0:
        logger.error("pg_restore --list failed (rc=%d): %s", res.returncode, res.stderr[:300])
        return False
    kept = [ln for ln in res.stdout.splitlines() if " EXTENSION " not in ln and " EXTENSION -" not in ln]
    toc_path.write_text("\n".join(kept) + "\n")
    return True


def _create_pg_dump(dest_path: Path) -> bool:
    """Create a PostgreSQL dump file using pg_dump.

    Args:
        dest_path: Where to write the SQL dump file.

    Returns:
        True if the dump was created successfully, False otherwise.
    """
    db_url = _effective_db_url()
    if not db_url or not db_url.startswith("postgresql"):
        logger.warning("The application database is not PostgreSQL, skipping pg_dump")
        return False

    params = _parse_database_url(db_url)
    env = os.environ.copy()
    env["PGPASSWORD"] = params["password"]

    try:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            [
                "pg_dump",
                "-h", params["host"],
                "-p", params["port"],
                "-U", params["user"],
                "--no-owner",
                "--no-acl",
                "-F", "c",  # Custom format (compressed, supports pg_restore)
                "-f", str(dest_path),
                params["dbname"],
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if result.returncode == 0:
            size_mb = dest_path.stat().st_size / (1024 * 1024)
            logger.info("PostgreSQL dump created: %s (%.2f MB)", dest_path, size_mb)
            # Restore-verify: a dump that pg_dump "succeeded" on is still a
            # placebo if it's empty/unlistable. Prove it can be read back and
            # contains a sane number of tables before trusting it.
            return _verify_pg_dump(dest_path)
        else:
            logger.error("pg_dump failed (rc=%d): %s", result.returncode, result.stderr)
            return False
    except FileNotFoundError:
        logger.error("pg_dump command not found. Install postgresql-client.")
        return False
    except subprocess.TimeoutExpired:
        logger.error("pg_dump timed out after 300 seconds")
        return False
    except Exception as e:
        logger.error("pg_dump failed: %s", e)
        return False


def _verify_pg_dump(dump_path: Path) -> bool:
    """Verify a freshly written pg_dump is restorable and non-trivial.

    Deep verification (preferred): run ``pg_restore --list`` against the dump
    and count the ``TABLE`` entries in the archive's table of contents. This
    reads the dump exactly the way a restore would parse it, without touching
    the live database, and proves the archive is well-formed. We require at
    least ``MIN_DUMP_TABLE_COUNT`` tables so a near-empty dump can't pass.

    Shallow fallback: if the ``pg_restore`` binary is unavailable, we cannot
    parse the custom-format archive ourselves, so we degrade to a
    file-exists + size>0 check and log loudly that deep verification was
    skipped. This is weaker (it won't catch a truncated/corrupt archive that
    is still non-empty) but is the best we can do without the tool.

    Returns:
        True if the dump passes verification, False if it should be rejected.
    """
    # Basic existence / non-empty gate (cheap, always runs).
    try:
        if not dump_path.exists() or dump_path.stat().st_size == 0:
            logger.error("pg_dump verification failed: dump missing or empty: %s", dump_path)
            return False
    except OSError as e:
        logger.error("pg_dump verification failed: cannot stat %s: %s", dump_path, e)
        return False

    try:
        result = subprocess.run(
            ["pg_restore", "--list", str(dump_path)],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except FileNotFoundError:
        # No pg_restore: degrade to the shallow size check we already passed.
        logger.warning(
            "pg_restore not found — deep dump verification SKIPPED. "
            "Accepting dump on file-size>0 check only (%s, %d bytes). "
            "Install postgresql-client to enable table-count verification.",
            dump_path, dump_path.stat().st_size,
        )
        return True
    except subprocess.TimeoutExpired:
        logger.error("pg_dump verification failed: pg_restore --list timed out")
        return False
    except Exception as e:
        logger.error("pg_dump verification failed: pg_restore --list error: %s", e)
        return False

    if result.returncode != 0:
        logger.error(
            "pg_dump verification failed: dump is unlistable (rc=%d): %s",
            result.returncode, result.stderr[:500],
        )
        return False

    # Count TABLE entries in the TOC. Lines look like:
    #   "123; 1259 16456 TABLE public clients guaardvark"
    table_count = sum(
        1 for line in result.stdout.splitlines()
        if " TABLE " in line and not line.lstrip().startswith(";")
    )
    if table_count < MIN_DUMP_TABLE_COUNT:
        logger.error(
            "pg_dump verification failed: dump lists only %d tables "
            "(expected >= %d) — treating as a placebo backup.",
            table_count, MIN_DUMP_TABLE_COUNT,
        )
        return False

    logger.info("pg_dump verified: %d tables listed (>= %d floor)", table_count, MIN_DUMP_TABLE_COUNT)
    return True


def _end_other_sessions(params: Dict[str, str]) -> None:
    """Release every lock on this database so pg_restore can take its own.

    --clean needs an exclusive lock on each table, and a session left idle in a
    transaction holds a lock on whatever it last read, so with the app running
    pg_restore otherwise waits on it until it is killed. Workers reconnect on
    their next query (pool_pre_ping).
    """
    if has_app_context():
        try:
            models.db.session.remove()
            models.db.engine.dispose()
        except Exception as e:  # noqa: BLE001 — pg_restore's lock timeout still bounds the wait
            logger.warning("Could not release this process's database sessions: %s", e)
    try:
        import psycopg2

        conn = psycopg2.connect(
            host=params["host"], port=params["port"], user=params["user"],
            password=params["password"], dbname=params["dbname"],
        )
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = current_database() AND usename = current_user "
                "AND pid <> pg_backend_pid()"
            )
            logger.info("Ended %d session(s) before pg_restore", cur.rowcount)
        conn.close()
    except Exception as e:  # noqa: BLE001 — pg_restore's lock timeout still bounds the wait
        logger.warning("Could not end other database sessions before restore: %s", e)


def _restore_pg_dump(dump_path: Path, sanity_check=None) -> bool:
    """Restore a PostgreSQL dump file using pg_restore.

    Args:
        dump_path: Path to the .pgdump file.
        sanity_check: Optional zero-arg callable invoked AFTER a restore that
            otherwise looks successful. It must return True if the restored DB
            is sane (e.g. an expected row/table is present) and False/raise
            otherwise. This is the post-restore assertion hook: a restore is
            only reported as success if this also passes.
            Defaults to a basic public table count >=30 (pg_restore -l style
            smoke per infra audit / charter "backup never restored is placebo").
            Caller can still pass custom for deeper checks (e.g. indexes if ever wired, row counts).

    Returns:
        True if restore succeeded (and sanity_check, if given, passed).

    Follow-up: deep restore verification (row counts vs. the dump's manifest,
    index integrity) is not yet wired here. Pass ``sanity_check`` from
    the caller, or run a smoke query against the restored DB, until that lands.
    Note: knowledge-base embeddings live in pgvector tables inside this database,
    so they are captured by the dump and restored with it. The restore target must
    have the ``vector`` extension available, or those tables will fail to restore.
    """
    db_url = _effective_db_url()
    if not db_url or not db_url.startswith("postgresql"):
        logger.warning("The application database is not PostgreSQL, skipping pg_restore")
        return False

    params = _parse_database_url(db_url)
    # A dump is restored only into the database it was taken from. A dump of
    # another product's database (or another machine's) must never land here
    # with --clean in front of it.
    source_db = _dump_dbname(dump_path)
    if source_db is not None and source_db != params["dbname"]:
        logger.error(
            "Refusing to restore: dump is of database %r, this application uses %r",
            source_db, params["dbname"],
        )
        return False
    # Undo path: dump what is there now before --clean removes it.
    try:
        safety_dir = Path(config.BACKUP_DIR) / "pre-restore"
        safety_dir.mkdir(parents=True, exist_ok=True)
        safety_path = safety_dir / f"{params['dbname']}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pgdump"
        if _create_pg_dump(safety_path):
            logger.info("Pre-restore safety dump written: %s", safety_path)
        else:
            logger.warning("Pre-restore safety dump could not be verified (%s); continuing", safety_path)
    except Exception as e:  # noqa: BLE001 — the safety net must not block the restore itself
        logger.warning("Pre-restore safety dump failed: %s", e)
    toc_path = dump_path.with_suffix(".toc")
    if not _write_restore_toc(dump_path, toc_path):
        return False
    _end_other_sessions(params)
    env = os.environ.copy()
    env["PGPASSWORD"] = params["password"]
    # A session that comes back mid-restore makes it wait, never hang.
    env["PGOPTIONS"] = f"-c lock_timeout={RESTORE_LOCK_TIMEOUT}"

    try:
        result = subprocess.run(
            [
                "pg_restore",
                "-h", params["host"],
                "-p", params["port"],
                "-U", params["user"],
                "-d", params["dbname"],
                "--no-owner",
                "--no-acl",
                "--clean",
                "--if-exists",
                # All of it or none of it, and stops at the first error. --clean
                # runs first, so without this a restore that stops part-way leaves
                # the database without its foreign keys and indexes.
                "--single-transaction",
                "-L", str(toc_path),
                str(dump_path),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=RESTORE_TIMEOUT_S,
        )

        restore_ok = False
        if result.returncode == 0:
            logger.info("PostgreSQL restore completed successfully")
            restore_ok = True
        else:
            # With --single-transaction a non-zero rc is a genuine failure. We no
            # longer treat "stderr merely mentions a warning" as success — that
            # heuristic let partial/failed restores report success. The only
            # benign non-zero case we still tolerate is the post-restore summary
            # "errors ignored on restore: N" where N is 0 (no objects failed).
            stderr_lower = result.stderr.lower()
            m = re.search(r"errors ignored on restore:\s*(\d+)", stderr_lower)
            if m and int(m.group(1)) == 0:
                logger.warning(
                    "pg_restore exited non-zero (rc=%d) but reported 0 ignored "
                    "errors; treating as success. stderr: %s",
                    result.returncode, result.stderr[:500],
                )
                restore_ok = True
            else:
                logger.error(
                    "pg_restore failed (rc=%d): %s",
                    result.returncode, result.stderr[:1000],
                )
                return False

        # Post-restore sanity assertion: a restore that pg_restore is happy with
        # can still leave the DB in a state the caller knows is wrong. Only
        # report success if the sanity_check agrees.
        # Default to a basic table-count smoke (per infra audit / charter:
        # "a backup never restored is a placebo"; "pg_restore -l table-count assert").
        if restore_ok:
            if sanity_check is None:
                def _default_sanity() -> bool:
                    try:
                        env2 = os.environ.copy()
                        env2["PGPASSWORD"] = params["password"]
                        res = subprocess.run(
                            [
                                "psql", "-h", params["host"], "-p", params["port"],
                                "-U", params["user"], "-d", params["dbname"],
                                "-t", "-c",
                                "SELECT count(*) FROM information_schema.tables WHERE table_schema='public';"
                            ],
                            env=env2, capture_output=True, text=True, timeout=30
                        )
                        if res.returncode == 0:
                            count_str = (res.stdout or "").strip()
                            count = int(count_str) if count_str else 0
                            logger.info("default restore sanity: %d public tables", count)
                            return count >= 30  # reasonable floor for Guaardvark schema
                        logger.warning("default restore sanity psql failed rc=%s", res.returncode)
                        return False
                    except Exception as e:
                        logger.warning("default restore sanity failed: %s", e)
                        return False
                sanity_check = _default_sanity

            try:
                if not sanity_check():
                    logger.error("pg_restore post-restore sanity check returned False")
                    return False
            except Exception as e:
                logger.error("pg_restore post-restore sanity check raised: %s", e)
                return False

        return restore_ok
    except FileNotFoundError:
        logger.error("pg_restore command not found. Install postgresql-client.")
        return False
    except subprocess.TimeoutExpired:
        logger.error("pg_restore timed out after %d seconds", RESTORE_TIMEOUT_S)
        return False
    except Exception as e:
        logger.error("pg_restore failed: %s", e)
        return False


def _generate_backup_filename(backup_type: str, name: str | None = None) -> str:
    """Generate a backup filename with optional custom name.

    Args:
        backup_type: Type of backup (data, full, code_release)
        name: Optional custom name for the backup

    Returns:
        Filename string without extension
    """
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    if name:
        # Sanitize name: remove invalid filesystem characters
        safe_name = re.sub(r'[<>:"/\\|?*]', '_', name.strip())
        # Remove any leading/trailing dots and spaces
        safe_name = safe_name.strip('. ')
        # Limit length to avoid filesystem issues
        if len(safe_name) > 100:
            safe_name = safe_name[:100]
        backup_name = f"{safe_name}_{timestamp}"
    else:
        # Default naming based on backup type
        type_map = {
            "data": "guaardvark_data_backup",
            "full": "guaardvark_full_backup",
            "code_release": "guaardvark_code_release",
        }
        base_name = type_map.get(backup_type, "guaardvark_backup")
        backup_name = f"{base_name}_{timestamp}"

    return backup_name


def create_data_backup(components: List[str] | None = None, name: str | None = None, include_plugins: bool = False) -> str:
    """Create a data backup ZIP file and return its path.

    Backs up database components, uploaded files, state files, and context data.
    If components is None, all components are included. If a list is provided,
    only those components are backed up (granular mode).

    Args:
        components: Optional list of components to include (None = all)
        name: Optional custom name for the backup file
        include_plugins: If True, include the plugins/ directory (excluding models, datasets, etc.)
    """
    if components is None:
        components = list(_ALL_COMPONENTS)
    else:
        components = [c for c in components if c in _ALL_COMPONENTS]

    app_created = False
    if not has_app_context():
        app = _create_app()
        ctx = app.app_context()
        ctx.push()
        app_created = True
    try:
        models.db.create_all()
        session = models.db.session
        data: Dict[str, any] = {
            "version": "1.0",
            "backup_type": "data",
            "components": components,
            "backup_date": datetime.now().isoformat(),
            "system_info": {
                "python_version": str(sys.version),
                "platform": os.name,
                "project_root": str(config.GUAARDVARK_ROOT),
            },
        }
        file_map: Dict[str, str] = {}

        if "clients" in components:
            clients, files = _gather_clients(session)
            data["clients"] = clients
            file_map.update(files)
        if "projects" in components:
            data["projects"] = [
                p.to_dict() for p in session.query(models.Project).all()
            ]
        if "websites" in components:
            data["websites"] = [
                w.to_dict() for w in session.query(models.Website).all()
            ]
        if "tasks" in components:
            data["tasks"] = [t.to_dict() for t in session.query(models.Task).all()]
        if "documents" in components:
            docs, files = _gather_documents(session)
            data["documents"] = docs
            file_map.update(files)
        if "rules" in components:
            data["rules"] = [r.to_dict() for r in session.query(models.Rule).all()]
        if "chats" in components:
            data["chats"] = _gather_chats(session)
        if "system_settings" in components:
            settings, files = _gather_system_settings(session)
            data["system_settings"] = settings
            file_map.update(files)

        _private_backup_dir()
        backup_name = _generate_backup_filename("data", name)
        zip_path = contained(config.BACKUP_DIR, f"{backup_name}.zip")

        # The install root the app runs from — config.GUAARDVARK_ROOT, never
        # this file's location: a test (or a relocated install) must be able to
        # point it elsewhere. 2026-08-29: unit tests swept the real data/ tree
        # (800MB per test, into tmpfs) and restored over it because this was
        # hardcoded to the source checkout.
        project_root = Path(config.GUAARDVARK_ROOT)

        # State JSON files always included in data backups
        state_json_files = [
            "data/folder_state.json",
            "data/dashboard_state.json",
            "data/code_editor_state.json",
            "data/code_editor_session.json",
            "data/documents_windows_v2_state.json",
            "data/default__vector_store.json",
            "data/graph_store.json",
            "data/index_store.json",
            "data/docstore.json",
            "data/plugin_state.json",
        ]

        # Data directories always included
        data_directories = [
            "data/uploads/",
            "data/logos/",
            "data/context/",
            "data/conversations/",
            "data/training/knowledge/",
            "data/training/servo_logs/",
            "data/memory/",
            "data/agent/",
            "data/training/loras/",
        ]

        with TemporaryDirectory(dir=_staging_dir()) as tmpdir:
            tmp = Path(tmpdir)
            json_path = tmp / "guaardvark_backup.json"
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            for rel, src in file_map.items():
                dest = tmp / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.copy2(src, dest)
                except Exception as e:
                    logger.warning("Failed to copy %s: %s", src, e)

            # Copy state JSON files
            for json_file in state_json_files:
                src_path = project_root / json_file
                if src_path.exists() and src_path.is_file():
                    dest_path = tmp / json_file
                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        shutil.copy2(src_path, dest_path)
                    except Exception as e:
                        logger.warning("Failed to copy state file %s: %s", json_file, e)

            # Copy data directories
            for data_dir in data_directories:
                src_path = project_root / data_dir
                if src_path.exists() and src_path.is_dir():
                    dest_dir = tmp / data_dir
                    try:
                        shutil.copytree(
                            src_path, dest_dir,
                            ignore=_data_ignore(project_root),
                            dirs_exist_ok=True,
                        )
                    except Exception as e:
                        logger.warning("Failed to copy data directory %s: %s", data_dir, e)

            # Copy plugins directory if requested
            if include_plugins:
                plugins_src = project_root / "plugins"
                if plugins_src.exists() and plugins_src.is_dir():
                    plugins_dest = tmp / "plugins"
                    try:
                        shutil.copytree(
                            plugins_src, plugins_dest,
                            ignore=_create_plugin_ignore_function(project_root),
                        )
                        data["plugins_included"] = True
                        logger.info("Plugins directory included in data backup")
                    except Exception as e:
                        logger.warning("Failed to copy plugins directory: %s", e)

            # Create PostgreSQL database dump.
            #
            # _create_pg_dump() now restore-verifies its own output, so a True
            # return means the dump exists, is listable, and contains a sane
            # number of tables. If the configured DB is PostgreSQL and the dump
            # fails verification, refuse to ship a placebo backup: raise so the
            # caller (e.g. the daily_backup task) records a failure and retries
            # rather than archiving a zip with a missing/empty DB dump.
            pg_dump_path = tmp / "data" / "database" / "guaardvark.pgdump"
            db_url = _effective_db_url()
            db_is_postgres = bool(db_url) and db_url.startswith("postgresql")
            if _create_pg_dump(pg_dump_path):
                data["pg_dump_included"] = True
            elif db_is_postgres:
                # PostgreSQL is the configured backend but we could not produce
                # a verified dump — this backup would be missing its database.
                raise RuntimeError(
                    "PostgreSQL dump failed verification; refusing to ship a "
                    "data backup without a valid database dump"
                )
            else:
                # Non-PostgreSQL backend (e.g. SQLite): the DB lives in the
                # copied data directory, so a missing pg_dump is expected.
                logger.info("PostgreSQL dump not included (non-PostgreSQL backend)")

            # Re-write manifest with pg_dump flag
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)

            with _private_zip(zip_path) as zf:
                for root, _dirs, filenames in os.walk(tmp):
                    for fn in filenames:
                        file_path = Path(root) / fn
                        zf.write(file_path, file_path.relative_to(tmp))

        logger.info("Data backup created: %s", zip_path)
        return str(zip_path)
    finally:
        if app_created:
            try:
                models.db.session.remove()
            except Exception:
                pass
            ctx.pop()


# Backward compatibility alias
def create_backup(backup_type: str = "full", components: List[str] | None = None, name: str | None = None) -> str:
    """Backward-compatible wrapper. Maps old types to new functions."""
    if backup_type in ("full_system",):
        return create_full_backup(name=name)
    if backup_type in ("code_only",):
        return create_code_release(name=name)
    # "full", "granular", "system" all map to data backup
    if backup_type == "granular":
        return create_data_backup(components=components, name=name)
    return create_data_backup(components=None, name=name)


def create_full_backup(name: str | None = None) -> str:
    """Create a complete backup including ALL files needed to install and run the system.

    This includes:
    - All application data (database, files, settings)
    - All source code (backend, frontend)
    - All configuration files (requirements.txt, package.json, etc.)
    - All startup scripts (start.sh, stop.sh, etc.)
    - All documentation and guides
    - All system configuration files

    Extract and run ./start.sh to deploy on a new machine.
    
    This backup can be extracted to a new machine and run immediately.
    
    Args:
        name: Optional custom name for the backup file
    """
    logger.info("Creating complete full system backup")
    
    app_created = False
    if not has_app_context():
        app = _create_app()
        ctx = app.app_context()
        ctx.push()
        app_created = True
    
    try:
        models.db.create_all()
        session = models.db.session
        
        # Install root (see create_data_backup): config.GUAARDVARK_ROOT.
        project_root = Path(config.GUAARDVARK_ROOT)
        logger.info("Project root: %s", project_root)
        
        # Collect all data
        data = {
            "version": "1.0",
            "backup_type": "full",
            "timestamp": int(datetime.now().timestamp()),
            "description": "Complete system backup including all files needed to install and run on a new machine",
            "backup_date": datetime.now().isoformat(),
            "system_info": {
                "database_path": config.DATABASE_URL,
                "upload_folder": config.UPLOAD_FOLDER,
                "backup_folder": config.BACKUP_DIR,
                "python_version": str(sys.version),
                "platform": os.name,
                "project_root": str(project_root)
            }
        }
        
        # Gather all database data
        clients, client_files = _gather_clients(session)
        data["clients"] = clients
        
        data["projects"] = [p.to_dict() for p in session.query(models.Project).all()]
        data["websites"] = [w.to_dict() for w in session.query(models.Website).all()]
        data["tasks"] = [t.to_dict() for t in session.query(models.Task).all()]
        
        docs, doc_files = _gather_documents(session)
        data["documents"] = docs

        data["rules"] = [r.to_dict() for r in session.query(models.Rule).all()]
        data["chats"] = _gather_chats(session)
        
        settings, setting_files = _gather_system_settings(session)
        data["system_settings"] = settings
        
        # Combine all file maps
        file_map: Dict[str, str] = {}
        file_map.update(client_files)
        file_map.update(doc_files)
        file_map.update(setting_files)
        
        # Create backup filename with optional custom name
        backup_name = _generate_backup_filename("full", name)
        zip_path = contained(config.BACKUP_DIR, f"{backup_name}.zip")
        
        # Extract timestamp for installation instructions
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        
        _private_backup_dir()
        
        with TemporaryDirectory(dir=_staging_dir()) as tmpdir:
            tmp = Path(tmpdir)
            
            # Create JSON manifest
            json_path = tmp / "guaardvark_backup.json"
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            
            # Copy all referenced files to backup structure
            for rel, src in file_map.items():
                dest = tmp / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.copy2(src, dest)
                except Exception as e:
                    logger.warning("Failed to copy %s: %s", src, e)
            
            # Copy ALL critical system files
            critical_files = [
                # Startup and management scripts
                "start.sh",
                "stop.sh",
                "restart.sh",
                "start_redis.sh",
                "start_celery.sh",
                "start_postgres.sh",
                "start-docker.sh",
                "setup.sh",
                "install.sh",
                "killswitch.sh",
                "manager",
                "VERSION",
                ".gitignore",

                # Configuration files
                "backend/requirements.txt",
                "backend/constraints.txt",
                "backend/oom_priority.py",
                "backend/requirements-base.txt",
                "backend/requirements-llm.txt",
                "backend/requirements-cv.txt",
                "backend/requirements-test.txt",
                "frontend/package.json",
                "frontend/package-lock.json",
                "pytest.ini",
                "docker-compose.yml",
                "docker-compose.gpu.yml",
                "docker-compose.rocm.yml",
                ".dockerignore",
                "docker/",

                # Documentation directory and root docs
                "docs/ARCHITECTURE.md",
                "docs/screenshots/",
                "LICENSE",
                "README.md",
                "INSTALL.md",
                "CLAUDE.md",
                "GROK.md",
                "GEMINI.md",
                "FILE_GENERATION_GUIDE.md",
                "GPU_SETUP_README.md",
                "AUTOMATION_QUICKSTART.md",

                # Python configuration
                "sitecustomize.py",
                "run_tests.py",
                "test_runner.py",
                "task_manager.py",
                "first_run_diagnostic.py",
                "cleanup_system_rules.py",
                "load_memory.py",
                "memory_bridge.py",

                # Environment files (if they exist)
                ".env",
                ".env.example",
                ".env.automation.example",

                # Scripts directory
                "scripts/",

                # Core backend files
                "backend/__init__.py",
                "backend/app.py",
                "backend/config.py",
                "backend/models.py",
                "backend/celery_app.py",
                "backend/celery_tasks_isolated.py",
                "backend/socketio_events.py",
                "backend/socketio_instance.py",
                "backend/rule_utils.py",
                "backend/schema.sql",
                "backend/seed_data.py",
                "backend/seed_models.py",
                "backend/seed_rules.json",
                "backend/cuda_config.py",

                # Backend directories
                "backend/api/",
                "backend/services/",
                "backend/utils/",
                "backend/routes/",
                "backend/tools/",
                "backend/tests/",
                "backend/tasks/",
                "backend/migrations/",
                "backend/handlers/",
                "backend/middleware/",
                "backend/agents/",
                "backend/plugins/",
                "backend/mcp/",
                "backend/static/",

                # Root level plugins directory
                "plugins/",

                # CLI tool (guaardvark command)
                "cli/",

                # Frontend source code (excluding node_modules and dist)
                "frontend/src/",
                "frontend/public/",
                "frontend/index.html",
                "frontend/vite.config.js",
                "frontend/.eslintrc.cjs",
                "frontend/.eslintrc.json",

                # GitHub configuration
                ".github/",
            ]

            # Data directory - selective inclusion (exclude runtime/temp data and models)
            data_includes = [
                "data/database/",      # Database files
                "data/logos/",         # Client/system logos
                "data/system/",        # System configuration files
                "data/uploads/",       # User uploaded files
                "data/context/",       # Conversation context JSON files
                "data/conversations/", # Conversation session JSON files
                "data/training/datasets/",    # Training datasets (JSONL)
                "data/training/failures/",    # Servo failure logs (forensics + future training)
                "data/training/knowledge/",   # Learned calibration data, feedback, servo archive
                "data/training/servo_logs/",  # Interaction logs for future fine-tuning
                "data/training/loras/",       # LoRAs the person trained
                "data/memory/",        # User-saved memories (memories.jsonl)
                "data/agent/",         # Agent self-knowledge, recipes, files
                "data/cluster/",       # Cluster config
                "data/dep_reconciler/", # Dependency reconciler state
                "data/social_outreach/", # Outreach data
                # NOTE: data/models/ excluded - models can be downloaded on new machine
                # NOTE: data/training/screenshots/ excluded - ephemeral, regenerated at runtime
                # NOTE: data/cache/ excluded - vector store cache, regenerated at runtime
            ]
            
            # State JSON files in data root (explicit list to avoid temporary files)
            state_json_files = [
                "data/folder_state.json",
                "data/dashboard_state.json",
                "data/code_editor_state.json",
                "data/code_editor_session.json",
                "data/documents_windows_v2_state.json",
                "data/default__vector_store.json",
                "data/graph_store.json",
                "data/index_store.json",
                "data/docstore.json",
                "data/active_model.json",
                "data/agent_state.json",
                "data/plugin_state.json",
                "data/rag_experiment_config.json",
                "data/sticky_notes_state.json",
                "data/images_windows_state.json",
            ]

            # Empty directories to create (for runtime use on new machine)
            empty_dirs = [
                "logs",        # Empty logs directory (will be populated at runtime)
                "pids",        # Empty pids directory (will be populated at runtime)
                "data/outputs", # Generated outputs
                "data/models",  # AI models
                "backend/tools/voice/whisper.cpp",
                "backend/tools/voice/piper"
            ]

            _add_synced_paths(critical_files)

            # Copy critical files and directories
            for file_path in critical_files:
                src_path = project_root / file_path
                if src_path.exists():
                    if src_path.is_file():
                        # Copy single file
                        dest_path = tmp / file_path
                        dest_path.parent.mkdir(parents=True, exist_ok=True)
                        try:
                            shutil.copy2(src_path, dest_path)
                            logger.info("Copied file: %s", file_path)
                        except Exception as e:
                            logger.warning("Failed to copy file %s: %s", file_path, e)
                    elif src_path.is_dir():
                        # Copy directory (excluding certain patterns)
                        dest_dir = tmp / file_path
                        try:
                            # Use custom ignore function for plugins directory
                            if file_path == "plugins/":
                                ignore_func = _create_plugin_ignore_function(project_root)
                            else:
                                # Standard ignore function for other directories
                                ignore_func = shutil.ignore_patterns(
                                    *GLOBAL_IGNORE_PATTERNS,
                                    '*.bin',
                                    '*.onnx',
                                    '*.so',
                                    '*.so.*',
                                    '*.a',
                                    '*.o',
                                    'whisper-cli',
                                    'libwhisper*',
                                    'piper-models',
                                    'whisper-models'
                                )
                            
                            shutil.copytree(
                                src_path,
                                dest_dir,
                                ignore=_keep_source_folders(ignore_func, project_root)
                            )
                            logger.info("Copied directory: %s", file_path)
                        except Exception as e:
                            logger.warning("Failed to copy directory %s: %s", file_path, e)
                else:
                    logger.info("File/directory not found (skipping): %s", file_path)

            # Create PostgreSQL database dump
            pg_dump_path = tmp / "data" / "database" / "guaardvark.pgdump"
            if _create_pg_dump(pg_dump_path):
                data["pg_dump_included"] = True
                # Re-write manifest with pg_dump flag
                with open(json_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
            else:
                logger.warning("PostgreSQL dump not included in full backup")

            # Copy selective data directories (exclude runtime/temporary data)
            for data_path in data_includes:
                src_path = project_root / data_path
                if src_path.exists() and src_path.is_dir():
                    dest_dir = tmp / data_path
                    try:
                        shutil.copytree(
                            src_path,
                            dest_dir,
                            ignore=_data_ignore(project_root),
                            dirs_exist_ok=True,
                        )
                        logger.info("Copied data directory: %s", data_path)
                    except Exception as e:
                        logger.warning("Failed to copy data directory %s: %s", data_path, e)
                else:
                    # Create empty directory structure for missing data folders
                    dest_dir = tmp / data_path
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    logger.info("Created empty data directory: %s", data_path)
            
            # Copy state JSON files from data root
            for json_file in state_json_files:
                src_path = project_root / json_file
                if src_path.exists() and src_path.is_file():
                    dest_path = tmp / json_file
                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        shutil.copy2(src_path, dest_path)
                        logger.info("Copied state file: %s", json_file)
                    except Exception as e:
                        logger.warning("Failed to copy state file %s: %s", json_file, e)
                else:
                    logger.debug("State file not found (skipping): %s", json_file)
            
            # Create installation instructions
            install_instructions = f"""# Guaardvark Full System Backup

## Backup Information
- **Date:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
- **Type:** Full System Backup (code + data)

## Install

1. **Extract:**
   ```bash
   unzip {backup_name}.zip
   cd guaardvark
   ```

2. **Start:**
   ```bash
   ./start.sh
   ```

The startup script handles everything: dependencies, database, frontend build, and all services.

| Service | URL |
|---------|-----|
| Web UI | http://localhost:5173 |
| API | http://localhost:5000 |
| Health Check | http://localhost:5000/api/health |

## Troubleshooting

- Permission issues: `chmod +x *.sh`
- Health diagnostics: `./start.sh --test`
- Check logs in `logs/`
"""
            
            # Write installation instructions
            install_path = tmp / "INSTALL.md"
            with open(install_path, "w", encoding="utf-8") as f:
                f.write(install_instructions)

            # Create empty system directories for new installations
            for dir_name in empty_dirs:
                dir_path = tmp / dir_name
                dir_path.mkdir(parents=True, exist_ok=True)
                # Create a README file to preserve empty directory structure and explain purpose
                readme_path = dir_path / "README.md"
                readme_content = {
                    "logs": "# Logs Directory\n\nThis directory will contain runtime logs when the system is running.\nIt is intentionally empty in the backup to reduce file size.\n",
                    "pids": "# PIDs Directory\n\nThis directory will contain process ID files when the system is running.\nIt is intentionally empty in the backup to reduce file size.\n",
                    "data/outputs": "# Outputs Directory\n\nThis directory will contain generated outputs (images, videos, etc.).\nIt is intentionally empty in the backup to reduce file size.\n",
                    "data/models": "# Models Directory\n\nThis directory is for AI models.\nIt is intentionally empty in the backup as models can be downloaded or generated.\n",
                    "backend/tools/voice/whisper.cpp": "# Whisper.cpp Directory\n\nThis directory is for the Whisper.cpp tool.\nIt is intentionally empty in the backup following the 3rd-party software policy.\n",
                    "backend/tools/voice/piper": "# Piper Directory\n\nThis directory is for the Piper TTS tool.\nIt is intentionally empty in the backup following the 3rd-party software policy.\n"
                }
                with open(readme_path, "w") as f:
                    f.write(readme_content.get(dir_name, f"# {dir_name.title()} Directory\n\nRuntime directory.\n"))
                logger.info("Created empty directory with README: %s", dir_name)
            
            # Create ZIP archive
            with _private_zip(zip_path) as zf:
                for root, _dirs, filenames in os.walk(tmp):
                    for name in filenames:
                        file_path = Path(root) / name
                        arcname = file_path.relative_to(tmp)
                        zf.write(file_path, arcname)
            
            logger.info("Full system backup created successfully: %s", zip_path)
            logger.info("Backup size: %.2f MB", zip_path.stat().st_size / (1024 * 1024))
            
        return str(zip_path)
        
    finally:
        if app_created:
            try:
                models.db.session.remove()
            except Exception:
                pass
            ctx.pop()


def _add_synced_paths(critical_files: list) -> None:
    """Add what the Interconnector syncs to a backup's hand-kept file list.

    Everything the Interconnector syncs is what a running install needs; its
    list is kept complete by a test, where the hand lists missed backend
    files the app imports at start.
    """
    try:
        from backend.services.interconnector_file_sync_service import InterconnectorFileSyncService
        for synced in InterconnectorFileSyncService().default_sync_paths:
            if synced not in critical_files:
                critical_files.append(synced)
    except Exception as e:
        logger.warning("Backup: the Interconnector's file list was not read: %s", e)


def _add_shipped_extras(critical_files: list) -> None:
    """Add what a fresh machine needs that no sync carries: the tracked part of
    extensions/ and the agent knowledge files that ship with the product."""
    try:
        from backend.services.agent_knowledge import SHIPPED_FILES
        from backend.services.interconnector_file_sync_service import EXTENSIONS_SCAFFOLD
        for extra in (*EXTENSIONS_SCAFFOLD, *(f"data/agent/{name}" for name in SHIPPED_FILES)):
            if extra not in critical_files:
                critical_files.append(extra)
    except Exception as e:
        logger.warning("Code release: the shipped extras were not read: %s", e)


def create_code_release(name: str | None = None) -> str:
    """Create a code release backup - source code and configuration only, zero data.

    This backup includes:
    - All source code (backend, frontend)
    - All configuration files (requirements.txt, package.json, etc.)
    - All startup scripts (start.sh, stop.sh, etc.)
    - All documentation and guides
    - System configuration files (.env.example, etc.)

    This backup EXCLUDES:
    - Database files
    - User uploaded files
    - Client logos
    - Chat history
    - All runtime data
    - State JSON files

    Use this for distributing the codebase to new machines or open-source releases.
    Recipients run ./start.sh and get a fresh, clean installation.

    Args:
        name: Optional custom name for the backup file
    """
    logger.info("Creating code release backup (excluding all data)")
    
    app_created = False
    if not has_app_context():
        app = _create_app()
        ctx = app.app_context()
        ctx.push()
        app_created = True
    
    try:
        # Get project root directory
        project_root = Path(__file__).parent.parent.parent
        logger.info("Project root: %s", project_root)
        
        # Create backup filename with optional custom name
        backup_name = _generate_backup_filename("code_release", name)
        zip_path = contained(config.BACKUP_DIR, f"{backup_name}.zip")
        
        # Extract timestamp for installation instructions
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        
        _private_backup_dir()
        
        with TemporaryDirectory(dir=_staging_dir()) as tmpdir:
            tmp = Path(tmpdir)
            
            # Metadata about the backup (no data included)
            metadata = {
                "version": "1.0",
                "backup_type": "code_release",
                "timestamp": int(datetime.now().timestamp()),
                "description": "Code and configuration backup excluding all data",
                "backup_date": datetime.now().isoformat(),
                "system_info": {
                    "python_version": str(sys.version),
                    "platform": os.name,
                },
                "note": "This backup contains source code and configuration files only. No database, uploads, or user data is included.",
                "symlinks": {
                    "manager": "scripts/system-manager/system-manager"
                },
                "post_restore": "Run ./start.sh to install dependencies, provision databases, and start services."
            }
            
            # Write metadata JSON
            meta_path = tmp / "guaardvark_backup.json"
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump(metadata, f, indent=2)
            
            # Critical files and directories to include (code/config only)
            critical_files = [
                # Root configuration and startup files
                "README.md",
                "INSTALL.md",
                "CLAUDE.md",
                "GROK.md",
                "GEMINI.md",
                "AUTOMATION_QUICKSTART.md",
                "VERSION",
                ".gitignore",
                "start.sh",
                "stop.sh",
                "restart.sh",
                "start_celery.sh",
                "start_redis.sh",
                "start_postgres.sh",
                "start-docker.sh",
                "setup.sh",
                "install.sh",
                "killswitch.sh",
                # NOTE: "manager" is a symlink to scripts/system-manager/system-manager
                # which is already included via "scripts/" below. start.sh recreates
                # the symlink on fresh machines, so we don't need to copy it here.
                "run_tests.py",
                ".env.example",
                ".env.automation.example",
                # NOTE: .env is handled separately below (sanitized for portability)
                
                # Scripts directory (contains install_pytorch.sh and other setup scripts)
                "scripts/",
                
                # Core backend files
                "backend/__init__.py",
                "backend/app.py",
                "backend/config.py",
                "backend/models.py",
                "backend/celery_app.py",
                "backend/celery_tasks_isolated.py",
                "backend/socketio_events.py",
                "backend/socketio_instance.py",
                "backend/rule_utils.py",
                "backend/schema.sql",
                "backend/seed_data.py",
                "backend/seed_models.py",
                "backend/seed_rules.json",
                "backend/cuda_config.py",
                "backend/constraints.txt",
                "backend/oom_priority.py",
                "backend/requirements.txt",
                "backend/requirements-base.txt",
                "backend/requirements-llm.txt",
                "backend/requirements-cv.txt",
                
                # Backend directories (code only)
                "backend/api/",
                "backend/services/",
                "backend/utils/",
                "backend/routes/",
                "backend/tests/",
                "backend/tasks/",
                "backend/migrations/",
                "backend/handlers/",
                "backend/middleware/",
                "backend/agents/",
                "backend/plugins/",
                "backend/mcp/",
                "backend/static/",
                
                # Backend tools directory (voice binaries excluded via ignore_patterns)
                "backend/tools/",
                
                # Frontend source code (excluding node_modules and dist)
                "frontend/src/",
                "frontend/public/",
                "frontend/index.html",
                "frontend/vite.config.js",
                "frontend/.eslintrc.cjs",
                "frontend/.eslintrc.json",
                "frontend/package.json",
                "frontend/package-lock.json",

                # Root level scripts and config
                "pytest.ini",
                "test_runner.py",
                "task_manager.py",
                "first_run_diagnostic.py",
                "cleanup_system_rules.py",
                "load_memory.py",
                "memory_bridge.py",
                "LICENSE",

                # Root level plugins directory (code only)
                "plugins/",

                # CLI tool (guaardvark command)
                "cli/",

                # Agent recipes (deterministic action library — not user data)
                "data/agent/recipes.json",

                # Project documentation (selective — not personal docs/)
                "CONTRIBUTING.md",
                "CAPABILITIES.md",
                "KNOWN_BUGS.md",
                "README_zh.md",
                "docs/ARCHITECTURE.md",
                "docs/screenshots/",
                "docker-compose.yml",
                "docker-compose.gpu.yml",
                "docker-compose.rocm.yml",
                ".dockerignore",
                "docker/",

                # GitHub configuration
                ".github/",
            ]
            _add_synced_paths(critical_files)
            _add_shipped_extras(critical_files)

            # Empty directories to create (for runtime use on new machine)
            empty_dirs = [
                "logs",        # Empty logs directory (will be populated at runtime)
                "pids",        # Empty pids directory (will be populated at runtime)
                "docs",        # Placeholder; shipped docs (ARCHITECTURE/screenshots) copied above
                "data/outputs", # Generated outputs
                "data/models",  # AI models
                "data/context", # Context files
                "data/conversations", # Conversation files
                "backend/tools/voice/whisper.cpp",
                "backend/tools/voice/piper"
            ]
            
            # Copy critical files and directories
            for file_path in critical_files:
                src_path = project_root / file_path
                if src_path.exists():
                    if src_path.is_file():
                        # Copy single file
                        dest_path = tmp / file_path
                        dest_path.parent.mkdir(parents=True, exist_ok=True)
                        try:
                            shutil.copy2(src_path, dest_path)
                            logger.info("Copied file: %s", file_path)
                        except Exception as e:
                            logger.warning("Failed to copy file %s: %s", file_path, e)
                    elif src_path.is_dir():
                        # Copy directory (excluding certain patterns)
                        dest_dir = tmp / file_path
                        try:
                            def ignore_func(dirname, names):
                                # Use smarter ignore for plugins
                                if 'plugins' in dirname:
                                    # Reuse the plugin ignore logic but adapted for this context
                                    ignored = set(shutil.ignore_patterns(
                                        *GLOBAL_IGNORE_PATTERNS,
                                        '*.bin', '*.onnx', '*.so', '*.so.*', '*.a', '*.o',
                                        'piper-models', 'whisper-models'
                                    )(dirname, names))
                                    
                                    # If we are in the training directory, ignore the data subdirs
                                    rel_dir = os.path.basename(dirname)
                                    if rel_dir == 'training' or dirname.endswith('plugins/training'):
                                        for name in names:
                                            if name in ['datasets', 'processed', 'raw_transcripts', 'output', 'batch_input']:
                                                ignored.add(name)
                                    rel_parent = Path(dirname).resolve().relative_to(project_root.resolve())
                                    ignored |= {name for name in names
                                                if _stays_out_of_release((rel_parent / name).as_posix())}
                                    return ignored | _external_symlinks(dirname, names, project_root)

                                ignored = set(shutil.ignore_patterns(
                                    *GLOBAL_IGNORE_PATTERNS,
                                    '*.bin',
                                    '*.onnx',
                                    '*.so',
                                    '*.so.*',
                                    '*.a',
                                    '*.o',
                                    'whisper-cli',
                                    'libwhisper*',
                                    'piper-models',
                                    'whisper-models'
                                )(dirname, names))
                                return ignored
                            
                            shutil.copytree(
                                src_path,
                                dest_dir,
                                ignore=_keep_source_folders(ignore_func, project_root)
                            )
                            logger.info("Copied directory: %s", file_path)
                        except Exception as e:
                            logger.warning("Failed to copy directory %s: %s", file_path, e)
                else:
                    logger.info("File/directory not found (skipping): %s", file_path)

            # Sanitize .env for portability — see sanitize_env_for_release()
            # at module top for rule details.
            env_src = project_root / ".env"
            if env_src.exists():
                with open(env_src, "r", encoding="utf-8") as f:
                    env_text = f.read()
                sanitized = sanitize_env_for_release(
                    env_text,
                    project_root=str(project_root),
                    home_dir=os.path.expanduser("~"),
                )
                env_dest = tmp / ".env"
                with open(env_dest, "w", encoding="utf-8") as f:
                    f.write(sanitized)
                logger.info("Wrote sanitized .env (machine-specific values stripped, account credentials preserved)")

            # Create empty data directory structure (without copying actual data)
            data_dirs = [
                "data/database/",
                "data/logos/",
                "data/system/",
                "data/uploads/",
            ]
            for data_dir in data_dirs:
                dest_dir = tmp / data_dir
                dest_dir.mkdir(parents=True, exist_ok=True)
                # Create README explaining the directory is intentionally empty
                readme_path = dest_dir / "README.md"
                readme_content = f"""# {data_dir} Directory

This directory is intentionally empty in this code-only backup.

This backup contains source code and configuration files only. No data files
(database, uploads, logos, etc.) are included.

To restore data, use a separate data backup or start with a fresh installation.
"""
                with open(readme_path, "w", encoding="utf-8") as f:
                    f.write(readme_content)
                logger.info("Created empty data directory: %s", data_dir)
            
            # Create installation instructions
            install_instructions = f"""# Guaardvark Code Release

## Backup Information
- **Date:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
- **Type:** Code Release (no data — database and files are created fresh on first run)

## Install (Linux)

**On a fresh machine with internet access**, the one-liner installs the latest
Guaardvark release straight from GitHub (no zip needed):

```bash
curl -fsSL https://guaardvark.com/install.sh | bash
```

**To install THIS zip's exact code snapshot** (offline, or to pin this version):

1. **Extract:**
   ```bash
   unzip {backup_name}.zip
   cd guaardvark
   chmod +x start.sh start-docker.sh
   ```

2. **Start:**
   ```bash
   ./start.sh
   ```

The startup script handles everything: Python 3.12 (auto-installed if needed), dependencies, database, frontend build, and all services.

**Ubuntu 26.04 and other distros with Python 3.13+:** Your system `python3` may be 3.14 — that is fine. `./start.sh` installs Python 3.12 automatically with uv, inside your home folder, without adding a package source to your system.

| Service | URL |
|---------|-----|
| Web UI | http://localhost:5173 |
| API | http://localhost:5000 |
| Health Check | http://localhost:5000/api/health |

First run may ask for your password once (PostgreSQL, Node.js, or Python packages via apt).

## Alternative: Docker (Linux)

```bash
./start-docker.sh          # CPU
./start-docker.sh --gpu    # NVIDIA GPU (requires nvidia-container-toolkit)
```

Docker runs the API, UI, PostgreSQL, Redis and Ollama in containers; ComfyUI, Audio Foundry and Upscaling install and start from the Plugins page. Ollama starts empty: pull a chat model and `nomic-embed-text` with `docker compose exec ollama ollama pull <model>`. INSTALL.md (Docker) has the details.

Stop: `docker compose down`

## Troubleshooting

- Permission issues: `chmod +x *.sh`
- Health diagnostics: `./start.sh --test`
- Wrong Python venv (e.g. after upgrade): `rm -rf backend/venv && ./start.sh`
- Check logs in `logs/`

## Data

To restore existing data, use a separate Guaardvark data backup.
"""
            
            # Write installation instructions
            install_path = tmp / "INSTALL.md"
            with open(install_path, "w", encoding="utf-8") as f:
                f.write(install_instructions)
            
            # Create empty system directories for new installations
            for dir_name in empty_dirs:
                dir_path = tmp / dir_name
                dir_path.mkdir(parents=True, exist_ok=True)
                # Create a README file to preserve empty directory structure
                readme_path = dir_path / "README.md"
                readme_content = {
                    "logs": "# Logs Directory\n\nThis directory will contain runtime logs when the system is running.\nIt is intentionally empty in the backup to reduce file size.\n",
                    "pids": "# PIDs Directory\n\nThis directory will contain process ID files when the system is running.\nIt is intentionally empty in the backup to reduce file size.\n",
                    "docs": "# Docs Directory\n\nShipped docs (ARCHITECTURE.md, screenshots/) live alongside this README.\nPersonal operator notes are not included in code releases.\n",
                    "data/outputs": "# Outputs Directory\n\nThis directory will contain generated outputs.\nIt is intentionally empty in this code-only backup.\n",
                    "data/models": "# Models Directory\n\nThis directory is for AI models.\nIt is intentionally empty in this code-only backup.\n",
                    "data/context": "# Context Directory\n\nThis directory is for conversation context files.\nIt is intentionally empty in this code-only backup.\n",
                    "data/conversations": "# Conversations Directory\n\nThis directory is for conversation session files.\nIt is intentionally empty in this code-only backup.\n",
                    "backend/tools/voice/whisper.cpp": "# Whisper.cpp Directory\n\nThis directory is for the Whisper.cpp tool.\nIt is intentionally empty in this code-only backup following the 3rd-party software policy.\n",
                    "backend/tools/voice/piper": "# Piper Directory\n\nThis directory is for the Piper TTS tool.\nIt is intentionally empty in this code-only backup following the 3rd-party software policy.\n"
                }
                with open(readme_path, "w", encoding="utf-8") as f:
                    f.write(readme_content.get(dir_name, f"# {dir_name.title()} Directory\n\nRuntime directory.\n"))
                logger.info("Created empty directory with README: %s", dir_name)
            
            # Create ZIP archive
            with _private_zip(zip_path, CODE_RELEASE_ZIP_MODE) as zf:
                for root, _dirs, filenames in os.walk(tmp):
                    for name in filenames:
                        file_path = Path(root) / name
                        arcname = file_path.relative_to(tmp)
                        zf.write(file_path, arcname)
            
            logger.info("Code release backup created successfully: %s", zip_path)
            logger.info("Backup size: %.2f MB", zip_path.stat().st_size / (1024 * 1024))
            
        return str(zip_path)
        
    finally:
        if app_created:
            try:
                models.db.session.remove()
            except Exception:
                pass
            ctx.pop()


def _safe_extract(zf: ZipFile, member: str, dest_root: Path) -> Path | None:
    try:
        dest = contained(dest_root, member)
    except PathEscapesRoot:
        logger.warning("Skipping suspicious path %s", member)
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zf.open(member) as src, open(dest, "wb") as dst:
        dst.write(src.read())
    # The archive records each file's mode. Without it every script loses its
    # execute bit, so ./start.sh cannot run after a restore, and .env turns readable.
    mode = (zf.getinfo(member).external_attr >> 16) & 0o777
    if mode:
        os.chmod(dest, mode)
    return dest


def _load_json(p: Path) -> dict:
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def _restore_clients(data: list[dict]) -> int:
    count = 0
    upload_base = Path(config.UPLOAD_FOLDER)

    for c in data:
        name = c.get("name")
        if not name:
            continue
        existing = models.Client.query.filter_by(name=name).first()
        if existing:
            client = existing
        else:
            client = models.Client(name=name)
            models.db.session.add(client)

        # Restore all client fields
        client.email = c.get("email")
        client.phone = c.get("phone")
        client.description = c.get("description")
        client.notes = c.get("notes")
        client.contact_url = c.get("contact_url")
        client.location = c.get("location")
        client.primary_service = c.get("primary_service")
        client.secondary_service = c.get("secondary_service")
        client.brand_tone = c.get("brand_tone")
        client.business_hours = c.get("business_hours")

        # Handle JSON array fields - store as JSON strings in database
        social_links = c.get("social_links")
        if isinstance(social_links, list):
            client.social_links = json.dumps(social_links)
        else:
            client.social_links = social_links

        # Handle JSON array fields - store as JSON strings in database
        industry = c.get("industry")
        if isinstance(industry, list):
            client.industry = json.dumps(industry)
        else:
            client.industry = industry

        target_audience = c.get("target_audience")
        if isinstance(target_audience, list):
            client.target_audience = json.dumps(target_audience)
        else:
            client.target_audience = target_audience

        unique_selling_points = c.get("unique_selling_points")
        if isinstance(unique_selling_points, list):
            client.unique_selling_points = json.dumps(unique_selling_points)
        else:
            client.unique_selling_points = unique_selling_points

        competitor_urls = c.get("competitor_urls")
        if isinstance(competitor_urls, list):
            client.competitor_urls = json.dumps(competitor_urls)
        else:
            client.competitor_urls = competitor_urls

        client.brand_voice_examples = c.get("brand_voice_examples")

        keywords = c.get("keywords")
        if isinstance(keywords, list):
            client.keywords = json.dumps(keywords)
        else:
            client.keywords = keywords

        content_goals = c.get("content_goals")
        if isinstance(content_goals, list):
            client.content_goals = json.dumps(content_goals)
        else:
            client.content_goals = content_goals

        client.regulatory_constraints = c.get("regulatory_constraints")

        geographic_coverage = c.get("geographic_coverage")
        if isinstance(geographic_coverage, list):
            client.geographic_coverage = json.dumps(geographic_coverage)
        else:
            client.geographic_coverage = geographic_coverage

        # Handle logo path: copy from extracted location to proper UPLOAD_FOLDER location
        logo_path = c.get("logo_path")
        if logo_path:
            # Logo was extracted to project_root/data/logos/client_X_filename.png
            project_root = Path(config.GUAARDVARK_ROOT)
            extracted_logo = project_root / logo_path

            if extracted_logo.is_file():
                try:
                    if extracted_logo.resolve().is_relative_to(upload_base.resolve()):
                        rel_path = extracted_logo.resolve().relative_to(upload_base.resolve())
                        client.logo_path = rel_path.as_posix()
                    else:
                        # Legacy backup path – place under logos/ using original name
                        rel_path = Path("logos") / extracted_logo.name
                        dest_file = upload_base / rel_path
                        dest_file.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(extracted_logo, dest_file)
                        client.logo_path = rel_path.as_posix()
                    logger.info("Restored logo for client %s: %s", name, client.logo_path)
                except Exception as e:
                    logger.warning("Failed to restore logo for client %s: %s", name, e)
                    client.logo_path = None
            else:
                logger.warning("Logo file not found for client %s: %s", name, extracted_logo)
                client.logo_path = None
        else:
            client.logo_path = None

        count += 1
    models.db.session.commit()
    return count


def _restore_projects(data: list[dict]) -> int:
    count = 0
    for p in data:
        name = p.get("name")
        if not name:
            continue
        proj = models.Project.query.filter_by(name=name).first() or models.Project(
            name=name
        )
        proj.description = p.get("description")
        proj.client_id = p.get("client_id")
        models.db.session.add(proj)
        count += 1
    models.db.session.commit()
    return count


def _restore_websites(data: list[dict]) -> int:
    count = 0
    for w in data:
        url = w.get("url")
        if not url:
            continue
        site = models.Website.query.filter_by(url=url).first() or models.Website(
            url=url
        )
        site.sitemap = w.get("sitemap")
        site.status = w.get("status")
        site.project_id = w.get("project_id")
        site.client_id = w.get("client_id")
        models.db.session.add(site)
        count += 1
    models.db.session.commit()
    return count


def _restore_tasks(data: list[dict]) -> int:
    count = 0
    for t in data:
        name = t.get("name")
        if not name:
            continue
        task = models.Task(name=name)
        task.status = t.get("status")
        task.priority = t.get("priority")
        task.type = t.get("type")
        task.description = t.get("description")
        task.project_id = t.get("project_id")
        models.db.session.add(task)
        count += 1
    models.db.session.commit()
    return count


def _restore_documents(data: list[dict]) -> int:
    count = 0
    upload_base = Path(config.UPLOAD_FOLDER)
    project_root = Path(config.GUAARDVARK_ROOT)

    for d in data:
        backup_path = d.get("path")
        if not backup_path:
            continue

        # Document files are extracted to project_root/files/doc_X_filename
        extracted_file = (project_root / backup_path).resolve()
        relative_path = None

        if extracted_file.is_file():
            try:
                if extracted_file.is_relative_to(upload_base.resolve()):
                    rel = extracted_file.relative_to(upload_base.resolve())
                    relative_path = rel.as_posix()
                    dest_file = extracted_file  # already in place
                else:
                    # Legacy layout (e.g., files/doc_*). Place under uploads root.
                    rel = Path(backup_path).name
                    relative_path = rel if isinstance(rel, str) else rel.as_posix()
                    dest_file = upload_base / relative_path
                    dest_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(extracted_file, dest_file)
                logger.info("Restored document file: %s", relative_path)
            except Exception as e:
                logger.warning("Failed to restore document file %s: %s", backup_path, e)
                relative_path = None
        else:
            logger.warning("Document file not found: %s", extracted_file)
            relative_path = None

        if not relative_path:
            continue

        # Check if document already exists by path
        doc = models.Document.query.filter_by(path=relative_path).first()
        if not doc:
            # A restored row is not re-queued for indexing here.
            doc = models.Document(
                filename=d.get("filename", os.path.basename(relative_path)),
                path=relative_path,
                index_status="NOT_INDEXED",
            )
            models.db.session.add(doc)

        doc.type = d.get("type")
        doc.project_id = d.get("project_id")
        doc.website_id = d.get("website_id")
        tags = d.get("tags")
        if isinstance(tags, list):
            tags = json.dumps(tags)
        doc.tags = tags
        count += 1

    models.db.session.commit()
    return count


def _restore_rules(data: list[dict]) -> int:
    count = 0
    for r in data:
        name = r.get("name")
        level = r.get("level")
        if not name or not level:
            continue
        rule = models.Rule.query.filter_by(
            name=name, level=level
        ).first() or models.Rule(name=name, level=level)
        rule.type = r.get("type")
        rule.command_label = r.get("command_label")
        rule.rule_text = r.get("rule_text")
        rule.description = r.get("description")
        rule.project_id = r.get("project_id")
        rule.target_models_json = json.dumps(r.get("target_models", ["__ALL__"]))
        rule.is_active = r.get("is_active", True)
        models.db.session.add(rule)
        count += 1
    models.db.session.commit()
    return count


def _restore_system_settings(data: list[dict]) -> int:
    count = 0
    upload_base = Path(config.UPLOAD_FOLDER)
    project_root = Path(config.GUAARDVARK_ROOT)

    for s in data:
        key = s.get("key")
        if not key:
            continue

        row = models.SystemSetting.query.get(key) or models.SystemSetting(key=key)
        value = s.get("value")

        # Handle logo_path specially - copy from extracted location to UPLOAD_FOLDER
        if key == "logo_path" and value:
            extracted_logo = (project_root / value).resolve()

            if extracted_logo.is_file():
                try:
                    if extracted_logo.is_relative_to(upload_base.resolve()):
                        rel_path = extracted_logo.relative_to(upload_base.resolve()).as_posix()
                        row.value = rel_path
                        logger.info("Restored system logo: %s", row.value)
                    else:
                        rel_path = Path("system") / extracted_logo.name
                        dest_file = upload_base / rel_path
                        dest_file.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(extracted_logo, dest_file)
                        row.value = rel_path.as_posix()
                        logger.info("Restored system logo (legacy path): %s", row.value)
                except Exception as e:
                    logger.warning("Failed to restore system logo: %s", e)
                    row.value = value
            else:
                logger.warning("System logo file not found: %s", extracted_logo)
                row.value = value
        else:
            row.value = value

        models.db.session.add(row)
        count += 1

    models.db.session.commit()
    return count


# What a code release writes for a fresh machine: a sanitized .env (no
# database URL, no secret key), generated install notes and README stand-ins
# for empty folders. Restored over an install that already has them, the .env
# breaks the next start and the stand-ins replace real files, so a code
# release restore leaves the existing ones in place. A full backup writes the same
# stand-ins, so its restore keeps them too, but its .env is the real one.
_RELEASE_STAND_INS = frozenset({
    ".env", "INSTALL.md", "logs/README.md", "pids/README.md", "docs/README.md",
    "data/outputs/README.md", "data/models/README.md", "data/context/README.md",
    "data/conversations/README.md", "backend/tools/voice/whisper.cpp/README.md",
    "backend/tools/voice/piper/README.md",
})


def _restore_symlinks(symlinks: dict, project_root: Path, summary: dict) -> None:
    """Recreate the symlinks a backup manifest records (link name -> target,
    both relative to the checkout)."""
    for link_name, link_target in symlinks.items():
        # Both ends stay inside the checkout, the same limit restore_backup
        # keeps for the archive's files. The target is resolved from the
        # link's own folder, which is where the link will resolve it.
        try:
            if os.path.isabs(link_target):
                raise PathEscapesRoot(link_target)
            link_path = contained(project_root, link_name)
            if link_path == Path(os.path.abspath(project_root)):
                raise PathEscapesRoot(link_name)
            target_path = contained(project_root, link_path.parent / link_target)
        except (PathEscapesRoot, TypeError):
            logger.warning("Skipping suspicious restore symlink: %s -> %s", link_name, link_target)
            continue
        if target_path.exists():
            try:
                if link_path.exists() or link_path.is_symlink():
                    link_path.unlink()
                os.symlink(link_target, link_path)
                logger.info("Recreated symlink: %s -> %s", link_name, link_target)
                summary.setdefault("symlinks_restored", 0)
                summary["symlinks_restored"] += 1
            except Exception as e:
                logger.warning("Failed to create symlink %s -> %s: %s", link_name, link_target, e)
        else:
            logger.warning("Symlink target not found: %s -> %s", link_name, link_target)


def restore_backup(zip_file: str) -> Dict[str, int]:
    """Restore a backup from ``zip_file``.

    Extracts files and restores database records from the backup archive.
    After restore completes, run ``./start.sh`` to install Python/Node
    dependencies, provision databases, set up the CLI tool, and start
    services. The restore itself does NOT install dependencies.
    """
    app_created = False
    if not has_app_context():
        app = _create_app()
        ctx = app.app_context()
        ctx.push()
        app_created = True
    summary = {}
    try:
        _ensure_document_folder_column()
        with ZipFile(zip_file, "r") as zf:
            tmpdir = TemporaryDirectory(dir=_staging_dir())
            tmp_path = Path(tmpdir.name)
            meta_path = None

            # First extract the manifest
            for m in zf.namelist():
                if m.endswith("/"):
                    continue
                if m == "guaardvark_backup.json":
                    meta_path = _safe_extract(zf, m, tmp_path)
                    break
            if not meta_path:
                raise ValueError("No backup manifest found in ZIP file")
            data = _load_json(meta_path)

            # Extract all files to the appropriate locations
            project_root = Path(config.GUAARDVARK_ROOT)

            # A restore can write over this checkout's code, so the inbound guard
            # reads those files first; while it enforces, a held restore stops here.
            from backend.services import inbound_guard_service as inbound_guard
            if inbound_guard.is_on():
                staged = []
                for member in zf.namelist():
                    if member.endswith("/") or member == "guaardvark_backup.json":
                        continue
                    temp_file = _safe_extract(zf, member, tmp_path)
                    if temp_file:
                        staged.append((member, temp_file))
                try:
                    inbound_guard.guard_restore(staged, project_root)
                except inbound_guard.InboundRefused as refused:
                    raise ValueError(f"Restore refused: {refused}") from refused

            code_release = data.get("backup_type") == "code_release"
            stand_ins = _RELEASE_STAND_INS if code_release else _RELEASE_STAND_INS - {".env"}
            for member in zf.namelist():
                if member.endswith("/") or member == "guaardvark_backup.json":
                    continue
                if member in stand_ins and (project_root / member).exists():
                    summary.setdefault("kept_existing", []).append(member)
                    continue

                # Extract to temporary location first
                temp_file = _safe_extract(zf, member, tmp_path)
                if temp_file:
                    # Determine the final destination, ensuring it stays under project_root
                    try:
                        dest_path = contained(project_root, member)
                    except PathEscapesRoot:
                        logger.warning("Skipping suspicious restore path: %s", member)
                        continue
                    dest_path.parent.mkdir(parents=True, exist_ok=True)

                    try:
                        shutil.copy2(temp_file, dest_path)
                        logger.info("Restored file: %s", dest_path)
                    except Exception as e:
                        logger.warning("Failed to restore file %s: %s", member, e)
            # Recreate symlinks recorded in the manifest
            _restore_symlinks(data.get("symlinks", {}), project_root, summary)

            # Restore PostgreSQL dump if present
            if data.get("pg_dump_included"):
                pg_dump_file = project_root / "data" / "database" / "guaardvark.pgdump"
                if pg_dump_file.is_file():
                    if _restore_pg_dump(pg_dump_file):
                        summary["pg_restore"] = "success"
                        logger.info("PostgreSQL database restored from dump")
                    else:
                        summary["pg_restore"] = "failed"
                        logger.error("PostgreSQL restore failed, falling back to JSON data")
                else:
                    summary["pg_restore"] = "dump_missing"
                    logger.warning("pg_dump_included flag set but dump file not found")

            # Restore from JSON data (fallback or supplement to pg_dump)
            if data.get("clients"):
                summary["clients"] = _restore_clients(data["clients"])
            if data.get("projects"):
                summary["projects"] = _restore_projects(data["projects"])
            if data.get("websites"):
                summary["websites"] = _restore_websites(data["websites"])
            if data.get("tasks"):
                summary["tasks"] = _restore_tasks(data["tasks"])
            if data.get("documents"):
                summary["documents"] = _restore_documents(data["documents"])
            if data.get("rules"):
                summary["rules"] = _restore_rules(data["rules"])
            if data.get("system_settings"):
                summary["system_settings"] = _restore_system_settings(
                    data["system_settings"]
                )
    finally:
        if app_created:
            try:
                models.db.session.remove()
            except Exception:
                pass
            ctx.pop()
    return summary


# Manifest backup_type -> the type the listing shows.
_LISTED_TYPES = {"full": "full", "code_release": "code", "data": "data"}


def _manifest_type(zip_path: str) -> Optional[str]:
    """The backup_type a zip's manifest records, or None when it cannot be read."""
    try:
        with ZipFile(zip_path) as zf:
            return json.loads(zf.read("guaardvark_backup.json")).get("backup_type")
    except Exception:
        return None


def list_backups() -> list:
    """Return list of backup entries with metadata (name, size, type, date)."""
    if not os.path.isdir(config.BACKUP_DIR):
        return []
    entries = []
    pinned = list_pinned()
    for f in sorted(os.listdir(config.BACKUP_DIR)):
        if not f.endswith(".zip"):
            continue
        path = os.path.join(config.BACKUP_DIR, f)
        try:
            stat = os.stat(path)
            size = stat.st_size
            mtime = stat.st_mtime
        except OSError:
            size = 0
            mtime = 0

        # The file name tells the type, except for a backup the person named.
        if "full_backup" in f or "system_backup" in f:
            btype = "full"
        elif "code_release" in f:
            btype = "code"
        elif "auto_daily" in f:
            btype = "auto"
        else:
            btype = _LISTED_TYPES.get(_manifest_type(path), "data")

        entries.append({
            "name": f,
            "size": size,
            "type": btype,
            "modified": mtime,
            "pinned": f in pinned,
        })
    # Sort newest first
    entries.sort(key=lambda e: e["modified"], reverse=True)
    return entries


def _pinned_path() -> str:
    return os.path.join(config.BACKUP_DIR, PINNED_FILE)


def list_pinned() -> set:
    """Names of the pinned backups."""
    try:
        with open(_pinned_path(), "r", encoding="utf-8") as f:
            names = json.load(f)
    except (OSError, ValueError):
        return set()
    return {n for n in names if isinstance(n, str)} if isinstance(names, list) else set()


def set_pinned(filename: str, pinned: bool) -> bool:
    """Pin or unpin one backup. False when the file is not a backup here."""
    try:
        path = contained_path(config.BACKUP_DIR, filename)
    except PathEscapesRoot:
        return False
    if not filename.endswith(".zip") or not os.path.isfile(path):
        return False
    names = list_pinned()
    if pinned:
        names.add(filename)
    else:
        names.discard(filename)
    _private_backup_dir()
    tmp = _pinned_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(sorted(names), f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, _pinned_path())
    return True


def delete_backup(filename: str, force: bool = False) -> bool:
    """Delete a backup file. A pinned backup raises BackupPinned unless force."""
    try:
        path = contained_path(config.BACKUP_DIR, filename)
    except PathEscapesRoot:
        return False
    if not force and filename in list_pinned():
        raise BackupPinned(filename)
    if os.path.exists(path):
        os.remove(path)
        names = list_pinned()
        if filename in names:
            set_pinned_names(names - {filename})
        return True
    return False


def set_pinned_names(names) -> None:
    """Replace the pinned list (used after a pinned file is removed by hand)."""
    _private_backup_dir()
    tmp = _pinned_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(sorted(set(names)), f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, _pinned_path())


# Automatic-backup retention. Only backups the daily job made ("auto") are
# ever removed; a backup a person named is theirs until they delete it.
DEFAULT_KEEP_LAST = 7
DEFAULT_MAX_AGE_DAYS = 30
DEFAULT_MAX_TOTAL_GB = 0        # 0 = no size cap
DEFAULT_MIN_FREE_GB = 5


def prune_auto_backups(keep_last: int = DEFAULT_KEEP_LAST,
                       max_age_days: int = DEFAULT_MAX_AGE_DAYS,
                       max_total_bytes: int = 0,
                       now: Optional[datetime] = None) -> list:
    """Remove automatic backups past the limits. Returns the names removed.

    The newest ``keep_last`` automatic backups always stay, pinned ones
    always stay, and a backup goes only when it is older than
    ``max_age_days`` or the automatic backups together exceed
    ``max_total_bytes`` (0 = no cap)."""
    now = now or datetime.now()
    keep_last = max(0, int(keep_last))
    pinned = list_pinned()
    autos = [e for e in list_backups() if e["type"] == "auto"]   # newest first
    removed = []

    def _remove(entry):
        try:
            if delete_backup(entry["name"], force=False):
                removed.append(entry["name"])
        except BackupPinned:
            pass

    candidates = autos[keep_last:]
    if max_age_days and max_age_days > 0:
        cutoff = now - timedelta(days=int(max_age_days))
        for e in list(candidates):
            if e["name"] in pinned:
                continue
            if datetime.fromtimestamp(e["modified"]) < cutoff:
                _remove(e)
                candidates.remove(e)
    if max_total_bytes and max_total_bytes > 0:
        total = sum(e["size"] for e in autos if e["name"] not in removed)
        for e in reversed(candidates):          # oldest first
            if total <= max_total_bytes:
                break
            if e["name"] in pinned:
                continue
            _remove(e)
            total -= e["size"]
    return removed


def backup_disk_check(min_free_bytes: int) -> dict:
    """Is there room for another automatic backup?

    Needs the size of the newest automatic backup (a fair guess of the next
    one) plus ``min_free_bytes`` left over afterwards."""
    _private_backup_dir()
    usage = shutil.disk_usage(config.BACKUP_DIR)
    autos = [e for e in list_backups() if e["type"] == "auto"]
    expected = autos[0]["size"] if autos else 0
    needed = expected + max(0, int(min_free_bytes))
    return {
        "ok": usage.free >= needed,
        "free": usage.free,
        "needed": needed,
        "expected_backup_size": expected,
    }
