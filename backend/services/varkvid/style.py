"""What makes one style differ from another beyond its colours.

A style in ``design.LOOKS`` names a ground, a decor and a cut; the painters for
those names are here. A ground is the still picture behind a shot, decor is the
few moving pieces that sit on it, and a cut is what crosses the frame while one
shot changes to the next. Every painter takes its colours from the look it is
given, so a flooded shot can reuse them. The banner that stays over every shot
is drawn here too.
"""

from __future__ import annotations

import math
import random
from dataclasses import replace
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from backend.services.varkvid import design, mlt
from backend.services.varkvid.design import Look, rgb, rgba
from backend.services.varkvid.scene import Frame, Layer, Scene

# Grounds are drawn in a few variants so neighbouring shots do not share one picture.
GROUND_VARIANTS = 4


def _seed(variant: int) -> int:
    return 7 + variant * 13


def _overlay(width: int, height: int) -> Image.Image:
    return Image.new("RGBA", (width, height), (0, 0, 0, 0))


def _grain(picture: Image.Image, sigma: float, seed: int) -> Image.Image:
    noise = np.random.default_rng(seed).normal(0.0, sigma, (picture.height, picture.width, 1)).astype(np.float32)
    return Image.fromarray(np.clip(np.asarray(picture, dtype=np.float32) + noise, 0, 255).astype(np.uint8), mode="RGB")


def _over(picture: Image.Image, overlay: Image.Image) -> Image.Image:
    out = picture.convert("RGBA")
    out.alpha_composite(overlay)
    return out.convert("RGB")


# ------------------------------------------------------------------ grounds


def _mesh(look: Look, w: int, h: int, variant: int) -> Image.Image:
    return design.mesh_background(look, w, h, _seed(variant))


def _grid(look: Look, w: int, h: int, variant: int) -> Image.Image:
    """Ruled lines, a few traces that end in nodes, and scan lines."""
    u = min(w, h) / 1080
    rng = random.Random(_seed(variant))
    picture = design.mesh_background(look, w, h, _seed(variant))
    overlay = _overlay(w, h)
    draw = ImageDraw.Draw(overlay)
    step = max(8, int(90 * u))
    ox, oy = rng.randrange(step), rng.randrange(step)
    thin = max(1, int(1.5 * u))
    for i, x in enumerate(range(ox, w, step)):
        draw.line((x, 0, x, h), fill=rgba(look.accent, 0.13 if i % 4 == 0 else 0.06), width=thin)
    for i, y in enumerate(range(oy, h, step)):
        draw.line((0, y, w, y), fill=rgba(look.accent, 0.13 if i % 4 == 0 else 0.06), width=thin)
    cols, rows = max(1, (w - ox) // step), max(1, (h - oy) // step)
    arm = int(9 * u)
    for _ in range(16):
        x, y = ox + rng.randrange(cols + 1) * step, oy + rng.randrange(rows + 1) * step
        draw.line((x - arm, y, x + arm, y), fill=rgba(look.accent, 0.55), width=max(2, int(2 * u)))
        draw.line((x, y - arm, x, y + arm), fill=rgba(look.accent, 0.55), width=max(2, int(2 * u)))
    for index in range(6):
        colour = look.second if (look.second and index % 3 == 2) else look.accent
        x, y = ox + rng.randrange(cols + 1) * step, oy + rng.randrange(rows + 1) * step
        points = [(x, y)]
        across = rng.random() < 0.5
        for _ in range(rng.randint(2, 4)):
            reach = rng.choice((-3, -2, -1, 1, 2, 3)) * step
            x, y = (x + reach, y) if across else (x, y + reach)
            points.append((x, y))
            across = not across
        draw.line(points, fill=rgba(colour, 0.3), width=max(2, int(2.5 * u)), joint="curve")
        r = int(6 * u)
        for px, py in (points[0], points[-1]):
            draw.ellipse((px - r, py - r, px + r, py + r), fill=rgba(colour, 0.55))
    out = np.asarray(_over(picture, overlay), dtype=np.float32)
    period = max(2, int(round(4 * u)))
    out[::period] *= 0.9
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), mode="RGB")


def _gradient(stops: Sequence[Tuple[float, str]], w: int, h: int, seed: int) -> Image.Image:
    """A top-to-bottom blend through ``stops``, dithered so it does not band."""
    ys = np.linspace(0.0, 1.0, h, dtype=np.float32)
    column = np.zeros((h, 3), dtype=np.float32)
    places = [p for p, _ in stops]
    for channel in range(3):
        column[:, channel] = np.interp(ys, places, [rgb(c)[channel] for _, c in stops])
    field = np.repeat(column[:, None, :], w, axis=1)
    noise = np.random.default_rng(seed).normal(0.0, 1.4, (h, w, 1)).astype(np.float32)
    return Image.fromarray(np.clip(field + noise, 0, 255).astype(np.uint8), mode="RGB")


