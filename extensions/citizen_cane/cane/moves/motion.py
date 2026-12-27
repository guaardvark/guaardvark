"""Animation, camera and flash moves: pure functions of time, no drawing.

Times are seconds. Parameter names match moves/catalog.json and the style file,
so a style's numbers pass straight through.
"""
from __future__ import annotations

import math
import random
from typing import Iterable, Optional, Sequence, Tuple

EASES = {
    "linear": lambda u: u,
    "smoothstep": lambda u: u * u * (3 - 2 * u),
    "cubic-out": lambda u: 1 - (1 - u) ** 3,
    "cubic-in-out": lambda u: 4 * u ** 3 if u < 0.5 else 1 - (-2 * u + 2) ** 3 / 2,
}


def ease(name: str, u: float) -> float:
    return EASES[name](max(0.0, min(1.0, u)))


# --------------------------------------------------------------------------- enter animations (scale curves)

def pop(dt: float, *, dur_s: float = 4 / 30, peak: float = 1.32, **_) -> float:
    """Lands oversized at dt = 0 and settles to 1.0 on a cubic-out."""
    if dt < 0:
        return 0.0
    x = dt / dur_s
    if x >= 1:
        return 1.0
    return peak - (peak - 1.0) * (1 - (1 - x) ** 3)


def slam(dt: float, *, dur_s: float = 5 / 30, undershoot: float = 0.94, **kw) -> float:
    """Comes in big, lands just under 1.0, then settles."""
    start = kw.get("from", 2.4)
    if dt < 0:
        return 0.0
    x = dt / dur_s
    if x >= 1:
        return 1.0
    if x < 0.85:
        return start + (undershoot - start) * x * x
    return undershoot + (1.0 - undershoot) * ((x - 0.85) / 0.15)


def none(dt: float, **_) -> float:
    return 0.0 if dt < 0 else 1.0


ENTER = {"pop": pop, "slam": slam, "none": none}


def spin(dt: float, *, deg_per_s: float = 8.0, **_) -> float:
    """Extra rotation, degrees counter-clockwise, while the element is up."""
    return deg_per_s * max(0.0, dt)


def wobble(dt: float, *, amp_deg: float = 0.0, hz: float = 1.6, **_) -> float:
    return amp_deg * math.sin(dt * 2 * math.pi * hz)


# --------------------------------------------------------------------------- camera

def shake(t: float, hits: Iterable[float], *, amp_px: float = 18, dur_s: float = 3 / 30, seed: int = 3,
          **_) -> Tuple[int, int]:
    """(dx, dy) in output pixels for a few frames after each hit; decays linearly.
    amp_px is already scaled to the output frame."""
    for h in hits:
        if h <= t < h + dur_s:
            r = random.Random(int((t - h) * 1000) + seed)
            k = 1 - (t - h) / dur_s
            return int(r.uniform(-amp_px, amp_px) * k), int(r.uniform(-amp_px, amp_px) * k)
    return 0, 0


def punch_in(src_w: int, src_h: int, out_w: int, out_h: int, u: float, *,
             frm: Sequence[float] = (0.5, 0.5, 1.0), to: Optional[Sequence[float]] = None, ease_name: str = "smoothstep",
             shake_px: Tuple[float, float] = (0, 0)) -> Tuple[float, float, float, float]:
    """Source crop box (x0, y0, x1, y1), sub-pixel, for progress u in [0, 1] through the shot.
    frm/to = (cx, cy, zoom): centre as source fractions, zoom over the largest box of the
    output's aspect that fits the source. Shake moves the box, in output pixels."""
    to = to if to is not None else frm
    e = ease(ease_name, u) if ease_name else u
    cx, cy, z = (frm[i] + (to[i] - frm[i]) * e for i in range(3))
    bw = min(src_w, src_h * out_w / out_h)
    bh = bw * out_h / out_w
    bw, bh = bw / z, bh / z
    k = bw / out_w
    x0 = cx * src_w - bw / 2 + shake_px[0] * k
    y0 = cy * src_h - bh / 2 + shake_px[1] * k
    x0 = max(0, min(src_w - bw, x0))
    y0 = max(0, min(src_h - bh, y0))
    return (x0, y0, x0 + bw, y0 + bh)


def default_punch(style_camera: dict) -> dict:
    """The style's punch-in as a cam dict, for shots whose edit gives no framing."""
    p = (style_camera or {}).get("punch_in") or {}
    if p.get("on", "never") == "never":
        return {"from": (0.5, 0.5, 1.0), "to": (0.5, 0.5, 1.0)}
    dx, dy = p.get("drift", (0.0, 0.0))
    return {"from": (0.5, 0.5, p.get("zoom_from", 1.0)), "to": (0.5 + dx, 0.5 + dy, p.get("zoom_to", 1.0)),
            "ease": p.get("ease", "smoothstep")}


# --------------------------------------------------------------------------- flashes

def white_flash(dt: float, *, levels: Sequence[float] = (0.85, 0.5, 0.2), step_s: float = 1 / 30, **_) -> float:
    """White mix after a flash at dt = 0: one level per 30 fps frame, then nothing."""
    # A frame time that lands on a step boundary is a hair to either side of it in floating point.
    step = math.floor(dt / step_s + 1e-6)
    return levels[step] if 0 <= step < len(levels) else 0.0

