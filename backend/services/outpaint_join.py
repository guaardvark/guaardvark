"""The pixels of an outpaint: what the model is shown, and how its picture is joined to the photo.

An outpaint adds margins around a photo and has the editing model paint them
(ComfyUIImageGenerator._outpaint_qwen). Here are the steps around the model,
plain functions on pictures with no model and no GPU:

    reference   the photo as the model sees it, at the scale and place it has on the canvas
    start, mask the canvas the model paints on, and where it paints
    mismatch    how far a painted canvas is from meeting the photo
    lay_back    the photo's own pixels over the painted canvas, with no visible join

lay_around_heads does the same for a scene rendered again with somebody's face
in it: the scene's own pixels everywhere but the chosen heads.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Tuple

import numpy as np

SIDES = ("left", "right", "top", "bottom")
# The painted area reaches this far into the photo and then fades over as much
# again, in pixels of the sampled canvas. At 32 the model redrew the photo's
# edge its own way (narrower legs); at 12 what it paints starts from the photo's
# own edge.
REACH = 12
# A reference keeps at least this share of the photo's width and height.
MIN_REFERENCE_SHARE = 0.35


# A head, face and hair, as an oval around the face box: its half width and half
# height in face widths and heights, how far its middle sits below the face's,
# and the part of it that is the soft edge.
HEAD_ACROSS, HEAD_TALL, HEAD_DOWN, HEAD_EDGE = 1.35, 1.6, 0.25, 0.25


@dataclass(frozen=True)
class Canvas:
    """A photo's size and the pixels added on each side of it."""
    width: int
    height: int
    left: int = 0
    right: int = 0
    top: int = 0
    bottom: int = 0

    @classmethod
    def around(cls, photo, pad: Dict[str, Any]) -> "Canvas":
        return cls(photo.width, photo.height, *(max(0, int(pad.get(side) or 0)) for side in SIDES))

    @property
    def size(self) -> Tuple[int, int]:
        return self.width + self.left + self.right, self.height + self.top + self.bottom

    def sampled(self, megapixels: float, grid: int = 16) -> Tuple[int, int]:
        """The canvas's shape at about ``megapixels``, sides on ``grid``."""
        w, h = self.size
        k = (megapixels * 1024 * 1024 / (w * h)) ** 0.5
        return max(grid, round(w * k / grid) * grid), max(grid, round(h * k / grid) * grid)

    def photo_box(self, size: Tuple[int, int]) -> Tuple[int, int, int, int]:
        """Left, top, right and bottom of the photo on a canvas sampled at ``size``."""
        kx, ky = size[0] / self.size[0], size[1] / self.size[1]
        x, y = round(self.left * kx), round(self.top * ky)
        return x, y, x + max(1, round(self.width * kx)), y + max(1, round(self.height * ky))


def reference(photo, canvas: Canvas, size: Tuple[int, int]):
    """The photo as the model's reference picture for a canvas sampled at ``size``.

    Qwen-Image-Edit lines a reference up with its canvas center on center, one
    pixel to one pixel, and copies what it shows. So the reference is the photo
    at the scale it has on the canvas, cut to the part that is centered on the
    canvas. A reference at another scale is painted at that scale, and the
    margins miss the photo's lines; one with margins of its own has those copied.
    """
    from PIL import Image

    def part(length, before, after):
        keep = max(length - abs(before - after), round(length * MIN_REFERENCE_SHARE))
        return (length - keep if after > before else 0), keep

    x, w = part(photo.width, canvas.left, canvas.right)
    y, h = part(photo.height, canvas.top, canvas.bottom)
    kx, ky = size[0] / canvas.size[0], size[1] / canvas.size[1]
    shown = tuple(max(1, round(side * k / 32)) * 32 for side, k in ((w, kx), (h, ky)))
    return photo.crop((x, y, x + w, y + h)).resize(shown, Image.LANCZOS)


def start(photo, canvas: Canvas, size: Tuple[int, int]):
    """The canvas with the photo in place and its edge carried outward."""
    import cv2
    from PIL import Image
    x0, y0, x1, y1 = canvas.photo_box(size)
    small = np.asarray(photo.resize((x1 - x0, y1 - y0), Image.LANCZOS))
    return Image.fromarray(cv2.copyMakeBorder(small, y0, max(0, size[1] - y1), x0, max(0, size[0] - x1),
                                              cv2.BORDER_REPLICATE)[:size[1], :size[0]])


