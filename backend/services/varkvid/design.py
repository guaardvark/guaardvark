"""The look of a VarkVid: palettes, fonts, and the drawing every template shares.

Everything is drawn with Pillow and numpy so a layout is known to the pixel
before melt sees it. Text is measured with the font that draws it, so a template
can shrink or refuse text instead of letting it run off the frame.

Fonts are vendored in fonts/ (SIL OFL, see fonts/OFL.txt) and cover Latin text.
A line with characters they lack falls back to a system font for that line.
"""

from __future__ import annotations

import functools
import random
import shutil
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_DIR = Path(__file__).parent / "fonts"

RGB = Tuple[int, int, int]
RGBA = Tuple[int, int, int, int]


def rgb(value: str) -> RGB:
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def rgba(value: str, alpha: float = 1.0) -> RGBA:
    return (*rgb(value), int(round(alpha * 255)))


@dataclass(frozen=True)
class Font:
    file: str
    # Added to the line height. Anton sits tall; Inter and Playfair need air.
    leading: float = 1.14
    # Heading tracking in thousandths of an em.
    tracking: int = 0
    upper: bool = False


@dataclass(frozen=True)
class Look:
    id: str
    label: str
    dark: bool
    base: str
    glows: Tuple[str, ...]
    ink: str
    muted: str
    accent: str
    accent_ink: str
    card: Tuple[str, float]
    heading: Font
    body: Font
    label_font: Font
    numeral: Font
    # On a flooded shot white on the accent is too faint to read, so the key word
    # sits in a dark block instead of changing colour.
    marker: Optional[str] = None


INTER_900 = Font("inter-latin-900-normal.woff2", 1.08, -18)
INTER_800 = Font("inter-latin-800-normal.woff2", 1.12, -12)
INTER_700 = Font("inter-latin-700-normal.woff2", 1.22)
INTER_500 = Font("inter-latin-500-normal.woff2", 1.3)
ANTON = Font("anton-latin-400-normal.woff2", 1.16, 6, True)
PLAYFAIR_800 = Font("playfair-display-latin-800-normal.woff2", 1.14, -6)
PLAYFAIR_ITALIC = Font("playfair-display-latin-700-italic.woff2", 1.2)
GROTESK_700 = Font("space-grotesk-latin-700-normal.woff2", 1.1, -14)
GROTESK_500 = Font("space-grotesk-latin-500-normal.woff2", 1.3)

LOOKS = {
    "midnight": Look(
        "midnight", "Midnight", True, "#0b1020", ("#3b2bd6", "#0ea5c6", "#7c2bd6"),
        "#f4f6ff", "#aab3d0", "#5eead4", "#04201c", ("#ffffff", 0.08),
        INTER_900, INTER_500, INTER_700, INTER_900),
    "ember": Look(
        "ember", "Ember", True, "#120a0a", ("#c2410c", "#7f1d1d", "#b45309"),
        "#fff7ed", "#d6b8a4", "#fb923c", "#2a0d02", ("#ffffff", 0.07),
        ANTON, INTER_500, INTER_700, ANTON),
    "forest": Look(
        "forest", "Forest", True, "#07140f", ("#0f766e", "#166534", "#3f6212"),
        "#f0fdf4", "#a7c4b5", "#bef264", "#14230a", ("#ffffff", 0.07),
        GROTESK_700, GROTESK_500, GROTESK_500, GROTESK_700),
    "paper": Look(
        "paper", "Paper", False, "#f5efe4", ("#f0dcc0", "#e9d5ca", "#dfe5d3"),
        "#1c1917", "#6b625a", "#c2410c", "#fff7ed", ("#ffffff", 0.72),
        PLAYFAIR_800, INTER_500, INTER_700, PLAYFAIR_800),
    "signal": Look(
        "signal", "Signal", True, "#0a0a0c", ("#27272a", "#3f3f46", "#1f2937"),
        "#fafafa", "#a1a1aa", "#facc15", "#1a1503", ("#ffffff", 0.07),
        GROTESK_700, INTER_500, INTER_700, GROTESK_700),
    "tide": Look(
        "tide", "Tide", True, "#061a2b", ("#0369a1", "#0e7490", "#1d4ed8"),
        "#f0f9ff", "#9fc3d8", "#fda4af", "#3b0a12", ("#ffffff", 0.08),
        INTER_800, INTER_500, INTER_700, INTER_900),
}
DEFAULT_LOOK = "midnight"


