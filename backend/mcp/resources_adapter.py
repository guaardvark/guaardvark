"""
Adapter: ``data/outputs/`` → MCP ``Resource``.

Exposes generated images / videos / audio / code / docs under the
``guaardvark://outputs/{relative_path}`` URI scheme. Read-only. Chrooted:
any URI that resolves outside the configured outputs root is denied.

Only the generated-media folders named in ``ResourcePolicy.outputs_folders``
(and, when enabled, files directly in the root) are resources. The same
:class:`OutputScope` decides both what a listing shows and what a read
returns, so a path that is never listed cannot be read by guessing its URI.

Listing is newest first, one page at a time, so a render that just finished
is on the first page. Every page walks the served folders again, which keeps
new files visible without a restart. Filesystem work runs off the event loop. A file above the inline limit is not
embedded in the protocol response; the result names where to download it.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import mimetypes
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote, unquote, urlparse

import mcp.types as mcp_types

from backend.mcp.audit import audit_call
from backend.mcp.config import MCPConfig, ResourcePolicy, load_config
from backend.utils.backend_http import backend_base_url

logger = logging.getLogger(__name__)

URI_SCHEME = "guaardvark"
URI_PREFIX = f"{URI_SCHEME}://outputs/"

# Directories and file patterns we never surface (runtime state, not artifacts).
# Any name starting with a dot is skipped as well (job stores, scratch folders).
_EXCLUDE_DIRS = {".progress_jobs", "__pycache__", ".git"}
_EXCLUDE_FILES = {".DS_Store", "Thumbs.db"}
# Likeness consent sidecars (``<image>.consent``, backend/services/consent_records.py)
# can sit next to an image in a served folder; they are records, not outputs.
_EXCLUDE_SUFFIXES = (".consent",)
# Resources per resources/list page.
PAGE_SIZE = 200
# The startup banner counts at most this many files.
_BANNER_COUNT_LIMIT = 500


def _skipped_name(name: str) -> bool:
    return name.startswith(".") or name in _EXCLUDE_DIRS


@dataclass(frozen=True)
class OutputScope:
    """Which paths under the outputs root are resources.

    ``folders`` holds each served folder as a tuple of path parts relative to
    the root; everything below one is served. ``root_files`` serves files that
    sit directly in the root. Paths are compared part by part, exactly, so a
    differently cased or partial folder name is not served.
    """

    folders: tuple[tuple[str, ...], ...]
    root_files: bool

    @classmethod
    def from_policy(cls, policy: ResourcePolicy) -> "OutputScope":
        folders = []
        for entry in policy.outputs_folders:
            parts = tuple(p for p in str(entry).replace("\\", "/").split("/") if p)
            if parts and not any(p in (".", "..") for p in parts):
                folders.append(parts)
        return cls(folders=tuple(folders), root_files=bool(policy.outputs_root_files))

    def enters(self, dir_parts: tuple[str, ...]) -> bool:
        """True when the directory at ``dir_parts`` is, or leads to, a served folder."""
        if any(_skipped_name(p) for p in dir_parts):
            return False
        return any(
            dir_parts[:len(folder)] == folder or folder[:len(dir_parts)] == dir_parts
            for folder in self.folders
        )

    def serves(self, file_parts: tuple[str, ...]) -> bool:
        """True when the file at ``file_parts`` is a resource."""
        if not file_parts or any(_skipped_name(p) for p in file_parts):
            return False
        name = file_parts[-1]
        if name in _EXCLUDE_FILES or name.endswith(_EXCLUDE_SUFFIXES):
            return False
        if len(file_parts) == 1:
            return self.root_files
        return any(
            len(file_parts) > len(folder) and file_parts[:len(folder)] == folder
            for folder in self.folders
        )


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def _outputs_root(config: MCPConfig) -> Path:
    root = Path(config.resources.outputs_root)
    if not root.is_absolute():
        root = _project_root() / root
    return root.resolve()


def _uri_for(path: Path, root: Path) -> str:
    rel = path.relative_to(root).as_posix()
    # Percent-encode each segment; keep the slash separators intact.
    return URI_PREFIX + "/".join(quote(seg, safe="") for seg in rel.split("/"))


def _path_for_uri(uri: str, root: Path) -> Path | None:
    """Resolve a guaardvark://outputs/... URI to a file path, or None if bad."""
    if not uri.startswith(URI_PREFIX):
        return None
    parsed = urlparse(uri)
    if parsed.scheme != URI_SCHEME:
        return None
    # guaardvark://outputs/a/b.png parses as netloc 'outputs', path '/a/b.png'.
    # The netloc is the scheme's fixed authority, never part of the file path,
    # so a real subfolder named 'outputs' round-trips like any other.
    rel = unquote(parsed.path.lstrip("/"))

    candidate = (root / rel).resolve()
    # Chroot check — the resolved path must be under root. No .. escapes.
    try:
        candidate.relative_to(root)
    except ValueError:
        logger.warning("MCP: rejected out-of-chroot URI %s", uri)
        return None
    return candidate


