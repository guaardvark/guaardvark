"""What the Interconnector should carry, derived from the checkout itself.

``default_sync_paths`` in the file sync service is a hand-kept allowlist: a
file or package outside it never reaches a client. This module lists the
files the repository says exist (git, or a manifest written at release time
for installs without ``.git``), applies the sync's exclude rules plus a short
never-sync list, and compares the result with what the allowlist covers.

Everything here reads the local disk only. Nothing is hashed, sent or written.
"""
import fnmatch
import logging
import os
import subprocess
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Written by scripts/build_sync_manifest.py for installs that ship without .git.
MANIFEST_NAME = ".sync-manifest"

SOURCE_GIT = "git"
SOURCE_MANIFEST = "manifest"
SOURCE_NONE = "none"

# Applied on top of the sync's own exclude patterns, to inventory files only.
# The allowlist names folders known to hold code; the inventory covers the whole
# tree, so it also refuses anything that looks like a credential or local notes.
NEVER_SYNC_DIRS = frozenset({
    "local-workspace-only",
    ".claude",
    ".ssh",
    ".gnupg",
    "secrets",
})
NEVER_SYNC_NAMES = (
    "*.pem", "*.key", "*.p12", "*.pfx", "*.kdbx", "*.keystore",
    "id_rsa*", "id_ed25519*", "id_ecdsa*",
    ".netrc", ".npmrc", ".pypirc",
    "credentials*.json", "client_secret*.json", "*.sqlite", "*.sqlite3",
    ".portable-local-patterns",
    MANIFEST_NAME,
)

_GIT_TIMEOUT_SECONDS = 60
_SAMPLE_LIMIT = 500


def never_sync_reason(rel_path: str) -> Optional[str]:
    """Why the inventory refuses ``rel_path``, or None when it may travel."""
    parts = rel_path.replace("\\", "/").lower().split("/")
    for segment in parts[:-1]:
        if segment in NEVER_SYNC_DIRS:
            return f"under {segment}/"
    for pattern in NEVER_SYNC_NAMES:
        if fnmatch.fnmatch(parts[-1], pattern):
            return f"name matches {pattern}"
    return None


def _git_ls_files(root: Path, *args: str) -> Optional[List[str]]:
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", *args],
            capture_output=True, timeout=_GIT_TIMEOUT_SECONDS, env=env, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("[SYNC_INVENTORY] git ls-files failed in %s: %s", root, exc)
        return None
    if out.returncode != 0:
        return None
    return [p for p in out.stdout.decode("utf-8", "surrogateescape").split("\0") if p]


def _git_toplevel_is(root: Path) -> bool:
    """True when ``root`` is itself the top of a git work tree.

    An install unpacked inside someone else's repository must not inherit that
    repository's file list.
    """
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--show-toplevel"],
            capture_output=True, timeout=_GIT_TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if out.returncode != 0:
        return False
    try:
        return Path(out.stdout.decode().strip()).resolve() == root.resolve()
    except OSError:
        return False


def read_manifest(root: Path) -> Optional[List[str]]:
    path = root / MANIFEST_NAME
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    entries = (ln.strip() for ln in lines if not ln.startswith("#"))
    return [e for e in entries if e and _stays_inside(e)]


def _stays_inside(rel_path: str) -> bool:
    """Whether a manifest line names a path under the install: not absolute
    (POSIX or drive-lettered) and with no parent step."""
    parts = rel_path.replace("\\", "/").split("/")
    return bool(parts[0]) and not parts[0].endswith(":") and ".." not in parts


def repository_files(root: Path) -> Dict[str, object]:
    """Files the checkout declares: ``{"source", "tracked", "untracked"}``.

    ``tracked`` is what git has in its index (or the manifest's list);
    ``untracked`` is what git sees on disk and does not ignore. Paths are
    relative, forward-slashed, and exist as files on disk.
    """
    root = Path(root)
    tracked: Optional[List[str]] = None
    untracked: List[str] = []
    source = SOURCE_NONE
    if _git_toplevel_is(root):
        tracked = _git_ls_files(root, "--cached")
        if tracked is not None:
            source = SOURCE_GIT
            untracked = _git_ls_files(root, "--others", "--exclude-standard") or []
    if tracked is None:
        tracked = read_manifest(root)
        if tracked is not None:
            source = SOURCE_MANIFEST
    present = lambda paths: sorted({p for p in paths if (root / p).is_file()})
    return {
        "source": source,
        "tracked": present(tracked or []),
        "untracked": present(untracked),
    }


def _covered_by(rel_path: str, sync_paths: Iterable[str]) -> bool:
    for entry in sync_paths:
        entry = entry.replace("\\", "/").rstrip("/")
        if rel_path == entry or rel_path.startswith(entry + "/"):
            return True
    return False


def inventory_additions(
    service, root: Path, sync_paths: Iterable[str],
    exclude_patterns: Optional[List[str]] = None,
) -> Tuple[List[str], str]:
    """Tracked files that pass every exclude and lie outside ``sync_paths``.

    These are the paths a real sync adds when the inventory switch is on.
    Untracked files are left out: outside the allowlisted folders, a file
    travels only once the repository has it.
    """
    listing = repository_files(root)
    sync_paths = list(sync_paths)
    extra = [
        p for p in listing["tracked"]
        if not _covered_by(p, sync_paths)
        and not service.should_exclude_file(p, exclude_patterns)
        and never_sync_reason(p) is None
    ]
    return extra, listing["source"]


