# backend/utils/embedded_recipe.py
# The settings a picture or clip was made with, carried inside the file, so
# dropping it back onto Image Gen, Video Gen or the chat box loads them again.
#
#   PNG   one iTXt chunk, keyword "guaardvark", holding the recipe as JSON,
#         and a tEXt "Software" chunk naming the app.
#   MP4   the same JSON in the container's `comment` tag and "Made with
#         Guaardvark" in `description`. Measured with ffmpeg 8.0: both survive
#         a stream copy to .mp4 or .mov and a re-encode; a custom key written
#         with `-movflags use_metadata_tags` is dropped by the next plain
#         remux, and `encoder` is overwritten by the muxer.
#
# A recipe read from a file is untrusted input: anyone can write those bytes.
# sanitize() is the only way in. It caps the size, keeps known keys with the
# expected types, reduces every file reference to a bare name, and returns
# None for anything that is not a recipe. Nothing in a recipe is ever opened,
# resolved or evaluated here.
#
# Standard library only (plus the ffmpeg/ffprobe binaries for video), so the
# module loads without the app.

from __future__ import annotations

import json
import logging
import math
import os
import re
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

MARKER = "Guaardvark"
MADE_WITH_TEXT = "Made with Guaardvark"
RECIPE_VERSION = 1
PNG_KEYWORD = "guaardvark"

# Largest recipe written or accepted, as encoded JSON.
MAX_RECIPE_BYTES = 64 * 1024
MAX_LORAS = 16
# A PNG is walked chunk by chunk; stop after this many so a crafted file
# cannot hold the reader.
_MAX_PNG_CHUNKS = 4096

IMAGE_SUFFIXES = (".png",)
VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v")

KINDS = ("image", "video")
MODES = ("t2i", "i2i", "edit", "t2v", "i2v", "flf2v", "ref2v")

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# key -> (kind, limit). Text kinds: max length; int/float: (low, high).
# steps_typed: the person typed the step count, rather than a preset or a
# speed profile choosing it.
_FIELDS: Dict[str, tuple] = {
    "prompt": ("text", 8000),
    "negative_prompt": ("text", 4000),
    "model": ("token", 160),
    "style": ("token", 80),
    "prompt_style": ("token", 80),
    "speed_profile": ("token", 80),
    "sampler": ("token", 80),
    "scheduler": ("token", 80),
    "start_image": ("name", 200),
    "end_image": ("name", 200),
    "seed": ("int", (0, 2**53 - 1)),   # exact in JSON readers too
    "steps": ("int", (1, 1000)),
    "width": ("int", (16, 16384)),
    "height": ("int", (16, 16384)),
    "frames": ("int", (1, 100000)),
    "fps": ("int", (1, 240)),
    "guidance": ("float", (0.0, 100.0)),
    "motion_strength": ("float", (0.0, 100.0)),
    "steps_typed": ("flag", None),
}


def app_version() -> str:
    """The version in the repo's VERSION file, or "" when it is not readable."""
    try:
        text = (Path(__file__).resolve().parents[2] / "VERSION").read_text(encoding="utf-8")
        return text.strip()[:32]
    except OSError:
        return ""


# -- validation ----------------------------------------------------------------

def _text(value: Any, limit: int) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = _CONTROL.sub("", value).strip()
    return value[:limit] if value else None


def _token(value: Any, limit: int) -> Optional[str]:
    """A one-line identifier (a model id, a sampler name)."""
    value = _text(value, limit)
    if value is None:
        return None
    value = " ".join(value.split())
    return value or None


def _name(value: Any, limit: int) -> Optional[str]:
    """A file reference reduced to its last component: a recipe can name a
    file, never point at one."""
    value = _token(value, 4096)
    if value is None:
        return None
    value = re.split(r"[\\/]", value)[-1].strip()
    if value in ("", ".", ".."):
        return None
    return value[:limit]


def _int(value: Any, bounds: tuple) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and (not math.isfinite(value) or value != int(value)):
        return None
    value = int(value)
    return value if bounds[0] <= value <= bounds[1] else None


def _float(value: Any, bounds: tuple) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    if not math.isfinite(value) or not bounds[0] <= value <= bounds[1]:
        return None
    return round(value, 4)


