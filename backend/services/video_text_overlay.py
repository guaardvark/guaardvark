"""Text burned into a video with ffmpeg.

add_text_to_video draws one text at a named position. It wraps
`ffmpeg -vf drawtext=...` so the API/UI layer doesn't have to know about
ffmpeg filter-graph escaping rules. burn_texts draws any number of texts
where a person put them on the picture, turned and timed. Output is a new
file; we never overwrite the input.

Why not write the filter expression on the frontend? Because escaping
ffmpeg's drawtext is genuinely awful — single quotes, colons, commas,
and backslashes all need careful handling, and the rules differ between
the text= argument and the surrounding -vf chain. Doing it server-side
in one place beats getting bug reports about apostrophes breaking the
overlay.
"""
from __future__ import annotations

import functools
import json
import logging
import math
import re
import shutil
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


# A bold sans font for drawtext. The Debian path was the only one for a long
# time and every Mac hit it; the list now covers the common platform locations,
# an explicit override wins, and fontconfig is asked before giving up.
_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",       # Debian/Ubuntu/Mint
    "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf",     # Fedora
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",                    # Arch
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",           # macOS
    "/Library/Fonts/Arial Bold.ttf",                               # macOS (user-installed)
    "/System/Library/Fonts/Helvetica.ttc",                         # macOS (always present)
    "C:/Windows/Fonts/arialbd.ttf",                                # Windows
)


def resolve_font_path() -> str:
    """The first usable bold sans font on this machine, or raise with the reason."""
    override = (os.environ.get("GUAARDVARK_OVERLAY_FONT") or "").strip()
    if override:
        if Path(override).is_file():
            return override
        raise VideoOverlayError(f"GUAARDVARK_OVERLAY_FONT points at a missing file: {override}")
    for candidate in _FONT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    try:
        found = subprocess.run(
            ["fc-match", "-f", "%{file}", "sans:bold"], capture_output=True, text=True, timeout=5
        ).stdout.strip()
        if found and Path(found).is_file():
            return found
    except (OSError, subprocess.SubprocessError):
        pass
    raise VideoOverlayError(
        "No bold sans font found for the text overlay. Set GUAARDVARK_OVERLAY_FONT to a .ttf path."
    )

# Named positions → (x, y) ffmpeg drawtext expressions. The text_w / text_h
# variables are populated by ffmpeg at filter eval time. 20px margin keeps
# text off the very edge so it survives YouTube/social-media safe-area crops.
_POSITION_EXPRESSIONS = {
    "top-left":      ("20",                "20"),
    "top-center":    ("(w-text_w)/2",      "20"),
    "top-right":     ("w-text_w-20",       "20"),
    "middle-left":   ("20",                "(h-text_h)/2"),
    "center":        ("(w-text_w)/2",      "(h-text_h)/2"),
    "middle-right":  ("w-text_w-20",       "(h-text_h)/2"),
    "bottom-left":   ("20",                "h-text_h-20"),
    "bottom-center": ("(w-text_w)/2",      "h-text_h-20"),
    "bottom-right":  ("w-text_w-20",       "h-text_h-20"),
}


class VideoOverlayError(RuntimeError):
    """ffmpeg refused to encode, or the input wasn't a usable video."""


def _ffmpeg_escape_text(text: str) -> str:
    """Escape user text for use inside drawtext's `text='...'` argument.

    The caller wraps the result in single quotes. The value is then read
    three times: by the filtergraph parser (quotes), by drawtext's option
    parser (`:` and `\\`) and by drawtext's text expansion (`%` and `\\`).
    Nothing can be escaped inside single quotes, so an apostrophe closes the
    quote, is written escaped, and reopens it; left as `\\'` it ended the
    quoted text, which dropped the apostrophe and let the rest of the text be
    read as filter syntax. A backslash and a percent sign need one escape per
    later reading, or the percent sign makes drawtext draw nothing. Control
    characters are stripped; a real newline is kept.
    """
    if text is None:
        return ""
    cleaned = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)
    # Order matters: backslash first, otherwise we double-escape later ones.
    cleaned = cleaned.replace("\\", "\\" * 4)
    cleaned = cleaned.replace("'", "'" + "\\" * 3 + "''")
    cleaned = cleaned.replace(":", r"\:")
    cleaned = cleaned.replace(",", r"\,")
    cleaned = cleaned.replace("%", "\\" * 2 + "%")
    return cleaned