def allowlist_files(service, root: Path) -> Tuple[List[str], List[str]]:
    """Paths today's allowlist sync would offer, without hashing them.

    Returns ``(files, too_large)``; ``too_large`` are files the sync finds and
    then drops for exceeding its per-file size cap.
    """
    from backend.services.interconnector_file_sync_service import (
        MAX_FILE_SIZE_BYTES,
        complete_frontend_sync_paths,
    )

    root = Path(root)
    sync_paths, _ = complete_frontend_sync_paths(service.default_sync_paths)
    found, too_large = set(), set()

    def consider(full: Path, rel: str):
        if service.should_exclude_file(rel):
            return
        try:
            size = full.stat().st_size
        except OSError:
            return
        (too_large if size > MAX_FILE_SIZE_BYTES else found).add(rel)

    for entry in sync_paths:
        full = root / entry
        if full.is_file():
            consider(full, entry.replace("\\", "/").rstrip("/"))
            continue
        if not full.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(full):
            rel_dir = Path(dirpath).relative_to(root).as_posix()
            # A folder the exclude rules reject holds nothing that syncs; the
            # probe name matches no pattern on its own.
            dirnames[:] = [
                d for d in dirnames
                if not service.should_exclude_file(f"{rel_dir}/{d}/_")
            ]
            for name in filenames:
                path = Path(dirpath) / name
                if path.is_file():
                    consider(path, f"{rel_dir}/{name}")
    return sorted(found), sorted(too_large)


def _by_top(paths: Iterable[str]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for p in paths:
        top = p.split("/", 1)[0] if "/" in p else "(root files)"
        counts[top] = counts.get(top, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def _listed(paths: List[str], full: bool) -> Dict[str, object]:
    shown = paths if full else paths[:_SAMPLE_LIMIT]
    return {
        "count": len(paths),
        "by_top": _by_top(paths),
        "files": shown,
        "truncated": len(shown) < len(paths),
    }


def build_report(service, root: Path, full: bool = False) -> Dict[str, object]:
    """Dry run: today's allowlist against the repository inventory for ``root``.

    ``service`` is an InterconnectorFileSyncService (its allowlist and exclude
    rules are the ones compared). Lists are capped unless ``full``.
    """
    from backend.services.interconnector_file_sync_service import MAX_FILE_SIZE_BYTES

    root = Path(root)
    listing = repository_files(root)
    tracked, untracked = listing["tracked"], listing["untracked"]
    tracked_set, untracked_set = set(tracked), set(untracked)
    allow, allow_too_large = allowlist_files(service, root)
    allow_set = set(allow) | set(allow_too_large)

    missed, withheld, excluded, missed_too_large = [], [], [], []
    for p in tracked:
        if p in allow_set:
            continue
        if service.should_exclude_file(p):
            excluded.append(p)
            continue
        reason = never_sync_reason(p)
        if reason:
            withheld.append({"path": p, "reason": reason})
            continue
        try:
            big = (root / p).stat().st_size > MAX_FILE_SIZE_BYTES
        except OSError:
            big = False
        (missed_too_large if big else missed).append(p)

    untracked_outside = [
        p for p in untracked
        if p not in allow_set and not service.should_exclude_file(p)
    ]
    not_in_repo = [p for p in allow if p not in tracked_set]
    allow_untracked = [p for p in not_in_repo if p in untracked_set]
    allow_ignored = [p for p in not_in_repo if p not in untracked_set]
    sensitive_today = [
        {"path": p, "reason": never_sync_reason(p)}
        for p in allow if never_sync_reason(p)
    ]

    return {
        "root": str(root),
        "source": listing["source"],
        "max_file_size_bytes": MAX_FILE_SIZE_BYTES,
        "counts": {
            "allowlist_sync_today": len(allow),
            "repository_tracked": len(tracked),
            "with_inventory_switch_on": len(allow) + len(missed),
            "missed_today": len(missed),
            "missed_too_large": len(missed_too_large),
            "tracked_but_excluded": len(excluded),
            "withheld_by_never_sync": len(withheld),
            "untracked_outside_allowlist": len(untracked_outside),
            "synced_today_untracked": len(allow_untracked),
            "synced_today_git_ignored": len(allow_ignored) if listing["source"] == SOURCE_GIT else None,
            "synced_today_looks_sensitive": len(sensitive_today),
            "allowlist_too_large": len(allow_too_large),
        },
        # Tracked, allowed by every rule, and outside the allowlist: these do
        # not reach a client today and would with the switch on.
        "missed_today": _listed(missed, full),
        "missed_too_large": missed_too_large,
        # Tracked but stopped by the sync's own exclude patterns (data/, .git*,
        # .env*, ...). They stay behind with the switch on or off.
        "tracked_but_excluded": _listed(excluded, full),
        # Tracked, but refused by the inventory's never-sync list.
        "withheld_by_never_sync": withheld,
        # On disk, not ignored, not committed, outside the allowlist: neither
        # mode sends these until they are committed.
        "untracked_outside_allowlist": _listed(untracked_outside, full),
        # Inside allowlisted folders, so they sync today, though git does not
        # track them. Unchanged by the switch.
        "synced_today_untracked": _listed(allow_untracked, full),
        "synced_today_git_ignored": _listed(allow_ignored, full),
        "synced_today_looks_sensitive": sensitive_today,
        "allowlist_too_large": allow_too_large,
    }