def _flag(value: Any, _limit: Any) -> Optional[bool]:
    return True if value is True else None


_READERS = {"flag": _flag, "text": _text, "token": _token, "name": _name, "int": _int, "float": _float}


def _loras(value: Any) -> list:
    out = []
    if not isinstance(value, list):
        return out
    for entry in value[:MAX_LORAS]:
        if isinstance(entry, str):
            entry = {"name": entry}
        if not isinstance(entry, dict):
            continue
        name = _name(entry.get("name"), 200)
        if not name:
            continue
        row: Dict[str, Any] = {"name": name}
        strength = _float(entry.get("strength"), (-10.0, 10.0))
        if strength is not None:
            row["strength"] = strength
        out.append(row)
    return out


def sanitize(raw: Any) -> Optional[Dict[str, Any]]:
    """The recipe in ``raw`` (a dict, or its JSON as str/bytes) with only the
    known keys and types, or None when it is not a recipe this app wrote."""
    if isinstance(raw, (bytes, bytearray)):
        if len(raw) > MAX_RECIPE_BYTES:
            return None
        try:
            raw = bytes(raw).decode("utf-8")
        except UnicodeDecodeError:
            return None
    if isinstance(raw, str):
        if len(raw) > MAX_RECIPE_BYTES:
            return None
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            return None
    if not isinstance(raw, dict) or raw.get("made_with") != MARKER:
        return None
    if raw.get("kind") not in KINDS:
        return None

    recipe: Dict[str, Any] = {
        "v": RECIPE_VERSION,
        "made_with": MARKER,
        "kind": raw["kind"],
    }
    version = _token(raw.get("app_version"), 32)
    if version:
        recipe["app_version"] = version
    if raw.get("mode") in MODES:
        recipe["mode"] = raw["mode"]
    for key, (kind, limit) in _FIELDS.items():
        value = _READERS[kind](raw.get(key), limit)
        if value is not None:
            recipe[key] = value
    loras = _loras(raw.get("loras"))
    if loras:
        recipe["loras"] = loras
    # A recipe with nothing to load is not offered.
    if not any(k in recipe for k in ("prompt", "model", "seed")):
        return None
    return recipe


def build(kind: str, **fields: Any) -> Optional[Dict[str, Any]]:
    """A recipe for a file being written now. Unknown or empty fields are
    dropped, so callers pass what they have."""
    return sanitize({**fields, "kind": kind, "made_with": MARKER,
                     "app_version": app_version()})


def _encode(recipe: Dict[str, Any]) -> Optional[str]:
    clean = sanitize(recipe)
    if clean is None:
        return None
    text = json.dumps(clean, ensure_ascii=False, separators=(",", ":"))
    return text if len(text.encode("utf-8")) <= MAX_RECIPE_BYTES else None


def _replace(tmp: str, path: Path) -> None:
    try:
        os.chmod(tmp, path.stat().st_mode & 0o777)
    except OSError:
        pass
    os.replace(tmp, path)


# -- PNG -----------------------------------------------------------------------

def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def _png_chunks(data: bytes):
    """(kind, body, start, end) for each chunk; stops at the first malformed one."""
    pos = len(_PNG_SIGNATURE)
    for _ in range(_MAX_PNG_CHUNKS):
        if pos + 8 > len(data):
            return
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        kind = data[pos + 4:pos + 8]
        end = pos + 12 + length
        if end > len(data):
            return
        yield kind, data[pos + 8:pos + 8 + length], pos, end
        if kind == b"IEND":
            return
        pos = end


def _is_ours(kind: bytes, body: bytes) -> bool:
    if kind == b"iTXt":
        return body.split(b"\x00", 1)[0] == PNG_KEYWORD.encode()
    if kind == b"tEXt":
        key, _, value = body.partition(b"\x00")
        return key == b"Software" and value.startswith(MARKER.encode())
    return False