def _hills(look: Look, w: int, h: int, variant: int) -> Image.Image:
    """Layered soft hills low in the frame under an open sky."""
    rng = random.Random(_seed(variant))
    picture = _gradient([(0.0, look.base), (1.0, design._mix(look.base, look.glows[2], 0.7))], w, h, _seed(variant))
    overlay = _overlay(w, h)
    sun = design.orb(w, h, look.glows[1], 0.5, 0.2 + 0.6 * rng.random(), 0.16, 0.85)
    overlay.alpha_composite(sun)
    scale = 2
    big = _overlay(w * scale, h * scale)
    draw = ImageDraw.Draw(big)
    tones = [look.glows[0], design._mix(look.glows[0], look.second or look.accent, 0.3),
             design._mix(look.glows[0], look.second or look.accent, 0.55)]
    for i, tone in enumerate(tones):
        level = h * (0.60 + 0.115 * i)
        swell = h * rng.uniform(0.035, 0.06)
        length = w * rng.uniform(0.8, 1.5)
        phase = rng.uniform(0, math.tau)
        points = [(x * scale, (level + swell * math.sin(x / length * math.tau + phase)
                               + swell * 0.4 * math.sin(x / length * math.tau * 2.3 + phase * 1.7)) * scale)
                  for x in range(0, w + 16, 16)]
        draw.polygon([(0, h * scale), *points, (w * scale, h * scale)], fill=rgba(tone, 0.85))
    overlay.alpha_composite(big.resize((w, h), Image.LANCZOS))
    return _over(picture, overlay)


