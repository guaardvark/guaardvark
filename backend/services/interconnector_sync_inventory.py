"""What the Interconnector should carry, derived from the checkout itself.

``default_sync_paths`` in the file sync service is a hand-kept list of folders
walked on disk. This module lists the files the repository says exist (git, or
a manifest written at release time for installs without ``.git``) and applies
the sync's exclude rules plus a short never-sync list. A default sync carries
both: the walked folders and every other tracked file that passes the rules,
so a new top-level file or package travels without a line in the hand list.

``preflight`` is the check to read before starting a sync: every tracked file
that will stay behind with the rule that stops it, and every file that is on
disk but not committed.

Everything here reads the local disk only. Nothing is hashed, sent or written.
"""
import fnmatch
import logging
import os
import re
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


def private_reason(root: Path, rel_path: str) -> Optional[str]:
    """Why the sync's leak guard keeps ``rel_path`` on this install, or None.

    The same rule the real scan applies (private extension folders, paths whose
    real location is outside the install), so the report never counts or
    suggests committing a file no sync would send.
    """
    from backend.services.interconnector_file_sync_service import private_path_reason

    return private_path_reason(root, rel_path)


def _git_ls_files(root: Path, *args: str) -> Optional[List[str]]:
    # core.quotePath does not apply under -z, so names arrive as they are on disk.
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
    """Files the checkout declares.

    ``tracked`` is what git has in its index (or the manifest's list);
    ``untracked`` is what git sees on disk and does not ignore; ``modified``
    are tracked files whose content on disk differs from the index;
    ``links`` are tracked symbolic links that do not lead to a file (a link
    to a folder; the sync carries regular files); ``missing`` are tracked
    files no longer on disk. Paths are relative and forward-slashed.
    """
    root = Path(root)
    tracked: Optional[List[str]] = None
    untracked: List[str] = []
    modified: List[str] = []
    source = SOURCE_NONE
    if _git_toplevel_is(root):
        tracked = _git_ls_files(root, "--cached")
        if tracked is not None:
            source = SOURCE_GIT
            untracked = _git_ls_files(root, "--others", "--exclude-standard") or []
            modified = _git_ls_files(root, "--modified") or []
    if tracked is None:
        tracked = read_manifest(root)
        if tracked is not None:
            source = SOURCE_MANIFEST
    present = lambda paths: sorted({p for p in paths if (root / p).is_file()})
    on_disk = present(tracked or [])
    absent = set(tracked or []) - set(on_disk)
    links = {p for p in absent if (root / p).is_symlink()}
    return {
        "source": source,
        "tracked": on_disk,
        "untracked": present(untracked),
        "modified": present(modified),
        "links": sorted(links),
        "missing": sorted(absent - links),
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

    These are the paths a default sync adds to the walked folders.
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
        and private_reason(root, p) is None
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
        if service.should_exclude_file(rel) or private_reason(root, rel):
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


def build_report(
    service, root: Path, full: bool = False, listing=None, walked=None,
) -> Dict[str, object]:
    """Dry run: the hand-kept path list against the repository inventory for ``root``.

    ``service`` is an InterconnectorFileSyncService (its path list and exclude
    rules are the ones compared). Lists are capped unless ``full``.
    ``listing`` and ``walked`` take the results of ``repository_files`` and
    ``allowlist_files`` when the caller already has them.
    """
    from backend.services.interconnector_file_sync_service import MAX_FILE_SIZE_BYTES

    root = Path(root)
    listing = listing or repository_files(root)
    tracked, untracked = listing["tracked"], listing["untracked"]
    tracked_set, untracked_set = set(tracked), set(untracked)
    allow, allow_too_large = walked or allowlist_files(service, root)
    allow_set = set(allow) | set(allow_too_large)

    missed, withheld, excluded, missed_too_large = [], [], [], []
    for p in tracked:
        if p in allow_set:
            continue
        if service.should_exclude_file(p):
            excluded.append(p)
            continue
        reason = never_sync_reason(p) or private_reason(root, p)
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
        and private_reason(root, p) is None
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


REASON_OUTSIDE_PATHS = "outside the sync paths, and the repository inventory is off"
REASON_MISSING = "tracked, but no longer on disk"
REASON_LINK = "symbolic link to a folder (the sync carries regular files)"

# Over the per-file limit these are reported, not warned about: no install
# needs a demo clip to run.
_MEDIA_SUFFIXES = (".mp4", ".mov", ".webm", ".mkv", ".gif", ".wav", ".mp3", ".flac")


# What a receiving machine loads at start from the synced code: everything under
# backend/ (app.py, config.py and celery_app.py import its packages) and the
# local files frontend/vite.config.js imports. The same two rules are asserted
# for the shipped path list in test_interconnector_exclude.py. Only a file here
# that a sync leaves out is a warning; the rest of the tree is optional there.
_VITE_CONFIG = "frontend/vite.config.js"
_VITE_LOCAL_IMPORT = re.compile(r"""^\s*import\s[^;]*?from\s+["'](\.{1,2}/[^"']+)["']""", re.M)
_NAMES_SHOWN = 8


def vite_local_imports(root: Path) -> List[str]:
    """Files under the install that vite.config.js imports by relative path."""
    root = Path(root)
    try:
        text = (root / _VITE_CONFIG).read_text(encoding="utf-8")
    except OSError:
        return []
    found = []
    for spec in _VITE_LOCAL_IMPORT.findall(text):
        rel = os.path.normpath(os.path.join(os.path.dirname(_VITE_CONFIG), spec)).replace(os.sep, "/")
        if _stays_inside(rel):
            found.append(rel)
    return sorted(set(found))


def _startup_name(rel_path: str) -> str:
    """The package or file to name in a warning: backend/<pkg>/ or the file itself."""
    parts = rel_path.split("/")
    if parts[0] == "backend" and len(parts) > 2:
        return f"backend/{parts[1]}/"
    return rel_path


def _named(paths: Iterable[str]) -> List[str]:
    return sorted({_startup_name(p) for p in paths})


def _names_text(names: List[str]) -> str:
    shown = ", ".join(names[:_NAMES_SHOWN])
    if len(names) > _NAMES_SHOWN:
        shown += f" and {len(names) - _NAMES_SHOWN} more"
    return shown


def _backend_entries_outside(service, root: Path, sync_paths: List[str]) -> List[str]:
    """Top-level backend/ entries on disk that no sync path covers (no repository listing)."""
    backend = Path(root) / "backend"
    if not backend.is_dir():
        return []
    missing = []
    for entry in sorted(backend.iterdir()):
        if entry.name.startswith("."):
            continue
        rel = f"backend/{entry.name}"
        probe = f"{rel}/probe.py" if entry.is_dir() else rel
        if service.should_exclude_file(probe) or private_reason(root, rel):
            continue
        if not _covered_by(probe, sync_paths):
            missing.append(f"{rel}/" if entry.is_dir() else rel)
    return missing


def _too_large_reason(limit: int) -> str:
    return f"larger than the {limit // (1024 * 1024)} MB per-file limit"


def _size(root: Path, rel_path: str) -> int:
    try:
        return (root / rel_path).stat().st_size
    except OSError:
        return 0


def _reasoned(items: List[Dict[str, str]], full: bool) -> Dict[str, object]:
    by_reason: Dict[str, int] = {}
    for item in items:
        by_reason[item["reason"]] = by_reason.get(item["reason"], 0) + 1
    shown = items if full else items[:_SAMPLE_LIMIT]
    return {
        "count": len(items),
        "by_reason": dict(sorted(by_reason.items(), key=lambda kv: (-kv[1], kv[0]))),
        "files": shown,
        "truncated": len(shown) < len(items),
    }


def preflight(
    service, root: Path, inventory_on: Optional[bool] = None, full: bool = False,
    listing=None, walked=None,
) -> Dict[str, object]:
    """What a default sync from ``root`` will and will not carry, read before starting one.

    ``tracked_not_sent`` names every tracked file that stays behind, each with
    the rule that stops it. The ``uncommitted_*`` lists are files on disk that
    the repository does not have: outside the sync paths they are not sent at
    all, inside them they are sent from this disk only. ``warnings`` is the
    short form of the same, ``ok`` is true when it holds no warning.
    """
    from backend.services.interconnector_file_sync_service import (
        MAX_FILE_COUNT, MAX_FILE_SIZE_BYTES, MAX_TOTAL_BYTES, complete_frontend_sync_paths,
    )

    root = Path(root)
    if inventory_on is None:
        inventory_on = service.inventory_switch_on()
    listing = listing or repository_files(root)
    source = listing["source"]
    tracked, untracked = listing["tracked"], listing["untracked"]
    tracked_set, untracked_set = set(tracked), set(untracked)
    allow, allow_too_large = walked or allowlist_files(service, root)
    allow_set, allow_too_large_set = set(allow), set(allow_too_large)
    too_large = _too_large_reason(MAX_FILE_SIZE_BYTES)

    sent = set(allow)
    not_sent: List[Dict[str, str]] = []
    for p in tracked:
        if p in allow_set:
            continue
        reason = service.exclusion_reason(p)
        if reason is None and p in allow_too_large_set:
            reason = too_large
        if reason is None:
            never = never_sync_reason(p)
            private = private_reason(root, p)
            if never:
                reason = f"never-sync list: {never}"
            elif private:
                reason = f"kept on this install: {private}"
            elif _size(root, p) > MAX_FILE_SIZE_BYTES:
                reason = too_large
            elif not inventory_on:
                reason = REASON_OUTSIDE_PATHS
        if reason is None:
            sent.add(p)
        else:
            not_sent.append({"path": p, "reason": reason})
    not_sent.extend({"path": p, "reason": REASON_MISSING} for p in listing["missing"])
    not_sent.extend({"path": p, "reason": REASON_LINK} for p in listing.get("links", []))
    not_sent.sort(key=lambda item: item["path"])

    uncommitted_not_sent = [
        p for p in untracked
        if p not in allow_set and service.exclusion_reason(p) is None
        and private_reason(root, p) is None
    ]
    uncommitted_sent = [p for p in untracked if p in allow_set]
    ignored_sent = (
        [p for p in allow if p not in tracked_set and p not in untracked_set]
        if source == SOURCE_GIT else []
    )
    modified = [p for p in listing["modified"] if p in sent]
    total_bytes = sum(_size(root, p) for p in sent)

    vite_imports = set(vite_local_imports(root))

    def at_start(p: str) -> bool:
        return p.startswith("backend/") or p in vite_imports

    outside = [i for i in not_sent if i["reason"] == REASON_OUTSIDE_PATHS]
    outside_other = [i for i in outside if not at_start(i["path"])]
    uncommitted_other = [p for p in uncommitted_not_sent if not at_start(p)]
    big = [i for i in not_sent if i["reason"] == too_large]
    big_media = [i for i in big if i["path"].lower().endswith(_MEDIA_SUFFIXES)]
    big_other = [i for i in big if i not in big_media and not at_start(i["path"])]
    gone = [i for i in not_sent if i["reason"] == REASON_MISSING]

    # Files the other machine needs at start and will not get: tracked or
    # uncommitted, outside the sync paths, or over the size limit.
    needed = [i["path"] for i in outside if at_start(i["path"])]
    needed += [p for p in uncommitted_not_sent if at_start(p)]
    needed += [i["path"] for i in big if i not in big_media and at_start(i["path"])]
    needed_names = _named(needed)
    if source == SOURCE_NONE:
        sync_paths, _ = complete_frontend_sync_paths(service.default_sync_paths)
        needed_names = sorted(
            set(needed_names) | set(_backend_entries_outside(service, root, sync_paths))
            | {p for p in vite_imports if not _covered_by(p, sync_paths)}
        )

    warnings: List[Dict[str, object]] = []

    def warn(code: str, count: int, message: str, level: str = "warning", **extra):
        warnings.append({"level": level, "code": code, "count": count, "message": message, **extra})

    if needed_names:
        warn("startup_files_left_out", len(needed_names),
             f"The other machine will not get {len(needed_names)} package(s) or file(s) "
             f"its backend or dev server loads at start: {_names_text(needed_names)}. "
             f"Add them to default_sync_paths, or it fails at its next start.",
             names=needed_names)
    if len(sent) > MAX_FILE_COUNT or total_bytes > MAX_TOTAL_BYTES:
        warn("over_bulk_limit", len(sent),
             f"The sync set ({len(sent)} files, {total_bytes // (1024 * 1024)} MB) is over "
             f"the single-request limit ({MAX_FILE_COUNT} files, "
             f"{MAX_TOTAL_BYTES // (1024 * 1024)} MB): a one-request file pull is cut "
             f"short. Update Now fetches by path and is not affected.")
    if source == SOURCE_NONE:
        warn("no_repository", 0,
             "This install has no git checkout and no .sync-manifest, so only the "
             "folders named in the sync paths are sent.", level="info")
    if outside_other:
        warn("inventory_off", len(outside_other),
             f"{len(outside_other)} tracked file(s) outside the sync paths are not sent "
             f"(documents, packaging, container and desktop files). A stock sync leaves "
             f"them out on purpose; the other machine does not load them.", level="info")
    if uncommitted_other:
        warn("uncommitted_not_sent", len(uncommitted_other),
             f"{len(uncommitted_other)} file(s) are not committed and lie outside the "
             f"sync paths, so they are not sent; the other machine does not load them.",
             level="info")
    if uncommitted_sent:
        warn("uncommitted_sent_from_disk", len(uncommitted_sent),
             f"{len(uncommitted_sent)} file(s) are not committed. They are sent from "
             f"this disk, but the repository does not have them.", level="info")
    if big_other:
        warn("too_large", len(big_other),
             f"{len(big_other)} tracked file(s) stay behind: {too_large}.", level="info")
    if gone:
        warn("missing_on_disk", len(gone),
             f"{len(gone)} tracked file(s) are missing from this disk, so the other "
             f"machine keeps whatever copy it has.", level="info")
    linked = [i for i in not_sent if i["reason"] == REASON_LINK]
    held_back = len(not_sent) - len(outside) - len(big) - len(gone) - len(linked)
    if held_back:
        warn("kept_back_by_rule", held_back,
             f"{held_back} tracked file(s) are kept back by an exclude rule, the "
             f"never-sync list or the private-folder guard (data, secrets, repository "
             f"housekeeping, this install's own extensions).", level="info")
    if big_media:
        warn("too_large_media", len(big_media),
             f"{len(big_media)} tracked media file(s) stay behind: {too_large}.", level="info")
    if linked:
        warn("links", len(linked),
             f"{len(linked)} tracked symbolic link(s) to folders are not recreated on "
             f"the other machine; the files they lead to are sent.", level="info")
    if modified:
        warn("modified_not_committed", len(modified),
             f"{len(modified)} tracked file(s) have changes that are not committed; "
             f"the version on this disk is the one sent.", level="info")
    if ignored_sent:
        warn("ignored_sent_from_disk", len(ignored_sent),
             f"{len(ignored_sent)} file(s) git ignores sit inside the sync paths and "
             f"are sent from this disk.", level="info")

    return {
        "root": str(root),
        "source": source,
        "inventory_on": bool(inventory_on),
        "ok": not any(w["level"] == "warning" for w in warnings),
        "will_send": {"count": len(sent), "bytes": total_bytes, "by_top": _by_top(sent)},
        "limits": {
            "max_file_size_bytes": MAX_FILE_SIZE_BYTES,
            "max_file_count": MAX_FILE_COUNT,
            "max_total_bytes": MAX_TOTAL_BYTES,
        },
        "warnings": warnings,
        "tracked_not_sent": _reasoned(not_sent, full),
        "uncommitted_not_sent": _listed(uncommitted_not_sent, full),
        "uncommitted_sent_from_disk": _listed(uncommitted_sent, full),
        "modified_not_committed": _listed(modified, full),
        "ignored_sent_from_disk": _listed(ignored_sent, full),
    }


def explain_path(
    service, root: Path, rel_path: str, inventory_on: Optional[bool] = None, listing=None,
) -> Dict[str, object]:
    """Whether a default sync from ``root`` carries ``rel_path``, and the rule that decides."""
    from backend.services.interconnector_file_sync_service import (
        MAX_FILE_SIZE_BYTES, complete_frontend_sync_paths,
    )

    root = Path(root)
    rel_path = rel_path.replace("\\", "/").strip("/")
    if inventory_on is None:
        inventory_on = service.inventory_switch_on()
    listing = listing or repository_files(root)
    committed = rel_path in set(listing["tracked"])

    def answer(sent: bool, reason: str) -> Dict[str, object]:
        return {"path": rel_path, "sent": sent, "tracked": committed, "reason": reason}

    if not _stays_inside(rel_path) or not (root / rel_path).is_file():
        return answer(False, "not a file in this install")
    excluded = service.exclusion_reason(rel_path)
    if excluded:
        return answer(False, excluded)
    private = private_reason(root, rel_path)
    if private:
        return answer(False, f"kept on this install: {private}")
    if _size(root, rel_path) > MAX_FILE_SIZE_BYTES:
        return answer(False, _too_large_reason(MAX_FILE_SIZE_BYTES))
    sync_paths, _ = complete_frontend_sync_paths(service.default_sync_paths)
    for entry in sync_paths:
        if _covered_by(rel_path, [entry]):
            note = "" if committed or listing["source"] == SOURCE_NONE else ", sent from disk though not committed"
            return answer(True, f"inside the sync path {entry}{note}")
    if not committed:
        return answer(False, "not committed, and outside the sync paths")
    never = never_sync_reason(rel_path)
    if never:
        return answer(False, f"never-sync list: {never}")
    if not inventory_on:
        return answer(False, REASON_OUTSIDE_PATHS)
    return answer(True, f"tracked by the repository ({listing['source']})")
