"""The styles of a VarkVid: palettes, fonts, motion, and the drawing every template shares.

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
class Motion:
    """How a style's parts arrive: an entrance (see ``mlt.layer_rect``) and its seconds."""
    heading: Tuple[str, float] = ("rise", 0.55)
    item: Tuple[str, float] = ("slide_left", 0.42)
    figure: Tuple[str, float] = ("pop", 0.5)
    kicker: Tuple[str, float] = ("slide_left", 0.5)
    # Seconds between the lines of a heading.
    stagger: float = 0.13
    # How a statement fills in as the voice says it: "sweep" brightens dim words left to
    # right, "words" puts each word up at the moment it is spoken.
    spoken: str = "sweep"


@dataclass(frozen=True)
class Look:
    """One named style: its colours and fonts, and which ground, decor, motion, cut and captions it uses."""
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
    # A key word sits in a block of this colour, drawn in the base colour, instead of
    # changing colour. Flooded shots use it because white on the accent is too faint.
    marker: Optional[str] = None
    # A second accent, for decor and cuts.
    second: Optional[str] = None
    # More colours for scattered shapes.
    extras: Tuple[str, ...] = ()
    # The painters in style.py this style uses.
    ground: str = "mesh"
    decor: str = "arcs"
    cut: str = "swipe"
    caption: str = "pill"
    caption_font: Optional[Font] = None
    motion: Motion = Motion()
    # Key words: "colour", "underline", or "italic" (drawn in ``emphasis_font``).
    emphasis: str = "colour"
    emphasis_font: Optional[Font] = None
    quote_font: Optional[Font] = None
    # Headings lean by this much (a shear, as a fraction of height).
    slant: float = 0.0
    # Headings glow in the accent instead of casting a dark shadow.
    glow: bool = False
    # Card corners as a share of the usual radius; 0 is square.
    corner: float = 1.0
    # Cards carry a thin accent outline with corner marks.
    outline: bool = False
    # Badges: "disc", "square" or "tilt".
    badge: str = "disc"
    # Statements in the middle of a video turn the style inside out.
    floods: bool = True
    vignette: float = 0.55
    # One line for the page's style menu.
    blurb: str = ""


INTER_900 = Font("inter-latin-900-normal.woff2", 1.08, -18)
INTER_800 = Font("inter-latin-800-normal.woff2", 1.12, -12)
INTER_700 = Font("inter-latin-700-normal.woff2", 1.22)
INTER_500 = Font("inter-latin-500-normal.woff2", 1.3)
ANTON = Font("anton-latin-400-normal.woff2", 1.16, 6, True)
PLAYFAIR_800 = Font("playfair-display-latin-800-normal.woff2", 1.14, -6)
PLAYFAIR_ITALIC = Font("playfair-display-latin-700-italic.woff2", 1.2)
GROTESK_700 = Font("space-grotesk-latin-700-normal.woff2", 1.1, -14)
GROTESK_500 = Font("space-grotesk-latin-500-normal.woff2", 1.3)
CHAKRA_700 = Font("chakra-petch-latin-700-normal.woff2", 1.16, 22, True)
CHAKRA_600 = Font("chakra-petch-latin-600-normal.woff2", 1.3)
MONO_700 = Font("jetbrains-mono-latin-700-normal.woff2", 1.2)
BARLOW_ITALIC = Font("barlow-condensed-latin-800-italic.woff2", 1.04, 4, True)
FREDOKA_700 = Font("fredoka-latin-700-normal.woff2", 1.12)
FREDOKA_600 = Font("fredoka-latin-600-normal.woff2", 1.28)
NUNITO_800 = Font("nunito-latin-800-normal.woff2", 1.18, -6)
NUNITO_600 = Font("nunito-latin-600-normal.woff2", 1.32)
DM_SERIF = Font("dm-serif-display-latin-400-normal.woff2", 1.14)
DM_SERIF_ITALIC = Font("dm-serif-display-latin-400-italic.woff2", 1.16)