def mask(canvas: Canvas, size: Tuple[int, int]):
    """White where the model paints: the margins and REACH into the photo, fading out over as much again."""
    from PIL import Image
    m = np.clip(2 - _depth(canvas, size) / REACH, 0, 1)
    return Image.fromarray((m * 255).round().astype(np.uint8)).convert("RGB")


def _depths(canvas: Canvas, size: Tuple[int, int]):
    """How far each column and each row is inside the photo from its nearest extended side; negative outside."""
    w, h = canvas.size
    far = float(w + h)

    def along(length, scale, before, photo, after):
        at = np.arange(length, dtype=np.float32) + 0.5
        depth = np.full(length, far, np.float32)
        if before:
            depth = np.minimum(depth, at - before * scale)
        if after:
            depth = np.minimum(depth, (before + photo) * scale - at)
        return depth

    return (along(size[0], size[0] / w, canvas.left, canvas.width, canvas.right),
            along(size[1], size[1] / h, canvas.top, canvas.height, canvas.bottom))


def _depth(canvas: Canvas, size: Tuple[int, int]):
    columns, rows = _depths(canvas, size)
    return np.minimum(rows[:, None], columns[None, :])


def _lab(rgb):
    import cv2
    return cv2.cvtColor(np.clip(rgb, 0, 255).astype(np.float32) / 255, cv2.COLOR_RGB2LAB)


def _turned(pixels, side: str):
    """``pixels`` as a view whose rows run from the ``side`` edge inward."""
    if side in ("left", "right"):
        pixels = np.swapaxes(pixels, 0, 1)
    return pixels[::-1] if side in ("right", "bottom") else pixels


def _blur(x, sigma: float):
    import cv2
    return cv2.GaussianBlur(x, (0, 0), sigma, borderType=cv2.BORDER_REPLICATE)


def _toned(painted, photo, canvas: Canvas):
    """``painted`` with its margins in the photo's tone, at its own size, as 8-bit pixels.

    The tone is measured where both exist: the strip of the photo the model painted over.
    """
    from PIL import Image
    x0, y0, x1, y1 = canvas.photo_box(painted.size)
    made = np.asarray(painted.convert("RGB")).astype(np.float32)
    own = made.copy()
    own[y0:y1, x0:x1] = np.asarray(photo.resize((x1 - x0, y1 - y0), Image.LANCZOS))[:made.shape[0] - y0, :made.shape[1] - x0]
    depth = _depth(canvas, painted.size)
    return _match_tone(made, own, ((depth > 0) & (depth < REACH)).astype(np.float32))


def _match_tone(made, own, strip):
    """``made`` moved to the tone ``own`` has in ``strip`` (1 where both are to be compared), as 8-bit pixels.

    A place counts when both show the same thing there, or when both are plain:
    a smooth sky a shade lighter is a difference of tone, a leg in another place
    is not. What is found is carried outward from the strip.
    """
    difference = own - made
    apart = np.linalg.norm(_blur(difference * strip[..., None], 2), axis=-1) / 3 ** 0.5
    rough = sum(np.sqrt(np.maximum(_blur(x ** 2, 4) - _blur(x, 4) ** 2, 0)) for x in (own.mean(-1), made.mean(-1)))
    strip *= np.maximum(np.exp(-(apart / 9) ** 2), np.exp(-(rough / 12) ** 2) * np.exp(-(apart / 45) ** 4))
    weighted = difference * strip[..., None]
    total, weight = np.zeros_like(made), np.zeros(made.shape[:2] + (1,), np.float32)
    for sigma, share in ((REACH * 2, 1.0), (REACH * 8, 0.05)):
        total += share * _blur(weighted, sigma)
        weight += share * _blur(strip, sigma)[..., None]
    mean = weighted.sum((0, 1)) / max(float(strip.sum()), 1e-6)
    return np.clip(made + (total + 1e-4 * mean) / (weight + 1e-4), 0, 255).round().astype(np.uint8)