def write_png(path, recipe: Dict[str, Any]) -> bool:
    """Put the recipe into the PNG at ``path``, replacing one written before.
    The pixels are not touched: the chunks go in front of IEND."""
    text = _encode(recipe)
    if text is None:
        return False
    path = Path(path)
    data = path.read_bytes()
    if not data.startswith(_PNG_SIGNATURE):
        return False
    out = [_PNG_SIGNATURE]
    saw_end = False
    for kind, body, start, end in _png_chunks(data):
        if kind == b"IEND":
            software = f"{MARKER} {recipe.get('app_version') or ''}".strip()
            out.append(_png_chunk(b"tEXt", b"Software\x00" + software.encode("latin-1", "replace")))
            # keyword, NUL, compression flag 0, method 0, empty language and
            # translated keyword, then UTF-8 text.
            out.append(_png_chunk(b"iTXt", PNG_KEYWORD.encode() + b"\x00\x00\x00\x00\x00" + text.encode("utf-8")))
            saw_end = True
        elif _is_ours(kind, body):
            continue
        out.append(data[start:end])
    if not saw_end:
        return False
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".recipe-", suffix=".png")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(b"".join(out))
        _replace(tmp, path)
    except OSError:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return True


def read_png_bytes(data: bytes) -> Optional[Dict[str, Any]]:
    if not data.startswith(_PNG_SIGNATURE):
        return None
    prefix = PNG_KEYWORD.encode() + b"\x00"
    for kind, body, _, _ in _png_chunks(data):
        if kind != b"iTXt" or not body.startswith(prefix):
            continue
        rest = body[len(prefix):]
        # Only the uncompressed form this module writes is read.
        if len(rest) < 2 or rest[0] != 0:
            return None
        parts = rest[2:].split(b"\x00", 2)
        if len(parts) != 3:
            return None
        return sanitize(parts[2])
    return None


def read_png(path) -> Optional[Dict[str, Any]]:
    try:
        return read_png_bytes(Path(path).read_bytes())
    except OSError:
        return None


# -- video ---------------------------------------------------------------------

def write_video(path, recipe: Dict[str, Any], timeout: int = 300) -> bool:
    """Put the recipe into the clip at ``path`` with a stream copy (no
    re-encode). The file is replaced only when ffmpeg succeeds."""
    text = _encode(recipe)
    if text is None:
        return False
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".recipe-", suffix=path.suffix)
    os.close(fd)
    cmd = [
        "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
        "-i", str(path),
        "-map", "0:v", "-map", "0:a?", "-c", "copy",
        "-map_metadata", "0",
        "-metadata", f"comment={text}",
        "-metadata", f"description={MADE_WITH_TEXT}",
        "-movflags", "+faststart",
        tmp,
    ]
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=timeout)
        if done.returncode != 0 or os.path.getsize(tmp) == 0:
            logger.warning("Recipe not written into %s: %s", path.name,
                           done.stderr.decode("utf-8", "replace").strip()[-300:])
            return False
        _replace(tmp, path)
        return True
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("Recipe not written into %s: %s", path.name, e)
        return False
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_video(path, timeout: int = 30) -> Optional[Dict[str, Any]]:
    cmd = ["ffprobe", "-v", "error", "-show_entries", "format_tags=comment",
           "-of", "json", str(path)]
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    # The exit code is not checked: the tags of a file cut short after its
    # header (a drop sends only the start of a large clip) still print.
    if len(done.stdout) > MAX_RECIPE_BYTES * 8:
        return None
    try:
        tags = (json.loads(done.stdout).get("format") or {}).get("tags") or {}
    except ValueError:
        return None
    comment = next((v for k, v in tags.items() if k.lower() == "comment"), None)
    return sanitize(comment) if isinstance(comment, str) else None


# -- by file type --------------------------------------------------------------

def read(path) -> Optional[Dict[str, Any]]:
    """The recipe inside ``path``, or None: no recipe, not ours, or malformed."""
    suffix = Path(path).suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return read_png(path)
    if suffix in VIDEO_SUFFIXES:
        return read_video(path)
    return None


def embed(path, recipe: Optional[Dict[str, Any]]) -> bool:
    """Write ``recipe`` into the file at ``path``. Never raises: a render is
    not failed over its label."""
    if not recipe or not path:
        return False
    try:
        suffix = Path(path).suffix.lower()
        if suffix in IMAGE_SUFFIXES:
            return write_png(path, recipe)
        if suffix in VIDEO_SUFFIXES:
            return write_video(path, recipe)
    except Exception as e:  # noqa: BLE001 — the file stays as it was rendered
        logger.warning("Recipe not written into %s: %s", Path(path).name, e)
    return False
