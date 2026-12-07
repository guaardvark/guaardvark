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
JSON record (name, where the clip came from, when it was saved, and the
languages it is the default voice for). A clip without one is shown under its
file name. The record carries no permission; only the consent record does.

A saved voice can be the default for a language (``default_for``): a request
that names that language and no voice is spoken in it (:func:`default_voice_for`).
Each language has at most one; deleting the clip or withdrawing its consent
ends it with the voice.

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
_MAX_LANGUAGE_CHARS = 8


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


def clean_language(language: Any) -> str:
    """A language code as records keep it: trimmed, lower case; '' when it is
    empty or longer than any code."""
    code = str(language or "").strip().lower()
    return code if 0 < len(code) <= _MAX_LANGUAGE_CHARS else ""


def default_languages(meta: dict[str, Any]) -> list[str]:
    """The languages a name record makes its voice the default for."""
    raw = meta.get("default_for")
    if not isinstance(raw, list):
        return []
    return sorted({code for code in map(clean_language, raw) if code})


def write_meta(
    clip: PathLike,
    *,
    name: Any = None,
    source: Optional[str] = None,
    default_for: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Save the clip's name record and return it.

    An existing record keeps what is not given again: renaming leaves the
    source, the saved time and the default languages alone.
    """
    clip = Path(clip)
    record = read_meta(clip)
    record["kind"] = RECORD_KIND
    cleaned = clean_name(name)
    if cleaned:
        record["name"] = cleaned
    if source in SOURCES:
        record["source"] = source
    if default_for is not None:
        languages = default_languages({"default_for": default_for})
        if languages:
            record["default_for"] = languages
        else:
            record.pop("default_for", None)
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
        "default_for": default_languages(meta),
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


def language_defaults(ref_dir: Optional[PathLike] = None) -> dict[str, str]:
    """``{language: voice id}`` for every language a saved voice is the default
    for. Only saved voices count, so a clip whose consent was withdrawn is
    nobody's default."""
    defaults: dict[str, str] = {}
    for voice in list_voices(ref_dir):
        for language in voice["default_for"]:
            defaults.setdefault(language, voice["id"])
    return defaults


def default_voice_for(language: Any, ref_dir: Optional[PathLike] = None) -> Optional[str]:
    """The saved voice that speaks ``language`` when a request names no voice,
    or None when that language has none."""
    code = clean_language(language)
    return language_defaults(ref_dir).get(code) if code else None


def set_language_default(
    voice_id: str, language: Any, default: bool = True, ref_dir: Optional[PathLike] = None,
) -> dict[str, str]:
    """Make the saved voice the default for ``language`` (``default`` False:
    stop it being that). A language has one default, so making it another
    voice's takes it from the voice that had it. Returns language_defaults().

    Raises ValueError for an empty language, and what :func:`resolve` raises
    for an id that is not a saved voice.
    """
    code = clean_language(language)
    if not code:
        raise ValueError("A language code is needed, e.g. 'de'.")
    folder = Path(ref_dir if ref_dir is not None else consent.references_dir())
    clip = resolve(voice_id, folder)
    if default:
        for other in list_voices(folder):
            if other["id"] != voice_id and code in other["default_for"]:
                other_clip = folder / other["clip"]
                kept = [c for c in default_languages(read_meta(other_clip)) if c != code]
                write_meta(other_clip, default_for=kept)
    languages = set(default_languages(read_meta(clip)))
    languages = languages | {code} if default else languages - {code}
    write_meta(clip, default_for=sorted(languages))
    return language_defaults(folder)
