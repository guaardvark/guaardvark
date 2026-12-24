"""The mouth pass over footage that already exists: where the face is cut out, and where it goes back.

A mouth pass repaints the mouth of a clip that is already rendered, on a square
crop that follows the face, and pastes the crop back through a feathered mask.
This module holds the geometry both the pass and the meters that judge it read,
all on the CPU, from a face track (``face_track/1``, written by
lip_sync_worker.py's track job):

crop_plan         one square box per frame around the smoothed face center.
cut_crop, to_crop a frame, and points on it, brought into the crop's pixels.
paste_mask        the feathered mask the crop is pasted back through.
zones             the parts of a crop the meters read: skin inside the paste,
                  untouched face outside it, the lips and the inside of the mouth.
opening, mouth_width  how far the lips are apart and how wide they are, over
                  the face's width.

It imports nothing from Long Take, so any page that has a clip and a track can
use it.
"""

from __future__ import annotations

from typing import Dict, Optional

# The side of the square the pass works at, whatever size the crop was cut at.
PASS_PX = 480
# Crop side over the face box's height. The trial cut 160 px for a face about
# 129 px tall; that leaves the chin and both cheeks inside the box.
CROP_FACE_RATIO = 1.25
# Crop sides are multiples of this, as the video model's sizes are.
CROP_GRID = 16
# Frames of Gaussian smoothing on the crop's center, so the box drifts with the
# head and does not follow the detector's frame-to-frame jitter.
CENTER_SIGMA_FRAMES = 4.0

# 2d106 landmark numbers, in drawing order around each outline.
OUTER = (52, 64, 63, 71, 67, 68, 61, 58, 59, 53, 56, 55)
INNER = (65, 66, 62, 70, 69, 57, 60, 54)
# Brows, eyes and nose: the marks a repainted mouth must leave where they were.
STABLE = tuple(range(33, 52)) + tuple(range(72, 106))

# The trial's mask, the only one measured, as fractions of the crop's side: a
# feather of sigma 22 at 480 passed the seam meter and sigma 6 failed it. The
# landmark-shaped mask of the composite arrives with the paint stage.
ELLIPSE_MASK = {"center": (240 / 480, 318 / 480), "axes": (100 / 480, 70 / 480), "feather_sigma": 22 / 480}

# Zone sizes in pixels of a 480 px crop, from the measuring prototypes.
_REFERENCE_PX = 480
_RING_MASK_LEVEL = 0.6      # skin counts as inside the paste above this
_REST_MASK_LEVEL = 0.02     # and as untouched below this
_RING_CLEAR_PX = 25         # the skin ring keeps this far from either mouth
_LIP_GROW_PX = 7            # lips reach this far past the outer outline
_INNER_SHRINK_PX = 5        # the inside of the mouth stops this short of the lips
_CHIN_ROW = 0.7625          # with no marks, skin is read below this row (122 of 160)
_REST_BROW_PERCENTILE = 55  # the untouched zone starts below the eyes


def crop_plan(track: dict, *, pass_px: int = PASS_PX) -> Optional[dict]:
    """One square box per frame that follows the face, or None when no frame has one.

    The side is the same on every frame, so the crop does not zoom. Frames
    where no face was found take a center between their neighbors that have one.
    """
    import numpy as np
    from scipy.ndimage import gaussian_filter1d

    rows = track.get("frames") or []
    width, height = int(track.get("width") or 0), int(track.get("height") or 0)
    seen = [i for i, row in enumerate(rows) if row and row.get("marks")]
    largest = min(width, height) // CROP_GRID * CROP_GRID
    if not seen or largest < CROP_GRID:
        return None
    face_height = float(np.median([rows[i]["box"][3] - rows[i]["box"][1] for i in seen]))
    side = int(CROP_FACE_RATIO * face_height / CROP_GRID + 0.5) * CROP_GRID
    side = int(min(max(side, CROP_GRID), largest))

    found = np.array([np.mean(np.asarray(rows[i]["marks"], np.float64), axis=0) for i in seen])
    every = np.arange(len(rows))
    centers = np.stack([np.interp(every, seen, found[:, axis]) for axis in (0, 1)], axis=1)
    centers = gaussian_filter1d(centers, CENTER_SIGMA_FRAMES, axis=0, mode="nearest")
    boxes = [[int(round(float(np.clip(cx - side / 2, 0, width - side)))),
              int(round(float(np.clip(cy - side / 2, 0, height - side)))), side, side] for cx, cy in centers]
    return {"side": side, "pass_px": int(pass_px), "frames": len(rows), "face_frames": len(seen), "boxes": boxes}


