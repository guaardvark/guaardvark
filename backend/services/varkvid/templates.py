"""The designed shots a plan can use.

Each template owns its layout. The planner names a template and supplies text;
nothing the model writes can place, size or colour anything. ``FIELDS`` is the
contract the planner is held to, and ``fits`` runs the same layout code the
render will, so a shot that would overflow is caught while it can still be fixed.
"""

from __future__ import annotations

import math
import os
import random
import subprocess
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from backend.services.varkvid import design, icons
from backend.services.varkvid.design import Font, TextBlock, draw_line, fit_text, paste, rgba
from backend.services.varkvid.scene import (
    FPS, Frame, SceneContext, centre_of, format_number, parse_number,
)

# What each template needs, for the planner and the plan card. A list field is
# (minimum, maximum) items; ``chars`` bounds one text field.
FIELDS: Dict[str, Dict] = {
    "title": {"heading": {"chars": 70, "required": True}, "kicker": {"chars": 34}},
    "statement": {"heading": {"chars": 110, "required": True}},
    "stat": {"value": {"chars": 12, "required": True}, "label": {"chars": 70, "required": True},
             "kicker": {"chars": 34}},
    "list": {"heading": {"chars": 60, "required": True}, "items": {"min": 2, "max": 5, "chars": 58}},
    "steps": {"heading": {"chars": 60, "required": True}, "items": {"min": 2, "max": 4, "chars": 44}},
    "compare": {"left_title": {"chars": 22, "required": True}, "right_title": {"chars": 22, "required": True},
                "left_items": {"min": 1, "max": 3, "chars": 40}, "right_items": {"min": 1, "max": 3, "chars": 40}},
    "quote": {"heading": {"chars": 150, "required": True}, "attribution": {"chars": 50}},
    "chart": {"heading": {"chars": 60, "required": True}, "bars": {"min": 2, "max": 6}},
    "still": {"heading": {"chars": 70, "required": True}, "media": {"required": True}},
    "clip": {"heading": {"chars": 70, "required": True}, "media": {"required": True}},
    "closing": {"heading": {"chars": 70, "required": True}, "action": {"chars": 46}},
}
TEMPLATES = tuple(FIELDS)


def _ink(look: design.Look, alpha: float = 1.0):
    return rgba(look.ink, alpha)


def _accent(look: design.Look, alpha: float = 1.0):
    return rgba(look.accent, alpha)


def _text_layer(ctx: SceneContext, block: TextBlock, x: float, y: float, width: float,
                fill, *, align: str = "left", highlight: Sequence[str] = (), shadow: bool = True) -> List[Image.Image]:
    """One picture per line of ``block``, so lines can arrive one after another."""
    pictures = []
    look = ctx.look
    marker = rgba(look.marker) if look.marker else None
    word_colour = rgba(look.base) if look.marker else _accent(look)
    for line, baseline in design.block_lines(block):
        picture = ctx.canvas()
        draw_line(picture, x, y + baseline, line, block.font, block.size, fill, align=align,
                  width=width, highlight=highlight, accent=word_colour, marker=marker)
        if shadow and look.dark:
            picture = design.soft_shadow(picture, 14 * ctx.frame.u, 0.5, (0, int(5 * ctx.frame.u)))
        pictures.append(picture)
    return pictures


def _one(ctx: SceneContext, text: str, font: Font, x: float, y: float, width: float, height: float,
         max_size: float, min_size: float, fill, *, align: str = "left", max_lines: int = 4,
         highlight: Sequence[str] = (), balanced: bool = True) -> Tuple[Image.Image, float]:
    """A single block drawn on one picture; returns it and the height it took."""
    block = _block(text, font, width, height, max_size, min_size, max_lines, balanced)
    picture = ctx.canvas()
    for line, baseline in design.block_lines(block):
        draw_line(picture, x, y + baseline, line, font, block.size, fill, align=align, width=width,
                  highlight=highlight, accent=_accent(ctx.look))
    if ctx.look.dark:
        picture = design.soft_shadow(picture, 10 * ctx.frame.u, 0.4, (0, int(3 * ctx.frame.u)))
    return picture, block.height


class Overflow(ValueError):
    """Text a template cannot fit even at its smallest size."""


