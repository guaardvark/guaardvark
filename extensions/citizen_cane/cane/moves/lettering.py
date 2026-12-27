"""Graphic moves: lettering, starbursts, badges, stamps, price slashes.

Each builder returns an Element: a premultiplied RGBA skia.Image plus a tilt
the placer adds to the overlay's own rotation, so a tilted badge is resampled
once, not twice. Sizes are in pixels at a 1080-pixel short side and multiplied
by `scale`. Angles are degrees, positive counter-clockwise (the convention the
car wash scripts and the style files were written in).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Sequence, Tuple

import numpy as np
import skia

FONTS = Path(__file__).resolve().parents[2] / "assets" / "fonts"


@dataclass(frozen=True)
class Element:
    image: skia.Image
    tilt: float = 0.0

    @property
    def width(self) -> int:
        return self.image.width()

    @property
    def height(self) -> int:
        return self.image.height()


def colour(c) -> int:
    """'#RRGGBB' or an [r, g, b] list as a skia colour."""
    if isinstance(c, str):
        c = c.lstrip("#")
        return skia.Color(int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))
    return skia.Color(*[int(v) for v in c[:3]])


def _px(v: float, scale: float) -> int:
    return max(1, int(round(v * scale))) if v else 0


@lru_cache(maxsize=None)
def typeface(name: str) -> skia.Typeface:
    tf = skia.Typeface.MakeFromFile(str(FONTS / name))
    if tf is None:
        raise FileNotFoundError(FONTS / name)
    return tf


@lru_cache(maxsize=None)
def _hb_font(name: str):
    import uharfbuzz as hb

    face = hb.Face((FONTS / name).read_bytes())
    return hb.Font(face), face.upem


def text_path(text: str, font_name: str, size: float) -> skia.Path:
    return shaped(text, font_name, size)[0]


def shaped(text: str, font_name: str, size: float) -> Tuple[skia.Path, float]:
    """Glyph outlines of one line and its advance, shaped with HarfBuzz (kerning, as Pillow's
    raqm layout gave the 11-06 lettering), baseline at y = 0, pen starting at x = 0."""
    import uharfbuzz as hb

    hbf, upem = _hb_font(font_name)
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(hbf, buf, {})
    font = skia.Font(typeface(font_name), size)
    k = size / upem
    path = skia.Path()
    pen = 0.0
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        gp = font.getPath(info.codepoint)
        if gp is not None:
            path.addPath(gp, pen + pos.x_offset * k, -pos.y_offset * k)
        pen += pos.x_advance * k
    return path, pen


def _int_bounds(p: skia.Path) -> Tuple[int, int, int, int]:
    b = p.computeTightBounds()
    return math.floor(b.left()), math.floor(b.top()), math.ceil(b.right()), math.ceil(b.bottom())


def _surface(w: int, h: int) -> skia.Surface:
    return skia.Surface.MakeRaster(skia.ImageInfo.MakeN32Premul(max(1, w), max(1, h)))


def _stroke(c: int, width: float) -> skia.Paint:
    return skia.Paint(AntiAlias=True, Color=c, Style=skia.Paint.kStrokeAndFill_Style, StrokeWidth=width,
                      StrokeJoin=skia.Paint.kRound_Join, StrokeCap=skia.Paint.kRound_Cap)


def _fill(c: int) -> skia.Paint:
    return skia.Paint(AntiAlias=True, Color=c, Style=skia.Paint.kFill_Style)


def _rotated(img: skia.Image, deg: float) -> skia.Image:
    """Rotate about the centre onto a canvas that holds the whole result."""
    if not deg:
        return img
    w, h = img.width(), img.height()
    a = math.radians(deg)
    rw = int(math.ceil(abs(w * math.cos(a)) + abs(h * math.sin(a)))) + 2
    rh = int(math.ceil(abs(w * math.sin(a)) + abs(h * math.cos(a)))) + 2
    s = _surface(rw, rh)
    c = s.getCanvas()
    c.translate(rw / 2, rh / 2)
    c.rotate(-deg)
    c.drawImage(img, -w / 2, -h / 2, skia.SamplingOptions(skia.CubicResampler.Mitchell()))
    return s.makeImageSnapshot()


@lru_cache(maxsize=256)
def _block_image(text: str, size: float, fill: str, stroke: str, stroke_w: float, shadow: Tuple[float, float],
                 font: str, line_gap: float, outer: str, outer_w: float, scale: float) -> skia.Image:
    size_px = _px(size, scale)
    sw, ow = _px(stroke_w, scale), _px(outer_w, scale)
    sx, sy = _px(shadow[0], scale), _px(shadow[1], scale)
    r = sw + ow
    lh = int(size_px * line_gap) + sw
    lines = text.split("\n")
    paths, boxes = [], []
    for i, line in enumerate(lines):
        p = text_path(line, font, size_px)
        b = p.computeTightBounds()
        # Stroke-inclusive ink box centred on x = 0, its top at i * lh.
        p.offset(-(b.left() + b.right()) / 2, i * lh - (b.top() - r))
        paths.append(p)
        boxes.append(p.computeTightBounds().makeOutset(r, r))
    union = skia.Rect(boxes[0].left(), boxes[0].top(), boxes[0].right(), boxes[0].bottom())
    for b in boxes[1:]:
        union.join(b)
    pad = 2
    x0, y0 = union.left() - pad, union.top() - pad
    w = int(math.ceil(union.width() + max(sx, 0) + 2 * pad))
    h = int(math.ceil(union.height() + max(sy, 0) + 2 * pad))
    surf = _surface(w, h)
    c = surf.getCanvas()
    c.translate(-x0, -y0)
    black = skia.ColorBLACK
    for p in paths:  # hard drop shadow
        if sx or sy:
            c.save()
            c.translate(sx, sy)
            c.drawPath(p, _stroke(black, 2 * r))
            c.restore()
    if ow:
        for p in paths:
            c.drawPath(p, _stroke(colour(outer), 2 * r))
    for p in paths:
        c.drawPath(p, _stroke(colour(stroke), 2 * sw))
        c.drawPath(p, _fill(colour(fill)))
    return surf.makeImageSnapshot()


def block(text: str, *, size=170, fill="#FFE500", stroke="#E10600", stroke_w=14, shadow=(14, 16),
          font="Anton-Regular.ttf", line_gap=0.92, outer="#000000", outer_w=6, scale=1.0, **_) -> Element:
    """Heavy outlined caps: fill, coloured stroke, thin outer line and a hard
    offset drop shadow. Lines are centred on each other."""
    return Element(_block_image(text, float(size), fill, stroke, float(stroke_w), tuple(shadow), font,
                                float(line_gap), outer, float(outer_w or 0), float(scale)))


@lru_cache(maxsize=32)
def _starburst_image(radius, points, fill, edge, edge_w, inner, scale) -> skia.Image:
    R, ew = _px(radius, scale), _px(edge_w, scale)
    s = R * 2 + _px(40, scale)
    c0 = s / 2

    def star(k: float, dx: float = 0, dy: float = 0) -> skia.Path:
        pts = []
        for i in range(points * 2):
            r = (R if i % 2 == 0 else R * inner) * k
            a = math.pi * i / points
            pts.append(skia.Point(c0 + dx + r * math.cos(a), c0 + dy + r * math.sin(a)))
        return skia.Path.Polygon(pts, True)

    surf = _surface(s, s)
    c = surf.getCanvas()
    c.drawPath(star(1.0, _px(12, scale), _px(14, scale)), _fill(skia.ColorBLACK))
    c.drawPath(star(1.0), _fill(colour(edge)))
    c.drawPath(star((R - ew) / R), _fill(colour(fill)))
    return surf.makeImageSnapshot()


def starburst(*, radius=230, points=18, fill="#E10600", edge="#FFE500", edge_w=10, inner=0.78, scale=1.0,
              **_) -> Element:
    return Element(_starburst_image(float(radius), int(points), fill, edge, float(edge_w), float(inner),
                                    float(scale)))


def badge(text: str, *, radius=230, fill="#E10600", edge="#FFE500", text_fill="#FFFFFF", size=86, tilt=-12,
          font="Bungee-Regular.ttf", points=18, edge_w=10, inner=0.78, scale=1.0, **_) -> Element:
    """Starburst with stacked text on it, tilted like a price sticker."""
    sb = _starburst_image(float(radius), int(points), fill, edge, float(edge_w), float(inner), float(scale))
    t = _block_image(text, float(size), text_fill, "#000000", 6.0, (0, 0), font, 1.0, "#000000", 0.0, float(scale))
    R = _px(radius, scale)
    k = min(1.0, R * 1.45 / t.width(), R * 1.2 / t.height())
    surf = _surface(sb.width(), sb.height())
    c = surf.getCanvas()
    c.drawImage(sb, 0, 0)
    tw, th = t.width() * k, t.height() * k
    c.drawImageRect(t, skia.Rect.MakeXYWH((sb.width() - tw) / 2, (sb.height() - th) / 2, tw, th),
                    skia.SamplingOptions(skia.FilterMode.kLinear, skia.MipmapMode.kLinear))
    return Element(surf.makeImageSnapshot(), float(tilt))


def _alpha_image(a: np.ndarray) -> skia.Image:
    rgba = np.zeros(a.shape + (4,), np.uint8)
    rgba[..., 3] = a
    return skia.Image.fromarray(rgba, colorType=skia.kRGBA_8888_ColorType, alphaType=skia.kPremul_AlphaType)


@lru_cache(maxsize=16)
def _stamp_image(text, size, color, seed, font, scale) -> skia.Image:
    size_px = _px(size, scale)
    p, adv = shaped(text, font, size_px)
    _, bt, _, bb = _int_bounds(p)
    bl, br = 0, int(round(adv))  # the text box spans the pen advance, as Pillow measures it
    tw, th = br - bl, bb - bt
    pad = _px(46, scale)
    W, H = tw + pad * 2 + _px(40, scale), th + pad * 2 + _px(40, scale)

    # The stamp's shape as coverage: double rounded frame plus the words.
    shape = _surface(W, H)
    c = shape.getCanvas()
    white = skia.ColorWHITE
    for inset, rad, width in ((10, 26, 16), (34, 16, 6)):
        i, wpx = _px(inset, scale), _px(width, scale)
        rect = skia.Rect(i + wpx / 2, i + wpx / 2, W - i - wpx / 2, H - i - wpx / 2)
        c.drawRRect(skia.RRect.MakeRectXY(rect, _px(rad, scale), _px(rad, scale)),
                    skia.Paint(AntiAlias=True, Color=white, Style=skia.Paint.kStroke_Style, StrokeWidth=wpx))
    p.offset((W - tw) // 2 - bl, (H - th) // 2 - bt)
    c.drawPath(p, _fill(white))
    shape_img = shape.makeImageSnapshot()

    # Worn ink: sparse holes from a seeded grid, upsampled soft.
    cell = _px(4, scale)
    rng = np.random.default_rng(seed)
    holes = ((rng.random((H // cell, W // cell)) > 0.07).astype(np.uint8) * 255)
    holes_img = _alpha_image(holes)
    ink = _surface(W, H)
    c = ink.getCanvas()
    c.drawImage(shape_img, 0, 0)
    c.drawImageRect(holes_img, skia.Rect.MakeWH(W, H), skia.SamplingOptions(skia.CubicResampler.CatmullRom()),
                    skia.Paint(BlendMode=skia.BlendMode.kDstIn))
    ink_mask = ink.makeImageSnapshot()

    out = _surface(W, H)
    c = out.getCanvas()
    # A white halo under the ink keeps it readable over red paint and bright sky.
    halo = skia.ImageFilters.Blur(_px(3, scale), _px(3, scale),
                                  input=skia.ImageFilters.Dilate(_px(6, scale), _px(6, scale)))
    c.drawImage(shape_img, 0, 0, skia.SamplingOptions(),
                skia.Paint(ImageFilter=halo, ColorFilter=skia.ColorFilters.Blend(white, skia.BlendMode.kSrcIn)))
    c.drawImage(ink_mask, 0, 0, skia.SamplingOptions(),
                skia.Paint(ImageFilter=skia.ImageFilters.Blur(0.5, 0.5),
                           ColorFilter=skia.ColorFilters.Blend(colour(color), skia.BlendMode.kSrcIn)))
    return out.makeImageSnapshot()


def stamp(text: str = "UNCENSORED AI", *, size=150, color="#E10600", tilt=-9, seed=7, font="Anton-Regular.ttf",
          scale=1.0, **_) -> Element:
    """Rubber stamp: hollow double frame, worn ink, white halo, tilted."""
    return Element(_stamp_image(text, float(size), color, int(seed), font, float(scale)), float(tilt))


def price_slash(text: str = "$$$/MO\n$0", *, size=150, old_fill="#FFFFFF", new_fill="#FFE500",
                new_stroke="#E10600", slash="#E10600", font="Anton-Regular.ttf", scale=1.0, **_) -> Element:
    """The old price struck through, the new one huge underneath. text = 'old\\nnew'."""
    old, new = (text.split("\n", 1) + ["$0"])[:2]
    a = _block_image(old, float(int(size * 0.7)), old_fill, "#000000", 8.0, (8, 9), font, 0.92, "#000000", 6.0,
                     float(scale))
    b = _block_image(new, float(int(size * 1.6)), new_fill, new_stroke, 16.0, (16, 18), font, 0.92, "#000000", 6.0,
                     float(scale))
    lap = _px(20, scale)
    W, H = max(a.width(), b.width()), a.height() + b.height() - lap
    surf = _surface(W, H)
    c = surf.getCanvas()
    ax = (W - a.width()) // 2
    c.drawImage(a, ax, 0)
    c.drawLine(ax + _px(10, scale), a.height() * 0.62, ax + a.width() - _px(10, scale), a.height() * 0.38,
               skia.Paint(AntiAlias=True, Color=colour(slash), StrokeWidth=_px(22, scale),
                          Style=skia.Paint.kStroke_Style))
    c.drawImage(b, (W - b.width()) // 2, a.height() - lap)
    return Element(surf.makeImageSnapshot())


def ff_badge(text: str = "FAST-FORWARD", *, size=64, fill="#FFFFFF", stroke="#000000", stroke_w=6, shadow=(4, 5),
             font="Bungee-Regular.ttf", scale=1.0, **_) -> Element:
    """'>> FAST-FORWARD' on every sped-up stretch of a screen capture. No multiplier, on purpose."""
    return block(f">> {text}", size=size, fill=fill, stroke=stroke, stroke_w=stroke_w, shadow=shadow, font=font,
                 outer_w=0, scale=scale)


GRAPHICS = {
    "block": block,
    "starburst": lambda text="", **kw: starburst(**kw),
    "badge": badge,
    "stamp": stamp,
    "price-slash": price_slash,
    "ff-badge": ff_badge,
}


def build(move: str, text: str, params: dict, scale: float) -> Element:
    fn = GRAPHICS[move]
    kw = {k: (tuple(v) if isinstance(v, list) and k == "shadow" else v) for k, v in params.items()}
    return fn(text, scale=scale, **kw) if text is not None else fn(scale=scale, **kw)


def to_rgba(img: skia.Image) -> np.ndarray:
    """Unpremultiplied RGBA array, for saving or for PIL-side comparisons."""
    return img.convert(colorType=skia.kRGBA_8888_ColorType, alphaType=skia.kUnpremul_AlphaType).toarray()


__all__: Sequence[str] = ["Element", "GRAPHICS", "build", "block", "starburst", "badge", "stamp", "price_slash",
                          "ff_badge", "colour", "to_rgba"]