LOOKS = {
    "high-tech": Look(
        "high-tech", "High-Tech", True, "#04080f", ("#0a3a5c", "#062438", "#0f2f66"),
        "#e8f8ff", "#86aabf", "#22e4ff", "#001a20", ("#22e4ff", 0.06),
        CHAKRA_700, CHAKRA_600, MONO_700, MONO_700, second="#7c5cff",
        ground="grid", decor="hud", cut="glitch", caption="block", caption_font=CHAKRA_600,
        motion=Motion(("glitch", 0.3), ("type", 0.5), ("flicker", 0.4), ("type", 0.45), 0.08),
        quote_font=CHAKRA_600, glow=True, corner=0.0, outline=True, badge="square", vignette=0.6,
        blurb="Grid, HUD marks, text that types and glitches in"),
    "cool": Look(
        "cool", "Cool", True, "#150a2b", ("#6d28d9", "#be185d", "#2563eb"),
        "#f7f3ff", "#b9abe0", "#ff7ac6", "#2a0418", ("#ffffff", 0.09),
        GROTESK_700, INTER_500, INTER_700, GROTESK_700, second="#67e8f9",
        ground="mesh", decor="arcs", cut="swipe", caption="pill",
        motion=Motion(("glide", 0.6), ("glide", 0.5), ("pop", 0.5), ("slide_left", 0.5), 0.11),
        glow=True, blurb="Neon gradients, turning arcs, smooth glides"),
    "calm": Look(
        "calm", "Calm", False, "#eef3ee", ("#d3e6da", "#e4dff0", "#d8e8f2"),
        "#1f2a2a", "#5f6f6c", "#2f7d6d", "#f1fbf7", ("#ffffff", 0.7),
        NUNITO_800, NUNITO_600, NUNITO_800, NUNITO_800, second="#8fb8ad",
        ground="hills", decor="rings", cut="none", caption="soft", caption_font=NUNITO_800,
        motion=Motion(("bloom", 1.0), ("bloom", 0.8), ("bloom", 0.9), ("fade", 0.8), 0.22),
        quote_font=DM_SERIF_ITALIC, floods=False, corner=1.5, vignette=0.1,
        blurb="Soft hills, slow fades, nothing sudden"),
    "badass": Look(
        "badass", "Badass", True, "#0a0a0a", ("#4a0707", "#1c1c1c", "#5c0a0a"),
        "#ffffff", "#b8b8b8", "#ff2d2d", "#0a0a0a", ("#ffffff", 0.07),
        ANTON, INTER_700, ANTON, ANTON, marker="#ffd60a", second="#ffd60a",
        ground="grit", decor="slashes", cut="slash", caption="bold", caption_font=ANTON,
        motion=Motion(("slam", 0.22), ("slam", 0.2), ("slam", 0.24), ("glide", 0.3), 0.16, "words"),
        quote_font=BARLOW_ITALIC, slant=0.12, corner=0.0, badge="tilt", vignette=0.78,
        blurb="Black, red and grit; words slam in and shake"),
    "suave": Look(
        "suave", "Suave", True, "#0d0c0b", ("#3a2c17", "#1c1a17", "#2a2118"),
        "#f6efe2", "#b9ab93", "#d4af6a", "#1a1307", ("#d4af6a", 0.07),
        PLAYFAIR_800, INTER_500, INTER_700, PLAYFAIR_800,
        ground="stage", decor="frame", cut="dip", caption="line",
        motion=Motion(("unveil", 0.8), ("unveil", 0.7), ("bloom", 0.9), ("fade", 0.9), 0.2),
        emphasis="italic", emphasis_font=PLAYFAIR_ITALIC, floods=False, corner=0.15, outline=True,
        vignette=0.7, blurb="Charcoal and gold, lines unveiled from behind a mask"),
    "inspiration": Look(
        "inspiration", "Inspiration", True, "#170f40", ("#4a1d6e", "#b8395a", "#e8734a"),
        "#fff8ee", "#ead5e2", "#ffd27a", "#3a1d05", ("#ffffff", 0.12),
        DM_SERIF, INTER_500, INTER_700, DM_SERIF,
        ground="sunrise", decor="rays", cut="flash", caption="pill",
        motion=Motion(("bloom", 0.9), ("rise", 0.6), ("bloom", 0.8), ("fade", 0.8), 0.2),
        emphasis="italic", emphasis_font=DM_SERIF_ITALIC, quote_font=DM_SERIF_ITALIC, vignette=0.35,
        blurb="A sunrise, turning rays of light, words that bloom"),
    "motivation": Look(
        "motivation", "Motivation", True, "#0d0b09", ("#c2410c", "#7c2d12", "#b45309"),
        "#ffffff", "#d9c2b0", "#ff7a1a", "#1f0a00", ("#ffffff", 0.08),
        BARLOW_ITALIC, INTER_700, BARLOW_ITALIC, BARLOW_ITALIC, second="#ffd60a",
        ground="burst", decor="chevrons", cut="chevron", caption="bold", caption_font=BARLOW_ITALIC,
        motion=Motion(("punch", 0.34), ("glide", 0.3), ("punch", 0.4), ("glide", 0.3), 0.09, "words"),
        quote_font=BARLOW_ITALIC, emphasis="underline", corner=0.4, badge="tilt", vignette=0.5,
        blurb="Speed lines and chevrons; each word lands as it is said"),
    "fun": Look(
        "fun", "Fun", False, "#fff3d1", ("#ffd3e6", "#c6efff", "#d6ffcc"),
        "#1d1b3a", "#5b5878", "#ff4f79", "#ffffff", ("#ffffff", 0.78),
        FREDOKA_700, FREDOKA_600, FREDOKA_700, FREDOKA_700, second="#3b82f6",
        extras=("#3b82f6", "#22c55e", "#f59e0b", "#a855f7"),
        ground="confetti", decor="shapes", cut="iris", caption="soft", caption_font=FREDOKA_600,
        motion=Motion(("drop", 0.6), ("drop", 0.5), ("punch", 0.5), ("punch", 0.4), 0.1),
        quote_font=FREDOKA_600, emphasis="underline", corner=1.6, vignette=0.05,
        blurb="Bright shapes and round letters that drop and bounce"),
    "serious": Look(
        "serious", "Serious", True, "#0c1118", ("#1b2636", "#111827", "#1f2937"),
        "#f3f5f7", "#9aa6b2", "#f5b942", "#1a1303", ("#ffffff", 0.06),
        INTER_800, INTER_500, INTER_700, INTER_900,
        ground="slate", decor="rule", cut="wipe", caption="block",
        motion=Motion(("rise", 0.5), ("slide_left", 0.42), ("pop", 0.45), ("slide_left", 0.5), 0.12),
        emphasis="underline", corner=0.2, badge="square", vignette=0.55,
        blurb="Slate, one amber rule, plain and steady"),
}
DEFAULT_LOOK = "cool"