def _block(text: str, font: Font, width: float, height: float, max_size: float, min_size: float,
           max_lines: int = 4, balanced: bool = True) -> TextBlock:
    block = fit_text(text, font, width, height, int(max_size), int(min_size),
                     max_lines=max_lines, balanced=balanced)
    if block is None:
        raise Overflow(f"'{text[:40]}' does not fit")
    return block


def _kicker(ctx: SceneContext, text: str, x: float, y: float, *, align: str = "left", width: float = 0) -> Image.Image:
    look, u = ctx.look, ctx.frame.u
    picture = ctx.canvas()
    size = int(34 * u)
    label = text.upper()
    font = look.label_font
    pil_font = design.face(font, size, label)
    spaced = " ".join(label) if len(label) <= 18 else label
    line_w = pil_font.getlength(spaced)
    if align == "center":
        x += (width - line_w) / 2
    draw = ImageDraw.Draw(picture)
    if align == "left":
        draw.rectangle((x, y + size * 0.4, x + 46 * u, y + size * 0.4 + 5 * u), fill=_accent(look))
        x += 66 * u
    draw.text((x, y + size * 0.86), spaced, font=pil_font, fill=_accent(look), anchor="ls")
    return picture


def _decor(ctx: SceneContext) -> None:
    """Slowly turning arcs and a dot grid, placed differently per shot so frames do not repeat."""
    frame, look, u = ctx.frame, ctx.look, ctx.frame.u
    rng = random.Random(ctx.seed)
    size = int(rng.uniform(760, 980) * u)
    corners = [(frame.width - size * 0.62, -size * 0.34), (frame.width - size * 0.58, frame.height - size * 0.62),
               (-size * 0.45, frame.height - size * 0.55)]
    x, y = rng.choice(corners)
    picture = design.arcs(size, int(9 * u), _accent(look, 0.3), ctx.seed)
    turn = 5.0 * ctx.duration * rng.choice((-1, 1))
    ctx.add(picture, "arcs", 0.0, enter="fade", enter_s=0.9, box=(x, y, size, size), spin=(0.0, turn)).exit_s = 0.3
    dots = ctx.canvas()
    grid = design.dot_grid(frame.width, frame.height, 7, 5, int(30 * u), max(4, int(6 * u)), _ink(look, 0.20))
    gx = frame.right - grid.width if x < frame.width / 2 else frame.left
    gy = frame.top * 0.42 if y > 0 else frame.bottom - grid.height * 0.2
    _paste_clipped(dots, grid, gx, gy)
    ctx.add(dots, "dots", 0.15, enter="fade", enter_s=0.8)


def _paste_clipped(canvas: Image.Image, piece: Image.Image, x: float, y: float) -> None:
    canvas.paste(piece, (int(x), int(y)), piece)


def _ghost_icon(ctx: SceneContext, text: str) -> None:
    """A large quiet picture of what the shot is about, behind the words."""
    name = icons.find(text)
    if name is None:
        return
    f, look, u = ctx.frame, ctx.look, ctx.frame.u
    size = int((620 if f.portrait else 640) * u)
    picture = ctx.canvas()
    glyph = icons.draw(name, size, _accent(look, 0.12 if look.dark else 0.16))
    x = f.width - size - (40 if f.portrait else 70) * u
    y = (f.height * 0.56 if f.portrait else (f.height - size) / 2 - 20 * u)
    _paste_clipped(picture, glyph, x, y)
    ctx.add(picture, "ghost", 0.0, enter="pop", enter_s=1.0, anchor=centre_of(picture)).exit_s = 0.3


# ---------------------------------------------------------------- title


def title(ctx: SceneContext, shot: Dict) -> None:
    f, look, u = ctx.frame, ctx.look, ctx.frame.u
    _decor(ctx)
    _ghost_icon(ctx, shot["heading"])
    kicker = shot.get("kicker") or ""
    width = f.box_w * (1.0 if f.portrait else 0.84)
    block = _block(shot["heading"], look.heading, width, f.box_h * 0.72, 176 * u, 74 * u, 5)
    gap = 44 * u
    bar_h = 12 * u
    total = block.height + gap + bar_h + (64 * u if kicker else 0)
    y = f.top + (f.box_h - total) / 2
    t = 0.04
    if kicker:
        ctx.add(_kicker(ctx, kicker, f.left, y), "kicker", t, enter="slide_left", enter_s=0.5)
        y += 64 * u
        t += 0.14
    for i, picture in enumerate(_text_layer(ctx, block, f.left, y, width, _ink(look), highlight=shot.get("highlight") or ())):
        ctx.add(picture, f"line{i}", t, enter="rise", enter_s=0.55)
        t += 0.13
    bar = ctx.canvas()
    y += block.height + gap
    ImageDraw.Draw(bar).rectangle((f.left, y, f.left + 220 * u, y + bar_h), fill=_accent(look))
    ctx.add(bar, "bar", t + 0.05, enter="wipe_x", enter_s=0.5, wipe_from=f.left / f.width)