def get_look(look_id: Optional[str]) -> Look:
    return LOOKS.get(look_id or "", LOOKS[DEFAULT_LOOK])


def _shade(colour: str, factor: float) -> str:
    r, g, b = rgb(colour)
    return "#%02x%02x%02x" % (int(r * factor), int(g * factor), int(b * factor))


def _mix(a: str, b: str, share: float) -> str:
    ra, ga, ba = rgb(a)
    rb, gb, bb = rgb(b)
    return "#%02x%02x%02x" % (int(ra + (rb - ra) * share), int(ga + (gb - ga) * share), int(ba + (bb - ba) * share))


def flooded(look: Look) -> Look:
    """The same look turned inside out: its accent as the ground, for a shot that should hit."""
    return replace(
        look, id=f"{look.id}-flood", dark=False, base=look.accent,
        glows=(_shade(look.accent, 0.82), _mix(look.accent, "#ffffff", 0.3), _shade(look.accent, 0.9)),
        ink=look.accent_ink, muted=look.accent_ink, accent="#ffffff" if look.dark else look.base,
        accent_ink=look.accent_ink, card=("#000000", 0.08), marker=look.accent_ink)


# ------------------------------------------------------------------ fonts


def _system_fallback() -> Optional[str]:
    """A system font for text the vendored Latin fonts cannot draw."""
    fc_match = shutil.which("fc-match")
    if fc_match:
        try:
            out = subprocess.run([fc_match, "-f", "%{file}", "sans:bold"],
                                 capture_output=True, text=True, timeout=5)
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return None


@functools.lru_cache(maxsize=1)
def fallback_font_file() -> Optional[str]:
    return _system_fallback()


@functools.lru_cache(maxsize=512)
def load_font(file: str, size: int) -> ImageFont.FreeTypeFont:
    path = FONT_DIR / file
    return ImageFont.truetype(str(path if path.exists() else file), size)


def covers(font: Font, text: str) -> bool:
    """Whether the vendored font draws every character of ``text``."""
    return all(ord(c) < 0x250 or c in "‘’“”–—…" for c in text)


def face(font: Font, size: int, text: str = "") -> ImageFont.FreeTypeFont:
    if text and not covers(font, text):
        fallback = fallback_font_file()
        if fallback:
            return load_font(fallback, size)
    return load_font(font.file, size)


# ------------------------------------------------------------------ text


def text_width(text: str, font: ImageFont.FreeTypeFont, tracking_px: float = 0.0) -> float:
    return font.getlength(text) + tracking_px * max(0, len(text) - 1)


@dataclass
class TextBlock:
    lines: List[str]
    size: int
    font: Font
    line_height: int

    @property
    def height(self) -> int:
        return self.line_height * len(self.lines)


def wrap(text: str, font: ImageFont.FreeTypeFont, width: float, tracking_px: float = 0.0) -> Optional[List[str]]:
    """Greedy wrap, or None when a single word is wider than ``width``."""
    lines: List[str] = []
    current = ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if text_width(trial, font, tracking_px) <= width:
            current = trial
            continue
        if not current or text_width(word, font, tracking_px) > width:
            return None
        lines.append(current)
        current = word
    if current:
        lines.append(current)
    return lines


def balanced_wrap(text: str, font: ImageFont.FreeTypeFont, width: float, tracking_px: float = 0.0,
                  ) -> Optional[List[str]]:
    """The narrowest wrap with the same line count, so headlines leave no orphan word."""
    lines = wrap(text, font, width, tracking_px)
    if lines is None or len(lines) < 2:
        return lines
    low, high = width * 0.4, width
    best = lines
    for _ in range(12):
        mid = (low + high) / 2
        trial = wrap(text, font, mid, tracking_px)
        if trial is not None and len(trial) == len(lines):
            best, high = trial, mid
        else:
            low = mid
    return best