def _validate_color(color: str) -> str:
    """Allow ffmpeg color names + #rrggbb/#rrggbbaa hex; reject anything else.

    ffmpeg accepts a wide vocabulary (`white`, `red`, `0xRRGGBB`, etc.) but
    we lock the input down so a stray quote can't break the filter chain.
    Default fallback is white — safer than silently passing invalid input.
    """
    if not color:
        return "white"
    if re.fullmatch(r"[a-zA-Z]{3,20}(@[01](?:\.\d+)?)?", color):
        return color
    if re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", color):
        return color.replace("#", "0x")
    logger.warning("Rejecting unknown color literal %r — falling back to white", color)
    return "white"


def add_text_to_video(
    input_path: Path,
    output_path: Path,
    text: str,
    font_size: int = 48,
    font_color: str = "white",
    position: str = "bottom-center",
    border: bool = True,
    border_width: int = 2,
    border_color: str = "black",
    box_background: bool = False,
    box_color: str = "black@0.5",
    box_border_width: int = 10,
    timeout_s: int = 300,
    font_path: Optional[str] = None,
) -> None:
    """Burn a single text element into a video via ffmpeg drawtext.

    Args:
        input_path: existing video file (must be a path ffmpeg can decode)
        output_path: where the new file goes (parent dir auto-created)
        text: the text to overlay (any printable string; escaped server-side)
        font_size: pixel height of the text
        font_color: ffmpeg color name or #rrggbb / #rrggbbaa hex
        position: one of the keys in _POSITION_EXPRESSIONS (e.g. bottom-center)
        border: if True, adds an outline so the text reads against any background
        border_width / border_color: outline tuning when border=True
        box_background: if True, draws a translucent box behind the text
        box_color / box_border_width: tune the background box when enabled
        timeout_s: ffmpeg subprocess timeout
        font_path: override the default DejaVu font

    Raises:
        VideoOverlayError on bad input, missing tools, ffmpeg failure, or timeout.
    """
    if shutil.which("ffmpeg") is None:
        raise VideoOverlayError("ffmpeg not found on PATH; cannot overlay text")
    if not input_path.is_file():
        raise VideoOverlayError(f"Input video not found: {input_path}")
    if not text or not text.strip():
        raise VideoOverlayError("Empty text — nothing to overlay")

    pos_key = position if position in _POSITION_EXPRESSIONS else "bottom-center"
    if pos_key != position:
        logger.warning("Unknown position %r; defaulting to bottom-center", position)
    x_expr, y_expr = _POSITION_EXPRESSIONS[pos_key]

    chosen_font = font_path or resolve_font_path()
    if not Path(chosen_font).is_file():
        raise VideoOverlayError(
            f"Font file not found: {chosen_font}. "
            "Install fonts-dejavu-core or pass an explicit font_path."
        )

    # Build the drawtext filter argument. Each k=v pair is colon-separated;
    # the text value is single-quoted because it contains arbitrary user input.
    parts = [
        f"fontfile={chosen_font}",
        f"text='{_ffmpeg_escape_text(text)}'",
        f"fontsize={int(font_size)}",
        f"fontcolor={_validate_color(font_color)}",
        f"x={x_expr}",
        f"y={y_expr}",
    ]
    if border:
        parts.append(f"borderw={int(border_width)}")
        parts.append(f"bordercolor={_validate_color(border_color)}")
    if box_background:
        parts.append("box=1")
        parts.append(f"boxcolor={_validate_color(box_color)}")
        parts.append(f"boxborderw={int(box_border_width)}")

    drawtext_filter = "drawtext=" + ":".join(parts)

    output_path.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        "ffmpeg",
        "-y",                    # overwrite if output_path already exists
        "-i", str(input_path),
        "-vf", drawtext_filter,
        # Re-encode video; copy audio as-is so we don't gratuitously transcode.
        # libx264 + yuv420p keeps the result broadly compatible (browsers,
        # mobile, social) without dragging in NVENC config.
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-c:a", "copy",
        "-movflags", "+faststart",
        str(output_path),
    ]

    logger.info(
        "Running ffmpeg drawtext: input=%s output=%s text=%r position=%s size=%d",
        input_path, output_path, text[:40], pos_key, font_size,
    )

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired as e:
        raise VideoOverlayError(f"ffmpeg timed out after {timeout_s}s") from e

    if result.returncode != 0:
        # Trim stderr — ffmpeg dumps a lot of header noise before the actual
        # error line. Last ~25 lines almost always contain the cause.
        tail = "\n".join(result.stderr.strip().splitlines()[-25:])
        logger.error("ffmpeg exit %d:\n%s", result.returncode, tail)
        raise VideoOverlayError(
            f"ffmpeg returned {result.returncode}. "
            f"Last lines:\n{tail}"
        )

    if not output_path.is_file() or output_path.stat().st_size == 0:
        raise VideoOverlayError(
            f"ffmpeg succeeded but output is missing or empty: {output_path}"
        )

    logger.info("ffmpeg drawtext wrote %s (%d bytes)", output_path, output_path.stat().st_size)


