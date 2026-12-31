"""Contact sheets: every shot of a VarkVid on one numbered picture.

A plan sheet draws each shot as render.preview does, so a plan can be judged
where the VarkVid page is not open (an MCP client, a terminal). A frame sheet
samples the finished video, so the result can be seen the same way. One
picture rather than one per shot, because an MCP tool result carries one image.
"""

from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw

from backend.services.varkvid import design

# Part of every kept sheet's file name: raise it when the layout changes, so
# sheets drawn by an older layout are drawn again.
VERSION = 1

# Tile width per shape. Wide tiles at 480 px keep a heading readable; three
# columns of them make a 1488 px sheet, about 300 KB as JPEG for seven shots.
TILE_W = {"wide": 480, "tall": 240}
GAP = 12
MARGIN = 16
# The line above each tile: its number or time, and what it is. Outside the tile,
# so it never covers the heading a shot puts in its corner.
LABEL_H = 30
HEADER_H = 64
SHEET_BG = (17, 19, 24)
QUALITY = 82
# A frame sheet samples this many moments at most, whatever the video's length.
MAX_FRAMES = 12
MIN_FRAMES = 4

_INK = (244, 246, 255)
_MUTED = (170, 179, 208)


def columns(shape: str, count: int) -> int:
    if shape == "tall":
        return max(1, min(count, 6))
    return 2 if count <= 4 else 3