def outputs_root() -> Path:
    """The outputs root the provider serves under the loaded config."""
    return _outputs_root(load_config())


def is_served(path: str | os.PathLike, root: str | os.PathLike,
              policy: ResourcePolicy | None = None) -> bool:
    """True when ``path`` (symlinks resolved) is a file under ``root`` that the
    outputs provider would list and read under ``policy`` (default: the loaded
    config). Tools that take outputs as inputs from MCP clients check this, so
    they accept exactly what resources/read would return."""
    if policy is None:
        policy = load_config().resources
    try:
        rel = Path(os.path.realpath(path)).relative_to(os.path.realpath(root))
    except ValueError:
        return False
    return OutputScope.from_policy(policy).serves(rel.parts)


def _mime_for(path: Path) -> str:
    mime, _ = mimetypes.guess_type(path.name)
    return mime or "application/octet-stream"


def _walk(
    directory: Path,
    scope: OutputScope,
    parts: tuple[str, ...] = (),
) -> Iterator[os.DirEntry]:
    """Served files below ``directory`` (whose path from the root is ``parts``).
    Symlinks are not listed; folders outside ``scope`` are not read."""
    try:
        with os.scandir(directory) as scan:
            entries = list(scan)
    except OSError:
        return
    for entry in entries:
        entry_parts = parts + (entry.name,)
        try:
            if entry.is_dir(follow_symlinks=False):
                if scope.enters(entry_parts):
                    yield from _walk(Path(entry.path), scope, entry_parts)
            elif entry.is_file(follow_symlinks=False) and scope.serves(entry_parts):
                yield entry
        except OSError:
            continue  # removed between the listing and the check


# A page position: the modification time and relative path of the last file on
# the page before. Files are ordered newest first, then by path, so a file
# written while a client pages sorts ahead of the cursor and is not repeated.
_Position = tuple[int, str]


def _cursor_for(position: _Position) -> str:
    mtime_ns, rel = position
    return base64.urlsafe_b64encode(f"{mtime_ns}:{rel}".encode("utf-8")).decode("ascii")


def _cursor_position(cursor: str | None) -> _Position | None:
    if not cursor:
        return None
    try:
        text = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        stamp, sep, rel = text.partition(":")
        mtime_ns = int(stamp)
    except (binascii.Error, UnicodeError, ValueError) as exc:
        raise ValueError(f"Invalid resources cursor: {cursor!r}") from exc
    parts = rel.split("/")
    if not sep or not rel or any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"Invalid resources cursor: {cursor!r}")
    return mtime_ns, rel


def _order(position: _Position) -> tuple[int, str]:
    return -position[0], position[1]