# ---------------------------------------------------------------- statement


def statement(ctx: SceneContext, shot: Dict) -> None:
    f, look, u = ctx.frame, ctx.look, ctx.frame.u
    _decor(ctx)
    name = icons.find(shot["heading"])
    disc = 0
    width = f.box_w * (1.0 if f.portrait else 0.92)
    if name:
        disc = int((360 if f.portrait else 400) * u)
        width = f.box_w - (0 if f.portrait else disc + 70 * u)
    height = f.box_h - (disc + 60 * u if f.portrait else 0)
    block = _block(shot["heading"], look.heading, width, height, 128 * u, 62 * u, 7)
    if name:
        picture = ctx.canvas()
        x = f.right - disc if not f.portrait else f.left
        top = f.top + (f.box_h - disc) / 2 if not f.portrait else f.top + (f.box_h - disc - 60 * u - block.height) / 2
        paste(picture, design.ellipse(disc, _accent(look, 0.16 if look.dark else 0.3)), x, top)
        glyph = int(disc * 0.56)
        paste(picture, icons.draw(name, glyph, _accent(look)), x + (disc - glyph) / 2, top + (disc - glyph) / 2)
        ctx.add(picture, "feature", 0.1, enter="pop", enter_s=0.6, anchor=((x + disc / 2) / f.width, (top + disc / 2) / f.height))
    y = (top + disc + 60 * u) if (name and f.portrait) else f.top + (f.box_h - block.height) / 2
    t = 0.02
    words = shot.get("highlight") or ()
    # The words sit dim, then fill in as the voice reaches them.
    windows = ctx.line_windows(block.lines)
    for i, picture in enumerate(_text_layer(ctx, block, f.left, y, width, _ink(look, 0.26), shadow=False)):
        ctx.add(picture, f"dim{i}", t, enter="rise", enter_s=0.5)
        t += 0.1
    bright = _text_layer(ctx, block, f.left, y, width, _ink(look), highlight=words)
    for i, (picture, (line, _), window) in enumerate(zip(bright, design.block_lines(block), windows)):
        top = y + block.line_height * i - 10 * u
        ctx.add(picture, f"line{i}", 0.0, enter="none", enter_s=0.0,
                reveal_box=(0, top, f.width, block.line_height + 20 * u), reveal_span=window)


# ---------------------------------------------------------------- stat


def _stat_face(ctx: SceneContext, text: str, cx: float, cy: float, size: int, ring_size: int,
               sweep: Optional[float]) -> Image.Image:
    look, u = ctx.look, ctx.frame.u
    picture = ctx.canvas()
    if sweep is not None:
        x, y = cx - ring_size / 2, cy - ring_size / 2
        paste(picture, design.ring(ring_size, int(30 * u), _ink(look, 0.12)), x, y)
        if sweep > 0:
            paste(picture, design.ring(ring_size, int(30 * u), _accent(look), sweep), x, y)
    draw = ImageDraw.Draw(picture)
    draw.text((cx, cy), text, font=design.face(look.numeral, size, text), fill=_accent(look), anchor="mm")
    return picture