# The frame a placed text's numbers are written in, whatever the video's own size: x is a part of
# 1920 across, y and fontSize a part of 1080 down. Video Editor projects store texts this way.
TEXT_SPACE = (1920, 1080)
MAX_TEXTS = 50
# The outline's width as a part of the text's size, drawn outside the letters.
TEXT_OUTLINE = 0.05


@functools.lru_cache(maxsize=512)
def _probed(path: str, _mtime: float) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,width,height,avg_frame_rate,duration:stream_side_data=rotation:format=duration", "-of", "json", path],
        capture_output=True, text=True, timeout=60)
    return json.loads(out.stdout or "{}")


def media_facts(path: Path) -> dict:
    """{seconds, width, height, fps, audio} of a video or sound file; width, height and fps are None for
    a sound. The size is the picture's as it is shown, a turned phone video included."""
    try:
        said = _probed(str(path), path.stat().st_mtime)
        streams = said.get("streams") or []
        video = next((s for s in streams if s.get("codec_type") == "video" and s.get("width")), None)
        # The picture's own length where the file says it: its sound may run on after it.
        seconds = float((video or {}).get("duration") or (said.get("format") or {})["duration"])
        facts = {"seconds": round(seconds, 4), "width": None, "height": None, "fps": None,
                 "audio": any(s.get("codec_type") == "audio" for s in streams)}
        if video:
            turned = next((d["rotation"] for d in video.get("side_data_list") or [] if "rotation" in d), 0)
            w, h = int(video["width"]), int(video["height"])
            facts["width"], facts["height"] = (h, w) if round(float(turned)) % 180 else (w, h)
            above, _, below = str(video.get("avg_frame_rate") or "0/1").partition("/")
            facts["fps"] = round(float(above) / float(below or 1), 3) if float(below or 1) else None
        return facts
    except (OSError, subprocess.SubprocessError, ValueError, LookupError, TypeError) as e:
        raise VideoOverlayError(f"{path.name} could not be read") from e


def _frame_size(path: Path) -> tuple[int, int]:
    """Width and height of the picture as it is shown."""
    facts = media_facts(path)
    if not facts["width"]:
        raise VideoOverlayError(f"{path.name} has no picture")
    return facts["width"], facts["height"]


def _number(element: dict, key: str, default: float) -> float:
    try:
        value = float(element.get(key, default))
    except (TypeError, ValueError):
        return default
    return value if math.isfinite(value) else default


