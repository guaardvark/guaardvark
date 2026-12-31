"""Captions: phrases timed against the voice, drawn for the frame, written as SRT."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw

from backend.services.varkvid import design
from backend.services.varkvid.scene import Frame

# Longest caption on one line. Past this a phrase is hard to read in the time it shows.
MAX_CHARS_WIDE = 46
MAX_CHARS_TALL = 32
# A caption stays up at least this long, or it flashes past before it can be read.
MIN_SECONDS = 0.7

CAPTION_FONT = design.INTER_800


@dataclass
class Cue:
    text: str
    start: float
    end: float
    # Each word with its time, so the word being said can be lit.
    words: Optional[List[Tuple[str, float, float]]] = None


def spoken_weight(word: str) -> float:
    """How long a word takes relative to others: its letters, plus a beat for punctuation."""
    letters = sum(c.isalnum() for c in word)
    pause = 2.0 if word[-1:] in ",;:" else 4.0 if word[-1:] in ".!?" else 0.0
    return max(letters, 2) + 1.0 + pause


def word_times(text: str, start: float, end: float) -> List[Tuple[str, float, float]]:
    """Each word of a spoken sentence with an estimated start and end, by its share of the sentence."""
    words = text.split()
    if not words:
        return []
    weights = [spoken_weight(w) for w in words]
    total = sum(weights)
    span = max(0.01, end - start)
    out, cursor = [], start
    for word, weight in zip(words, weights):
        length = span * weight / total
        out.append((word, cursor, cursor + length))
        cursor += length
    return out


_BREAK_AFTER = re.compile(r"[,;:.!?]$")
_SOFT_BEFORE = {"and", "but", "or", "so", "because", "which", "that", "when", "while", "with", "for", "to", "in", "on"}


def phrases(timed_words: Sequence[Tuple[str, float, float]], max_chars: int) -> List[Cue]:
    """Group words into short phrases, breaking at punctuation and before joining words."""
    cues: List[Cue] = []
    current: List[Tuple[str, float, float]] = []

    def flush() -> None:
        if current:
            cues.append(Cue(" ".join(w for w, _, _ in current), current[0][1], current[-1][2], list(current)))
            current.clear()

    for i, item in enumerate(timed_words):
        word = item[0]
        length = len(" ".join(w for w, _, _ in current)) + len(word) + 1
        if current and length > max_chars:
            flush()
        current.append(item)
        length = len(" ".join(w for w, _, _ in current))
        following = timed_words[i + 1][0].lower().strip(",.") if i + 1 < len(timed_words) else ""
        if _BREAK_AFTER.search(word) and length >= max_chars * 0.35:
            flush()
        elif following in _SOFT_BEFORE and length >= max_chars * 0.6:
            flush()
    flush()
    return _hold_long_enough(_no_lone_word(cues))


def _no_lone_word(cues: List[Cue]) -> List[Cue]:
    """Pull a word down so no caption is a single stranded word."""
    for i in range(1, len(cues)):
        previous, cue = cues[i - 1], cues[i]
        words = previous.text.split()
        if len(cue.text.split()) == 1 and len(words) >= 3 and abs(previous.end - cue.start) < 0.05:
            moved = words.pop()
            previous.text = " ".join(words)
            cue.text = f"{moved} {cue.text}"
            if previous.words and cue.words:
                cue.words.insert(0, previous.words.pop())
                previous.end = previous.words[-1][2]
                cue.start = cue.words[0][1]
            else:
                share = (previous.end - previous.start) * (len(moved) + 1) / max(1, len(previous.text))
                previous.end -= share
                cue.start = previous.end
    return cues


def _hold_long_enough(cues: List[Cue]) -> List[Cue]:
    """Stretch a short caption into the gap after it, stopping before the next one."""
    for i, cue in enumerate(cues):
        limit = cues[i + 1].start if i + 1 < len(cues) else cue.end + MIN_SECONDS
        cue.end = max(cue.end, min(cue.start + MIN_SECONDS, limit))
    return cues


def lit_colour(look: design.Look) -> Tuple[int, int, int, int]:
    """The colour of the word being said, chosen to read on the style's caption."""
    if look.caption == "soft":
        return design.rgba(look.accent)
    r, g, b = design.rgb(look.second if (look.caption == "bold" and look.second) else look.accent)
    while (0.299 * r + 0.587 * g + 0.114 * b) < 150:
        r, g, b = min(255, r + 18), min(255, g + 18), min(255, b + 18)
    return (r, g, b, 255)