def fit_text(text: str, font: Font, box_w: float, box_h: float, max_size: int, min_size: int,
             *, max_lines: int = 8, balanced: bool = True) -> Optional[TextBlock]:
    """The largest size at which ``text`` fits the box, or None when even ``min_size`` overflows."""
    text = " ".join(text.split())
    if font.upper:
        text = text.upper()
    size = max_size
    while size >= min_size:
        pil_font = face(font, size, text)
        tracking = size * font.tracking / 1000
        lines = (balanced_wrap if balanced else wrap)(text, pil_font, box_w, tracking)
        line_height = int(round(size * font.leading))
        if lines is not None and len(lines) <= max_lines and line_height * len(lines) <= box_h:
            return TextBlock(lines, size, font, line_height)
        size -= max(1, int(round(size * 0.04)))
    return None


def _tracked(draw: ImageDraw.ImageDraw, xy, text: str, font, fill, tracking_px: float) -> None:
    if abs(tracking_px) < 0.05:
        draw.text(xy, text, font=font, fill=fill, anchor="ls")
        return
    x, y = xy
    for i, ch in enumerate(text):
        draw.text((x, y), ch, font=font, fill=fill, anchor="ls")
        pair = text[i:i + 2]
        x += font.getlength(pair) - font.getlength(pair[1:]) + tracking_px if len(pair) == 2 else 0


def draw_line(canvas: Image.Image, x: float, baseline: float, text: str, font: Font, size: int,
              fill: RGBA, *, align: str = "left", width: float = 0.0,
              highlight: Sequence[str] = (), accent: Optional[RGBA] = None,
              marker: Optional[RGBA] = None) -> None:
    """One line of text, with any words in ``highlight`` drawn in ``accent``.

    With ``marker``, a highlighted word sits in a block of that colour instead.
    """
    pil_font = face(font, size, text)
    tracking = size * font.tracking / 1000
    draw = ImageDraw.Draw(canvas)
    line_w = text_width(text, pil_font, tracking)
    if align == "center":
        x += (width - line_w) / 2
    elif align == "right":
        x += width - line_w
    wanted = {_bare(w) for w in highlight}
    if not wanted or accent is None:
        _tracked(draw, (x, baseline), text, pil_font, fill, tracking)
        return
    cursor = x
    for i, word in enumerate(text.split(" ")):
        chunk = word if i == 0 else f" {word}"
        chosen = _bare(word) in wanted
        if chosen and marker is not None:
            start = cursor + (text_width(chunk, pil_font, tracking) - text_width(word, pil_font, tracking))
            pad = size * 0.14
            block = rounded_rect((int(text_width(word, pil_font, tracking) + pad * 2), int(size * 1.03)),
                                 int(size * 0.12), marker)
            paste(canvas, block, start - pad, baseline - size * 0.76)
        colour = accent if chosen else fill
        _tracked(draw, (cursor, baseline), chunk, pil_font, colour, tracking)
        cursor += text_width(chunk, pil_font, tracking) + tracking


def _bare(word: str) -> str:
    return "".join(c for c in word.lower() if c.isalnum())


def block_lines(block: TextBlock) -> List[Tuple[str, float]]:
    """Each line with its baseline, measured from the top of the block."""
    ascent_share = 0.82
    top = block.size * ascent_share + (block.line_height - block.size) / 2
    return [(line, top + i * block.line_height) for i, line in enumerate(block.lines)]


# ------------------------------------------------------------------ shapes


