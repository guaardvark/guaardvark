"""A file name no finished or waiting job uses.

The tools that write one named file replace a file of that name, which is what
a chat request for the same file means. A job made on the Jobs page is a new
job, often an earlier one run again with a setting changed, so it gets the
next free name ("report-2.csv") and the earlier file stays.
"""

from __future__ import annotations

import json
import os
import re
from typing import Iterable

# tool -> (the argument that names its file, its folder in the outputs, the
# extension it adds to a bare name)
_TOOL_FILES = {
    "generate_csv": ("filename", "csv", ".csv"),
    "generate_file": ("filename", "files", ""),
    "codegen": ("output_filename", "code", ""),
}
_NUMBERED = re.compile(r"^(?P<stem>.*?)-(?P<n>\d{1,3})$")


def _exists_in(folder: str, name: str) -> bool:
    """Whether ``folder`` holds a file called ``name``. A name that would lead
    outside the folder is never looked up: the tools write only a bare file
    name there, so such a name cannot collide, and the answer must not tell
    the caller what exists elsewhere on disk."""
    root = os.path.realpath(folder)
    path = os.path.realpath(os.path.join(root, name))
    if not path.startswith(root + os.sep):
        return False
    return os.path.exists(path)


def free_name(folder: str, name: str, taken: Iterable[str] = ()) -> str:
    """``name``, or its next numbered form when a file in ``folder`` or ``taken`` has it."""
    used = set(taken)
    if name not in used and not _exists_in(folder, name):
        return name
    base, ext = os.path.splitext(name)
    m = _NUMBERED.match(base)
    stem, n = (m.group("stem"), int(m.group("n"))) if m else (base, 1)
    while True:
        n += 1
        candidate = f"{stem}-{n}{ext}"
        if candidate not in used and not _exists_in(folder, candidate):
            return candidate


def _unfinished(session, columns: str, where: str) -> list:
    from sqlalchemy import text

    return session.execute(text(
        f"SELECT {columns} FROM tasks WHERE status IN ('waiting', 'pending', 'queued', 'in-progress', 'running') "
        f"AND {where}")).fetchall()


def for_tool(session, tool: str, arguments: dict) -> dict:
    """``arguments`` with the tool's file name made free; unchanged for a tool that names none."""
    from backend.config import OUTPUT_DIR

    key, folder, ext = _TOOL_FILES.get(tool, (None, None, None))
    name = str(arguments.get(key) or "").strip() if key else ""
    if not name:
        return arguments
    if ext and not os.path.splitext(name)[1]:
        name += ext
    taken = set()
    for (config,) in _unfinished(session, "workflow_config", "type = 'tool_call'"):
        try:
            request = (json.loads(config) if isinstance(config, str) else config or {}).get("request") or {}
        except (ValueError, AttributeError):
            continue
        if request.get("tool_name") == tool:
            taken.add(str((request.get("parameters") or {}).get(key) or ""))
    return {**arguments, key: free_name(os.path.join(OUTPUT_DIR, folder), name, taken)}


def for_task(session, name: str) -> str:
    """A free name for a Text, Code file or CSV file job, which write to the outputs folder."""
    from backend.config import OUTPUT_DIR

    taken = {row[0] for row in _unfinished(session, "output_filename", "output_filename IS NOT NULL")}
    return free_name(OUTPUT_DIR, name, taken)