# Looks from before styles had names; a plan saved with one opens in the style nearest to it.
FORMER_LOOKS = {"midnight": "cool", "tide": "cool", "ember": "motivation", "forest": "calm",
                "paper": "calm", "signal": "serious"}


def look_id(value: Optional[str]) -> Optional[str]:
    """The style a name refers to, or None when it names none."""
    key = (value or "").strip().lower().replace("_", "-").replace(" ", "-")
    key = FORMER_LOOKS.get(key, key)
    return key if key in LOOKS else None


def get_look(value: Optional[str]) -> Look:
    return LOOKS[look_id(value) or DEFAULT_LOOK]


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
        accent_ink=look.accent_ink, card=("#000000", 0.08), marker=look.accent_ink, second=look.base,
        ground="mesh", glow=False, emphasis="colour", vignette=0.14)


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
              marker: Optional[RGBA] = None, emphasis: str = "colour",
              emphasis_font: Optional[Font] = None) -> None:
    """One line of text, with any words in ``highlight`` picked out.

    A picked word is drawn in ``accent``. With ``marker`` it sits in a block of that
    colour; with ``emphasis`` "underline" it keeps its colour over an accent bar, and
    with "italic" it is drawn in ``emphasis_font``.
    """
    pil_font = face(font, size, text)
    tracking = size * font.tracking / 1000
    draw = ImageDraw.Draw(canvas)
    wanted = {_bare(w) for w in highlight}
    if accent is None:
        wanted = set()
    other = face(emphasis_font, size, text) if emphasis == "italic" and emphasis_font and marker is None else None
    words = text.split(" ")
    chosen = [bool(wanted) and _bare(word) in wanted for word in words]
    fonts = [other if (pick and other) else pil_font for pick in chosen]
    chunks = [word if i == 0 else f" {word}" for i, word in enumerate(words)]
    widths = [text_width(chunk, f, tracking) + (tracking if i else 0) for i, (chunk, f) in enumerate(zip(chunks, fonts))]
    line_w = sum(widths) if other else text_width(text, pil_font, tracking)
    if align == "center":
        x += (width - line_w) / 2
    elif align == "right":
        x += width - line_w
    if not any(chosen):
        _tracked(draw, (x, baseline), text, pil_font, fill, tracking)
        return
    cursor = x
    for word, chunk, pick, word_font, chunk_w in zip(words, chunks, chosen, fonts, widths):
        word_w = text_width(word, word_font, tracking)
        start = cursor + chunk_w - word_w - (0 if chunk == word else 0)
        colour = fill
        if pick and marker is not None:
            pad = size * 0.14
            # Sized from the font's own capitals: tall faces such as Anton stand well above 0.76 em.
            cap = -word_font.getbbox("H", anchor="ls")[1]
            block = rounded_rect((int(word_w + pad * 2), int(cap + size * 0.3)), int(size * 0.12), marker)
            paste(canvas, block, start - pad, baseline - cap - size * 0.13)
            colour = accent
        elif pick and emphasis == "underline":
            bar = rounded_rect((int(word_w + size * 0.08), max(3, int(size * 0.13))), int(size * 0.05), accent)
            paste(canvas, bar, start - size * 0.04, baseline + size * 0.07)
        elif pick:
            colour = accent
        _tracked(draw, (cursor, baseline), chunk, word_font, colour, tracking)
        cursor += chunk_w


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