def stat(ctx: SceneContext, shot: Dict) -> None:
    f, look, u = ctx.frame, ctx.look, ctx.frame.u
    _decor(ctx)
    value = str(shot["value"]).strip()
    info = parse_number(value)
    percent = bool(info) and info["suffix"].strip() == "%" and 0 <= info["value"] <= 100
    kicker = shot.get("kicker") or ""
    if f.portrait:
        figure_box = f.box_w
        cx, cy = f.width / 2, f.top + f.box_h * 0.34
        label_x, label_y, label_w, label_h = f.left, cy + f.box_w * 0.5 + 40 * u, f.box_w, f.bottom - (cy + f.box_w * 0.5 + 40 * u)
        align = "center"
    else:
        figure_box = min(f.box_h, f.box_w * 0.46)
        cx, cy = f.left + f.box_w * 0.25, f.top + f.box_h / 2
        label_x = f.left + f.box_w * 0.54
        label_w, label_h = f.box_w * 0.46, f.box_h * 0.72
        label_y = f.top + (f.box_h - label_h) / 2
        align = "left"
    ring_size = int(figure_box * 0.96) if percent else 0
    span = (ring_size * 0.68) if percent else figure_box * 0.96
    size = int(250 * u)
    while size > 70 * u and design.face(look.numeral, size, value).getlength(value) > span:
        size -= 4
    if design.face(look.numeral, size, value).getlength(value) > span:
        raise Overflow(f"'{value}' does not fit")
    start = 0.18
    final = _stat_face(ctx, value, cx, cy, size, ring_size, (info["value"] / 100 if percent else None))
    if info and not ctx.dry:
        count_frames = 26
        pictures = []
        for i in range(count_frames):
            eased = 1 - (1 - (i + 1) / count_frames) ** 3
            shown = format_number(info, info["value"] * eased)
            pictures.append(_stat_face(ctx, shown, cx, cy, size, ring_size,
                                       (info["value"] / 100 * eased if percent else None)))
        ctx.add_sequence(pictures, "count", start)
        ctx.add(final, "value", start + count_frames / FPS, enter="none", enter_s=0.0)
    else:
        ctx.add(final, "value", start, enter="pop", enter_s=0.45, anchor=(cx / f.width, cy / f.height))
    y = label_y
    block = _block(shot["label"], look.heading if not look.heading.upper else look.body, label_w,
                   label_h - (64 * u if kicker else 0), 70 * u, 38 * u, 5)
    if not f.portrait:
        y = f.top + (f.box_h - block.height - (64 * u if kicker else 0)) / 2
    if kicker:
        ctx.add(_kicker(ctx, kicker, label_x, y, align=align, width=label_w), "kicker", 0.5, enter="fade")
        y += 64 * u
    for i, picture in enumerate(_text_layer(ctx, block, label_x, y, label_w, _ink(look), align=align,
                                            highlight=shot.get("highlight") or ())):
        ctx.add(picture, f"label{i}", 0.62 + i * 0.1, enter="rise", enter_s=0.45)


# ---------------------------------------------------------------- list and steps


def _heading(ctx: SceneContext, text: str, y: float, *, width: Optional[float] = None) -> float:
    """A section heading across the top; returns where the content below it starts."""
    f, look, u = ctx.frame, ctx.look, ctx.frame.u
    width = width or f.box_w
    picture, height = _one(ctx, text, look.heading, f.left, y, width, 220 * u, 84 * u, 46 * u, _ink(look), max_lines=3)
    ctx.add(picture, "heading", 0.0, enter="rise", enter_s=0.45)
    return y + height + 42 * u


