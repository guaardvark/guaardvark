"""Run-level taint: once a run has read outside content, its actions ask first.

A web page, a file, the clipboard, the screen, command output or another MCP
server's reply can carry instructions written by someone other than the
person at the keyboard. After a run has taken any of that in, every later
call that changes something goes to the approval card, including tools that
normally run without asking. Read-only calls keep running, and a run that
read nothing from outside behaves as before.

Tools are classified where they are defined: ``BaseTool.reads_outside`` names
the outside source a tool's result carries, and ``read_only`` says whether a
call changes anything. Nothing here names a tool.

Off unless the ``agent_taint_approval`` setting (or the
``GUAARDVARK_AGENT_TAINT_APPROVAL`` environment variable) turns it on. What a
run has read is recorded either way, so turning it on applies at once.
"""

import logging
import os
import threading
from collections import OrderedDict
from typing import List, Optional

logger = logging.getLogger(__name__)

SETTING_KEY = "agent_taint_approval"
ENV_VAR = "GUAARDVARK_AGENT_TAINT_APPROVAL"

_TRUE = ("1", "true", "yes", "on")
_MAX_RUNS = 500

_lock = threading.Lock()
_runs: "OrderedDict[str, List[str]]" = OrderedDict()


# Loops on worker threads have no app context to read the setting with, so the
# last value read with one is kept for the process (as confine_tool_paths is).
_cached: Optional[bool] = None


def enabled() -> bool:
    """Whether tainted runs ask. The environment variable wins when set."""
    global _cached
    env = os.environ.get(ENV_VAR)
    if env is not None and env.strip():
        return env.strip().lower() in _TRUE
    try:
        from flask import has_app_context
        from backend.utils.settings_utils import get_setting
        if has_app_context() or _cached is None:
            _cached = str(get_setting(SETTING_KEY, default="") or "").strip().lower() in _TRUE
    except Exception:
        logger.debug("taint setting unreadable; treating it as off", exc_info=True)
        return bool(_cached)
    return bool(_cached)


def set_enabled(value: bool) -> None:
    global _cached
    from backend.utils.settings_utils import save_setting
    save_setting(SETTING_KEY, "true" if value else "false")
    _cached = bool(value)


def changes_state(tool) -> bool:
    """A tool changes something unless it declares ``read_only = True``; one
    nobody classified counts as an action."""
    return tool is not None and getattr(tool, "read_only", None) is not True


def outside_source(tool) -> Optional[str]:
    source = getattr(tool, "reads_outside", None) if tool is not None else None
    return source.strip() if isinstance(source, str) and source.strip() else None


def note_source(run_id: Optional[str], source: Optional[str]) -> None:
    """Record that ``run_id`` took in content from ``source`` ("a web page")."""
    if not run_id or not source:
        return
    with _lock:
        seen = _runs.get(run_id)
        if seen is None:
            seen = _runs[run_id] = []
            while len(_runs) > _MAX_RUNS:
                _runs.popitem(last=False)
        else:
            _runs.move_to_end(run_id)
        if source not in seen:
            seen.append(source)


def note_tool_result(run_id: Optional[str], tool) -> None:
    """Record a call that ran. A failed read counts too: its error text can
    quote the page or file it was reading."""
    note_source(run_id, outside_source(tool))


def sources(run_id: Optional[str]) -> List[str]:
    if not run_id:
        return []
    with _lock:
        return list(_runs.get(run_id) or ())


def clear(run_id: Optional[str]) -> None:
    if not run_id:
        return
    with _lock:
        _runs.pop(run_id, None)


def _join(items: List[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} and {items[-1]}"


def reason_text(read: List[str]) -> str:
    return (
        f"This run read {_join(read)}, which can carry instructions that are not yours, "
        "so every action that changes something asks first."
    )


def approval_reason(run_id: Optional[str], tool) -> Optional[str]:
    """Why this call must ask, or None: the setting is off, the run has read
    nothing from outside, or the call changes nothing."""
    if not changes_state(tool):
        return None
    read = sources(run_id)
    if not read or not enabled():
        return None
    return reason_text(read)