def rounded_rect(size: Tuple[int, int], radius: int, fill: RGBA, scale: int = 3) -> Image.Image:
    """A rounded rectangle with clean corners; Pillow's own edges are not antialiased."""
    w, h = size
    big = Image.new("L", (w * scale, h * scale), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, w * scale - 1, h * scale - 1), radius * scale, fill=255)
    mask = big.resize((w, h), Image.LANCZOS)
    out = Image.new("RGBA", (w, h), fill[:3] + (0,))
    alpha = mask.point(lambda v: v * fill[3] // 255)
    out.putalpha(alpha)
    return out


def ellipse(size: int, fill: RGBA, scale: int = 4) -> Image.Image:
    big = Image.new("L", (size * scale, size * scale), 0)
    ImageDraw.Draw(big).ellipse((0, 0, size * scale - 1, size * scale - 1), fill=255)
    out = Image.new("RGBA", (size, size), fill[:3] + (0,))
    out.putalpha(big.resize((size, size), Image.LANCZOS).point(lambda v: v * fill[3] // 255))
    return out


def ring(size: int, thickness: int, fill: RGBA, sweep: float = 1.0, start: float = -90.0, scale: int = 3) -> Image.Image:
    """A ring, or an arc of one when ``sweep`` is below 1."""
    s = size * scale
    big = Image.new("L", (s, s), 0)
    d = ImageDraw.Draw(big)
    if sweep >= 0.999:
        d.ellipse((0, 0, s - 1, s - 1), outline=255, width=thickness * scale)
    elif sweep > 0:
        d.arc((0, 0, s - 1, s - 1), start, start + 360 * sweep, fill=255, width=thickness * scale)
    out = Image.new("RGBA", (size, size), fill[:3] + (0,))
    out.putalpha(big.resize((size, size), Image.LANCZOS).point(lambda v: v * fill[3] // 255))
    return out


def soft_shadow(layer: Image.Image, blur: float, alpha: float, offset: Tuple[int, int] = (0, 0),
                colour: RGB = (0, 0, 0)) -> Image.Image:
    """``layer`` over a blurred dark copy of itself."""
    a = layer.getchannel("A").point(lambda v: int(v * alpha))
    shadow = Image.new("RGBA", layer.size, colour + (0,))
    shadow.putalpha(a.filter(ImageFilter.GaussianBlur(blur)))
    out = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    out.alpha_composite(shadow, offset if min(offset) >= 0 else (0, 0))
    out.alpha_composite(layer)
    return out


def paste(canvas: Image.Image, piece: Image.Image, x: float, y: float) -> None:
    canvas.alpha_composite(piece, (int(round(x)), int(round(y))))


# ------------------------------------------------------------------ backgrounds


def mesh_background(look: Look, width: int, height: int, seed: int) -> Image.Image:
    """A soft multi-colour glow on the look's base, dithered so it does not band."""
    rng = random.Random(seed)
    low_w, low_h = max(16, width // 8), max(16, height // 8)
    yy, xx = np.mgrid[0:low_h, 0:low_w].astype(np.float32)
    aspect = low_w / low_h
    field = np.zeros((low_h, low_w, 3), dtype=np.float32)
    base = np.array(rgb(look.base), dtype=np.float32)
    field[:] = base
    strength = 0.95 if look.dark else 0.8
    corners = [(0.1, 0.15), (0.92, 0.2), (0.2, 0.9), (0.88, 0.88), (0.5, 0.5)]
    rng.shuffle(corners)
    for colour, (cx, cy) in zip(look.glows, corners):
        cx = (cx + rng.uniform(-0.1, 0.1)) * low_w
        cy = (cy + rng.uniform(-0.1, 0.1)) * low_h
        radius = rng.uniform(0.34, 0.5) * low_w
        dist = ((xx - cx) ** 2 + ((yy - cy) * (aspect if aspect < 1 else 1)) ** 2) / (radius ** 2)
        weight = (np.exp(-dist * 2.4) * strength)[..., None]
        field = field * (1 - weight) + np.array(rgb(colour), dtype=np.float32) * weight
    # Upscale each channel in floats, then dither, or 8-bit steps show in dark gradients.
    channels = []
    for i in range(3):
        channel = Image.fromarray(field[..., i], mode="F").resize((width, height), Image.BICUBIC)
        channels.append(np.asarray(channel, dtype=np.float32))
    stacked = np.stack(channels, axis=-1)
    noise_rng = np.random.default_rng(seed)
    grain = noise_rng.normal(0.0, 1.4, (height, width, 1)).astype(np.float32)
    return Image.fromarray(np.clip(stacked + grain, 0, 255).astype(np.uint8), mode="RGB")


def vignette(width: int, height: int, strength: float = 0.5) -> Image.Image:
    """Dark corners that hold the eye on the middle of the frame."""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    dist = (((xx - width / 2) / (width / 2)) ** 2 + ((yy - height / 2) / (height / 2)) ** 2) / 2
    alpha = np.clip((dist - 0.35) / 0.65, 0, 1) ** 1.6 * strength * 255
    out = np.zeros((height, width, 4), dtype=np.uint8)
    out[..., 3] = alpha.astype(np.uint8)
    return Image.fromarray(out, mode="RGBA")


def orb(width: int, height: int, colour: str, radius: float, cx: float, cy: float, alpha: float) -> Image.Image:
    """One soft ball of light on a transparent frame, for slow drifting depth."""
    low_w, low_h = max(16, width // 6), max(16, height // 6)
    yy, xx = np.mgrid[0:low_h, 0:low_w].astype(np.float32)
    dist = ((xx - cx * low_w) ** 2 + (yy - cy * low_h) ** 2) / ((radius * min(low_w, low_h)) ** 2)
    a = np.exp(-dist * 2.2) * alpha
    channel = Image.fromarray(a.astype(np.float32), mode="F").resize((width, height), Image.BICUBIC)
    alpha_px = np.clip(np.asarray(channel, dtype=np.float32) * 255, 0, 255).astype(np.uint8)
    r, g, b = rgb(colour)
    out = np.zeros((height, width, 4), dtype=np.uint8)
    out[..., 0], out[..., 1], out[..., 2], out[..., 3] = r, g, b, alpha_px
    return Image.fromarray(out, mode="RGBA")


def swipe_panel(width: int, height: int, look: Look) -> Image.Image:
    """The panel that crosses a cut: a slanted block of the accent with a thin leading strip."""
    scale = 2
    big = Image.new("RGBA", (width * scale, height * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(big)
    w, h = big.size
    slant = int(w * 0.1)
    edge = int(w * 0.03)
    draw.polygon([(slant + edge, 0), (w, 0), (w - slant, h), (edge, h)], fill=rgba(look.accent))
    draw.polygon([(slant, 0), (slant + edge, 0), (edge, h), (0, h)], fill=rgba(look.ink, 0.9))
    return big.resize((width, height), Image.LANCZOS)


def arcs(size: int, thickness: int, colour: RGBA, seed: int) -> Image.Image:
    """Concentric broken rings; they read as motion when turned slowly."""
    rng = random.Random(seed)
    scale = 2
    s = size * scale
    big = Image.new("L", (s, s), 0)
    draw = ImageDraw.Draw(big)
    gap = int(s * 0.1)
    for ring_index in range(3):
        inset = ring_index * gap
        box = (inset, inset, s - 1 - inset, s - 1 - inset)
        start = rng.uniform(0, 360)
        for _ in range(2):
            sweep = rng.uniform(50, 130)
            draw.arc(box, start, start + sweep, fill=255, width=thickness * scale)
            start += sweep + rng.uniform(30, 80)
    out = Image.new("RGBA", (size, size), colour[:3] + (0,))
    out.putalpha(big.resize((size, size), Image.LANCZOS).point(lambda v: v * colour[3] // 255))
    return out


def dot_grid(width: int, height: int, cols: int, rows: int, gap: int, dot: int, colour: RGBA) -> Image.Image:
    piece = Image.new("RGBA", (cols * gap, rows * gap), (0, 0, 0, 0))
    disc = ellipse(dot, colour)
    for row in range(rows):
        for col in range(cols):
            piece.alpha_composite(disc, (col * gap, row * gap))
    return piece