def _text_picture(element: dict, frame: tuple[int, int], font_path: str):
    """(the text as a transparent picture, its left, its top) in the video's pixels. x and y are the
    top left of the text before it is turned about its middle, as the page shows it."""
    from PIL import Image, ImageColor, ImageDraw, ImageFont
    w, h = frame
    size = max(1, round(_number(element, "fontSize", 48) * h / TEXT_SPACE[1]))
    font = ImageFont.truetype(font_path, size)
    outline = max(1, round(size * TEXT_OUTLINE))
    lines = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(element.get("text") or "")).split("\n")
    line_h = sum(font.getmetrics())
    text_w, text_h = max(1, math.ceil(max(font.getlength(line) for line in lines))), line_h * len(lines)
    try:
        color = ImageColor.getrgb(str(element.get("fontColor") or "white"))
    except ValueError:
        color = ImageColor.getrgb("white")
    picture = Image.new("RGBA", (text_w + 2 * outline, text_h + 2 * outline), (0, 0, 0, 0))
    draw = ImageDraw.Draw(picture)
    for n, line in enumerate(lines):
        draw.text((outline, outline + n * line_h), line, font=font, fill=color, stroke_width=outline, stroke_fill="black")
    middle = (_number(element, "x", 0) * w / TEXT_SPACE[0] + text_w / 2, _number(element, "y", 0) * h / TEXT_SPACE[1] + text_h / 2)
    turn = _number(element, "rotation", 0)
    if turn:
        # Pillow turns against the clock; the page turns with it.
        picture = picture.rotate(-turn, expand=True, resample=Image.BICUBIC)
    return picture, round(middle[0] - picture.width / 2), round(middle[1] - picture.height / 2)


def burn_texts(input_path: Path, output_path: Path, elements: list[dict], timeout_s: int = 1800) -> None:
    """Draw ``elements`` into a copy of the video where they were placed:
    {text, x, y, fontSize, fontColor, rotation, startSeconds?, endSeconds?} in
    TEXT_SPACE. A text without a start or an end stays to that side of the
    video. The sound is copied. Raises VideoOverlayError."""
    if shutil.which("ffmpeg") is None:
        raise VideoOverlayError("ffmpeg not found on PATH; cannot overlay text")
    if not input_path.is_file():
        raise VideoOverlayError(f"Input video not found: {input_path}")
    wanted = [el for el in elements if isinstance(el, dict) and str(el.get("text") or "").strip()]
    if not wanted:
        raise VideoOverlayError("Empty text — nothing to overlay")
    frame, font_path = _frame_size(input_path), resolve_font_path()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="texts_", dir=output_path.parent) as folder:
        cmd, chain, before = ["ffmpeg", "-y", "-i", str(input_path)], [], "0:v"
        for n, element in enumerate(wanted, start=1):
            picture, left, top = _text_picture(element, frame, font_path)
            file = Path(folder) / f"text{n}.png"
            picture.save(file)
            cmd += ["-i", str(file)]
            start, end = element.get("startSeconds"), element.get("endSeconds")
            when = [f"gte(t,{_number(element, 'startSeconds', 0):.3f})"] if start not in (None, "") else []
            when += [f"lt(t,{_number(element, 'endSeconds', 0):.3f})"] if end not in (None, "") else []
            shown = f":enable='{'*'.join(when)}'" if when else ""
            chain.append(f"[{before}][{n}:v]overlay={left}:{top}{shown}[v{n}]")
            before = f"v{n}"
        cmd += ["-filter_complex", ";".join(chain), "-map", f"[{before}]", "-map", "0:a?", "-c:v", "libx264", "-preset", "fast",
                "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(output_path)]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
        except subprocess.TimeoutExpired as e:
            raise VideoOverlayError(f"ffmpeg timed out after {timeout_s}s") from e
    if result.returncode != 0 or not output_path.is_file() or not output_path.stat().st_size:
        output_path.unlink(missing_ok=True)
        tail = "\n".join(result.stderr.strip().splitlines()[-8:])
        logger.error("burn_texts: ffmpeg exit %d:\n%s", result.returncode, tail)
        raise VideoOverlayError(f"The text could not be drawn: {tail}")
