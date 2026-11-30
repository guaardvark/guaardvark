"""Saved voices: cloned voices a person can pick by name anywhere a voice is picked.

A saved voice is a reference clip in ``<uploads>/voice_references`` that has a
consent record (voice_consent.py). Nothing else makes one: recording or
importing a clip in the Audio Studio and confirming consent saves the voice,
withdrawing consent or deleting the clip removes it from every picker.

It is addressed as ``clone:<file name>`` (``clone:my-voice.wav``) in the same
``voice_id`` field that carries a built-in voice, so a caller that stores or
sends one voice id needs no second field for clips. The id is turned back
into the clip in one place, the plugin's /generate/voice checks, through
:func:`resolve`, which applies the consent rules again.

The name shown for a voice is kept beside the clip as ``<clip>.voice``: a small
JSON record (name, where the clip came from, when it was saved). A clip
without one is shown under its file name. The record carries no permission;
only the consent record does.

Standard library only: the backend loads this file by path, outside the
plugin's venv, and binds ``consent`` to its own copy of voice_consent.
"""

from __future__ import annotations

import json
import os
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Union

try:
    from backends import voice_consent as consent
except ImportError:  # loaded by path; the loader binds ``consent``
    consent = None  # type: ignore[assignment]

PathLike = Union[str, "os.PathLike[str]"]

PREFIX = "clone:"
META_SUFFIX = ".voice"
RECORD_KIND = "saved_voice"
MAX_NAME_CHARS = 60
SOURCES = ("recorded", "imported")

_MAX_RECORD_BYTES = 16 * 1024


class UnknownSavedVoice(LookupError):
    """The id does not name a saved voice; the message says why."""


def is_saved_voice_id(voice_id: Any) -> bool:
    return isinstance(voice_id, str) and voice_id.startswith(PREFIX) and len(voice_id) > len(PREFIX)


def voice_id_for(clip: PathLike) -> str:
    return PREFIX + Path(clip).name


def clip_name(voice_id: str) -> str:
    """The clip file name inside a saved-voice id."""
    if not is_saved_voice_id(voice_id):
        raise UnknownSavedVoice(f"'{voice_id}' is not a saved voice id (clone:<clip file>).")
    return voice_id[len(PREFIX):]


def meta_path(clip: PathLike) -> Path:
    clip = Path(clip)
    return clip.with_name(clip.name + META_SUFFIX)


def clean_name(name: Any) -> str:
    """A display name: one line, trimmed, at most MAX_NAME_CHARS."""
    text = " ".join(str(name or "").split())
    return text[:MAX_NAME_CHARS].strip()


def read_meta(clip: PathLike) -> dict[str, Any]:
    """The clip's name record, or {} when it has none."""
    path = meta_path(clip)
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_RECORD_BYTES:
            return {}
        with open(path, "r", encoding="utf-8") as fh:
            data = json.loads(fh.read() or "null")
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("kind") != RECORD_KIND:
        return {}
    return data


def display_name(clip: PathLike) -> str:
    return clean_name(read_meta(clip).get("name")) or Path(clip).stem


def write_meta(clip: PathLike, *, name: Any = None, source: Optional[str] = None) -> dict[str, Any]:
    """Save the clip's name record and return it.

    An existing record keeps what is not given again: renaming leaves the
    source and the saved time alone.
    """
    clip = Path(clip)
    record = read_meta(clip)
    record["kind"] = RECORD_KIND
    cleaned = clean_name(name)
    if cleaned:
        record["name"] = cleaned
    if source in SOURCES:
        record["source"] = source
    record.setdefault("saved_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    fd, tmp = tempfile.mkstemp(prefix=".voice-", dir=str(clip.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(record, fh, indent=2)
        os.replace(tmp, meta_path(clip))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return record


def remove_meta(clip: PathLike) -> None:
    path = meta_path(clip)
    try:
        if not stat.S_ISDIR(os.lstat(path).st_mode):
            os.unlink(path)
    except FileNotFoundError:
        pass


def describe(clip: PathLike) -> dict[str, Any]:
    """One saved voice as pickers list it."""
    clip = Path(clip)
    meta = read_meta(clip)
    return {
        "id": voice_id_for(clip),
        "label": clean_name(meta.get("name")) or clip.stem,
        "clip": clip.name,
        "source": meta.get("source") if meta.get("source") in SOURCES else None,
        "saved_at": meta.get("saved_at"),
    }


def list_voices(ref_dir: Optional[PathLike] = None) -> list[dict[str, Any]]:
    """Every saved voice, by name. A clip without consent is not one."""
    folder = Path(ref_dir if ref_dir is not None else consent.references_dir())
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return []
    voices = []
    for entry in entries:
        if entry.suffix.lower() not in consent.AUDIO_EXTENSIONS:
            continue
        try:
            clip = consent.locate_clip(entry.name, folder)
        except consent.ConsentRequired:
            continue
        if consent.has_consent(clip):
            voices.append(describe(clip))
    voices.sort(key=lambda v: (v["label"].casefold(), v["id"]))
    return voices


def voice_ids(ref_dir: Optional[PathLike] = None) -> list[str]:
    return [v["id"] for v in list_voices(ref_dir)]


def resolve(voice_id: str, ref_dir: Optional[PathLike] = None) -> Path:
    """The clip a saved-voice id names, as a real path that may be cloned.

    Raises UnknownSavedVoice for an id that is not one, and
    voice_consent.ConsentRequired when the clip is gone or its consent was
    withdrawn, so a stored id stops working the moment the voice is removed.
    """
    return consent.require_consent(clip_name(voice_id), ref_dir)
