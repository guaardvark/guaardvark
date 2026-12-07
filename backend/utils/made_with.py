# backend/utils/made_with.py
# One line of credit inside every picture and clip the app renders.
#
#   PNG   tEXt "Software" naming the app, and tEXt "Comment" with CREDIT.
#   MP4   CREDIT in the container's `comment` and `description` tags. Measured
#         with ffmpeg 8.0: both survive a stream copy to .mp4 or .mov and a
#         re-encode; `encoder` is overwritten by the muxer.
#
# Nothing about how the file was made is written, and nothing is read back.
#
# Standard library only (plus the ffmpeg binary for video), so the module
# loads without the app.

from __future__ import annotations

import logging
import os
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

logger = logging.getLogger(__name__)

MARKER = "Guaardvark"
SITE = "guaardvark.com"
CREDIT = f"Made with {MARKER} - {SITE}"

IMAGE_SUFFIXES = (".png",)
VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v")

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# A PNG is walked chunk by chunk; stop after this many.
_MAX_PNG_CHUNKS = 4096
# Keyword of the chunk earlier versions wrote a file's settings into; a file
# stamped again loses it.
_LEGACY_KEYWORD = b"guaardvark"


def _replace(tmp: str, path: Path) -> None:
    try:
        os.chmod(tmp, path.stat().st_mode & 0o777)
    except OSError:
        pass
    os.replace(tmp, path)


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
    key, _, value = body.partition(b"\x00")
    if kind == b"iTXt":
        return key == _LEGACY_KEYWORD
    if kind == b"tEXt":
        return key in (b"Software", b"Comment") and MARKER.encode() in value
    return False


def stamp_png(path) -> bool:
    """Put the credit into the PNG at ``path``, replacing one written before.
    The pixels are not touched: the chunks go in front of IEND."""
    path = Path(path)
    data = path.read_bytes()
    if not data.startswith(_PNG_SIGNATURE):
        return False
    out = [_PNG_SIGNATURE]
    saw_end = False
    for kind, body, start, end in _png_chunks(data):
        if kind == b"IEND":
            out.append(_png_chunk(b"tEXt", b"Software\x00" + MARKER.encode("latin-1")))
            out.append(_png_chunk(b"tEXt", b"Comment\x00" + CREDIT.encode("latin-1")))
            saw_end = True
        elif _is_ours(kind, body):
            continue
        out.append(data[start:end])
    if not saw_end:
        return False
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".credit-", suffix=".png")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(b"".join(out))
        _replace(tmp, path)
    except OSError:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return True


def stamp_video(path, timeout: int = 300) -> bool:
    """Put the credit into the clip at ``path`` with a stream copy (no
    re-encode). The file is replaced only when ffmpeg succeeds."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".credit-", suffix=path.suffix)
    os.close(fd)
    cmd = [
        "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
        "-i", str(path),
        "-map", "0:v", "-map", "0:a?", "-c", "copy",
        "-map_metadata", "0",
        "-metadata", f"comment={CREDIT}",
        "-metadata", f"description={CREDIT}",
        "-movflags", "+faststart",
        tmp,
    ]
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=timeout)
        if done.returncode != 0 or os.path.getsize(tmp) == 0:
            logger.warning("Credit not written into %s: %s", path.name,
                           done.stderr.decode("utf-8", "replace").strip()[-300:])
            return False
        _replace(tmp, path)
        return True
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("Credit not written into %s: %s", path.name, e)
        return False
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def stamp(path) -> bool:
    """Write the credit into the file at ``path``. Never raises: a render is
    not failed over its label."""
    if not path:
        return False
    try:
        suffix = Path(path).suffix.lower()
        if suffix in IMAGE_SUFFIXES:
            return stamp_png(path)
        if suffix in VIDEO_SUFFIXES:
            return stamp_video(path)
    except Exception as e:  # noqa: BLE001 — the file stays as it was rendered
        logger.warning("Credit not written into %s: %s", Path(path).name, e)
    return False