def _grit(look: Look, w: int, h: int, variant: int) -> Image.Image:
    """Halftone dots swelling out of one corner, long slashes, heavy grain."""
    u = min(w, h) / 1080
    picture = design.mesh_background(look, w, h, _seed(variant))
    overlay = _overlay(w, h)
    draw = ImageDraw.Draw(overlay)
    reach = w * 0.34
    for k in range(3):
        x0 = w * (0.18 + 0.3 * k + 0.07 * variant)
        draw.polygon([(x0, 0), (x0 + 90 * u, 0), (x0 + 90 * u - reach, h), (x0 - reach, h)], fill=rgba(look.ink, 0.03))
    corner = ((w, h), (0, h), (w, 0), (0, 0))[variant % 4]
    gap = max(6, int(24 * u))
    far = math.hypot(w, h) * 0.5
    for row, y in enumerate(range(0, h + gap, gap)):
        for x in range((gap // 2) * (row % 2), w + gap, gap):
            near = 1 - math.hypot(x - corner[0], y - corner[1]) / far
            if near > 0.05:
                r = near * 10 * u
                draw.ellipse((x - r, y - r, x + r, y + r), fill=rgba(look.accent, 0.42))
    return _grain(_over(picture, overlay), 6.0, _seed(variant))


def _stage(look: Look, w: int, h: int, variant: int) -> Image.Image:
    """A warm spot from above and out-of-focus points of light."""
    u = min(w, h) / 1080
    rng = random.Random(_seed(variant))
    picture = Image.new("RGB", (w, h), rgb(look.base))
    overlay = _overlay(w, h)
    overlay.alpha_composite(design.orb(w, h, look.glows[0], 0.95, 0.5 + 0.12 * (variant % 3 - 1), -0.08, 0.95))
    lights = _overlay(w, h)
    draw = ImageDraw.Draw(lights)
    for _ in range(18):
        r = rng.uniform(16, 80) * u
        x, y = rng.uniform(0, w), rng.uniform(0, h)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=rgba(look.accent, rng.uniform(0.04, 0.11)))
    overlay.alpha_composite(lights.filter(ImageFilter.GaussianBlur(5 * u)))
    return _grain(_over(picture, overlay), 2.6, _seed(variant))


def _sunrise(look: Look, w: int, h: int, variant: int) -> Image.Image:
    """Night at the top, first light at the bottom, and the sun just under the frame."""
    picture = _gradient([(0.0, look.base), (0.48, look.glows[0]), (0.82, look.glows[1]), (1.0, look.glows[2])],
                        w, h, _seed(variant))
    overlay = design.orb(w, h, look.accent, 0.62, 0.5 + 0.1 * (variant % 3 - 1), 1.04, 0.6)
    return _over(picture, overlay)


def _burst(look: Look, w: int, h: int, variant: int) -> Image.Image:
    """Speed lines fanning out of a corner."""
    picture = np.asarray(design.mesh_background(look, w, h, _seed(variant)), dtype=np.float32)
    ox, oy = ((-0.08 * w, 1.1 * h), (1.08 * w, 1.1 * h), (-0.08 * w, -0.1 * h), (1.08 * w, -0.1 * h))[variant % 4]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    angle = np.arctan2(yy - oy, xx - ox)
    dist = np.hypot(xx - ox, yy - oy)
    # The edge of a line is one pixel wide at any distance, so lines stay crisp near the origin.
    lines = np.clip(np.sin(angle * 46) * dist * 0.022, -1, 1) * 0.5 + 0.5
    fade = np.clip(1.15 - dist / math.hypot(w, h), 0, 1)
    shade = (1 - 0.2 * lines * fade)[..., None]
    return Image.fromarray(np.clip(picture * shade, 0, 255).astype(np.uint8), mode="RGB")


def _confetti(look: Look, w: int, h: int, variant: int) -> Image.Image:
    """Small bright shapes around the edge of the frame, clear of where words go."""
    frame = Frame(w, h)
    u = frame.u
    rng = random.Random(_seed(variant))
    picture = design.mesh_background(look, w, h, _seed(variant))
    scale = 2
    big = _overlay(w * scale, h * scale)
    draw = ImageDraw.Draw(big)
    colours = [look.accent, *look.extras]
    placed = 0
    for _ in range(400):
        if placed >= 34:
            break
        x, y = rng.uniform(0, w), rng.uniform(0, h)
        if frame.left - 20 * u < x < frame.right + 20 * u and frame.top - 20 * u < y < frame.bottom + 20 * u:
            continue
        placed += 1
        size = rng.uniform(16, 42) * u * scale
        colour = rgba(rng.choice(colours), 0.92)
        cx, cy = x * scale, y * scale
        kind = rng.choice(("disc", "ring", "bar", "triangle"))
        turn = rng.uniform(0, math.tau)
        if kind == "disc":
            draw.ellipse((cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2), fill=colour)
        elif kind == "ring":
            draw.ellipse((cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2), outline=colour, width=int(size * 0.22))
        elif kind == "bar":
            dx, dy = math.cos(turn) * size * 0.7, math.sin(turn) * size * 0.7
            draw.line((cx - dx, cy - dy, cx + dx, cy + dy), fill=colour, width=int(size * 0.3))
        else:
            draw.polygon([(cx + math.cos(turn + k * math.tau / 3) * size * 0.6,
                           cy + math.sin(turn + k * math.tau / 3) * size * 0.6) for k in range(3)], fill=colour)
    return _over(picture, big.resize((w, h), Image.LANCZOS))


def _slate(look: Look, w: int, h: int, variant: int) -> Image.Image:
    """A quiet ground with a few upright hairlines."""
    u = min(w, h) / 1080
    picture = design.mesh_background(look, w, h, _seed(variant))
    overlay = _overlay(w, h)
    draw = ImageDraw.Draw(overlay)
    step = int(240 * u)
    for x in range(step // 2 + variant * int(30 * u), w, step):
        draw.line((x, 0, x, h), fill=rgba(look.ink, 0.045), width=max(1, int(2 * u)))
    return _over(picture, overlay)


GROUNDS: Dict[str, Callable[[Look, int, int, int], Image.Image]] = {
    "mesh": _mesh, "grid": _grid, "hills": _hills, "grit": _grit, "stage": _stage,
    "sunrise": _sunrise, "burst": _burst, "confetti": _confetti, "slate": _slate,
}


def ground(look: Look, width: int, height: int, variant: int) -> Image.Image:
    """The picture behind a shot, with the style's vignette on it."""
    picture = GROUNDS.get(look.ground, _mesh)(look, width, height, variant % GROUND_VARIANTS).convert("RGBA")
    picture.alpha_composite(design.vignette(width, height, look.vignette))
    return picture.convert("RGB")


# ------------------------------------------------------------------ decor
#
# Each takes the shot's SceneContext. Decor stays in the corners and margins and
# adds at most three layers, since every layer is a track melt composites.


def _corner(ctx, size: float) -> Tuple[float, float, bool, bool]:
    """A corner for a piece ``size`` across, mostly off the frame; also whether it is left and top."""
    frame = ctx.frame
    rng = random.Random(ctx.seed)
    left, top = rng.choice(((False, True), (False, False), (True, False)))
    x = -size * 0.45 if left else frame.width - size * 0.6
    y = -size * 0.34 if top else frame.height - size * 0.6
    return x, y, left, top


def _arcs(ctx) -> None:
    look, u = ctx.look, ctx.frame.u
    rng = random.Random(ctx.seed)
    size = int(rng.uniform(760, 980) * u)
    x, y, left, top = _corner(ctx, size)
    picture = design.arcs(size, int(9 * u), rgba(look.accent, 0.3), ctx.seed)
    turn = 5.0 * ctx.duration * rng.choice((-1, 1))
    ctx.add(picture, "arcs", 0.0, enter="fade", enter_s=0.9, box=(x, y, size, size), spin=(0.0, turn)).exit_s = 0.3
    _dots(ctx, left, top)


def _dots(ctx, left: bool, top: bool) -> None:
    frame, look, u = ctx.frame, ctx.look, ctx.frame.u
    dots = ctx.canvas()
    grid = design.dot_grid(frame.width, frame.height, 7, 5, int(30 * u), max(4, int(6 * u)), rgba(look.ink, 0.20))
    gx = frame.right - grid.width if left else frame.left
    gy = frame.bottom - grid.height * 0.2 if top else frame.top * 0.42
    dots.paste(grid, (int(gx), int(gy)), grid)
    ctx.add(dots, "dots", 0.15, enter="fade", enter_s=0.8)


def _hud(ctx) -> None:
    """Corner brackets and a ruler that flicker on, a fast segmented ring, one scan down the frame."""
    frame, look, u = ctx.frame, ctx.look, ctx.frame.u
    w, h = frame.width, frame.height
    marks = ctx.canvas()
    draw = ImageDraw.Draw(marks)
    inset_x, inset_top, inset_bottom = frame.left * 0.5, frame.top * 0.5, frame.bottom + 40 * u
    arm, thick = 58 * u, max(2, int(4 * u))
    bright = rgba(look.accent, 0.85)
    for cx, cy, dx, dy in ((inset_x, inset_top, 1, 1), (w - inset_x, inset_top, -1, 1),
                           (inset_x, inset_bottom, 1, -1), (w - inset_x, inset_bottom, -1, -1)):
        draw.line((cx, cy, cx + dx * arm, cy), fill=bright, width=thick)
        draw.line((cx, cy, cx, cy + dy * arm), fill=bright, width=thick)
    rng = random.Random(ctx.seed)
    ruler_y = h * rng.uniform(0.3, 0.6)
    for k in range(13):
        length = (22 if k % 4 == 0 else 11) * u
        y = ruler_y + k * 20 * u
        draw.line((inset_x, y, inset_x + length, y), fill=rgba(look.accent, 0.5), width=max(1, int(2 * u)))
    for k in range(4):
        x = w - inset_x - 150 * u + k * 30 * u
        draw.rectangle((x, inset_top + 22 * u, x + 16 * u, inset_top + 30 * u),
                       fill=rgba(look.second or look.accent, 0.9 if k < 3 else 0.3))
    ctx.add(marks, "hud", 0.0, enter="flicker", enter_s=0.4)
    size = int(rng.uniform(560, 720) * u)
    x, y, _left, _top = _corner(ctx, size)
    ring = design.arcs(size, int(5 * u), rgba(look.accent, 0.34), ctx.seed)
    turn = 14.0 * ctx.duration * rng.choice((-1, 1))
    ctx.add(ring, "ring", 0.0, enter="fade", enter_s=0.6, box=(x, y, size, size), spin=(0.0, turn)).exit_s = 0.3
    if ctx.dry:
        return
    scan = ctx.canvas()
    band = int(90 * u)
    fade = Image.linear_gradient("L").resize((w, band))
    glow = Image.new("RGBA", (w, band), rgb(look.accent) + (0,))
    glow.putalpha(fade.point(lambda v: int(v * 0.22)))
    scan.paste(glow, (0, h // 2 - band), glow)
    ImageDraw.Draw(scan).rectangle((0, h // 2, w, h // 2 + max(2, int(3 * u))), fill=rgba(look.accent, 0.8))
    span = mlt.frames(1.1)
    rect = f"0={0} {-h * 0.56:.1f} {w} {h} 1;{span}={0} {h * 0.56:.1f} {w} {h} 1"
    ctx.add(scan, "scan", 0.05, enter="none", enter_s=0.0, exit="none", end=0.05 + 1.1, rect=rect)


def _slashes(ctx) -> None:
    """Three hard bars cut across a corner."""
    frame, look, u = ctx.frame, ctx.look, ctx.frame.u
    rng = random.Random(ctx.seed)
    picture = ctx.canvas()
    scale = 2
    big = _overlay(frame.width * scale, frame.height * scale)
    draw = ImageDraw.Draw(big)
    top = rng.random() < 0.6
    x0 = frame.width - 150 * u if top else 60 * u
    y0 = -40 * u if top else frame.height - 300 * u
    lean, length, thick = 0.5, 380 * u, 30 * u
    for k, (colour, alpha) in enumerate(((look.accent, 1.0), (look.ink, 0.92), (look.second or look.accent, 1.0))):
        x = x0 + k * 62 * u
        box = [(x, y0), (x + thick, y0), (x + thick - length * lean, y0 + length), (x - length * lean, y0 + length)]
        draw.polygon([(px * scale, py * scale) for px, py in box], fill=rgba(colour, alpha))
    picture.alpha_composite(big.resize(picture.size, Image.LANCZOS))
    ctx.add(picture, "slashes", 0.0, enter="slam", enter_s=0.2, anchor=((x0 + 60 * u) / frame.width, 0.0 if top else 1.0))


def _frame(ctx) -> None:
    """A hairline border with a small ornament, set well inside the frame."""
    frame, look, u = ctx.frame, ctx.look, ctx.frame.u
    w, h = frame.width, frame.height
    picture = ctx.canvas()
    draw = ImageDraw.Draw(picture)
    inset = 46 * u
    line = max(2, int(2 * u))
    draw.rectangle((inset, inset, w - inset, h - inset), outline=rgba(look.accent, 0.55), width=line)
    gap = 12 * u
    draw.rectangle((inset + gap, inset + gap, w - inset - gap, h - inset - gap), outline=rgba(look.accent, 0.2), width=max(1, line // 2))
    r = 13 * u
    for cy in (inset, h - inset):
        draw.rectangle((w / 2 - 44 * u, cy - line * 2, w / 2 + 44 * u, cy + line * 2), fill=rgb(look.base) + (255,))
        draw.polygon([(w / 2, cy - r), (w / 2 + r, cy), (w / 2, cy + r), (w / 2 - r, cy)], fill=rgba(look.accent, 0.9))
    ctx.add(picture, "frame", 0.0, enter="bloom", enter_s=1.3)


def _rays(ctx) -> None:
    """Soft beams turning slowly about the sun under the frame."""
    frame, look = ctx.frame, ctx.look
    size = int(max(frame.width, frame.height) * 1.5)
    small = size // 3
    yy, xx = np.mgrid[0:small, 0:small].astype(np.float32)
    cx = cy = small / 2
    angle = np.arctan2(yy - cy, xx - cx)
    dist = np.hypot(xx - cx, yy - cy) / (small / 2)
    beams = np.clip(np.sin(angle * 11) * 1.6, 0, 1) * np.clip(np.sin(angle * 4 + 1.0) * 0.5 + 0.8, 0, 1)
    alpha = beams * np.clip(1 - dist, 0, 1) ** 1.2 * np.clip(dist * 5, 0, 1) * 0.3
    picture = np.zeros((small, small, 4), dtype=np.uint8)
    picture[..., :3] = rgb(look.accent)
    picture[..., 3] = np.clip(alpha * 255, 0, 255).astype(np.uint8)
    rays = Image.fromarray(picture, mode="RGBA").filter(ImageFilter.GaussianBlur(2))
    rng = random.Random(ctx.seed)
    turn = 3.2 * ctx.duration * rng.choice((-1, 1))
    x, y = frame.width / 2 - size / 2, frame.height * 1.04 - size / 2
    ctx.add(rays, "rays", 0.0, enter="fade", enter_s=1.2, box=(x, y, size, size), spin=(0.0, turn)).exit_s = 0.4


def _chevrons(ctx) -> None:
    """A run of chevrons and a few speed streaks."""
    frame, look, u = ctx.frame, ctx.look, ctx.frame.u
    rng = random.Random(ctx.seed)
    scale = 2
    big = _overlay(frame.width * scale, frame.height * scale)
    draw = ImageDraw.Draw(big)
    top = rng.random() < 0.6
    size, thick = 74 * u, 26 * u
    x0 = frame.right - 4 * 70 * u if top else frame.left
    y0 = frame.top * 0.5 - size / 2 if top else frame.bottom + 70 * u
    for k in range(4):
        x = x0 + k * 70 * u
        shape = [(x, y0), (x + thick, y0), (x + thick + size / 2, y0 + size / 2), (x + thick, y0 + size),
                 (x, y0 + size), (x + size / 2, y0 + size / 2)]
        colour = look.second if (look.second and k == 3) else look.accent
        draw.polygon([(px * scale, py * scale) for px, py in shape], fill=rgba(colour, 0.35 + 0.2 * k))
    picture = ctx.canvas()
    picture.alpha_composite(big.resize(picture.size, Image.LANCZOS))
    ctx.add(picture, "chevrons", 0.0, enter="slide_left", enter_s=0.3)
    streaks = ctx.canvas()
    draw = ImageDraw.Draw(streaks)
    for _ in range(7):
        y = rng.uniform(0.05, 0.95) * frame.height
        x = rng.uniform(-0.1, 0.8) * frame.width
        length = rng.uniform(0.15, 0.4) * frame.width
        draw.line((x, y, x + length, y - length * 0.18), fill=rgba(look.ink, rng.uniform(0.05, 0.12)),
                  width=max(2, int(rng.uniform(2, 5) * u)))
    ctx.add(streaks, "streaks", 0.0, enter="fade", enter_s=0.4, drift=(1.0, 1.14), anchor=(0.0, 1.0)).exit_s = 0.3


def _rings(ctx) -> None:
    """Two thin circles that widen slowly."""
    frame, look, u = ctx.frame, ctx.look, ctx.frame.u
    rng = random.Random(ctx.seed)
    size = int(rng.uniform(620, 820) * u)
    x, y, _left, _top = _corner(ctx, size)
    centre = (x + size / 2, y + size / 2)
    draw_rings = ctx.canvas()
    draw = ImageDraw.Draw(draw_rings)
    for k, alpha in enumerate((0.3, 0.18, 0.1)):
        r = size / 2 + k * 70 * u
        draw.ellipse((centre[0] - r, centre[1] - r, centre[0] + r, centre[1] + r),
                     outline=rgba(look.accent, alpha), width=max(2, int(3 * u)))
    anchor = (min(1.0, max(0.0, centre[0] / frame.width)), min(1.0, max(0.0, centre[1] / frame.height)))
    ctx.add(draw_rings, "rings", 0.0, enter="fade", enter_s=1.4, drift=(1.0, 1.1), anchor=anchor).exit_s = 0.5


def _star(size: int, points: int, colour, inner: float = 0.62) -> Image.Image:
    scale = 3
    s = size * scale
    big = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    shape = []
    for k in range(points * 2):
        r = s / 2 * (1.0 if k % 2 == 0 else inner)
        a = k * math.pi / points
        shape.append((s / 2 + r * math.cos(a), s / 2 + r * math.sin(a)))
    ImageDraw.Draw(big).polygon(shape, fill=colour)
    return big.resize((size, size), Image.LANCZOS)


def _shapes(ctx) -> None:
    """A many-pointed star and a dashed ring, each turning in its own corner."""
    frame, look, u = ctx.frame, ctx.look, ctx.frame.u
    rng = random.Random(ctx.seed)
    size = int(rng.uniform(420, 520) * u)
    x, y, left, top = _corner(ctx, size)
    star = _star(size, 12, rgba(look.second or look.accent, 0.9), 0.8)
    ctx.add(star, "star", 0.0, enter="fade", enter_s=0.5, box=(x, y, size, size),
            spin=(0.0, 9.0 * ctx.duration * rng.choice((-1, 1)))).exit_s = 0.3
    small = int(size * 0.62)
    ring = design.arcs(small, int(16 * u), rgba(look.accent, 0.85), ctx.seed + 3)
    ox = frame.width - small * 0.55 if left else -small * 0.45
    oy = frame.height - small * 0.5 if top else -small * 0.4
    ctx.add(ring, "ring", 0.1, enter="fade", enter_s=0.5, box=(ox, oy, small, small),
            spin=(0.0, -12.0 * ctx.duration)).exit_s = 0.3


def _rule(ctx) -> None:
    """One short rule that draws itself, and a quiet grid of dots."""
    frame, look, u = ctx.frame, ctx.look, ctx.frame.u
    rng = random.Random(ctx.seed)
    picture = ctx.canvas()
    y = frame.top * 0.5
    draw = ImageDraw.Draw(picture)
    draw.rectangle((frame.left, y, frame.left + 150 * u, y + max(3, int(6 * u))), fill=rgba(look.accent))
    draw.rectangle((frame.left + 164 * u, y, frame.left + 164 * u + max(3, int(6 * u)), y + max(3, int(6 * u))), fill=rgba(look.ink, 0.6))
    ctx.add(picture, "rule", 0.05, enter="wipe_x", enter_s=0.5, wipe_from=frame.left / frame.width)
    _dots(ctx, rng.random() < 0.5, False)


DECOR: Dict[str, Callable] = {
    "arcs": _arcs, "hud": _hud, "slashes": _slashes, "frame": _frame, "rays": _rays,
    "chevrons": _chevrons, "rings": _rings, "shapes": _shapes, "rule": _rule,
}


def decor(ctx) -> None:
    DECOR.get(ctx.look.decor, _arcs)(ctx)


# ------------------------------------------------------------------ entrances drawn as frames


def glitch_frames(picture: Image.Image, look: Look, seed: int, count: int = 9) -> List[Image.Image]:
    """``picture`` breaking up and settling: colour fringes and slices knocked sideways, easing to rest."""
    rng = random.Random(seed)
    box = picture.getchannel("A").getbbox()
    if box is None:
        return [picture] * count
    u = min(picture.size) / 1080
    alpha = picture.getchannel("A")
    out = []
    for i in range(count):
        strength = (1 - i / count) ** 1.5
        shift = int(26 * u * strength) + 1
        frame = Image.new("RGBA", picture.size, (0, 0, 0, 0))
        for colour, dx in ((look.second or look.accent, -shift), (look.accent, shift)):
            fringe = Image.new("RGBA", picture.size, rgb(colour) + (0,))
            fringe.putalpha(alpha.point(lambda v: int(v * 0.75)))
            moved = Image.new("RGBA", picture.size, (0, 0, 0, 0))
            moved.paste(fringe, (dx, 0))
            frame = Image.alpha_composite(frame, moved)
        frame = Image.alpha_composite(frame, picture)
        for _ in range(int(2 + 5 * strength)):
            top = rng.randint(box[1], max(box[1] + 1, box[3] - 4))
            tall = rng.randint(max(2, int(8 * u)), max(3, int(46 * u)))
            dx = int(rng.uniform(-110, 110) * u * strength)
            strip = frame.crop((0, top, frame.width, min(frame.height, top + tall)))
            frame.paste((0, 0, 0, 0), (0, top, frame.width, min(frame.height, top + tall)))
            frame.paste(strip, (dx, top))
        if i < 2:
            frame.putalpha(frame.getchannel("A").point(lambda v, k=(0.45 + 0.3 * i): int(v * k)))
        out.append(frame)
    return out


# ------------------------------------------------------------------ cuts

# Cuts that move something across the frame get the swoosh; a flash or a dip is silent.
_SOUNDED = {"swipe", "wipe", "slash", "chevron", "iris", "glitch"}


def _panel(kind: str, look: Look, w: int, h: int) -> Image.Image:
    if kind == "swipe":
        return design.swipe_panel(w, h, look)
    scale = 2
    big = Image.new("RGBA", (w * scale, h * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(big)
    W, H = big.size
    if kind == "wipe":
        edge = int(W * 0.02)
        draw.rectangle((edge * 2, 0, W, H), fill=rgba(look.accent))
        draw.rectangle((0, 0, edge, H), fill=rgba(look.ink, 0.9))
    elif kind == "slash":
        slant = int(W * 0.2)
        bands = ((0.0, 0.035, look.second or look.ink), (0.06, 0.1, look.ink), (0.13, 1.0, look.accent))
        for start, stop, colour in bands:
            a, b = int(W * start), int((W - slant) * stop) if stop < 1 else W - slant
            draw.polygon([(a + slant, 0), (b + slant, 0), (b, H), (a, H)], fill=rgba(colour))
    elif kind == "chevron":
        point = int(W * 0.12)
        for start, stop, colour in ((0.0, 0.05, look.second or look.ink), (0.09, 1.0, look.accent)):
            a, b = int(W * start), int((W - point) * stop)
            draw.polygon([(a, 0), (b, 0), (b + point, H // 2), (b, H), (a, H), (a + point, H // 2)], fill=rgba(colour))
    return big.resize((w, h), Image.LANCZOS)


def _glitch_cut(look: Look, w: int, h: int, folder: Path, count: int) -> None:
    """Bars of the ground colour that pile up over the frame and clear again."""
    u = min(w, h) / 1080
    rng = random.Random(41)
    for i in range(count):
        cover = math.sin(math.pi * (i + 0.5) / count) ** 0.7
        frame = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(frame)
        if cover > 0.93:
            draw.rectangle((0, 0, w, h), fill=rgba(look.base))
        y = 0
        while y < h:
            tall = rng.randint(int(14 * u) + 1, int(120 * u) + 2)
            if rng.random() < cover:
                draw.rectangle((0, y, w, y + tall), fill=rgba(look.base))
                if rng.random() < 0.3:
                    x = rng.uniform(0, w * 0.7)
                    draw.rectangle((x, y, x + rng.uniform(0.1, 0.5) * w, y + max(2, tall // 5)),
                                   fill=rgba(rng.choice((look.accent, look.second or look.accent, look.ink)), 0.9))
            y += tall
        frame.save(folder / f"{i:04d}.png", compress_level=1)


def cuts(scenes: Sequence[Scene], look: Look, frame: Frame, assets: Path) -> Tuple[List[mlt.Clip], float]:
    """What crosses every other cut, and the length of the sound that goes with it (0 for none).

    The shots change while the frame is covered, at the midpoint.
    """
    kind = look.cut
    w, h = frame.width, frame.height
    marks = [scene for scene in scenes[1:] if scene.index % 2 == 1]
    if kind == "none" or not marks:
        return [], 0.0

    def full(scale: float, opacity: float) -> str:
        return f"{w * 0.5 * (1 - scale):.1f} {h * 0.5 * (1 - scale):.1f} {w * scale:.1f} {h * scale:.1f} {opacity:.3f}"

    seconds = {"slash": 0.5, "chevron": 0.5, "glitch": 0.3, "dip": 0.9, "flash": 0.7, "iris": 0.75}.get(kind, 0.7)
    span = mlt.frames(seconds)
    mid = span // 2
    count = 0
    if kind == "glitch":
        folder = assets / "cut"
        folder.mkdir(exist_ok=True)
        count = span
        _glitch_cut(look, w, h, folder, count)
        path, rect = folder / "%04d.png", None
    elif kind in ("flash", "dip"):
        path = assets / "cut.png"
        colour = design._mix(look.accent, "#ffffff", 0.75) if kind == "flash" else design._shade(look.base, 0.4)
        Image.new("RGB", (w, h), rgb(colour)).save(path)
        top = 0.9 if kind == "flash" else 1.0
        rect = f"0={full(1, 0)};{mid}={full(1, top)};{span - 1}={full(1, 0)}"
    elif kind == "iris":
        path = assets / "cut.png"
        picture = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        size = min(w, h)
        design.paste(picture, design.ellipse(size, rgba(look.accent)), (w - size) / 2, (h - size) / 2)
        picture.save(path, compress_level=1)
        grown = math.hypot(w, h) / size * 1.06
        rect = f"0g={full(0.02, 1)};{mid}={full(grown, 1)};{mid + 2}={full(grown, 1)};{span - 1}={full(grown, 0)}"
    else:
        path = assets / "cut.png"
        _panel(kind, look, w, h).save(path, compress_level=1)
        rect = f"0i={-1.75 * w:.1f} 0 {1.75 * w:.1f} {h} 1;{span - 1}={w:.1f} 0 {1.75 * w:.1f} {h} 1"
    clips = []
    for scene in marks:
        layer = Layer(str(path), 0, seconds, "none", 0, "none", role="swipe", rect=rect, frames=count)
        clips.append(mlt.Clip(layer, mlt.frames(scene.start) - mid, span, "swipe"))
    return clips, (seconds if kind in _SOUNDED else 0.0)


# ------------------------------------------------------------------ banner

# Past this share of the frame at its head or foot, a banner picture hides the video.
BANNER_MOST = 0.3
# Alpha under this is a shadow's soft edge, not something words have to keep out of.
_BANNER_SOLID = 24


class BannerProblem(ValueError):
    """A banner that cannot be drawn; ``code`` is what the page translates."""

    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code = code


def _banner_picture(path: str, frame: Frame) -> Image.Image:
    """The picture across the frame's width from its top edge, transparent everywhere else."""
    try:
        with Image.open(path) as source:
            picture = source.convert("RGBA")
    except OSError as e:
        raise BannerProblem("banner_missing", "The banner picture could not be read.") from e
    height = max(1, round(picture.height * frame.width / picture.width))
    if abs(height - frame.height) <= 2:
        height = frame.height
    if picture.size != (frame.width, height):
        picture = picture.resize((frame.width, height), Image.LANCZOS)
    box = picture.getchannel("A").point(lambda a: 255 if a >= _BANNER_SOLID else 0).getbbox()
    if box is None:
        raise BannerProblem("banner_empty", "The banner picture is empty.")
    if box[3] > frame.height:
        raise BannerProblem("banner_covers", "The banner picture is taller than the video.")
    whole = _overlay(frame.width, frame.height)
    whole.paste(picture.crop((0, 0, frame.width, min(height, frame.height))), (0, 0))
    return whole


def _banner_text(left: str, right: str, frame: Frame, look: Look) -> Image.Image:
    """A bar across the top in the style's colours: a name on the left, an address on the right."""
    u = frame.u
    height = int((84 if frame.portrait else 64) * u)
    rule = max(2, int(4 * u))
    side = int(frame.width * 0.03)
    if look.heading.upper:
        left = left.upper()
    size = int((36 if frame.portrait else 34) * u)
    smallest = 20 * u
    room = frame.width - side * 2 - (48 * u if left and right else 0)
    while True:
        fonts = [design.face(look.heading, size, text) for text in (left, right)]
        if sum(font.getlength(text) for font, text in zip(fonts, (left, right))) <= room:
            break
        size -= 1
        if size < smallest:
            raise BannerProblem("banner_too_long", "The banner's words do not fit across the video.")
    picture = _overlay(frame.width, frame.height)
    draw = ImageDraw.Draw(picture)
    draw.rectangle((0, 0, frame.width, height - 1), fill=rgba(look.base, 0.88))
    draw.rectangle((0, height, frame.width, height + rule - 1), fill=rgba(look.accent))
    for text, font, x, anchor in ((left, fonts[0], side, "lm"), (right, fonts[1], frame.width - side, "rm")):
        if text:
            draw.text((x, height / 2), text, font=font, fill=rgba(look.ink), anchor=anchor)
    return picture


def with_banner(frame: Frame, banner: Optional[Dict], look: Look) -> Tuple[Frame, Optional[Image.Image]]:
    """``frame`` with the banner's place kept clear, and the banner drawn over an empty frame.

    ``banner`` is ``{"image": path}`` for a transparent picture, or ``{"left", "right"}``
    for a bar with words. Without either the frame comes back as it is, with None.
    Raises ``BannerProblem`` when it cannot be drawn or would hide the video.
    """
    banner = banner or {}
    left, right = (" ".join(str(banner.get(side) or "").split()) for side in ("left", "right"))
    if banner.get("image"):
        picture = _banner_picture(banner["image"], frame)
    elif left or right:
        picture = _banner_text(left, right, frame, look)
    else:
        return frame, None
    rows = np.nonzero((np.asarray(picture.getchannel("A")) >= _BANNER_SOLID).any(axis=1))[0]
    head, foot = rows[rows < frame.height / 2], rows[rows >= frame.height / 2]
    top = int(head[-1]) + 1 if head.size else 0
    bottom = frame.height - int(foot[0]) if foot.size else 0
    if max(top, bottom) > frame.height * BANNER_MOST:
        raise BannerProblem("banner_covers", "The banner covers too much of the video.")
    return replace(frame, clear_top=float(top), clear_bottom=float(bottom)), picture