def mismatch(painted, photo, canvas: Canvas) -> float:
    """How far ``painted`` (the model's canvas) is from meeting the photo at its worst side.

    On each extended side the first pixels past the join are held against the
    photo's last ones, and the worst tenth of the places is measured against
    what the photo itself changes over the same distance. Tone is matched first, as
    lay_back does, so a step that can be taken out does not count. About 1 is a picture
    that goes on. Measured on renders of four photos: 0.8 to 1.7 where lines and
    limbs met, 3 to 13 where they stepped sideways.
    """
    import cv2
    from PIL import Image
    x0, y0, x1, y1 = canvas.photo_box(painted.size)
    own = _lab(np.asarray(photo.resize((x1 - x0, y1 - y0), Image.LANCZOS)))
    made = _lab(_toned(painted, photo, canvas))
    n, gap = 6, 2
    worst = 0.0
    outside = {"left": made[y0:y1, :x0], "right": made[y0:y1, x1:], "top": made[:y0, x0:x1], "bottom": made[y1:, x0:x1]}
    opposite = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}
    for side in SIDES:
        if not getattr(canvas, side):
            continue
        inward, outward = _turned(own, side), _turned(outside[side], opposite[side])
        if len(outward) < gap + 1 or len(inward) < 3 * n:
            continue

        def profile(rows):
            return cv2.GaussianBlur(np.ascontiguousarray(rows).mean(0)[None], (0, 0), 2)[0]

        edge = profile(inward[:n])
        across = np.linalg.norm(edge - profile(outward[gap:gap + n]), axis=-1)
        usual = np.linalg.norm(edge - profile(inward[2 * n:3 * n]), axis=-1)
        k = max(4, len(edge) // 10)
        worst = max(worst, float(np.sort(across)[-k:].mean()) / max(float(np.sort(usual)[-k:].mean()), 4.0))
    return worst


def lay_back(painted, photo, canvas: Canvas, *, grain: bool = True):
    """``painted`` at the canvas's full size with the photo's own pixels over it.

    The margins take the photo's tone, the two cross over in the strip just
    inside the photo's edge, and with ``grain`` the margins get the photo's fine
    texture, which the smaller canvas the model paints on cannot hold.
    """
    from PIL import Image
    out = np.array(Image.fromarray(_toned(painted, photo, canvas)).resize(canvas.size, Image.LANCZOS))

    fade = 0.75 * REACH * canvas.size[0] / painted.size[0]
    columns, rows = _depths(canvas, canvas.size)
    columns, rows = columns[canvas.left:canvas.left + canvas.width], rows[canvas.top:canvas.top + canvas.height]
    source = np.asarray(photo)
    inner = out[canvas.top:canvas.top + canvas.height, canvas.left:canvas.left + canvas.width]
    # In slices: a canvas of 48 megapixels is not held as floats all at once.
    for top in range(0, canvas.height, 256):
        share = np.clip(np.minimum(rows[top:top + 256, None], columns[None]) / fade, 0, 1)
        share = (share * share * (3 - 2 * share))[..., None]
        here = inner[top:top + 256]
        here[:] = (source[top:top + 256] * share + here * (1 - share)).round().astype(np.uint8)
    if grain:
        band = out[canvas.top:canvas.top + canvas.height]
        for side in ("left", "right"):
            _carry_grain(band, side, getattr(canvas, side), canvas.width)
        for side in ("top", "bottom"):
            _carry_grain(out, side, getattr(canvas, side), canvas.height)
    return Image.fromarray(out)


def _head_distance(box, size: Tuple[int, int]):
    """How far each pixel of a ``size`` picture is from a head: 1 on the oval around its face and hair, less inside."""
    x0, y0, x1, y1 = (float(v) for v in box)
    w, h = max(1.0, x1 - x0), max(1.0, y1 - y0)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2 + HEAD_DOWN * h
    x = (np.arange(size[0], dtype=np.float32)[None, :] + 0.5 - cx) / (HEAD_ACROSS * w)
    y = (np.arange(size[1], dtype=np.float32)[:, None] + 0.5 - cy) / (HEAD_TALL * h)
    return np.sqrt(x * x + y * y)


def head_share(size: Tuple[int, int], heads, others=()):
    """How much of each pixel belongs to the chosen ``heads`` (face boxes): 1 on a head, 0 past its soft edge.

    Where two heads meet, a pixel belongs to the nearer one, so nothing of
    ``others`` is ever taken, however close they stand.
    """
    near = np.min([_head_distance(box, size) for box in heads], axis=0)
    share = np.clip((1 - near) / HEAD_EDGE, 0, 1)
    if len(others):
        other = np.min([_head_distance(box, size) for box in others], axis=0)
        share = np.minimum(share, np.clip((other - near) / HEAD_EDGE, 0, 1))
    return share * share * (3 - 2 * share)


def lay_around_heads(rendered, scene, heads, others=()):
    """``scene`` with only the chosen ``heads`` taken from ``rendered``, the same scene rendered again.

    Rendering a scene again with a face in it changes more than that face:
    expressions, lettering, folds. Every pixel outside ``head_share`` is the
    scene's own.
    """
    from PIL import Image
    own = np.asarray(scene.convert("RGB"))
    if rendered.size != scene.size:
        rendered = rendered.resize(scene.size, Image.LANCZOS)
    share = head_share(scene.size, heads, others)
    made = np.asarray(rendered.convert("RGB")).astype(np.float32)
    toned = _match_tone(made, own.astype(np.float32), ((share > 0) & (share < 1)).astype(np.float32))
    share = share[..., None]
    return Image.fromarray((toned * share + own * (1 - share)).round().astype(np.uint8))


def _carry_grain(pixels, side: str, added: int, photo_length: int) -> None:
    """Give the ``added`` rows of ``pixels`` at ``side`` the fine texture of the photo beside them, in place.

    The texture is taken mirrored at the join, only where both sides have the
    same color, the margin has less of it than the photo, and it is texture:
    even in strength and running every way. A branch against the sky or a row of
    cooling fins is neither, and its mirror image would show as a ghost.
    """
    import cv2
    reach = min(added, photo_length)
    if reach < 16:
        return
    lines = _turned(pixels, side)
    margin = lines[:added][::-1][:reach]
    photo = np.ascontiguousarray(lines[added:added + min(photo_length, reach + 120)]).astype(np.float32)
    made = np.ascontiguousarray(margin).astype(np.float32)

    fine = photo - _blur(photo, 2)
    strength = np.sqrt((fine ** 2).mean(-1))
    near, wide = (np.sqrt(_blur(strength ** 2, s)) + 1e-3 for s in (5, 40))

    def lab8(rgb):
        """8-bit Lab, lightness to 255; the limits below were set on it."""
        return cv2.cvtColor(np.clip(rgb, 0, 255).astype(np.uint8), cv2.COLOR_RGB2LAB).astype(np.float32)

    lab = lab8(photo)
    spread = np.sqrt(np.maximum(_blur(lab ** 2, 14) - _blur(lab, 14) ** 2, 0)).max(-1)
    gx, gy = (cv2.Sobel(lab[..., 0], cv2.CV_32F, *d) for d in ((1, 0), (0, 1)))
    xx, yy, xy = _blur(gx * gx, 7), _blur(gy * gy, 7), _blur(gx * gy, 7)
    one_way = np.sqrt((xx - yy) ** 2 + 4 * xy ** 2) / (xx + yy + 1e-3)
    texture = (np.clip(2.2 - near / np.minimum(wide, _blur(near, 40)), 0, 1)
               * np.clip(1.6 - spread / 32, 0, 1) * np.clip((0.75 - one_way) / 0.2, 0, 1))
    texture = cv2.erode(texture.astype(np.float32), np.ones((9, 9)))

    alike = np.exp(-(np.linalg.norm(lab8(_blur(photo, 6))[:reach] - lab8(_blur(made, 6)), axis=-1) / 9) ** 2)
    own = made - _blur(made, 2)
    lacking = np.clip(1 - np.sqrt(_blur((own ** 2).mean(-1), 12)) / (np.sqrt(_blur(strength ** 2, 12))[:reach] + 1e-3), 0, 1)
    row = np.arange(reach, dtype=np.float32)[:, None]
    amount = _blur((alike * texture[:reach]).astype(np.float32), 8) * lacking
    amount *= np.clip((row + 6) / 12, 0, 1) * np.clip((reach - row) / (0.15 * reach), 0, 1)
    limit = 2.5 * wide[:reach][..., None]
    margin[:] = np.clip(made + np.clip(fine[:reach], -limit, limit) * amount[..., None], 0, 255).round().astype(np.uint8)