def list_shot(ctx: SceneContext, shot: Dict) -> None:
    f, look, u = ctx.frame, ctx.look, ctx.frame.u
    items = shot["items"]
    n = len(items)
    y = _heading(ctx, shot["heading"], f.top)
    gap = 22 * u
    area = f.bottom - y
    tallest = 250 * u if f.portrait else 170 * u
    row_h = min((area - gap * (n - 1)) / n, tallest)
    badge = int(min(row_h * 0.6, 84 * u))
    text_w = f.box_w - badge - 110 * u
    pad = 34 * u
    largest = 62 * u if f.portrait else 56 * u
    max_lines = 3 if f.portrait else 2
    blocks = [_block(item, look.body, text_w, row_h - 16 * u, largest, 28 * u, max_lines, balanced=False) for item in items]
    size = min(b.size for b in blocks)
    blocks = [_block(item, look.body, text_w, row_h - 16 * u, size, 28 * u, max_lines, balanced=False) for item in items]
    times = ctx.reveals(items)
    total = row_h * n + gap * (n - 1)
    y += max(0.0, (area - total) / 2)
    pictures: List[Optional[str]] = []
    for item in items:
        pictures.append(icons.find(item, pictures))
    use_icons = all(pictures)
    for i, (item, block) in enumerate(zip(items, blocks)):
        picture = ctx.canvas()
        card = design.rounded_rect((int(f.box_w), int(row_h)), int(20 * u), rgba(look.card[0], look.card[1]))
        paste(picture, card, f.left, y)
        disc = design.ellipse(badge, _accent(look))
        bx, by = f.left + pad, y + (row_h - badge) / 2
        paste(picture, disc, bx, by)
        if use_icons:
            glyph = int(badge * 0.62)
            paste(picture, icons.draw(pictures[i], glyph, rgba(look.accent_ink)), bx + (badge - glyph) / 2, by + (badge - glyph) / 2)
        else:
            number_font = design.face(look.label_font, int(badge * 0.5))
            ImageDraw.Draw(picture).text((bx + badge / 2, by + badge / 2), str(i + 1), font=number_font,
                                         fill=rgba(look.accent_ink), anchor="mm")
        text_y = y + (row_h - block.height) / 2
        for line, baseline in design.block_lines(block):
            draw_line(picture, bx + badge + 32 * u, text_y + baseline, line, look.body, block.size, _ink(look))
        ctx.add(picture, f"item{i}", times[i], enter="slide_left", enter_s=0.42)
        y += row_h + gap


def steps(ctx: SceneContext, shot: Dict) -> None:
    f, look, u = ctx.frame, ctx.look, ctx.frame.u
    items = shot["items"]
    n = len(items)
    y = _heading(ctx, shot["heading"], f.top)
    times = ctx.reveals(items)
    disc_size = int(92 * u)
    number_font = design.face(look.label_font, int(disc_size * 0.46))
    line_colour = _ink(look, 0.18)
    if f.portrait:
        area = f.bottom - y
        row = area / n
        x = f.left + disc_size / 2
        rail = ctx.canvas()
        ImageDraw.Draw(rail).rectangle((x - 3 * u, y + disc_size / 2, x + 3 * u, y + row * (n - 1) + disc_size / 2),
                                       fill=line_colour)
        ctx.add(rail, "rail", 0.25, enter="fade", enter_s=0.6)
        text_w = f.box_w - disc_size - 36 * u
        for i, item in enumerate(items):
            top = y + row * i
            block = _block(item, look.body, text_w, row - 24 * u, 64 * u, 30 * u, 4, balanced=False)
            picture = ctx.canvas()
            paste(picture, design.ellipse(disc_size, _accent(look)), f.left, top)
            ImageDraw.Draw(picture).text((f.left + disc_size / 2, top + disc_size / 2), str(i + 1),
                                         font=number_font, fill=rgba(look.accent_ink), anchor="mm")
            text_y = top + max(0, (disc_size - block.height) / 2)
            for line, baseline in design.block_lines(block):
                draw_line(picture, f.left + disc_size + 36 * u, text_y + baseline, line, look.body, block.size, _ink(look))
            ctx.add(picture, f"step{i}", times[i], enter="slide_left", enter_s=0.42)
        return
    area = f.bottom - y
    column = f.box_w / n
    disc_size = int(120 * u)
    number_font = design.face(look.label_font, int(disc_size * 0.46))
    rail_y = y + area * 0.26
    rail = ctx.canvas()
    ImageDraw.Draw(rail).rectangle((f.left + column / 2, rail_y - 3 * u, f.right - column / 2, rail_y + 3 * u), fill=line_colour)
    ctx.add(rail, "rail", 0.25, enter="fade", enter_s=0.6)
    text_w = column - 36 * u
    text_h = f.bottom - rail_y - disc_size / 2 - 30 * u
    blocks = [_block(item, look.body, text_w, text_h, 60 * u, 28 * u, 5, balanced=True) for item in items]
    size = min(b.size for b in blocks)
    blocks = [_block(item, look.body, text_w, text_h, size, 28 * u, 5, balanced=True) for item in items]
    for i, block in enumerate(blocks):
        cx = f.left + column * (i + 0.5)
        picture = ctx.canvas()
        paste(picture, design.ellipse(disc_size, _accent(look)), cx - disc_size / 2, rail_y - disc_size / 2)
        ImageDraw.Draw(picture).text((cx, rail_y), str(i + 1), font=number_font, fill=rgba(look.accent_ink), anchor="mm")
        text_y = rail_y + disc_size / 2 + 30 * u
        for line, baseline in design.block_lines(block):
            draw_line(picture, cx - text_w / 2, text_y + baseline, line, look.body, block.size, _ink(look),
                      align="center", width=text_w)
        ctx.add(picture, f"step{i}", times[i], enter="pop", enter_s=0.42, anchor=(cx / f.width, (rail_y + 60 * u) / f.height))


