"""The name a generated song gets in the library, the same for every music engine.

Order: the title typed in the Music tab, then the first sung lyric line (section
tags like ``[verse]`` skipped), then the start of the style caption. Cleaned for
a file name the way the Audio Foundry's ``sung_display_name`` does and cut to
about 60 characters. The file on disk keeps its own unique name; only the
library row's display name comes from here. A name a sibling already holds gets
the date (``register_file(..., dated_on_collision=True)``).
"""

from __future__ import annotations

import re
from typing import Optional

# Characters the Files rename route refuses, plus control characters.
_UNSAFE_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_NAME_MAX_CHARS = 60
# A section tag on a lyric line: "[verse]", "[Chorus 2]", "(Intro)".
_SECTION_TAG = re.compile(r"\[[^\]]*\]|^\([^)]*\)$")


def _clean(text: Optional[str]) -> str:
    name = " ".join(_UNSAFE_NAME_CHARS.sub(" ", text or "").split())
    if len(name) > _NAME_MAX_CHARS:
        cut = name[:_NAME_MAX_CHARS]
        name = cut.rsplit(" ", 1)[0] if " " in cut else cut
    return name.strip(" .,;:!-")


def first_sung_line(lyrics: Optional[str]) -> str:
    """The first lyric line with words in it once section tags are taken out."""
    for line in (lyrics or "").splitlines():
        words = _SECTION_TAG.sub(" ", line.strip()).strip()
        if words:
            return words
    return ""


def song_display_name(title: Optional[str], lyrics: Optional[str], caption: Optional[str],
                      suffix: str) -> str:
    """A library name for a song, e.g. "Under the harbour lights.wav"."""
    for source in (title, first_sung_line(lyrics), caption):
        name = _clean(source)
        if name:
            return f"{name}{suffix}"
    return f"Song{suffix}"