def draw_cue(cue: Cue, frame: Frame, lit: Optional[int] = None,
             colour: Tuple[int, int, int, int] = (255, 214, 102, 255),
             look: Optional[design.Look] = None) -> Image.Image:
    """A caption low in the frame and clear of a tall video's buttons, in the style's own dress.

    "pill" is white words on a dark pill; "block" a square plate with an accent bar;
    "soft" dark words on a light pill; "line" a plate over a hairline; "bold" has no
    plate, only large outlined capitals. ``lit`` picks the word currently being said.
    """
    u = frame.u
    kind = look.caption if look else "pill"
    caption_font = (look.caption_font if look and look.caption_font else None) or CAPTION_FONT
    picture = Image.new("RGBA", (frame.width, frame.height), (0, 0, 0, 0))
    bold = kind == "bold"
    size = int((58 if frame.portrait else 46) * u * (1.3 if bold else 1.0))
    width_limit = frame.width - 2 * frame.left
    text = cue.text.upper() if (bold or caption_font.upper) else cue.text
    font = design.face(caption_font, size, text)
    lines = design.balanced_wrap(text, font, width_limit) or [text]
    while (len(lines) > 2 or font.getlength(max(lines, key=len)) > width_limit) and size > 26 * u:
        size -= 2
        font = design.face(caption_font, size, text)
        lines = design.balanced_wrap(text, font, width_limit) or [text]
    line_h = int(size * 1.26)
    pad_x, pad_y = int(30 * u), int(14 * u)
    box_w = int(max(font.getlength(line) for line in lines)) + pad_x * 2
    box_h = line_h * len(lines) + pad_y * 2
    centre_y = ((frame.height - 112 * u) if not frame.portrait else frame.height * 0.765) - frame.lift
    x, y = (frame.width - box_w) / 2, centre_y - box_h / 2
    words_colour = (255, 255, 255, 255)
    stroke = 0
    if kind == "block":
        design.paste(picture, design.rounded_rect((box_w, box_h), max(1, int(2 * u)), (0, 0, 0, 200)), x, y)
        bar = max(3, int(7 * u))
        ImageDraw.Draw(picture).rectangle((x, y, x + bar, y + box_h - 1), fill=design.rgba(look.accent))
    elif kind == "soft":
        design.paste(picture, design.rounded_rect((box_w, box_h), box_h // 2 if len(lines) == 1 else int(30 * u),
                                                  (255, 255, 255, 232)), x, y)
        words_colour = design.rgba(look.ink)
    elif kind == "line":
        design.paste(picture, design.rounded_rect((box_w, box_h), max(1, int(3 * u)), (0, 0, 0, 150)), x, y)
        rule = max(2, int(2 * u))
        ImageDraw.Draw(picture).rectangle((x, y + box_h - rule, x + box_w - 1, y + box_h - 1), fill=design.rgba(look.accent))
    elif bold:
        stroke = max(3, int(size * 0.11))
    else:
        design.paste(picture, design.rounded_rect((box_w, box_h), int(16 * u), (0, 0, 0, 176)), x, y)
    draw = ImageDraw.Draw(picture)
    outline = {"stroke_width": stroke, "stroke_fill": (0, 0, 0, 255)} if stroke else {}
    index = 0
    for i, line in enumerate(lines):
        centre = y + pad_y + line_h * (i + 0.5)
        words = line.split(" ")
        if lit is None or not index <= lit < index + len(words):
            draw.text((frame.width / 2, centre), line, font=font, fill=words_colour, anchor="mm", **outline)
        else:
            x_at = (frame.width - font.getlength(line)) / 2
            # Outlines overlap their neighbours, so every outline goes down before any letter.
            places = []
            for position, word in enumerate(words):
                chunk = word if position == len(words) - 1 else f"{word} "
                places.append((x_at, word, colour if index + position == lit else words_colour))
                x_at += font.getlength(chunk)
            if stroke:
                for at, word, _fill in places:
                    draw.text((at, centre), word, font=font, fill=(0, 0, 0, 255), anchor="lm", **outline)
            for at, word, fill in places:
                draw.text((at, centre), word, font=font, fill=fill, anchor="lm")
        index += len(words)
    return picture


def lit_steps(cue: Cue) -> List[Tuple[Optional[int], float, float]]:
    """The spans of a caption, one per word being said, covering the caption's whole time."""
    if not cue.words:
        return [(None, cue.start, cue.end)]
    steps: List[Tuple[Optional[int], float, float]] = []
    for i, (_, start, _end) in enumerate(cue.words):
        stop = cue.words[i + 1][1] if i + 1 < len(cue.words) else cue.end
        steps.append((i, cue.start if i == 0 else start, stop))
    return steps


def _srt_time(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(cues: Sequence[Cue], path: Path) -> None:
    rows = []
    for i, cue in enumerate(cues, 1):
        rows.append(f"{i}\n{_srt_time(cue.start)} --> {_srt_time(cue.end)}\n{cue.text}\n")
    path.write_text("\n".join(rows), encoding="utf-8")