# ---------------------------------------------------------------- compare


def compare(ctx: SceneContext, shot: Dict) -> None:
    f, look, u = ctx.frame, ctx.look, ctx.frame.u
    gap = 34 * u
    if f.portrait:
        card_w, card_h = f.box_w, (f.box_h - gap) / 2
        boxes = [(f.left, f.top), (f.left, f.top + card_h + gap)]
    else:
        card_w, card_h = (f.box_w - gap) / 2, f.box_h
        boxes = [(f.left, f.top), (f.left + card_w + gap, f.top)]
    pad = 44 * u
    columns = [(shot["left_title"], shot["left_items"], False), (shot["right_title"], shot["right_items"], True)]
    times = ctx.reveals([shot["left_title"], shot["right_title"]])
    # Nothing else is on screen in this layout, so the first card does not wait for the voice.
    times[0] = 0.05
    text_w = card_w - pad * 2 - 54 * u
    rows = max(len(shot["left_items"]), len(shot["right_items"]))
    row_h = (card_h - pad * 2 - 130 * u) / rows
    all_items = [i for _, items, _ in columns for i in items]
    size = min(_block(i, look.body, text_w, row_h - 12 * u, 52 * u, 28 * u, 3, balanced=False).size for i in all_items)
    for index, ((heading, items, chosen), (x, y)) in enumerate(zip(columns, boxes)):
        picture = ctx.canvas()
        fill = rgba(look.card[0], look.card[1])
        card = design.rounded_rect((int(card_w), int(card_h)), int(26 * u), fill)
        paste(picture, card, x, y)
        if chosen:
            edge = design.rounded_rect((int(card_w), int(10 * u)), int(5 * u), _accent(look))
            paste(picture, edge, x, y)
        font = design.face(look.heading, int(58 * u), heading)
        label = heading.upper() if look.heading.upper else heading
        ImageDraw.Draw(picture).text((x + pad, y + pad + 50 * u), label, font=font,
                                     fill=_accent(look) if chosen else _ink(look, 0.72), anchor="ls")
        row_y = y + pad + 124 * u
        for item in items:
            block = _block(item, look.body, text_w, row_h - 12 * u, size, 28 * u, 3, balanced=False)
            mark = design.ellipse(int(18 * u), _accent(look) if chosen else _ink(look, 0.4))
            text_top = row_y + (row_h - block.height) / 2
            paste(picture, mark, x + pad, text_top + block.size * 0.42)
            for line, baseline in design.block_lines(block):
                draw_line(picture, x + pad + 44 * u, text_top + baseline, line, look.body, block.size,
                          _ink(look, 1.0 if chosen else 0.8))
            row_y += row_h
        ctx.add(picture, f"card{index}", times[index], enter="rise", enter_s=0.5)


# ---------------------------------------------------------------- quote


def quote(ctx: SceneContext, shot: Dict) -> None:
    f, look, u = ctx.frame, ctx.look, ctx.frame.u
    _decor(ctx)
    attribution = shot.get("attribution") or ""
    width = f.box_w * (1.0 if f.portrait else 0.9)
    mark_size = int(240 * u)
    room = f.box_h - 120 * u - (70 * u if attribution else 0)
    block = _block(shot["heading"], design.PLAYFAIR_ITALIC, width, room, 92 * u, 46 * u, 7)
    total = 120 * u + block.height + (70 * u if attribution else 0)
    y = f.top + (f.box_h - total) / 2
    mark = ctx.canvas()
    ImageDraw.Draw(mark).text((f.left - 8 * u, y + 150 * u), "“", fill=_accent(look),
                              font=design.face(design.PLAYFAIR_ITALIC, mark_size), anchor="ls")
    ctx.add(mark, "mark", 0.05, enter="pop", enter_s=0.5, anchor=((f.left + 60 * u) / f.width, (y + 60 * u) / f.height))
    y += 120 * u
    t = 0.2
    for i, picture in enumerate(_text_layer(ctx, block, f.left, y, width, _ink(look))):
        ctx.add(picture, f"line{i}", t, enter="rise", enter_s=0.5)
        t += 0.14
    if attribution:
        picture = ctx.canvas()
        draw_line(picture, f.left, y + block.height + 62 * u, attribution, look.label_font, int(36 * u), rgba(look.muted))
        ctx.add(picture, "attribution", t + 0.1, enter="fade", enter_s=0.5)