def _list_page(
    root: Path,
    scope: OutputScope,
    cursor: str | None,
    page_size: int | None = None,
) -> tuple[list[Path], str | None]:
    """One page of served files, newest first, and the cursor for the next page
    (None on the last)."""
    page_size = page_size or PAGE_SIZE
    after = _cursor_position(cursor)
    if not root.exists():
        return [], None
    found: list[tuple[_Position, Path]] = []
    for entry in _walk(root, scope):
        try:
            mtime_ns = entry.stat(follow_symlinks=False).st_mtime_ns
        except OSError:
            continue
        path = Path(entry.path)
        position = (mtime_ns, path.relative_to(root).as_posix())
        if after is None or _order(position) > _order(after):
            found.append((position, path))
    found.sort(key=lambda item: _order(item[0]))
    page = found[:page_size]
    more = len(found) > page_size
    return [path for _position, path in page], (_cursor_for(page[-1][0]) if more else None)


def _count(root: Path, scope: OutputScope, limit: int | None = None) -> int:
    """Served files under ``root``, counting at most ``limit`` when given."""
    if not root.exists():
        return 0
    files = _walk(root, scope)
    if limit is not None:
        files = islice(files, limit)
    return sum(1 for _ in files)


def _file_facts(path: Path) -> tuple[int | None, mcp_types.Annotations | None]:
    """A file's size and, as an annotation, when it was last written."""
    try:
        stat = path.stat()
    except OSError:
        return None, None
    modified = datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds")
    return stat.st_size, mcp_types.Annotations(last_modified=modified)


def _list_resources(
    root: Path, scope: OutputScope, cursor: str | None,
) -> tuple[list[mcp_types.Resource], str | None]:
    files, next_cursor = _list_page(root, scope, cursor)
    resources = []
    for path in files:
        size, annotations = _file_facts(path)
        resources.append(mcp_types.Resource(
            uri=_uri_for(path, root),
            name=path.name,
            description=f"Generated output: {path.relative_to(root).as_posix()}",
            mime_type=_mime_for(path),
            size=size,
            annotations=annotations,
        ))
    return resources, next_cursor


# What may follow "/outputs/" in a tool's result: a path up to whitespace or a
# closing quote or bracket.
_OUTPUT_REF_RE = re.compile(r"/outputs/([^\s\"'<>)\]}]+)")
# Links attached to one tool result.
MAX_RESULT_LINKS = 20


def output_links(config: MCPConfig):
    """A function that finds the served output files a tool result names and
    returns them as MCP resource links, so a client opens the file with
    resources/read instead of parsing a URL out of the text. Each link is a
    file resources/list would show. None when the outputs provider is off."""
    if not config.resources.outputs_enabled:
        return None
    root = _outputs_root(config)
    scope = OutputScope.from_policy(config.resources)

    def find(text: str) -> list[mcp_types.ResourceLink]:
        links: list[mcp_types.ResourceLink] = []
        seen: set[Path] = set()
        for match in _OUTPUT_REF_RE.finditer(text or ""):
            rel = unquote(match.group(1)).split("?", 1)[0].rstrip(".,;:")
            try:
                path = (root / rel).resolve()
                parts = path.relative_to(root).parts
            except (OSError, ValueError):
                continue
            if path in seen or not scope.serves(parts) or not path.is_file():
                continue
            seen.add(path)
            size, annotations = _file_facts(path)
            links.append(mcp_types.ResourceLink(
                type="resource_link",
                uri=_uri_for(path, root),
                name=path.name,
                mime_type=_mime_for(path),
                size=size,
                annotations=annotations,
            ))
            if len(links) == MAX_RESULT_LINKS:
                break
        return links

    return find


def count_resources(config: MCPConfig) -> int:
    """How many files the outputs provider serves right now (a full walk)."""
    if not config.resources.outputs_enabled:
        return 0
    return _count(_outputs_root(config), OutputScope.from_policy(config.resources))