def card(size: Tuple[int, int], radius: float, look: "Look", u: float, *, chosen: bool = False) -> Image.Image:
    """The panel a row or a column sits on, in the style's own shape."""
    w, h = int(size[0]), int(size[1])
    r = max(int(2 * u), int(radius * look.corner))
    out = rounded_rect((w, h), r, rgba(look.card[0], look.card[1]))
    if look.outline:
        line = max(2, int(2 * u))
        edge = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(edge)
        draw.rounded_rectangle((0, 0, w - 1, h - 1), r, outline=rgba(look.accent, 0.75 if chosen else 0.32), width=line)
        mark = int(min(w, h) * 0.16)
        bright = rgba(look.accent)
        thick = line * 2
        for cx, cy, dx, dy in ((0, 0, 1, 1), (w - 1, 0, -1, 1), (0, h - 1, 1, -1), (w - 1, h - 1, -1, -1)):
            draw.line((cx, cy, cx + dx * mark, cy), fill=bright, width=thick)
            draw.line((cx, cy, cx, cy + dy * mark), fill=bright, width=thick)
        out.alpha_composite(edge)
    return out


def badge(size: int, look: "Look", fill: RGBA) -> Image.Image:
    """The mark a number or an icon sits in: a disc, a square, or a square turned on its corner."""
    if look.badge == "square":
        return rounded_rect((size, size), max(2, int(size * 0.1)), fill)
    if look.badge == "tilt":
        scale = 4
        big = Image.new("L", (size * scale, size * scale), 0)
        s = size * scale
        lean = int(s * 0.16)
        ImageDraw.Draw(big).polygon([(lean, 0), (s - 1, 0), (s - 1 - lean, s - 1), (0, s - 1)], fill=255)
        out = Image.new("RGBA", (size, size), fill[:3] + (0,))
        out.putalpha(big.resize((size, size), Image.LANCZOS).point(lambda v: v * fill[3] // 255))
        return out
    return ellipse(size, fill)


def lean(picture: Image.Image, slant: float, baseline: float) -> Image.Image:
    """``picture`` sheared about ``baseline`` so upright letters lean forward."""
    if not slant:
        return picture
    return picture.transform(picture.size, Image.AFFINE, (1, slant, -slant * baseline, 0, 1, 0), Image.BICUBIC)


def glow(layer: Image.Image, blur: float, colour: RGB, alpha: float = 0.7) -> Image.Image:
    """``layer`` over a blurred copy of itself in ``colour``, like lit tubing."""
    a = layer.getchannel("A").filter(ImageFilter.GaussianBlur(blur)).point(lambda v: min(255, int(v * alpha * 1.6)))
    halo = Image.new("RGBA", layer.size, colour + (0,))
    halo.putalpha(a)
    out = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    out.alpha_composite(halo)
    out.alpha_composite(layer)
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