# ---------------------------------------------------------------- chart


def chart(ctx: SceneContext, shot: Dict) -> None:
    f, look, u = ctx.frame, ctx.look, ctx.frame.u
    bars = shot["bars"]
    n = len(bars)
    y = _heading(ctx, shot["heading"], f.top)
    values = [float(parse_number(str(b["value"]))["value"]) for b in bars]
    top = max(values) or 1.0
    names = [str(b["label"]) for b in bars]
    times = ctx.reveals(names)
    if f.portrait:
        area = f.bottom - y
        row = min(area / n, 190 * u)
        name_h = 66 * u
        track_w = f.box_w
        for i, (bar, value) in enumerate(zip(bars, values)):
            row_y = y + row * i
            label = ctx.canvas()
            draw_line(label, f.left, row_y + 46 * u, names[i], look.body, int(50 * u), _ink(look))
            draw_line(label, f.left, row_y + 46 * u, str(bar["value"]), look.label_font, int(52 * u), _accent(look),
                      align="right", width=track_w)
            ctx.add(label, f"label{i}", times[i], enter="fade", enter_s=0.3)
            length = max(14 * u, track_w * value / top)
            bar_h = int(row - name_h - 36 * u)
            bar_picture = ctx.canvas()
            paste(bar_picture, design.rounded_rect((int(length), bar_h), int(12 * u), _accent(look)), f.left, row_y + name_h + 8 * u)
            ctx.add(bar_picture, f"bar{i}", times[i] + 0.05, enter="wipe_x", enter_s=0.65, wipe_from=f.left / f.width)
        return
    label_h = 92 * u
    value_h = 60 * u
    base = f.bottom - label_h
    height = base - y - value_h
    slot = f.box_w / n
    width = min(slot * 0.56, 190 * u)
    baseline = ctx.canvas()
    ImageDraw.Draw(baseline).rectangle((f.left, base, f.right, base + 3 * u), fill=_ink(look, 0.25))
    ctx.add(baseline, "baseline", 0.2, enter="fade", enter_s=0.5)
    for i, (bar, value) in enumerate(zip(bars, values)):
        cx = f.left + slot * (i + 0.5)
        bar_h = max(10 * u, height * value / top)
        name = _block(names[i], look.body, slot - 24 * u, label_h - 12 * u, 38 * u, 22 * u, 2)
        column = ctx.canvas()
        paste(column, design.rounded_rect((int(width), int(bar_h)), int(14 * u), _accent(look)), cx - width / 2, base - bar_h)
        ctx.add(column, f"bar{i}", times[i], enter="wipe_y", enter_s=0.65, wipe_from=base / f.height)
        picture = ctx.canvas()
        for line, line_base in design.block_lines(name):
            draw_line(picture, cx - slot / 2, base + 14 * u + line_base, line, look.body, name.size, rgba(look.muted),
                      align="center", width=slot)
        ImageDraw.Draw(picture).text((cx, base - bar_h - 22 * u), str(bar["value"]), fill=_ink(look),
                                     font=design.face(look.label_font, int(46 * u)), anchor="ms")
        ctx.add(picture, f"label{i}", times[i] + 0.3, enter="fade", enter_s=0.4)


# ---------------------------------------------------------------- still and clip