def _read_contents(uri: str, root: Path, scope: OutputScope, max_inline_bytes: int) -> tuple[Any, int]:
    """The resource contents for ``uri`` and the file size. Raises FileNotFoundError."""
    path = _path_for_uri(uri, root)
    try:
        # The scope is checked on the resolved path, the file that would be sent,
        # so '..' segments and symlinks cannot reach a folder that is not served.
        if (
            path is None
            or not scope.serves(path.relative_to(root).parts)
            or not path.is_file()
        ):
            raise FileNotFoundError(f"Unknown or out-of-scope resource: {uri}")
        size = path.stat().st_size
        mime = _mime_for(path)
        if size > max_inline_bytes:
            rel = path.relative_to(root).as_posix()
            link = f"{backend_base_url()}/outputs/{quote(rel)}"
            return mcp_types.TextResourceContents(
                uri=uri,
                mime_type="text/plain",
                text=(
                    f"{path.name} is {size} bytes, above this server's {max_inline_bytes}-byte "
                    f"inline limit, so it is not embedded. Download it from {link} on this "
                    f"machine (send the X-API-Key header if this install sets "
                    f"GUAARDVARK_API_KEY), or read {path} directly."
                ),
            ), size
        # Text MIME types go as UTF-8 text; everything else as base64 blob.
        if mime.startswith("text/") or mime in {"application/json", "application/xml"}:
            return mcp_types.TextResourceContents(
                uri=uri,
                mime_type=mime,
                text=path.read_text(encoding="utf-8", errors="replace"),
            ), size
        return mcp_types.BlobResourceContents(
            uri=uri,
            mime_type=mime,
            blob=base64.b64encode(path.read_bytes()).decode("ascii"),
        ), size
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise FileNotFoundError(f"Resource could not be read: {uri} ({exc})") from exc


def build_resource_handlers(config: MCPConfig) -> tuple[Any, Any, int]:
    """
    Build ``on_list_resources`` / ``on_read_resource`` handlers for the mcp 2.x
    ``Server`` constructor. Returns (on_list, on_read, count-at-build-time);
    handlers are ``None`` when the outputs provider is disabled so the server
    doesn't advertise a resources capability it can't serve.
    """
    if not config.resources.outputs_enabled:
        logger.info("MCP: outputs resource provider disabled by config")
        return None, None, 0

    root = _outputs_root(config)
    if not root.exists():
        logger.info("MCP: outputs root %s does not exist yet — serving empty list", root)
    scope = OutputScope.from_policy(config.resources)
    max_inline_bytes = int(config.resources.max_inline_bytes)

    async def on_list_resources(
        _ctx: Any,
        params: mcp_types.PaginatedRequestParams | None,
    ) -> mcp_types.ListResourcesResult:
        cursor = getattr(params, "cursor", None) if params is not None else None
        with audit_call(method="resources/list", target=str(root)) as rec:
            resources, next_cursor = await asyncio.to_thread(_list_resources, root, scope, cursor)
            rec["bytes_out"] = len(resources)
            return mcp_types.ListResourcesResult(resources=resources, next_cursor=next_cursor)

    async def on_read_resource(
        _ctx: Any,
        params: mcp_types.ReadResourceRequestParams,
    ) -> mcp_types.ReadResourceResult:
        uri_str = str(params.uri)
        with audit_call(method="resources/read", target=uri_str) as rec:
            try:
                contents, size = await asyncio.to_thread(_read_contents, uri_str, root, scope, max_inline_bytes)
            except FileNotFoundError:
                rec["outcome"] = "error"
                rec["error_code"] = "not_found"
                raise
            rec["bytes_out"] = size
            return mcp_types.ReadResourceResult(contents=[contents])

    # Count at build time for the startup banner, capped so a large tree does not
    # delay startup; count_resources gives the full figure. Every list request
    # walks again so new files show up without a restart.
    count = _count(root, scope, _BANNER_COUNT_LIMIT)
    return on_list_resources, on_read_resource, count