def _tile_size(shape: str) -> Tuple[int, int]:
    width = TILE_W.get(shape, TILE_W["wide"])
    return (width, width * 9 // 16) if shape != "tall" else (width, width * 16 // 9)


def _label(draw: ImageDraw.ImageDraw, x: int, y: int, width: int, badge: str, caption: str) -> None:
    bold = design.load_font(design.INTER_700.file, 20)
    plain = design.load_font(design.INTER_500.file, 16)
    draw.text((x, y + 2), badge, font=bold, fill=_INK)
    if caption:
        left = x + int(design.text_width(badge, bold)) + 10
        shown = caption
        while shown and design.text_width(shown, plain) > width - (left - x):
            shown = shown[:-2]
        draw.text((left, y + 6), shown if shown == caption else shown.rstrip() + "…", font=plain, fill=_MUTED)


def _problem_tile(size: Tuple[int, int], note: str) -> Image.Image:
    """A tile for a shot that cannot be drawn, saying why, so the sheet still shows every shot."""
    tile = Image.new("RGB", size, (48, 30, 34))
    draw = ImageDraw.Draw(tile)
    font = design.load_font(design.INTER_500.file, 18)
    lines = design.wrap(note, font, size[0] - 40) or [note[:40]]
    y = size[1] // 2 - len(lines[:5]) * 13
    for line in lines[:5]:
        draw.text((20, y), line, font=font, fill=(255, 214, 214))
        y += 26
    return tile


def compose(tiles: Sequence[Tuple[Optional[Image.Image], str, str, str]], shape: str, title: str,
            subtitle: str) -> Image.Image:
    """Tile ``(picture or None, badge, caption, problem note)`` rows under a title line."""
    tile_w, tile_h = _tile_size(shape)
    cols = columns(shape, len(tiles))
    rows = max(1, -(-len(tiles) // cols))
    width = 2 * MARGIN + cols * tile_w + (cols - 1) * GAP
    height = HEADER_H + MARGIN + rows * (LABEL_H + tile_h) + (rows - 1) * GAP
    sheet = Image.new("RGB", (width, height), SHEET_BG)
    draw = ImageDraw.Draw(sheet, "RGBA")
    heading = design.face(design.INTER_700, 26, title)
    shown = title
    while shown and design.text_width(shown, heading) > width - 2 * MARGIN:
        shown = shown[:-2]
    if shown != title:
        shown = shown.rstrip() + "…"
    draw.text((MARGIN, 10), shown, font=heading, fill=_INK)
    draw.text((MARGIN, 42), subtitle, font=design.load_font(design.INTER_500.file, 16), fill=_MUTED)
    for i, (picture, badge, caption, note) in enumerate(tiles):
        x = MARGIN + (i % cols) * (tile_w + GAP)
        y = HEADER_H + (i // cols) * (LABEL_H + tile_h + GAP)
        _label(draw, x, y, tile_w, badge, caption)
        if picture is None:
            tile = _problem_tile((tile_w, tile_h), note)
        else:
            tile = picture.convert("RGB").resize((tile_w, tile_h), Image.LANCZOS)
        sheet.paste(tile, (x, y + LABEL_H))
    return sheet


def encode(picture: Image.Image, fmt: str = "jpeg") -> bytes:
    buffer = io.BytesIO()
    if fmt == "png":
        picture.save(buffer, "PNG", optimize=True)
    else:
        picture.save(buffer, "JPEG", quality=QUALITY, optimize=True, progressive=True)
    return buffer.getvalue()


def plan_sheet(planned: Dict, shape: str) -> Image.Image:
    """Every shot of ``planned`` drawn as it will look once all of it has arrived.

    ``planned`` has its media ids resolved to files (service._with_media). A shot
    that cannot be drawn (its text does not fit, its picture is gone) gets a tile
    saying so instead of failing the sheet.
    """
    from backend.services.varkvid import render
    from backend.services.varkvid.templates import BUILDERS, Overflow

    shots = planned.get("shots") or []
    tiles: List[Tuple[Optional[Image.Image], str, str, str]] = []
    for index, shot in enumerate(shots):
        number, template = str(index + 1), str(shot.get("template") or "")
        if template not in BUILDERS:
            tiles.append((None, number, template, f"No layout called {template or '(none)'}."))
            continue
        try:
            picture = Image.open(io.BytesIO(render.preview(shot, planned.get("look"), shape, index, len(shots),
                                                              planned.get("banner"))))
            tiles.append((picture, number, template, ""))
        except Overflow as e:
            tiles.append((None, number, template, f"Text too long to fit: {e}"))
        except KeyError as e:
            tiles.append((None, number, template, f"Missing {e.args[0] if e.args else 'a field'}."))
        except Exception as e:  # noqa: BLE001 - one bad shot must not hide the others
            tiles.append((None, number, template, f"Cannot draw this shot: {e}"))
    seconds = planned.get("estimated_seconds")
    subtitle = f"Plan · {len(shots)} shots" + (f" · about {seconds} s" if seconds else "") + " · not rendered yet"
    return compose(tiles, shape, str(planned.get("title") or "VarkVid"), subtitle)


def _clock(seconds: float) -> str:
    whole = int(round(seconds))
    return f"{whole // 60}:{whole % 60:02d}"


def video_duration(video: Path) -> float:
    probe = shutil.which("ffprobe")
    if probe is None:
        raise RuntimeError("ffprobe is not installed")
    out = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                         capture_output=True, text=True, timeout=30)
    return float(out.stdout.strip())


def frame_at(video: Path, seconds: float, width: int) -> Image.Image:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("ffmpeg is not installed")
    out = subprocess.run([ffmpeg, "-v", "error", "-ss", f"{seconds:.2f}", "-i", str(video), "-frames:v", "1",
                          "-vf", f"scale={width}:-2", "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "3", "-"],
                         capture_output=True, timeout=60)
    if out.returncode != 0 or not out.stdout:
        raise RuntimeError(out.stderr.decode(errors="replace")[-200:] or "no frame")
    return Image.open(io.BytesIO(out.stdout))


def video_sheet(video: Path, shape: str, title: str, shots: int) -> Image.Image:
    """Frames of a finished video, evenly spaced, each badged with its time.

    One frame per planned shot (within MIN_FRAMES..MAX_FRAMES). The times are
    evenly spread, not the shots' own starts, which the run does not keep, so
    the badges give the time rather than a shot number.
    """
    duration = video_duration(video)
    count = max(MIN_FRAMES, min(MAX_FRAMES, shots or MIN_FRAMES))
    tile_w, _ = _tile_size(shape)
    tiles: List[Tuple[Optional[Image.Image], str, str, str]] = []
    for i in range(count):
        at = duration * (i + 0.5) / count
        try:
            tiles.append((frame_at(video, at, tile_w), _clock(at), "", ""))
        except Exception as e:  # noqa: BLE001 - a frame that will not decode leaves a note in its place
            tiles.append((None, _clock(at), "", f"No frame: {e}"))
    subtitle = f"Finished video · {_clock(duration)} · {count} frames"
    return compose(tiles, shape, title or "VarkVid", subtitle)
