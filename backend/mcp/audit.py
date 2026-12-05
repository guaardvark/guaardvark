"""
Audit log for inbound MCP calls.

Every tools/call, resources/list and resources/read leaves one record: what
was called, by which client, with which arguments, how it ended and how long
it took. A record goes to two places:

  * ``logs/mcp_audit.log`` (``GUAARDVARK_LOG_DIR``), one JSON object per line.
    The server's stderr belongs to whichever client started it, so without the
    file Guaardvark itself keeps no trace of what MCP clients did.
  * the ``guaardvark.mcp.audit`` logger, as one readable line.

Every MCP server process on the machine appends to the same file; a line is a
single short write, so records from two clients do not interleave. The file is
moved aside to ``mcp_audit.log.1`` when a server starts and finds it larger
than ``MAX_LOG_BYTES``.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

logger = logging.getLogger("guaardvark.mcp.audit")

AUDIT_LOG_NAME = "mcp_audit.log"
MAX_LOG_BYTES = 5 * 1024 * 1024
# Arguments are kept up to this many characters of JSON, as the MCP client's
# own audit log keeps them (mcp_client_service._audit_args).
MAX_ARGUMENT_CHARS = 500

# "stdio" or "http", set by the transport that serves this process.
_transport = "stdio"
_file_lock = threading.Lock()
_file_path: Path | None = None
_file_failed = False


def set_transport(name: str) -> None:
    global _transport
    _transport = name


def audit_log_path() -> Path:
    try:
        from backend.config import LOG_DIR
        return Path(LOG_DIR) / AUDIT_LOG_NAME
    except Exception:  # noqa: BLE001 - no backend config: the stock location
        return Path(__file__).resolve().parent.parent.parent / "logs" / AUDIT_LOG_NAME


def _open_file() -> Path | None:
    """The audit file, rotated once at first use. None when it cannot be written."""
    global _file_path, _file_failed
    if _file_path is not None or _file_failed:
        return _file_path
    path = audit_log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > MAX_LOG_BYTES:
            os.replace(path, path.with_name(path.name + ".1"))
        _file_path = path
    except OSError as exc:
        _file_failed = True
        logger.warning("MCP audit records are not being written to %s: %s", path, exc)
    return _file_path


def _write(rec: dict[str, Any]) -> None:
    global _file_failed
    with _file_lock:
        path = _open_file()
        if path is None:
            return
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, default=str, ensure_ascii=False) + "\n")
        except OSError as exc:
            _file_failed = True
            logger.warning("MCP audit records are not being written to %s: %s", path, exc)


def client_of(ctx: Any) -> str | None:
    """``name/version`` of the client behind a request, from its initialize
    request, or None when the SDK does not have it."""
    try:
        info = ctx.session.client_params.client_info
        return f"{info.name}/{info.version}" if info.version else str(info.name)
    except AttributeError:
        return None


def _arguments_text(arguments: Any) -> str | None:
    if arguments is None:
        return None
    try:
        from backend.utils.secret_redaction import redact_fields
        safe_args = redact_fields(arguments)
    except Exception:  # noqa: BLE001 - never let redaction break auditing
        safe_args = arguments
    try:
        text = json.dumps(safe_args, default=str, ensure_ascii=False)
    except (TypeError, ValueError):
        text = repr(safe_args)
    return text if len(text) <= MAX_ARGUMENT_CHARS else text[:MAX_ARGUMENT_CHARS] + "…"


@contextmanager
def audit_call(method: str, target: str, ctx: Any = None, arguments: Any = None) -> Iterator[dict]:
    """
    Wrap an inbound RPC and emit one audit record when it ends.

    The caller may change ``rec`` while the call runs (``outcome``,
    ``error_code``, ``bytes_out``, ``count``); ``latency_ms`` is stamped on
    exit. ``principal`` says how the caller reached this server: every stdio
    client is a process on this machine, and the HTTP transport has no
    sign-in, so it names the transport rather than a person.
    """
    start = time.monotonic()
    rec: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "method": method,
        "target": target,
        "principal": "stdio-local" if _transport == "stdio" else _transport,
        "client": client_of(ctx),
        "arguments": _arguments_text(arguments),
        "outcome": "ok",
        "error_code": None,
        "bytes_in": 0,
        "bytes_out": 0,
        "pid": os.getpid(),
    }
    try:
        yield rec
    except Exception as exc:
        if rec["outcome"] == "ok":  # the handler has not already said why it failed
            rec["outcome"] = "exception"
            rec["error_code"] = exc.__class__.__name__
        raise
    finally:
        rec["latency_ms"] = int((time.monotonic() - start) * 1000)
        _write(rec)
        logger.info(
            "mcp.call %s %s -> %s%s in %d ms (client %s)",
            rec["method"], rec["target"], rec["outcome"],
            f" [{rec['error_code']}]" if rec["error_code"] else "",
            rec["latency_ms"], rec["client"] or "unknown",
            extra={"mcp": rec},
        )
