"""One release's section of CHANGELOG.md.

Each release is a ``## X.Y.Z`` heading (the version, then an optional title
after a dash) followed by its notes, up to the next ``## `` heading. Settings
shows the section as "What's new"; the text is returned as written and the
interface renders it as markdown with raw HTML left unrendered.
"""

from __future__ import annotations

import re
from typing import Dict, Optional

# A section longer than this is cut at a line end and marked; the notes are
# shown in a dialog, and a changelog that is not a changelog must not fill it.
MAX_SECTION_CHARS = 60_000
# The whole file is read from a release that was verified, but is still input.
MAX_CHANGELOG_BYTES = 4 * 1024 * 1024

# A hyphen, dot or plus joined straight onto the version is part of the version
# ("3.9.0-rc1", "3.9.0.post1"), so that heading belongs to another release; a
# title's dash stands apart from the number or is not a plain hyphen.
_HEADING = re.compile(
    r"^##[ \t]+v?(?P<version>\d+\.\d+\.\d+)(?![.\w+]|-[0-9A-Za-z])[ \t]*(?:[—–:-]+[ \t]*(?P<title>.*))?$")
_ANY_SECTION = re.compile(r"^##[ \t]+\S")


def section(changelog: Optional[str], version: Optional[str]) -> Optional[Dict[str, object]]:
    """``{"version", "title", "markdown", "truncated"}`` for ``version``, or
    None when the changelog has no section for it."""
    wanted = (version or "").strip().lstrip("v")
    if not changelog or not wanted:
        return None
    title = None
    body = None
    in_fence = False
    for line in changelog.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        if not in_fence and _ANY_SECTION.match(line):
            if body is not None:
                break
            match = _HEADING.match(line.rstrip())
            if match and match.group("version") == wanted:
                title = (match.group("title") or "").strip() or None
                body = []
            continue
        if body is not None:
            body.append(line)
    if body is None:
        return None
    markdown = "\n".join(body).strip()
    truncated = len(markdown) > MAX_SECTION_CHARS
    if truncated:
        markdown = markdown[:MAX_SECTION_CHARS].rsplit("\n", 1)[0].rstrip()
    return {"version": wanted, "title": title, "markdown": markdown, "truncated": truncated}