def _lower_third(ctx: SceneContext, heading: str) -> None:
    """Words low in the frame over a soft shade, so they read on any picture."""
    f, look, u = ctx.frame, ctx.look, ctx.frame.u
    scrim = ctx.canvas()
    height = int(f.height * 0.5)
    fade = Image.linear_gradient("L").resize((f.width, height))
    shade = Image.new("RGBA", (f.width, height), (0, 0, 0, 0))
    shade.putalpha(fade.point(lambda v: int(v * 0.8)))
    y_top = int(f.bottom + 150 * u) - height if not f.portrait else int(f.height * 0.72) - height
    scrim.paste(shade, (0, y_top), shade)
    ctx.add(scrim, "scrim", 0.1, enter="fade", enter_s=0.5)
    block = _block(heading, look.heading, f.box_w * 0.86, f.box_h * 0.4, 112 * u, 54 * u, 4)
    y = f.bottom - block.height
    for i, picture in enumerate(_text_layer(ctx, block, f.left, y, f.box_w, rgba("#ffffff"))):
        ctx.add(picture, f"line{i}", 0.3 + i * 0.13, enter="rise", enter_s=0.5)


def still(ctx: SceneContext, shot: Dict) -> None:
    """A person's picture filling the frame, with a slow push in."""
    f = ctx.frame
    if not ctx.dry:
        photo = ImageOps.fit(Image.open(shot["image"]).convert("RGB"), (f.width, f.height), Image.LANCZOS)
        path = ctx.assets / f"s{ctx.scene.index:02d}_photo.jpg"
        photo.save(path, quality=93)
        ctx.place(path, drift=(1.0, 1.07))
    _lower_third(ctx, shot["heading"])


def clip(ctx: SceneContext, shot: Dict) -> None:
    """A person's video clip filling the frame; its last frame holds if the voice runs longer."""
    f = ctx.frame
    if not ctx.dry:
        path = ctx.assets / f"s{ctx.scene.index:02d}_clip.mp4"
        filters = (f"scale={f.width}:{f.height}:force_original_aspect_ratio=increase,"
                   f"crop={f.width}:{f.height},fps={FPS},"
                   f"tpad=stop_mode=clone:stop_duration={ctx.duration + 1:.2f},format=yuv420p")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", shot["video"], "-vf", filters, "-t", f"{ctx.duration + 0.2:.2f}",
                        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", str(path)],
                       check=True, timeout=600, env={**os.environ, "CUDA_VISIBLE_DEVICES": ""})
        ctx.place(path, video=True)
    _lower_third(ctx, shot["heading"])


# ---------------------------------------------------------------- closing


def closing(ctx: SceneContext, shot: Dict) -> None:
    f, look, u = ctx.frame, ctx.look, ctx.frame.u
    _decor(ctx)
    action = (shot.get("action") or "").strip()
    block = _block(shot["heading"], look.heading, f.box_w, f.box_h * 0.68, 150 * u, 66 * u, 5)
    pill_h = int(110 * u) if action else 0
    gap = 60 * u if action else 0
    y = f.top + (f.box_h - block.height - gap - pill_h) / 2
    t = 0.02
    for i, picture in enumerate(_text_layer(ctx, block, f.left, y, f.box_w, _ink(look), align="center",
                                            highlight=shot.get("highlight") or ())):
        ctx.add(picture, f"line{i}", t, enter="rise", enter_s=0.5)
        t += 0.13
    if action:
        size = int(44 * u)
        font = design.face(look.label_font, size, action)
        while font.getlength(action) > f.box_w - 120 * u and size > 26 * u:
            size -= 2
            font = design.face(look.label_font, size, action)
        if font.getlength(action) > f.box_w - 120 * u:
            raise Overflow(f"'{action[:40]}' does not fit")
        pill_w = int(font.getlength(action) + 110 * u)
        picture = ctx.canvas()
        px, py = (f.width - pill_w) / 2, y + block.height + gap
        paste(picture, design.rounded_rect((pill_w, pill_h), pill_h // 2, _accent(look)), px, py)
        ImageDraw.Draw(picture).text((f.width / 2, py + pill_h / 2), action, font=font, fill=rgba(look.accent_ink), anchor="mm")
        ctx.add(picture, "action", t + 0.15, enter="pop", enter_s=0.45, anchor=(0.5, (py + pill_h / 2) / f.height))


BUILDERS: Dict[str, Callable[[SceneContext, Dict], None]] = {
    "title": title,
    "statement": statement,
    "stat": stat,
    "list": list_shot,
    "steps": steps,
    "compare": compare,
    "quote": quote,
    "chart": chart,
    "still": still,
    "clip": clip,
    "closing": closing,
}