def cut_crop(frame, box, pass_px: int = PASS_PX):
    """The box of a frame, enlarged to the size the pass works at."""
    import cv2
    x, y, side = int(box[0]), int(box[1]), int(box[2])
    return cv2.resize(frame[y:y + side, x:x + side], (pass_px, pass_px), interpolation=cv2.INTER_LANCZOS4)


def to_crop(points, box, pass_px: int = PASS_PX):
    """Points in the frame's pixels, in the pixels of that frame's crop."""
    import numpy as np
    return (np.asarray(points, np.float32) - np.float32([box[0], box[1]])) * (pass_px / float(box[2]))


def paste_mask(pass_px: int = PASS_PX):
    """The mask a crop is pasted back through: float32, 1 where the crop replaces the footage."""
    import cv2
    import numpy as np
    mask = np.zeros((pass_px, pass_px), np.float32)
    center = tuple(int(round(v * pass_px)) for v in ELLIPSE_MASK["center"])
    axes = tuple(max(1, int(round(v * pass_px))) for v in ELLIPSE_MASK["axes"])
    cv2.ellipse(mask, center, axes, 0, 0, 360, 1.0, -1)
    return cv2.GaussianBlur(mask, (0, 0), ELLIPSE_MASK["feather_sigma"] * pass_px)


def _filled(points, shape):
    import cv2
    import numpy as np
    out = np.zeros(shape, np.uint8)
    cv2.fillPoly(out, [np.round(np.asarray(points, np.float32)).astype(np.int32)], 1)
    return out


def _disc(reference_px: float, scale: float):
    """An elliptical kernel ``reference_px`` across at 480, never smaller than 3 px."""
    import cv2
    size = max(3, int(round(reference_px * scale)) | 1)
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))


def zones(mask, marks_source=None, marks_result=None) -> Dict[str, object]:
    """Boolean masks, at the mask's size, of the parts of a crop the meters read.

    Marks are 106 points in the crop's pixels: the untouched footage's and the
    repainted crop's. With one set, it stands for both sides. With none, only
    ``ring`` is returned, as a fixed zone on the chin.

    ring         skin inside the paste, clear of the lips on either side
    rest         face outside the paste, below the eyes: the same pixels before and after
    lips_source, lips_result   each side's lips, without the inside of the mouth
    inner        the inside of the result's mouth, empty when it is closed
    mouth        everything either side's lips enclose
    """
    import cv2
    import numpy as np

    mask = np.asarray(mask)
    size = mask.shape[0]
    rows = np.arange(size)[:, None]
    inside = mask > _RING_MASK_LEVEL
    if marks_source is None:
        return {"ring": inside & (rows > _CHIN_ROW * size)}

    source = np.asarray(marks_source, np.float32)
    result = source if marks_result is None else np.asarray(marks_result, np.float32)
    scale = size / _REFERENCE_PX
    outer, inner = list(OUTER), list(INNER)

    hull = _filled(cv2.convexHull(source)[:, 0], mask.shape).astype(bool)
    outer_source, outer_result = _filled(source[outer], mask.shape), _filled(result[outer], mask.shape)
    mouth = (outer_source | outer_result).astype(bool)
    clear = cv2.dilate(mouth.astype(np.uint8), _disc(_RING_CLEAR_PX, scale)).astype(bool)
    grow = _disc(_LIP_GROW_PX, scale)

    def lips(outline, points):
        return cv2.dilate(outline, grow).astype(bool) & ~_filled(points[inner], mask.shape).astype(bool)

    below_eyes = rows > np.percentile(source[72:106, 1], _REST_BROW_PERCENTILE)
    return {
        "ring": inside & hull & ~clear,
        "rest": hull & (mask < _REST_MASK_LEVEL) & below_eyes,
        "lips_source": lips(outer_source, source),
        "lips_result": lips(outer_result, result),
        "inner": cv2.erode(_filled(result[inner], mask.shape), _disc(_INNER_SHRINK_PX, scale)).astype(bool),
        "mouth": mouth,
    }


def _face_width(marks) -> float:
    outline = marks[:33, 0]
    return float(outline.max() - outline.min())


def opening(marks) -> Optional[float]:
    """The gap between the inner-lip midpoints over the face's width, or None for a face with no width."""
    import numpy as np
    marks = np.asarray(marks, np.float32)
    width = _face_width(marks)
    return float(np.linalg.norm(marks[60] - marks[62])) / width if width > 0 else None


def mouth_width(marks) -> Optional[float]:
    """The distance between the mouth's corners over the face's width, or None for a face with no width."""
    import numpy as np
    marks = np.asarray(marks, np.float32)
    width = _face_width(marks)
    return float(np.linalg.norm(marks[52] - marks[61])) / width if width > 0 else None
