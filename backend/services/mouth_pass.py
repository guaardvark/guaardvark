"""The mouth pass over footage that already exists: where the face is cut out, and where it goes back.

A mouth pass repaints the mouth of a clip that is already rendered, on a square
crop that follows the face, and pastes the crop back through a feathered mask.
This module holds the geometry both the pass and the meters that judge it read,
all on the CPU, from a face track (``face_track/1``, written by
lip_sync_worker.py's track job):

crop_plan         one square box per frame, on one of two anchors. "face" follows
                  the smoothed center of the face's marks. "mouth" follows the
                  smoothed center of the mouth, keeps each frame's own mouth
                  near the mask's spot in the box, and gives the place the
                  mask goes on every frame.
cut_crop, to_crop a frame, and points on it, brought into the crop's pixels.
paste_mask        the feathered mask the crop is pasted back through, at the
                  ellipse's own spot or centered where a frame's mouth is.
zones             the parts of a crop the meters read: skin inside the paste,
                  untouched face outside it, the lips and the inside of the mouth.
opening, mouth_width  how far the lips are apart and how wide they are, over
                  the face's width.

phonemes, cue_track  the words of a line turned into one mouth shape per frame: phonemes
                  for the written words, the events that place the ten shapes, and
                  the timing rules that settle them on the take's frames.

shape_prompt, paint_mask, shape_check, shape_table  the ten painted shapes as data: the words
                  and the mask each is painted with, the lip checks a painted one must pass
                  before it is used, and the neighbor a cue shows when it did not.
change_area, paint_reach, pull_lips_to_still, key_frames  the area a painted shape may claim
                  over footage, where its own paint is, its lips at the still's own color, and
                  the frames a set can be painted from.
skin_to_still, face_limit  a shape's skin at the still's tone, and the part of a frame's crop
                  that is its own lower face.
shape_weights, composite_frame, add_grain  one frame of the pass: how much of each painted shape
                  its cue shows, those shapes fitted onto the frame's crop in the frame's own light,
                  and the grain that gives them the footage's fine detail.
load_shapes, paste, painted_frames, paint_take  the pass over a video: a kept set of painted
                  shapes read back, each frame of the chosen stretches composited and pasted
                  into its box, and the result written with one encode beside the mask it was
                  pasted through.

It holds nothing of a take or a project, so any page that has a clip and a track
can use it. It reads and writes video through long_take_seams, imported inside
the functions that do.
"""

from __future__ import annotations

import bisect
import functools
import hashlib
import json
import os
import subprocess
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

import numpy as np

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
# Both lip outlines, as a range of mark numbers: their mean is the mouth's center.
_MOUTH_MARKS = (52, 72)

# The trial's mask, the only shape measured, as fractions of the crop's side: a
# feather of sigma 22 at 480 passed the seam meter and sigma 6 failed it. The
# shape is fixed; where it sits is each frame's own mouth (a mouth-anchored
# plan's "mask_centers"), and "center" is the spot a box is laid out to put the
# mouth on, used as it is only when no center is given.
ELLIPSE_MASK = {"center": (240 / 480, 318 / 480), "axes": (100 / 480, 70 / 480), "feather_sigma": 22 / 480}
# How far, as a share of the crop's side, a frame's mouth may sit from the
# mask's spot before the box is moved after it. Measured on one 241-frame walk
# with a 160 px box: the smoothed center lagged the mouth by a median 15 px and
# up to 65 px at 480, and with the mask 24 px off its spot its weight on the
# crop's border stays under 0.002.
MASK_SLACK = 24 / 480

# Zone sizes in pixels of a 480 px crop, from the measuring prototypes.
_REFERENCE_PX = 480
_RING_MASK_LEVEL = 0.6      # skin counts as inside the paste above this
_REST_MASK_LEVEL = 0.02     # and as untouched below this
_RING_CLEAR_PX = 25         # the skin ring keeps this far from either mouth
_LIP_GROW_PX = 7            # lips reach this far past the outer outline
_INNER_SHRINK_PX = 5        # the inside of the mouth stops this short of the lips
_CHIN_ROW = 0.7625          # with no marks, skin is read below this row (122 of 160)
_REST_BROW_PERCENTILE = 55  # the untouched zone starts below the eyes


def crop_plan(track: dict, *, pass_px: int = PASS_PX, anchor: str = "face") -> Optional[dict]:
    """One square box per frame that follows the face, or None when no frame has one.

    The side is the same on every frame, so the crop does not zoom. Frames
    where no face was found take a center between their neighbors that have one.

    ``anchor="face"`` centers each box on the smoothed center of all the marks.
    ``anchor="mouth"`` puts the smoothed center of the mouth on the mask's spot
    in the box, then moves a box whose own mouth is more than ``MASK_SLACK`` of
    the side from that spot the least that brings it back, so smoothing cannot
    leave the box behind a head that moves. Its plan also carries
    ``mask_centers`` (per frame, the mouth's center in that frame's box, in
    pass pixels: where the paste mask goes) and ``edge_frames`` (frames where
    the frame's border held the box back so far that the mask placed on the
    mouth reaches the crop's border or lies off the crop).
    """
    import numpy as np
    from scipy.ndimage import gaussian_filter1d

    if anchor not in ("face", "mouth"):
        raise ValueError(f"crop_plan anchor must be 'face' or 'mouth', not {anchor!r}")
    rows = track.get("frames") or []
    width, height = int(track.get("width") or 0), int(track.get("height") or 0)
    seen = [i for i, row in enumerate(rows) if row and row.get("marks")]
    largest = min(width, height) // CROP_GRID * CROP_GRID
    if not seen or largest < CROP_GRID:
        return None
    face_height = float(np.median([rows[i]["box"][3] - rows[i]["box"][1] for i in seen]))
    side = int(CROP_FACE_RATIO * face_height / CROP_GRID + 0.5) * CROP_GRID
    side = int(min(max(side, CROP_GRID), largest))

    marks = slice(_MOUTH_MARKS[0], _MOUTH_MARKS[1]) if anchor == "mouth" else slice(None)
    found = np.array([np.mean(np.asarray(rows[i]["marks"], np.float64)[marks], axis=0) for i in seen])
    every = np.arange(len(rows))
    own = np.stack([np.interp(every, seen, found[:, axis]) for axis in (0, 1)], axis=1)
    centers = gaussian_filter1d(own, CENTER_SIGMA_FRAMES, axis=0, mode="nearest")
    plan = {"side": side, "pass_px": int(pass_px), "frames": len(rows), "face_frames": len(seen)}
    if anchor == "face":
        plan["boxes"] = [[int(round(float(np.clip(cx - side / 2, 0, width - side)))),
                          int(round(float(np.clip(cy - side / 2, 0, height - side)))), side, side]
                         for cx, cy in centers]
        return plan

    spot = np.asarray(ELLIPSE_MASK["center"], np.float64) * side
    corners = centers - spot
    off = own - corners - spot
    slack = MASK_SLACK * side
    corners = corners + off - np.clip(off, -slack, slack)
    corners = np.round(np.clip(corners, 0, [width - side, height - side]))
    mask_centers = (own - corners) * (pass_px / float(side))
    left, top, right, bottom = _mask_room(int(pass_px))
    placed = np.round(mask_centers)
    inside = (placed[:, 0] >= left) & (placed[:, 0] <= right) & (placed[:, 1] >= top) & (placed[:, 1] <= bottom)
    edge_frames = [int(i) for i in np.flatnonzero(~inside)]
    plan.update(anchor="mouth", boxes=[[int(x), int(y), side, side] for x, y in corners],
                mask_centers=[[round(float(x), 3), round(float(y), 3)] for x, y in mask_centers],
                edge_frames=edge_frames)
    return plan


def cut_crop(frame, box, pass_px: int = PASS_PX):
    """The box of a frame, enlarged to the size the pass works at."""
    import cv2
    x, y, side = int(box[0]), int(box[1]), int(box[2])
    return cv2.resize(frame[y:y + side, x:x + side], (pass_px, pass_px), interpolation=cv2.INTER_LANCZOS4)


def to_crop(points, box, pass_px: int = PASS_PX):
    """Points in the frame's pixels, in the pixels of that frame's crop."""
    import numpy as np
    return (np.asarray(points, np.float32) - np.float32([box[0], box[1]])) * (pass_px / float(box[2]))


def paste_mask(pass_px: int = PASS_PX, center: Optional[Sequence[float]] = None):
    """The mask a crop is pasted back through: float32, 1 where the crop replaces the footage.

    ``center`` (pass pixels, taken to the nearest pixel) is where the ellipse
    sits; None is the ellipse's own spot.
    """
    import cv2
    import numpy as np
    mask = np.zeros((pass_px, pass_px), np.float32)
    if center is None:
        center = tuple(v * pass_px for v in ELLIPSE_MASK["center"])
    center = tuple(int(round(float(v))) for v in center)
    axes = tuple(max(1, int(round(v * pass_px))) for v in ELLIPSE_MASK["axes"])
    cv2.ellipse(mask, center, axes, 0, 0, 360, 1.0, -1)
    return cv2.GaussianBlur(mask, (0, 0), ELLIPSE_MASK["feather_sigma"] * pass_px)


@functools.lru_cache(maxsize=8)
def _mask_room(pass_px: int):
    """Where the mask's center may sit with its weight on the crop's border at or under
    ``_REST_MASK_LEVEL``: (left, top, right, bottom) in pass pixels, inclusive.

    The weight on a border only grows as the center nears it, so each side is
    found by halving. A mask too large for the crop gives a range that holds
    no center.
    """
    middle = pass_px // 2

    def clear(x, y):
        mask = paste_mask(pass_px, (x, y))
        return max(mask[0].max(), mask[-1].max(), mask[:, 0].max(), mask[:, -1].max()) <= _REST_MASK_LEVEL

    if not clear(middle, middle):
        return (1, 1, 0, 0)

    def last_clear(place, toward):
        near, far = middle, toward      # near is clear, far is not
        while abs(far - near) > 1:
            half = (near + far) // 2
            near, far = (half, far) if clear(*place(half)) else (near, half)
        return near

    return (last_clear(lambda v: (v, middle), -1), last_clear(lambda v: (middle, v), -1),
            last_clear(lambda v: (v, middle), pass_px), last_clear(lambda v: (middle, v), pass_px))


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



# --- Phonemes for written words ---------------------------------------------------------------

STRESS_MARKS = "ˈˌ"
LETTER_VOWELS = {"a": "æ", "e": "ɛ", "i": "ɪ", "o": "ɔ", "u": "u"}
LETTER_CONSONANTS = {"c": "k", "q": "k", "x": "s", "r": "ɹ", "g": "ɡ", "j": "ʤ"}
PHONEME_TIMEOUT_S = 120

_NO_ENVIRONMENT = "The Audio Foundry environment is not installed, so mouth shapes are read from spelling."
_NO_PACKAGE = ("The Audio Foundry environment has no phoneme package (misaki), "
               "so mouth shapes are read from spelling.")
_NO_PACK = ("The English language pack (en_core_web_sm) is not installed in the Audio Foundry "
            "environment, so mouth shapes are read from spelling.")
_CHILD_FAILED = "The phoneme script did not finish, so mouth shapes are read from spelling."


def _fold(word: str) -> str:
    return "".join(ch for ch in str(word).lower() if ch.isalnum())


def letter_phonemes(word: str) -> list:
    """Phoneme symbols guessed from a word's spelling, one per sounded letter.

    This mis-shapes words whose spelling misleads ("Christmas" gets a t, "me" gets EH). It exists
    so an install without the Audio Foundry venv still gets closures and rough vowels: m, b, p,
    f, v and w keep their lip shapes, and the other consonants fall to the tongue and teeth
    classes of the shape table.
    """
    letters = [ch for ch in str(word).lower() if "a" <= ch <= "z"]
    if len(letters) > 2 and letters[-1] == "e" and letters[-2] not in "aeiouy":
        letters.pop()
    out = []
    for index, letter in enumerate(letters):
        if index and letter == letters[index - 1]:
            continue
        if letter == "y":
            out.append("ɪ" if index else "j")
        elif letter in LETTER_VOWELS:
            out.append(LETTER_VOWELS[letter])
        else:
            out.append(LETTER_CONSONANTS.get(letter, letter))
    return out


def _from_letters(lines: Sequence[str], reason: Optional[str]) -> dict:
    return {"source": "letters", "reason": reason,
            "lines": [{"line": line, "words": [[_fold(w), letter_phonemes(w)] for w in line.split() if _fold(w)]}
                      for line in lines]}


def _last_json(text: str) -> Optional[dict]:
    """The last JSON object printed, whatever a library printed before it."""
    for row in reversed((text or "").splitlines()):
        try:
            value = json.loads(row)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


def phonemes(lines: Sequence[str]) -> dict:
    """The phonemes of each written line's words: {"source": "misaki" | "letters", "reason",
    "lines": [{"line", "words": [[folded word, [symbols]], ...]}]}.

    misaki reads them when the Audio Foundry venv has it and its English pack; the script is not
    started without the pack, because misaki would download it. In every other case, and when
    the script fails, the words are read from their spelling and ``reason`` says why.
    """
    from backend.services import audio_foundry_models

    lines = [str(line) for line in lines]
    python = audio_foundry_models.plugin_venv_python()
    if python is None:
        return _from_letters(lines, _NO_ENVIRONMENT)
    if not audio_foundry_models.venv_has_package("misaki"):
        return _from_letters(lines, _NO_PACKAGE)
    if not audio_foundry_models.venv_has_package("en_core_web_sm"):
        return _from_letters(lines, _NO_PACK)
    script = audio_foundry_models.PLUGIN_DIR / "scripts" / "phonemes.py"
    try:
        child = subprocess.run(
            [str(python), "-I", str(script)], input=json.dumps({"lines": lines}),
            capture_output=True, text=True, encoding="utf-8", timeout=PHONEME_TIMEOUT_S,
            env={**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PYTHONIOENCODING": "utf-8"})
    except (OSError, subprocess.SubprocessError):
        return _from_letters(lines, _CHILD_FAILED)
    answer = _last_json(child.stdout)
    if not answer or answer.get("error") or child.returncode != 0:
        error = (answer or {}).get("error")
        return _from_letters(lines, f"{str(error).rstrip('.')}, so mouth shapes are read from spelling."
                             if error else _CHILD_FAILED)
    rows = answer.get("lines")
    if not isinstance(rows, list) or len(rows) != len(lines):
        return _from_letters(lines, _CHILD_FAILED)
    out = []
    for line, row in zip(lines, rows):
        words = []
        for text, symbols in (row or {}).get("tokens") or []:
            if not any(ch.isalpha() for ch in str(text)):
                continue
            if symbols is None:
                words.append([_fold(text), letter_phonemes(text)])
            else:
                words.append([_fold(text), [s for s in str(symbols) if s not in STRESS_MARKS and not s.isspace()]])
        out.append({"line": line, "words": words})
    return {"source": "misaki", "reason": None, "lines": out}


# --- Mouth shapes and the raw events that place them ------------------------------------------

# REST is the footage as shot; the other ten are painted. The symbols are the ones misaki writes.
SHAPES = ("REST", "BREATH", "MBP", "FV", "TEETH", "EE", "EH", "AH", "OH", "OO", "SH")
VOWELS = ("AH", "EH", "EE", "OH", "OO")

VOWEL_SHAPES = {
    "ɑ": "AH", "æ": "AH",                                   # AH: father, cat (tall open jaw)
    "ʌ": "EH", "ə": "EH", "ᵊ": "EH", "ɛ": "EH", "ɜ": "EH",  # EH: cup, about, bed, bird (medium open, relaxed)
    "ɪ": "EE", "i": "EE",                                   # EE: sit, see (lips spread, small opening)
    "ɔ": "OH",                                              # OH: law (rounded oval)
    "ʊ": "OO", "u": "OO",                                   # OO: book, moon (small pucker)
}
# A diphthong is two shapes, the first held and the second closing the vowel.
DIPHTHONGS = {
    "A": ("EH", "EE"),  # day
    "I": ("AH", "EE"),  # my
    "W": ("AH", "OO"),  # now
    "O": ("OH", "OO"),  # go
    "Y": ("OH", "EE"),  # boy
}
CONSONANT_SHAPES = {
    "m": "MBP", "b": "MBP", "p": "MBP",                         # MBP: lips pressed together
    "f": "FV", "v": "FV",                                       # FV: lower lip under the upper teeth
    "w": "OO",                                                  # w is the OO pucker
    "ʃ": "SH", "ʒ": "SH", "ʧ": "SH", "ʤ": "SH", "ɹ": "SH",      # SH: she, vision, church, judge, red (lips pushed forward)
    # TEETH: s and z, and the tongue and throat sounds (t d k g n ng l th h y, the flap) that have
    # no lip shape of their own.
    **{symbol: "TEETH" for symbol in "tdszkɡgnŋlθðhjTɾ"},
}
# The spelled letters that can carry each consonant. A vowel takes the next vowel letter.
PHONEME_LETTERS = {"m": "m", "b": "b", "p": "p", "f": "fp", "v": "vf", "w": "wo", "ʃ": "sct", "ʒ": "sgz",
                   "ʧ": "ct", "ʤ": "jgd", "ɹ": "r", "t": "t", "d": "dt", "s": "sc", "z": "zs", "k": "kcq",
                   "ɡ": "g", "g": "g", "n": "n", "ŋ": "n", "l": "l", "θ": "t", "ð": "t", "h": "h", "j": "yu",
                   "T": "td", "ɾ": "td"}
VOWEL_LETTERS = "aeiouy"

LOUD_RATE = 16000
LOUD_FRAME = 640
LOUD_HOP = 160  # 10 ms

# Provisional: these are the values the first cue tracks were made with on one sung take; none
# has been judged on picture across voices yet.
GLIDE_SHARE = 0.25   # a diphthong's glide is the last quarter of the vowel,
GLIDE_MAX_S = 0.18   # and no longer than this, so a held note stays on its first shape
BREATH_S = 0.3       # the parted-lips breath before a phrase
REST_GAP_S = 0.06    # a silence longer than this between sounds closes the mouth
BREATH_GAP_S = 0.45  # a silence longer than this ends in a breath
QUIET_HOPS = 8       # 80 ms under the gate means the voice has stopped


def shape_of(phoneme: str):
    """The mouth shape of a phoneme symbol, or a diphthong's (first, glide) pair. A symbol the
    tables do not know reads as TEETH, the least committed open shape."""
    if phoneme in DIPHTHONGS:
        return DIPHTHONGS[phoneme]
    return VOWEL_SHAPES.get(phoneme) or CONSONANT_SHAPES.get(phoneme, "TEETH")


# --- The painted shapes -----------------------------------------------------------------------

PAINTED = SHAPES[1:]
# Part of a painted set's cache key, beside the words, masks and limits themselves (see
# shapes_key): raise it when the code that paints or checks a shape changes what a set holds.
SHAPE_SET_VERSION = 2
# The pass as a whole: raise it when the composite, the paste or the verdict changes what a take
# gets, so a stitch whose mouths an older pass painted (or gave up on) is made again by a finish.
PASS_VERSION = 2
# The side a shape is painted at: the size the painter trial ran at.
PAINT_PX = 960

# The masks a shape is painted through, in widths of the key frame's mouth (the x-extent of both
# lip outlines): half-axes across and down, the Gaussian feather, and how far below the mouth's
# center the ellipse sits. On the trial's face (a mouth 207 px wide at 960) "wide" was a 370 by
# 330 px ellipse with an 18 px feather over mouth and chin, and "tight" a 250 by 190 px ellipse
# with a 12 px feather on the mouth. "medium" lies between them and has not been painted
# through yet: provisional.
PAINT_MASKS = {
    "wide": {"axes": (0.89, 0.80), "feather": 0.087, "drop": 0.10},
    "medium": {"axes": (0.74, 0.60), "feather": 0.07, "drop": 0.075},
    "tight": {"axes": (0.60, 0.46), "feather": 0.058, "drop": 0.0},
}
# The mask each shape is painted through. Through the wide mask OO, SH and OH were painted
# below and beside the mouth's place and turned toward profile; through the tight one they
# stayed on the face and came out small. TEETH and EE never passed through the wide mask on
# one face, six seeds each: the mouth moved, or opened 0.119 and 0.142 of the face's width
# against a limit of 0.085. TEETH is therefore painted tight; EE, which must come out wider
# than the closed mouth, through the medium mask. Provisional: neither has been painted so yet.
SHAPE_MASKS: Dict[str, str] = {"BREATH": "wide", "MBP": "wide", "FV": "tight", "EH": "wide", "AH": "wide",
                               "EE": "medium", "TEETH": "tight", "OH": "tight", "OO": "tight", "SH": "tight"}
TIGHT_SHAPES = tuple(shape for shape in PAINTED if SHAPE_MASKS[shape] == "tight")

SHAPE_WORDS: Dict[str, str] = {
    "BREATH": "the lips are relaxed and slightly parted with a thin dark gap between them, as if breathing in quietly.",
    # Painted only when the key frame's mouth is not closed: a closed mouth in the footage is the closure.
    "MBP": "the lips are closed and pressed lightly together, as when humming the sound M.",
    "FV": "the mouth is nearly closed, the lower lip drawn in a little to touch the edge of the upper front teeth, as when saying the sound F.",
    "TEETH": "the lips are slightly parted and the upper and lower teeth are almost touching, both rows just visible, as when saying the sound S.",
    "EE": "the mouth is gently spread in the vowel EE, lips stretched a little sideways, a narrow opening, the edge of the upper teeth just showing.",
    "EH": "the mouth is open a medium amount for the vowel EH as in bed, jaw dropped a little, lips relaxed, upper teeth just visible.",
    "AH": "the mouth is open for the sung vowel AH, jaw dropped a moderate amount, both lips clearly visible around a soft oval opening, upper teeth just visible.",
    "OH": "the lips are softly rounded into a small oval for the vowel OH, jaw dropped a little, the opening dark.",
    "OO": "the lips are pushed forward and rounded into a small circle for the vowel OO as in moon, with a small dark opening.",
    "SH": "the lips are pushed slightly forward and parted, teeth close together and just visible, as when saying the sound SH.",
}
SCENE_FALLBACK = "Close-up photograph of a person's face"

# What a cue shows when its own shape could not be used, nearest first. Provisional: chosen by
# eye from the trial's pictures, not measured. A shape with no usable neighbor shows REST.
SHAPE_NEIGHBORS: Dict[str, Tuple[str, ...]] = {
    "AH": ("EH",), "EH": ("AH", "EE"), "EE": ("EH", "TEETH"), "OH": ("OO", "EH"), "OO": ("OH", "SH"),
    "SH": ("OO", "TEETH"), "TEETH": ("EE", "BREATH"), "FV": ("TEETH", "BREATH"), "BREATH": (), "MBP": (),
}

# When a painted shape may be used. Every number is provisional: set against one painter trial
# on one face, where five shapes were natural on the first seed and three kinds of failure were
# seen (a mouth painted below and beside its place and turned toward profile, a mouth in place
# that was not rounded, and an open mouth that was a dark box with no upper lip).
OUTSIDE_PAINT_MAX = 2          # levels a painted picture may differ from the key crop outside its mask
_OUTSIDE_MASK_LEVEL = 0.01     # the mask counts as outside under this
MOUTH_SHIFT_MAX = 0.04         # lip center against the key's, over the face's width
MOUTH_TURN_MAX_DEG = 6.0       # the line between the mouth's corners against the key's
LIP_WIDTH_RANGE = (0.6, 1.5)   # corner-to-corner width over the key's: an outline that is there
# Openings are gains over the key's, over the face's width; widths are over the key's mouth
# width; dark_max and teeth_min are shares of the inside of the mouth.
#
# opening_max keeps a shape no bigger than a softly sung line shows; closed_max is the most a
# closure may open. The opening_max values are provisional, set from one painted set on one
# face: AH read 0.195 as a full yawn and TEETH 0.096 with oversized teeth, while the shapes that
# looked right read BREATH 0.065, EH 0.087, OH 0.068, OO 0.071, SH 0.061 and FV 0.077.
SHAPE_GEOMETRY: Dict[str, Dict[str, float]] = {
    "AH": {"opening_min": 0.05, "opening_max": 0.15, "dark_max": 0.9},
    "EH": {"opening_min": 0.02, "opening_max": 0.11},
    "OH": {"opening_min": 0.02, "opening_max": 0.10, "width_max": 0.92},
    "OO": {"opening_max": 0.085, "width_max": 0.85},
    "SH": {"opening_max": 0.08, "width_max": 0.95},
    "EE": {"opening_max": 0.085, "width_min": 1.03},
    "TEETH": {"opening_max": 0.085, "teeth_min": 0.05},
    "FV": {"opening_max": 0.085},
    "BREATH": {"opening_max": 0.075},
    "MBP": {"closed_max": 0.02},
}

# The area a shape may claim, in pixels of a 960 px picture. The feather is the blur's sigma: 40
# is 20 at the pass's size, where the paste's own ellipse passed the seam meter with 22 and
# failed it with 6. A feather that wide does not always fit: on one take of three clips (a
# 160 px face box) the paint through the wide mask ends 186 px above the key crop's lower
# border and the mouth of a later frame sat up to 82 px lower than the key's, so a fixed 40
# put 21 of 241 frames over their crop's border. The feather is therefore cut to the room there
# is (_area_room): 38 for the wide mask on that take, 40 for the tight one, no frame at the
# border (0.008 at most, against EDGE_ALPHA). Against a sigma of 14 the take's report read a
# seam step of 2.08 mean and 3.73 at the 95th percentile (2.16 and 3.88), skin dE at the 95th
# percentile 2.50 (3.84) and lip chroma gain 2.93 (3.08). Its seam line is 2.0: what is left is
# worst where the head has turned from the key crop's pose. Provisional: one take, one face.
_CHANGE_LEVELS = 10
_CHANGE_GROW_PX = 20           # the paint's own pixels are grown by up to this before the blur
_CHANGE_BLUR_SIGMA = 40.0
_CHANGE_MIN_SIGMA = 14.0       # the feather is never cut under this, whatever the room
# Sigmas from the half-weight line of a blurred edge out to EDGE_ALPHA, the weight a frame may
# carry on its crop's border, and in to the same distance from full weight.
_EDGE_SIGMAS = 2.054
# How much larger than in the key crop a later frame's face may be fitted. The crop's side is
# the same on every frame, so a face that nears the camera grows in it: 1.08 at most on the
# take above, whose camera pulled back 0.5 percent a frame.
_FIT_ROOM = 1.1
# Where a shape's paint is, for the lip pull, in pixels of a 960 px picture: what differs from
# the key crop, grown and blurred as the trial did it. The pull reads the paint's lip color
# inside it, so it does not follow the area's feather.
_REACH_GROW_PX = 41
_REACH_BLUR_SIGMA = 14.0
# The lip pull, as the trial ran it: skin is read in a band this far around the lips at 960, a
# pixel counts as lip from 2 a* above the skin and fully at 8, and lightness moves 0.7 as far as
# color.
_LIP_BAND_PX = (15, 61)
_LIP_A_ABOVE_SKIN = 2.0
_LIP_A_SPAN = 6.0
_LIP_MIN_WEIGHT = 50.0
_LIP_L_SHARE = 0.7


def _mouth_marks(marks):
    return np.asarray(marks, np.float32)[_MOUTH_MARKS[0]:_MOUTH_MARKS[1]]


def _scaled_odd(reference_px: float, side: int) -> int:
    """A kernel size given at 960, at a picture ``side`` px across: odd, at least 3."""
    return max(3, int(round(reference_px * side / PAINT_PX)) | 1)


def paint_mask(marks, shape: str, px: int = PAINT_PX):
    """The mask ``shape`` is painted through: float32 at ``px``, 1 where the painter may paint.

    ``marks`` are the key crop's 106 points in its pixels at ``px``. The ellipse is sized from
    the mouth's width, so the same face gives the same mask at any ``px``.
    """
    import cv2
    spec = PAINT_MASKS[SHAPE_MASKS[shape]]
    mouth = _mouth_marks(marks)
    width = float(np.ptp(mouth[:, 0]))
    cx, cy = (float(v) for v in mouth.mean(0))
    mask = np.zeros((px, px), np.float32)
    center = (int(round(cx)), int(round(cy + spec["drop"] * width)))
    axes = tuple(max(1, int(round(v * width))) for v in spec["axes"])
    cv2.ellipse(mask, center, axes, 0, 0, 360, 1.0, -1)
    return cv2.GaussianBlur(mask, (0, 0), max(0.5, spec["feather"] * width))


def shape_prompt(shape: str, scene: str = "") -> str:
    """The painter's prompt for a shape: the picture first, then the mouth."""
    scene = str(scene or "").strip().rstrip(".,;: ") or SCENE_FALLBACK
    # Said for every shape the wide mask let slide off the mouth's place.
    place = "The person faces the same way, the mouth centered under the nose. " if SHAPE_MASKS[shape] != "wide" else ""
    return f"{scene}, natural bare skin, natural unpainted lips. {place}The person is singing softly: {SHAPE_WORDS[shape]}"


def shape_table(passed: Iterable[str], *, closed_source: bool = False) -> Optional[Dict[str, str]]:
    """Every cue shape mapped to the painted shape to show for it, or to REST (the footage).

    ``passed`` are the painted shapes that may be used. A shape that is not among them shows its
    nearest neighbor that is. With ``closed_source`` the key frame's mouth is closed, so MBP is
    the footage whatever was painted. None when neither EH nor AH passed: without an open vowel
    there is no set worth showing.
    """
    usable = set(passed) & set(PAINTED)
    if not usable & {"EH", "AH"}:
        return None
    table = {"REST": "REST"}
    for shape in PAINTED:
        if shape == "MBP" and closed_source:
            table[shape] = "REST"
        elif shape in usable:
            table[shape] = shape
        else:
            table[shape] = next((other for other in SHAPE_NEIGHBORS[shape] if other in usable), "REST")
    return table


def outside_change(shape_image, key_image, mask) -> int:
    """The largest level difference between a painted picture and the key crop where the mask
    left the painter nothing to paint."""
    outside = np.asarray(mask) < _OUTSIDE_MASK_LEVEL
    if not outside.any():
        return 0
    difference = np.abs(np.asarray(shape_image).astype(np.int16) - np.asarray(key_image).astype(np.int16))
    return int(difference[outside].max())


def _corner_angle(mouth) -> float:
    across = mouth[61 - _MOUTH_MARKS[0]] - mouth[52 - _MOUTH_MARKS[0]]
    return float(np.degrees(np.arctan2(across[1], across[0])))


def _lip_gap(mouth) -> float:
    return float(np.linalg.norm(mouth[60 - _MOUTH_MARKS[0]] - mouth[62 - _MOUTH_MARKS[0]]))


def _corner_width(mouth) -> float:
    return float(np.linalg.norm(mouth[61 - _MOUTH_MARKS[0]] - mouth[52 - _MOUTH_MARKS[0]]))


def shape_check(shape: str, marks_shape, marks_key, inner: Optional[Mapping[str, Any]] = None,
                outside: int = 0) -> Dict[str, Any]:
    """Whether a painted shape may be used: ``{"ok", "why", "shift", "turn_deg", "opening", "width"}``.

    ``marks_shape`` are the painted crop's marks and ``marks_key`` the key crop's, in the same
    pixels. Only the lip marks of the painted crop are read, against the key's face width: the
    painter leaves everything outside its mask as it was, and a re-read may place the rest of the
    face a little differently. ``inner`` is what video_consistency_metrics.inner_mouth returned
    for the painted crop, ``outside`` what outside_change did. ``shift`` is the lip center's
    move over the face's width, ``turn_deg`` the turn of the line between the corners,
    ``opening`` the gain in lip gap over the face's width and ``width`` the corner-to-corner
    width over the key's. ``why`` names the first failure. A limit whose reading is missing is
    not judged.
    """
    out = {"ok": False, "why": None, "shift": None, "turn_deg": None, "opening": None, "width": None}

    def failed(why: str) -> Dict[str, Any]:
        out["why"] = why
        return out

    if outside > OUTSIDE_PAINT_MAX:
        return failed("the picture changed outside the mask")
    if marks_shape is None:
        return failed("the face was not found")
    key = np.asarray(marks_key, np.float32)
    key_mouth, mouth = _mouth_marks(key), _mouth_marks(marks_shape)
    face, key_width = _face_width(key), _corner_width(key_mouth)
    if face <= 0 or key_width <= 0 or len(mouth) != _MOUTH_MARKS[1] - _MOUTH_MARKS[0]:
        return failed("the face was not found")
    turn = (_corner_angle(mouth) - _corner_angle(key_mouth) + 180.0) % 360.0 - 180.0
    # Judged as rounded, so a reading on a limit does not fall either way with float noise.
    shift = round(float(np.linalg.norm(mouth.mean(0) - key_mouth.mean(0))) / face, 4)
    turn = round(abs(turn), 2)
    opening = round((_lip_gap(mouth) - _lip_gap(key_mouth)) / face, 4)
    width = round(_corner_width(mouth) / key_width, 4)
    out.update(shift=shift, turn_deg=turn, opening=opening, width=width)

    limits = SHAPE_GEOMETRY.get(shape, {})
    inner = inner or {}
    dark, teeth = inner.get("dark_frac"), inner.get("teeth_frac")
    if shift > MOUTH_SHIFT_MAX:
        return failed("the mouth moved")
    if turn > MOUTH_TURN_MAX_DEG:
        return failed("the mouth turned")
    if not LIP_WIDTH_RANGE[0] <= width <= LIP_WIDTH_RANGE[1]:
        return failed("the lips are missing")
    if "opening_min" in limits and opening < limits["opening_min"]:
        return failed("the mouth did not open")
    if "opening_max" in limits and opening > limits["opening_max"]:
        return failed("the mouth is open too far")
    if "closed_max" in limits and opening > limits["closed_max"]:
        return failed("the lips did not close")
    if "width_max" in limits and width > limits["width_max"]:
        return failed("the mouth is not rounded")
    if "width_min" in limits and width < limits["width_min"]:
        return failed("the mouth is not spread")
    if "dark_max" in limits and dark is not None and dark > limits["dark_max"]:
        return failed("the mouth is a dark hole")
    if "teeth_min" in limits and teeth is not None and teeth < limits["teeth_min"]:
        return failed("no teeth show")
    out["ok"] = True
    return out


def tallest(openings: Mapping[str, float]) -> List[str]:
    """The shapes a set's own order rules out: AH, when it opens less than EH or OH did."""
    ah = openings.get("AH")
    if ah is None:
        return []
    return ["AH"] if any(openings.get(other) is not None and ah < openings[other] for other in ("EH", "OH")) else []


def _area_room(mask, center) -> float:
    """How far, in pixels of the picture, an area may reach past ``mask`` (boolean, with
    ``center`` the mouth in it) before it would touch the border of some frame's crop.

    A frame's mouth sits within MASK_SLACK of the mask's spot (crop_plan), not where the key
    crop's does, and its face may be _FIT_ROOM times the key's size; the answer is the least
    room left on any side in the worst of those cases, never under zero.
    """
    side = int(mask.shape[0])
    ys, xs = np.nonzero(mask)
    spot = np.asarray(ELLIPSE_MASK["center"], np.float64) * side
    slack = MASK_SLACK * side
    cx, cy = float(center[0]), float(center[1])
    rooms = (spot[0] - slack - _FIT_ROOM * (cx - float(xs.min())),
             side - 1 - spot[0] - slack - _FIT_ROOM * (float(xs.max()) - cx),
             spot[1] - slack - _FIT_ROOM * (cy - float(ys.min())),
             side - 1 - spot[1] - slack - _FIT_ROOM * (float(ys.max()) - cy))
    return max(0.0, min(rooms) / _FIT_ROOM)


def change_area(shape_image, key_image, key_marks=None):
    """Where a painted shape's paint may be laid over footage, as a float32 mask. All zero for a
    picture that did not change.

    The area is what differs from the key crop, grown a little and feathered with a blur of
    _CHANGE_BLUR_SIGMA. With ``key_marks`` (the key crop's 106 points in its pixels) the key's
    own lips are inside it at full weight too: a rounded shape is narrower than the closed
    mouth it replaces, whose corners would show beside it. Where the picture has no room for
    all of that on the frames it will be laid on (_area_room), the growth goes first and then
    the feather, down to _CHANGE_MIN_SIGMA; past that, frames whose area reaches their crop's
    border are left as shot (painted_frames). Without marks the mouth is taken to be at the
    middle of what changed, and all of that is kept at full weight where there is room.
    """
    return _change_area(shape_image, key_image, key_marks)[0]


def _change_area(shape_image, key_image, key_marks=None):
    import cv2
    key_image = np.asarray(key_image)
    side = int(key_image.shape[0])
    scale = side / PAINT_PX
    changed = cv2.absdiff(np.asarray(shape_image), key_image).max(axis=2) > _CHANGE_LEVELS
    most = _CHANGE_BLUR_SIGMA * scale
    if not changed.any():
        return np.zeros(changed.shape, np.float32), most
    lips = None
    if key_marks is not None:
        marks = np.asarray(key_marks, np.float32)
        center = _mouth_marks(marks).mean(0)
        lips = _filled(marks[list(OUTER)], changed.shape).astype(bool)
    else:
        ys, xs = np.nonzero(changed)
        center = ((float(xs.min()) + float(xs.max())) / 2, (float(ys.min()) + float(ys.max())) / 2)

    def grown(mask, by: float):
        size = 2 * int(round(by)) + 1
        if size < 3:
            return mask
        return cv2.dilate(mask.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))).astype(bool)

    room = _area_room(changed, center)
    sigma = float(np.clip(room / _EDGE_SIGMAS, _CHANGE_MIN_SIGMA * scale, most))
    reach = _EDGE_SIGMAS * sigma
    if lips is not None and lips.any():
        core = grown(changed, float(np.clip(room - reach, 0, _CHANGE_GROW_PX * scale)))
        core |= grown(lips, float(np.clip(_area_room(lips, center) - reach, 0, reach)))
    else:
        core = grown(changed, float(np.clip(room - reach, 0, reach)))
    return cv2.GaussianBlur(core.astype(np.float32), (0, 0), sigma), sigma


def paint_reach(shape_image, key_image):
    """Where a painted shape's own paint is, as a float32 mask: what pull_lips_to_still reads
    the paint's lips inside. All zero for a picture that did not change."""
    import cv2
    side = int(np.asarray(key_image).shape[0])
    changed = (cv2.absdiff(np.asarray(shape_image), np.asarray(key_image)).max(axis=2) > _CHANGE_LEVELS).astype(np.uint8)
    grow = _scaled_odd(_REACH_GROW_PX, side)
    grown = cv2.dilate(changed, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (grow, grow)))
    return cv2.GaussianBlur(grown.astype(np.float32), (0, 0), _REACH_BLUR_SIGMA * side / PAINT_PX)


def _lab(image):
    import cv2
    return cv2.cvtColor(np.asarray(image).astype(np.float32) / 255, cv2.COLOR_BGR2Lab)


def pull_lips_to_still(shape_image, key_image, key_marks, reach):
    """A painted shape with its lips brought to the color of the still's own lips, and the
    L*a*b* shift applied (None when the picture has too little lip to read and is returned as
    it came).

    The painter makes lips pinker than the footage's. This is done once per shape, at paint
    time, against the key crop the shape was painted from: the still's lip color is the mean
    inside its outer lip outline, skin is the median a* in a band around the lips, and a pixel
    moves by how lip-colored it is inside ``reach`` (paint_reach's mask). Pixels that are not
    lip-colored are returned untouched.
    """
    import cv2
    shape_image, key_image = np.asarray(shape_image), np.asarray(key_image)
    side = int(key_image.shape[0])
    still = _lab(key_image)
    lips = _filled(np.asarray(key_marks, np.float32)[list(OUTER)], key_image.shape[:2])
    near, far = (np.ones((_scaled_odd(px, side),) * 2, np.uint8) for px in _LIP_BAND_PX)
    band = cv2.dilate(lips, far).astype(bool) & ~cv2.dilate(lips, near).astype(bool)
    if not lips.any() or not band.any():
        return shape_image, None
    skin_a = float(np.median(still[..., 1][band]))
    target = still[lips.astype(bool)].mean(0)
    painted = _lab(shape_image)
    likeness = (np.clip((painted[..., 1] - skin_a - _LIP_A_ABOVE_SKIN) / _LIP_A_SPAN, 0, 1)
                * np.clip(2 * np.asarray(reach, np.float32), 0, 1))
    weight = float(likeness.sum())
    if weight <= _LIP_MIN_WEIGHT:
        return shape_image, None
    shift = target - (painted * likeness[..., None]).sum((0, 1)) / weight
    moved = painted + likeness[..., None] * shift * np.float32([_LIP_L_SHARE, 1, 1])
    pulled = np.clip(cv2.cvtColor(moved.astype(np.float32), cv2.COLOR_Lab2BGR) * 255, 0, 255).astype(np.uint8)
    # The trip through L*a*b* can move a pixel a level; one that is not lip-colored keeps its own.
    pulled = np.where(likeness[..., None] > 0, pulled, shape_image)
    return pulled, [round(float(v), 2) for v in shift]


def skin_to_still(shape_image, key_image, key_marks):
    """A painted shape with the slow color of its skin brought to the still's, and where that
    skin is (float32, 0 to 1).

    The painter repaints the skin inside its mask a little off the still's tone, and the frame's
    light (frame_light) is the frame against the still, so that drift stayed in every frame
    the shape was laid on. Here the L*a*b* difference to the key crop, blurred at LIGHT_SIGMA,
    is added back where it is small (SKIN_DRIFT_DE: tone, not the shape itself) and away from
    the key's lips, which the lip pull has already set. ``key_marks`` are the key crop's 106
    points in the picture's pixels.
    """
    import cv2
    shape_image, key_image = np.asarray(shape_image), np.asarray(key_image)
    side = int(key_image.shape[0])
    sigma = LIGHT_SIGMA * side
    painted = _lab(shape_image)
    apart = _lab(key_image) - painted
    low, high = SKIN_DRIFT_DE
    drift = np.linalg.norm(cv2.GaussianBlur(apart, (0, 0), sigma), axis=2)
    skin = np.clip((high - drift) / (high - low), 0, 1).astype(np.float32)
    reach = 2 * int(round(2 * sigma)) + 1
    lips = cv2.dilate(_filled(np.asarray(key_marks, np.float32)[list(OUTER)], skin.shape),
                      cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (reach, reach)))
    skin = cv2.GaussianBlur(skin * (1 - lips), (0, 0), sigma / 2)
    if float(skin.max()) <= 0:
        return shape_image, skin
    # The difference over skin alone: an opened mouth beside it is not averaged in.
    slow = cv2.GaussianBlur(apart * skin[..., None], (0, 0), sigma) / np.maximum(cv2.GaussianBlur(skin, (0, 0), sigma), 1e-3)[..., None]
    moved = painted + slow * skin[..., None]
    out = np.clip(cv2.cvtColor(moved.astype(np.float32), cv2.COLOR_Lab2BGR) * 255 + 0.5, 0, 255).astype(np.uint8)
    return np.where(skin[..., None] > 0, out, shape_image), skin


def key_frames(track: dict, first: int = 0, end: Optional[int] = None, count: int = 12) -> List[int]:
    """Frames of ``[first, end)`` a set of shapes can be painted from, best first, at most ``count``.

    Only frames with a face. Closed mouths come first (an opening at or under the range's
    median), then the most frontal: how far the mouth's center sits from the middle of the face
    outline, over half the outline's width, plus the tilt of the line between the mouth's
    corners over 90 degrees. Ties go to the earlier frame.
    """
    rows = track.get("frames") or []
    end = len(rows) if end is None else min(int(end), len(rows))
    read = []
    for index in range(max(0, int(first)), end):
        row = rows[index]
        if not row or not row.get("marks"):
            continue
        marks = np.asarray(row["marks"], np.float32)
        gap = opening(marks)
        if gap is None:
            continue
        mouth, outline = _mouth_marks(marks), marks[:33, 0]
        off = abs(float(mouth[:, 0].mean()) - float(outline.max() + outline.min()) / 2) / (_face_width(marks) / 2)
        tilt = abs((_corner_angle(mouth) + 90.0) % 180.0 - 90.0) / 90.0
        read.append((index, gap, round(off + tilt, 3)))
    if not read:
        return []
    median = float(np.median([gap for _, gap, _ in read]))
    read.sort(key=lambda row: (row[1] > median, row[2], row[0]))
    return [index for index, _, _ in read[:max(0, int(count))]]


def shapes_key(crop_sha256: str, painter: str, prompt_sha256: str, lora_ids: Sequence[str] = ()) -> str:
    """The name a painted set is kept under: 16 hex characters over the key crop, the painter,
    the prompt, the LoRAs in the order they are applied, the shape set's version, and what a set
    is painted, judged and laid by: every shape's words, the masks, the limits and the numbers
    its areas are cut with. A set kept under other words, limits or areas is therefore not read
    back; it is painted again."""
    recipe = [SHAPE_WORDS, PAINT_MASKS, SHAPE_MASKS, SHAPE_GEOMETRY, OUTSIDE_PAINT_MAX, MOUTH_SHIFT_MAX,
              MOUTH_TURN_MAX_DEG, LIP_WIDTH_RANGE,
              [_CHANGE_LEVELS, _CHANGE_GROW_PX, _CHANGE_BLUR_SIGMA, _CHANGE_MIN_SIGMA, _EDGE_SIGMAS, _FIT_ROOM, MASK_SLACK]]
    told = json.dumps([SHAPE_SET_VERSION, str(crop_sha256), str(painter), str(prompt_sha256),
                       [str(lora) for lora in lora_ids], recipe], sort_keys=True)
    return hashlib.sha256(told.encode("utf-8")).hexdigest()[:16]


def loudness_db(samples) -> np.ndarray:
    """Loudness of mono samples at LOUD_RATE, in dB, one value per LOUD_HOP."""
    import librosa
    rms = librosa.feature.rms(y=np.asarray(samples, dtype=np.float32), frame_length=LOUD_FRAME, hop_length=LOUD_HOP)[0]
    return 20 * np.log10(rms + 1e-6)


def voice_gate(db) -> float:
    """The loudness above which the voice counts as sounding: 35 percent of the way from the
    quiet floor of the curve to its loud top."""
    db = np.asarray(db, dtype=float)
    if not db.size:
        return 0.0
    heard = db[db > -80]
    floor = np.percentile(heard if heard.size else db, 10)
    return float(floor + 0.35 * (np.percentile(db, 95) - floor))


def _voice_end(db, gate: float, after: float, limit: float) -> float:
    """Where the voice stops between ``after`` and ``limit``: the start of the first QUIET_HOPS
    hops in a row under the gate. ``limit`` when it never stops, or the end of the curve."""
    hop = LOUD_HOP / LOUD_RATE
    quiet = 0
    for k in range(int(after * LOUD_RATE / LOUD_HOP), min(int(limit * LOUD_RATE / LOUD_HOP), len(db))):
        quiet = quiet + 1 if db[k] < gate else 0
        if quiet >= QUIET_HOPS:
            return (k - QUIET_HOPS + 1) * hop
    return min(limit, max(after, len(db) * hop))


def _place(letters: list, symbols: list) -> list:
    """[symbol, start or None, score] per phoneme, read off a word's timed letters in order: a
    consonant takes its own next letter, a vowel the next vowel letter, and a sound the spelling
    does not show takes none."""
    placed, cursor = [], 0
    for symbol in symbols:
        if symbol in VOWEL_SHAPES or symbol in DIPHTHONGS:
            carriers = VOWEL_LETTERS
        else:
            carriers = PHONEME_LETTERS.get(symbol, "")
        at = next((i for i in range(cursor, len(letters)) if letters[i][0] in carriers), None)
        if at is None:
            placed.append([symbol, None, 0.0])
            continue
        placed.append([symbol, float(letters[at][1]), float(letters[at][3])])
        cursor = at + 1
    return placed


def _line_phonemes(row: Optional[dict]):
    """A lookup that hands out a line's phoneme lists by folded word, in the order they were
    written, and falls back to spelling for a word the line does not have."""
    entries = list((row or {}).get("words") or [])
    cursor = 0

    def take(word: str) -> list:
        nonlocal cursor
        folded = _fold(word)
        for index in range(cursor, len(entries)):
            if entries[index][0] == folded:
                cursor = index + 1
                return list(entries[index][1] or [])
        return letter_phonemes(word)
    return take


def raw_events(lines: list, phones: list, db, gate: float, *, t0: float, t1: float) -> dict:
    """Timed words and their phonemes as mouth-shape events, before any timing rule.

    ``lines`` are aligned lines as music_video_lyrics.align_letters returns them, ``phones`` the
    ``lines`` of phonemes() for the same lines in the same order, ``db`` a loudness_db curve on
    the same clock and ``gate`` its voice_gate. Returns ``{"events": [[start_s, end_s, shape,
    phoneme, word, score], ...], "words": [{"word", "start", "voice_end", "score", "line",
    "first", "events": [first index, last index]}]}``.

    A phoneme starts at its letter (midway between its neighbors when the spelling has no letter
    for it) and runs to the next phoneme; the word's last runs until the voice stops, the next
    word starts or the line's span ends, whichever is first. A diphthong is two events. Events
    that reach into (t0, t1) are kept whole, and each silence before one is filled with REST, and
    with a BREATH before a phrase. Nothing follows the last event. Only words with an event in
    the window are listed. A line with no ``letters`` carries loosely timed ``[word, start_s,
    end_s]`` rows: its phonemes share each word's time evenly with score 1.0.
    """
    db = np.asarray(db, dtype=float)
    starts = sorted(float(word[1]) for line in lines or [] for word in line.get("words") or [])
    events, words = [], []  # an event carries the index of its word as a seventh value until the end
    for line_index, line in enumerate(lines or []):
        take = _line_phonemes(phones[line_index] if line_index < len(phones or []) else None)
        letters = list(line.get("letters") or [])
        span_end = float((line.get("span") or [0.0, t1])[1])
        cursor = 0
        for word_index, row in enumerate(line.get("words") or []):
            word, start = str(row[0]), float(row[1])
            symbols = take(word)
            if letters:
                own = letters[cursor:cursor + len(word)]
                cursor += len(word)
                placed = _place(own, symbols)
                later = next((s for s in starts if s > start + 1e-6), span_end)
                end = _voice_end(db, gate, max([start] + [float(l[1]) for l in own[-1:]]), min(later, span_end))
                times = [p[1] for p in placed]
                for i, at in enumerate(times):
                    if at is None:
                        before = times[i - 1] if i else start
                        after = next((t for t in times[i + 1:] if t is not None), end)
                        times[i] = round((before + after) / 2, 2)
                score = float(row[3]) if len(row) > 3 else 1.0
            else:
                end = float(row[2])
                share = (end - start) / max(1, len(symbols))
                placed = [[symbol, None, 1.0] for symbol in symbols]
                times = [start + i * share for i in range(len(symbols))]
                score = 1.0
            words.append({"word": word, "start": start, "voice_end": round(end, 2), "score": score,
                          "line": line_index, "first": word_index == 0, "events": None})
            for i, (symbol, _, letter_score) in enumerate(placed):
                a, b = times[i], times[i + 1] if i + 1 < len(placed) else end
                shape = shape_of(symbol)
                if isinstance(shape, tuple):
                    glide = max(b - GLIDE_SHARE * (b - a), b - GLIDE_MAX_S)
                    events.append([a, glide, shape[0], symbol, word, letter_score, len(words) - 1])
                    events.append([glide, b, shape[1], symbol + "-glide", word, letter_score, len(words) - 1])
                else:
                    events.append([a, b, shape, symbol, word, letter_score, len(words) - 1])

    events = sorted((e for e in events if e[1] > e[0] and e[1] > t0 and e[0] < t1), key=lambda e: (e[0], e[1]))
    filled, last = [], float(t0)
    for event in events:
        gap = event[0] - last
        if gap > BREATH_GAP_S:
            filled.append([last, event[0] - BREATH_S, "REST", "", "", 1.0, None])
            filled.append([event[0] - BREATH_S, event[0], "BREATH", "", "", 1.0, None])
        elif gap > REST_GAP_S:
            filled.append([last, event[0], "REST", "", "", 1.0, None])
        filled.append(event)
        last = max(last, event[1])
    for index, event in enumerate(filled):
        if event[6] is not None:
            owner = words[event[6]]
            owner["events"] = [owner["events"][0] if owner["events"] else index, index]
    return {"events": [[round(a, 2), round(b, 2), shape, symbol, word, score]
                       for a, b, shape, symbol, word, score, _ in filled],
            "words": [word for word in words if word["events"]]}


# --- Timing rules and the per-frame cue track -------------------------------------------------

# Published lip-sync timing puts a mouth shape about 120 ms ahead of its sound and 150 ms for
# rounded lips (JALI, SIGGRAPH 2016); 80 ms is the lead the first trial used. None of these has
# been judged on picture yet.
LEAD_S = 0.08
LEAD_ROUND_S = 0.15
ROUND_SHAPES = ("OO", "OH", "SH")
# Provisional, like the constants above: the values the first cue tracks were made with.
CAP_S = {"MBP": 0.16, "FV": 0.16, "TEETH": 0.20, "SH": 0.20}  # the longest a consonant shape is held
TONGUE = frozenset("tdnlkɡgŋhjTɾθð")  # made by the tongue or throat: the lips keep a vowel's shape
TONGUE_REACH_S = 0.3
MIN_FRAMES = 2
JOIN_GAP_S = 0.03
ONSET_HOPS = 6       # 60 ms at or above the gate means the voice has started
OPEN_RANGE = (0.6, 1.0)
OPEN_SPAN_DB = 30.0
LOW_SCORE = 0.5      # under this the aligner did not find the letter or the word
DIP_PERCENTILE = 25
DIP_REACH_FRAMES = 2
CUE_RULES_VERSION = 1

_CLOSURES = ("MBP", "FV")


def _hop(t: float) -> int:
    """The loudness hop a time falls in. Multiply before dividing: ``t * (LOUD_RATE / LOUD_HOP)``
    lands one hop early for some times (0.29 s, 0.57 s), and the reference tracks used this order."""
    return int(t * LOUD_RATE / LOUD_HOP)


def _start_lines_with_the_voice(ev: list, db, gate: float, t0: float) -> None:
    """Rule 1: a line's first sound the aligner did not find starts where the voice starts."""
    # Only this rule reads the gate rounded to a tenth of a decibel: the reference cue tracks were
    # made that way, and an unrounded gate moves some line starts by a hop.
    gate = round(gate, 1)
    for i, breath in enumerate(ev):
        if breath["s"] != "BREATH" or i + 1 >= len(ev) or ev[i + 1]["sc"] >= LOW_SCORE:
            continue
        before = ev[i - 1]["a"] if i else t0
        first, last = _hop(before), min(_hop(ev[i + 1]["b"]), len(db))
        onset = next((k for k in range(max(0, first), last) if db[k:k + ONSET_HOPS].min() >= gate), None)
        if onset is None:
            continue
        at = onset * LOUD_HOP / LOUD_RATE
        ev[i + 1]["a"] = breath["b"] = at
        breath["a"] = max(at - BREATH_S, before)
        if i:
            ev[i - 1]["b"] = breath["a"]


def _spread_unplaced_words(ev: list, words: list, db, *, t0: float, t1: float, fps: float) -> list:
    """Rule 2: words inside a line that the aligner did not find give up their letter times.

    Neighboring such words are taken together: their events share, evenly, the time from the end
    of the word before them to the start of the word after, and a silence that raw_events put in
    that stretch goes. A lip closure among them stays only where the voice dips; elsewhere it
    takes the shape of the vowel beside it. Returns the events that remain.
    """
    owned = []
    for word in words:
        span = word.get("events") or []
        owned.append(ev[span[0]:span[1] + 1] if len(span) == 2 else [])
    window = db[max(0, _hop(t0)):max(0, _hop(t1))]
    dip = float(np.percentile(window, DIP_PERCENTILE)) if len(window) else None
    reach = DIP_REACH_FRAMES / fps
    position = {id(e): i for i, e in enumerate(ev)}
    dropped = set()

    def unplaced(k: int) -> bool:
        return bool(owned[k]) and not words[k].get("first") and float(words[k].get("score", 1.0)) < LOW_SCORE

    k = 0
    while k < len(words):
        if not unplaced(k):
            k += 1
            continue
        end = k
        while end + 1 < len(words) and unplaced(end + 1) and words[end + 1].get("line") == words[k].get("line"):
            end += 1
        run = [e for j in range(k, end + 1) for e in owned[j]]
        before = owned[k - 1] if k and words[k - 1].get("line") == words[k].get("line") else []
        after = owned[end + 1] if end + 1 < len(words) and words[end + 1].get("line") == words[k].get("line") else []
        start = before[-1]["b"] if before else run[0]["a"]
        stop = after[0]["a"] if after else run[-1]["b"]
        k = end + 1
        if stop <= start:
            continue
        low = position[id(before[-1])] + 1 if before else position[id(run[0])]
        high = position[id(after[0])] - 1 if after else position[id(run[-1])]
        mine = {id(e) for e in run}
        dropped.update(id(e) for e in ev[low:high + 1] if id(e) not in mine)
        share = (stop - start) / len(run)
        for i, e in enumerate(run):
            e["a"], e["b"] = start + i * share, start + (i + 1) * share
        for i, e in enumerate(run):
            if e["s"] not in _CLOSURES:
                continue
            middle = (e["a"] + e["b"]) / 2
            near = db[max(0, _hop(middle - reach)):max(0, _hop(middle + reach) + 1)]
            if dip is not None and len(near) and float(near.min()) < dip:
                continue
            beside = [run[j] for j in (i - 1, i + 1) if 0 <= j < len(run) and run[j]["s"] in VOWELS]
            if beside:
                e["s"] = beside[0]["s"]
    return [e for e in ev if id(e) not in dropped]


def apply_rules(events: list, words: list, db, gate: float, *, t0: float, t1: float, fps: float,
                inline_low_score: bool = True) -> dict:
    """The timing rules over raw_events' output: ``{"cues": [[start_s, end_s, shape, phoneme, word,
    score], ...], "frames": [shape per frame], "open": [0.6 to 1.0 per frame], "narrow": [bool per
    frame]}`` for ``round((t1 - t0) * fps)`` frames, each read at its middle.

    In order: (1) a line's first sound with a letter score under LOW_SCORE starts where the voice
    starts; (2) with ``inline_low_score``, a word inside a line with a word score under LOW_SCORE
    is spread between its neighbors and keeps a lip closure only where the voice dips; (3) a
    tongue or throat consonant shows the lips of the vowel before it in its word, else of a vowel
    starting soon after, a little narrower; (4) a consonant shape is held no longer than its cap;
    (5) neighbors with one shape are one cue; (6) a cue starts ahead of its sound, rounded lips
    further ahead, and ends where the next begins; (7) a lip closure covers at least MIN_FRAMES
    frames and is never dropped, and any other shorter run inside the track takes the shape
    before it; (8) a vowel opens with the loudness of the voice.

    ``narrow`` marks the frames of rule 3's consonants only, not the vowel they were joined to.
    ``db`` and ``gate`` are loudness_db and voice_gate of the vocal on the events' clock.
    """
    db = np.asarray(db, dtype=float)
    ev = [{"a": float(a), "b": float(b), "s": s, "p": p, "w": w, "sc": float(sc), "narrow": False}
          for a, b, s, p, w, sc in events]
    owners = list(words or [])
    if len(db):
        _start_lines_with_the_voice(ev, db, gate, t0)
    if inline_low_score and owners:
        ev = _spread_unplaced_words(ev, owners, db, t0=t0, t1=t1, fps=fps)

    for i, e in enumerate(ev):
        if e["p"] not in TONGUE:
            continue
        before = ev[i - 1] if i and ev[i - 1]["w"] == e["w"] and ev[i - 1]["s"] in VOWELS else None
        after = next((x for x in ev[i + 1:i + 3] if x["s"] in VOWELS and x["a"] - e["b"] < TONGUE_REACH_S), None)
        source = before or after
        if source:
            e["s"], e["narrow"] = source["s"], True

    for i, e in enumerate(ev):
        cap = CAP_S.get(e["s"])
        if not cap or e["narrow"] or e["b"] - e["a"] <= cap:
            continue
        if i + 1 >= len(ev) or ev[i + 1]["s"] in ("REST", "BREATH"):
            e["b"] = e["a"] + cap
            if i + 1 < len(ev):
                ev[i + 1]["a"] = e["b"]
        elif i and ev[i - 1]["s"] in VOWELS:
            ev[i - 1]["b"] = e["a"] = e["b"] - cap

    cues = []
    for e in ev:
        if e["b"] - e["a"] <= 0:
            continue
        part = (e["a"], e["b"], e["narrow"])
        if cues and cues[-1]["s"] == e["s"] and abs(cues[-1]["b"] - e["a"]) < JOIN_GAP_S:
            last = cues[-1]
            last["b"], last["p"], last["sc"] = e["b"], last["p"] + e["p"][:1], min(last["sc"], e["sc"])
            last["parts"].append(part)
        else:
            cues.append({"a": e["a"], "b": e["b"], "s": e["s"], "p": e["p"], "w": e["w"], "sc": e["sc"],
                         "parts": [part]})
    for cue in cues:
        lead = 0.0 if cue["s"] == "REST" else LEAD_ROUND_S if cue["s"] in ROUND_SHAPES else LEAD_S
        start = max(t0, cue["a"] - lead)
        cue["shift"], cue["a"] = cue["a"] - start, start
    for cue, following in zip(cues, cues[1:]):
        cue["b"] = following["a"]

    n = int(round((t1 - t0) * fps))
    middles = [t0 + (f + 0.5) / fps for f in range(n)]
    frames = []
    for t in middles:
        cue = next((c for c in cues if c["a"] <= t < c["b"]), None)
        frames.append(cue["s"] if cue else "REST")
    for cue in cues:
        if cue["s"] not in _CLOSURES:
            continue
        # Count the closure's frames the way the sampler above reads them (start <= middle < end).
        # Counting from the times instead disagrees with it when a middle sits on a cue edge, which
        # left closures on one frame at 25, 30 and 50 fps. A closure still held at the track's end
        # is cut by the track, not short, and is left alone.
        if cue["b"] > t0 + (n + 0.5) / fps:
            continue
        first, end = bisect.bisect_left(middles, cue["a"]), bisect.bisect_left(middles, cue["b"])
        if 0 < end and end - first < MIN_FRAMES:
            for f in range(max(0, end - MIN_FRAMES), end):
                frames[f] = cue["s"]
    i = 0
    while i < n:
        j = i
        while j < n and frames[j] == frames[i]:
            j += 1
        if j - i < MIN_FRAMES and frames[i] not in _CLOSURES and 0 < i and j < n:
            frames[i:j] = [frames[i - 1]] * (j - i)
        i = j

    narrow = [False] * n
    for cue in cues:
        for k, (a, b, is_narrow) in enumerate(cue["parts"]):
            if not is_narrow:
                continue
            start = cue["a"] if k == 0 else max(cue["a"], a - cue["shift"])
            stop = cue["b"] if k == len(cue["parts"]) - 1 else min(cue["b"], b - cue["shift"])
            for f, t in enumerate(middles):
                if start <= t < stop and frames[f] == cue["s"]:
                    narrow[f] = True

    window = db[max(0, _hop(t0)):max(0, _hop(t1))]
    opening = [1.0] * n
    if len(window):
        top = float(np.percentile(window, 95))
        for f, t in enumerate(middles):
            if frames[f] in VOWELS:
                level = db[min(_hop(t + LEAD_S), len(db) - 1)]
                opening[f] = round(float(np.clip(1.0 - (top - level) / OPEN_SPAN_DB, *OPEN_RANGE)), 2)
    return {"cues": [[round(c["a"], 2), round(c["b"], 2), c["s"], c["p"], c["w"], c["sc"]]
                     for c in cues if c["b"] > t0 and c["a"] < t1],
            "frames": frames, "open": opening, "narrow": narrow}


def cue_track(samples, lines: list, phones: dict, *, t0: float, t1: float, fps: float, timing: str = "aligner",
              inline_low_score: bool = True) -> dict:
    """The ``mouth_cues/1`` track for the frames between ``t0`` and ``t1`` of a vocal: one mouth
    shape, one vowel opening and one narrow flag per frame, the cues they were read from, and
    where the words and their timing came from.

    ``samples`` is the vocal as mono samples at LOUD_RATE from its start, ``lines`` the aligned
    lines (each may carry ``source``: "lyrics" or "heard"; a line without one counts as lyrics),
    ``phones`` what phonemes() returned for those lines.
    """
    db = loudness_db(samples)
    gate = voice_gate(db)
    raw = raw_events(lines, (phones or {}).get("lines") or [], db, gate, t0=t0, t1=t1)
    ruled = apply_rules(raw["events"], raw["words"], db, gate, t0=t0, t1=t1, fps=fps, inline_low_score=inline_low_score)
    sources = {line.get("source") or "lyrics" for line in lines or []}
    return {"schema": "mouth_cues/1", "rules": CUE_RULES_VERSION, "fps": fps, "t0": t0, "t1": t1,
            "frames_total": len(ruled["frames"]), "lead_s": LEAD_S, "lead_round_s": LEAD_ROUND_S,
            "words": {"source": sources.pop() if len(sources) == 1 else "mixed" if sources else "lyrics",
                      "timing": timing, "phonemes": (phones or {}).get("source"),
                      "low_score_words": [{"word": w["word"], "t": w["start"], "score": w["score"]}
                                          for w in raw["words"] if w["score"] < LOW_SCORE]},
            "cues": ruled["cues"], "frames": ruled["frames"], "open": ruled["open"], "narrow": ruled["narrow"]}


# --- The composite ----------------------------------------------------------------------------

# The still's closed mouth and nose are fitted onto the frame's, which holds while the footage's
# mouth is at rest. Brows and eyes move with expression and gave a worse fit in the painter trial.
FIT_MARKS = tuple(range(52, 72)) + tuple(range(72, 87))
# The blur that separates a frame's light from its detail, over the crop's side. With the
# constants below it is the value of the one trial take the product's report read at skin dE
# 1.48, against 3.99 for a ring mean and spread match; provisional, like them.
LIGHT_SIGMA = 9 / 480
# A second, finer light for skin alone (a shape's ``skins`` mask: its paint where only the tone
# differs from the still, clear of the lips): what the frame's skin still shows and the lit
# paint does not, a crease or the shade beside the nose, is taken from the frame. Without it
# the still's shading sat a little off the frame's and the paste's edge showed as a step in
# lightness. Provisional, on one take of three clips: with the skin's tone already brought to
# the still's (skin_to_still: skin dE 2.07 to 1.71, seam step 2.11 to 2.03), sigma 6 read a
# seam step of 1.83 and sigma 4 read 1.54, skin dE 1.48 both; the mouth is not touched.
FINE_LIGHT_SIGMA = 4 / 480
# The shape a cue shows in place of its own when the voice drops or a tongue consonant narrows
# the vowel.
# The slow L*a*b* distance between a painted shape and its still that counts as the painter's
# drift in skin tone: all of it is taken back under the first, none over the second, where the
# shape itself (an opening, a dropped chin) is what differs. Provisional: on one take of three
# clips the report read the skin under the paste 2.07 dE from the footage's without this.
SKIN_DRIFT_DE = (6.0, 12.0)
SMALLER = {"AH": "EH", "EH": "BREATH", "OH": "OO", "EE": "TEETH", "OO": "BREATH", "SH": "TEETH",
           "TEETH": "BREATH", "FV": "BREATH"}
SCALED = ("AH", "EH", "OH", "EE")  # the cues the voice's loudness scales
# A frame shows one painted shape whole, its own or the next smaller. Two shapes mixed for the
# length of a held vowel are two mouths at once: on one take a vowel held 53 frames at 40 percent
# of its shape and 60 of the smaller one showed doubled teeth with a lip line across them.
LEVEL_FRAMES = 5                   # the vowel's opening is averaged over this many frames of its cue
OWN_SHAPE_FROM = 0.5               # a cue starts on its own shape at this level or above
SWITCH_LEVELS = (0.4, 0.6)         # it gives way under the first and comes back over the second
# How one shape gives way to the next: each frame's shape spread over its neighbors with these
# weights at FADE_FPS, so a change takes four frames, a quarter of a second. Provisional: with
# (0.25, 0.5, 0.25), two frames, the lips of one sung take at 16 fps were seen to snap into
# place; this kernel has not been judged on picture yet.
FADE_KERNEL = (0.1, 0.2, 0.4, 0.2, 0.1)
FADE_FPS = 16.0
# How far each shape opens the mouth, in steps. A change of more than one step passes through
# the next smaller shape of the more open side. Provisional: the order the trial's pictures
# were sorted in by eye, not a measurement.
OPENING_STEP = {"REST": 0, "MBP": 0, "BREATH": 1, "TEETH": 2, "EH": 2, "OH": 2, "OO": 2, "SH": 2, "FV": 2, "EE": 2,
                "AH": 3}
BETWEEN_S = 0.125                  # the longest the in-between shape is shown: two frames at 16 fps (provisional)
MIN_WEIGHT = 0.02                  # less of a shape than this is not shown
CLOSURES = _CLOSURES


def fade_kernel(fps: float = FADE_FPS) -> np.ndarray:
    """FADE_KERNEL at another frame rate: the same curve over the same time, read at that rate's
    frames. Never fewer than three taps."""
    reach = len(FADE_KERNEL) // 2
    per_frame = FADE_FPS / float(fps) if fps and fps > 0 else 1.0
    taps = max(1, int(round(reach / per_frame)))
    curve = np.interp(np.arange(-taps, taps + 1) * per_frame, np.arange(-reach - 1, reach + 2), (0.0, *FADE_KERNEL, 0.0))
    return curve / curve.sum()


def _ease_jumps(own: List[Dict[str, float]], codes: Sequence[str], table: Mapping[str, str], fps: float) -> None:
    """Put the next smaller shape between two shapes more than one step apart on OPENING_STEP.

    ``own`` holds one whole shape per frame, or nothing for the footage, and is changed in
    place. The in-between takes the frames of the more open shape that touch the jump: at most
    BETWEEN_S of them, and never more than its share of a short run (half when one end jumps, a
    third when both do), so the shape itself is still shown. A lip closure's frames are never
    taken, and a shape with no painted smaller one jumps as before.
    """
    most = max(1, int(round(BETWEEN_S * fps))) if fps and fps > 0 else 1
    shown = [next(iter(row), None) for row in own]
    runs = []
    start = 0
    for i in range(1, len(shown) + 1):
        if i == len(shown) or shown[i] != shown[start]:
            runs.append((start, i, shown[start]))
            start = i

    def step(name: Optional[str]) -> int:
        return OPENING_STEP.get(name, 0) if name else 0

    for k, (first, end, name) in enumerate(runs):
        if name is None:
            continue
        between = table.get(SMALLER.get(name, ""), "REST")
        sides = [side for side, other in (("in", runs[k - 1][2] if k else name),
                                          ("out", runs[k + 1][2] if k + 1 < len(runs) else name))
                 if step(name) - step(other) > 1 and between not in ("REST", name, other)]
        give = min(most, (end - first) // (len(sides) + 1))
        for side in sides:
            for i in (range(first, first + give) if side == "in" else range(end - 1, end - 1 - give, -1)):
                if codes[i] in CLOSURES:
                    break
                own[i] = {between: 1.0}


def shape_weights(codes: Sequence[str], open_: Sequence[float], narrow: Sequence[bool],
                  table: Mapping[str, str], fps: float = FADE_FPS) -> List[Dict[str, float]]:
    """Per frame, the weight of each painted shape; an empty dict is the footage.

    ``codes``, ``open_`` and ``narrow`` are a cue track's ``frames``, ``open`` and ``narrow``,
    ``table`` what shape_table() returned and ``fps`` the track's frame rate. Before the
    cross-fade every frame shows one shape whole: its cue's table shape, or the next smaller
    one. A scaled vowel's opening across OPEN_RANGE, averaged over LEVEL_FRAMES frames of its
    own cue (a run of one code), decides which: the cue starts on its own shape from
    OWN_SHAPE_FROM up, gives way to the smaller one when the level falls under SWITCH_LEVELS[0]
    and returns when it rises over SWITCH_LEVELS[1], so a level that wobbles around the middle
    does not flip the mouth. A narrow frame shows the smaller shape. Where the smaller shape is
    not painted the cue keeps its own. A change of more than one step of OPENING_STEP then
    passes through the next smaller shape (_ease_jumps), and shapes cross-fade over neighboring
    frames with fade_kernel(fps), except on a lip closure, which keeps exactly what its own cue
    gave it: a closure blended with the vowel beside it is no longer closed. A painted closure
    is likewise shown on its own frames only, and the frames beside it fade from the footage:
    dissolved into the shape after it (teeth on the lip into pushed-out lips, on one take) it
    was two mouths at once, and lips leave a closure in a frame anyway.
    """
    n = len(codes)
    low, high = OPEN_RANGE
    full = [float(np.clip((float(open_[i]) - low) / (high - low), 0.0, 1.0)) if code in SCALED else 1.0
            for i, code in enumerate(codes)]
    reach = LEVEL_FRAMES // 2
    own: List[Dict[str, float]] = [{} for _ in range(n)]
    start = 0
    while start < n:
        code = codes[start]
        stop = start + 1
        while stop < n and codes[stop] == code:
            stop += 1
        shape = table.get(code, "REST")
        if shape != "REST":
            smaller = table.get(SMALLER.get(code, ""), "REST")
            if smaller == "REST":
                smaller = shape
            on_own = None
            for i in range(start, stop):
                # Rounded, so a level on a threshold does not fall either way with float noise.
                level = round(float(np.mean(full[max(start, i - reach):min(stop, i + reach + 1)])), 6)
                if on_own is None:
                    on_own = level >= OWN_SHAPE_FROM
                elif on_own and level < SWITCH_LEVELS[0]:
                    on_own = False
                elif not on_own and level > SWITCH_LEVELS[1]:
                    on_own = True
                own[i][shape if on_own and not narrow[i] else smaller] = 1.0
        start = stop
    _ease_jumps(own, codes, table, fps)
    names = sorted({name for row in own for name in row})
    if not names:
        return own
    before = np.array([[row.get(name, 0.0) for name in names] for row in own], np.float64)
    kernel = fade_kernel(fps)
    pad = len(kernel) // 2
    edged = np.pad(before, ((pad, pad), (0, 0)), mode="edge")
    faded = sum(k * edged[j:j + n] for j, k in enumerate(kernel))
    weights = []
    for i, code in enumerate(codes):
        row = before[i] if code in CLOSURES else faded[i]
        weights.append({name: float(w) for name, w in zip(names, row)
                        if w >= MIN_WEIGHT and (code in CLOSURES or name not in CLOSURES)})
    return weights


def fit_still(key_marks, frame_marks) -> Optional[np.ndarray]:
    """The 2x3 matrix (turn, scale, shift) that lays the still's mouth and nose marks on a
    frame's, or None when no fit was found."""
    import cv2
    fit = list(FIT_MARKS)
    matrix, _ = cv2.estimateAffinePartial2D(np.asarray(key_marks, np.float32)[fit], np.asarray(frame_marks, np.float32)[fit])
    return matrix


def frame_light(crop, still_warped, sigma_px: float):
    """The light and color a frame has and the still lacks: their L*a*b* difference, blurred
    until only what changes slowly across the face is left. Both show the same closed mouth, so
    adding this to a shape painted from the still puts the shape in the frame's light."""
    import cv2
    return cv2.GaussianBlur(_lab(crop) - _lab(still_warped), (0, 0), float(sigma_px))


# The face a frame's paint must stay on. The still is fitted by mouth and nose, so on a head that
# has turned from the key crop's pose its cheek and jaw would be laid past the frame's own. The
# outline (marks 0 to 32, ear to ear under the chin) and the nose (72 to 86) bound the paint,
# let down by FACE_JAW_DROP of the face's width because an opened jaw's chin sits lower than
# the footage's closed one, and feathered inward with FACE_EDGE_SIGMA (over the crop's side).
# A bound across the base of the nose was tried and dropped: its edge ran through the skin
# over the upper lip, where shapes differ most, and the seam step rose from 2.03 to 3.49.
# On that take the report's seam step read 2.24 mean without the bound and 2.11 with it, the
# join where the head turns 3.40 and 2.80; no frame's outline came near its lips.
# Provisional: set on one take of three clips whose head turns at the end of the first.
OUTLINE = tuple(range(0, 33))
NOSE = tuple(range(72, 87))
FACE_EDGE_SIGMA = 8 / 480
FACE_JAW_DROP = 0.2


def face_limit(marks, side: int) -> Tuple[np.ndarray, bool]:
    """Where on a frame's crop paint may be laid, as a float32 mask, and whether the face's edge
    had to give way to the mouth.

    ``marks`` are the frame's 106 points in the crop's pixels, ``side`` the crop's. The mask is 1
    well inside the frame's own lower face and falls to EDGE_ALPHA at its outline. The lips keep
    their weight (0.95 or more) whatever the outline says; where the outline comes that near
    them the second answer is True: the face is close to profile, or the marks are wrong. The
    frame is painted all the same, since a mouth half laid is worse than paint at the face's edge.
    """
    import cv2
    marks = np.asarray(marks, np.float32)
    sigma = FACE_EDGE_SIGMA * side
    inset = 2 * int(round(_EDGE_SIGMAS * sigma)) + 1
    nose = marks[list(NOSE)]
    # Down the face: square to the line between the mouth's corners, on the side away from the nose.
    across = marks[61] - marks[52]
    down = np.float32([-across[1], across[0]]) / max(float(np.linalg.norm(across)), 1e-6)
    if float((_mouth_marks(marks).mean(0) - nose.mean(0)) @ down) < 0:
        down = -down
    bound = np.concatenate([marks[list(OUTLINE)], nose])
    # Only the jaw under the mouth is let down: moved whole, the outline would also be wider beside the mouth.
    jaw = bound[bound @ down > float(_mouth_marks(marks).mean(0) @ down)]
    face = _filled(cv2.convexHull(bound)[:, 0], (side, side))
    if len(jaw) >= 2:
        face |= _filled(cv2.convexHull(np.concatenate([jaw, jaw + down * FACE_JAW_DROP * _face_width(marks)]))[:, 0], (side, side))
    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (inset, inset))
    inside = cv2.erode(face, disc)
    lips = _filled(marks[list(OUTER)], (side, side))
    gave_way = bool((lips & ~inside.astype(bool)).any())
    return cv2.GaussianBlur((inside | cv2.dilate(lips, disc)).astype(np.float32), (0, 0), sigma), gave_way


# Grain. A shape is painted from one still at PAINT_PX and is smoother than footage: on one take
# of three clips at 16 fps with a 160 px face box the report's detail meter read the painted
# skin at 0.75 of the footage's, under its line of 0.8. With the grain below the same take read
# 0.89, boil 1.12 of the footage's (0.97 without), pump 0.96 (0.94) and the seam step 2.19
# (2.13). Matching the plain variance the meter takes, edges and all, read 1.03 and showed as
# speckle around the mouth (boil 1.29), so the bulk is matched instead (_grain_power).
# Provisional: one take, one face.
GRAIN_SEED = 20                     # with the frame's number, the seed of that frame's grain
GRAIN_SAME_L = 6.0                  # skin is read where paint and footage are within this much L*, blurred
GRAIN_FLOOR_SIGMA = 3.0             # what a blur this wide (pixels of the film) keeps of the noise is taken out
_GRAIN_ALPHA_FLOOR = 0.05           # under this weight the paint is not seen and takes no more grain
GRAIN_SIGMAS = (0.0, 0.4, 0.6, 0.8, 1.0, 1.3, 1.7)   # grain sizes tried, as a blur in pixels of the film


def _fine(plane):
    """What the report's detail meter (long_take_seams.detail) takes the variance of."""
    import cv2
    return cv2.Laplacian(np.asarray(plane, np.float32), cv2.CV_32F, ksize=1)


def _grain_power(values) -> float:
    """The variance of the bulk of ``values``, from their median distance to the median: a few
    strong edges in the zone (a crease, the rim of a nostril) are picture, not grain."""
    values = np.asarray(values, np.float32)
    return float((1.4826 * np.median(np.abs(values - np.median(values)))) ** 2)


@functools.lru_cache(maxsize=1)
def _grain_bands() -> Tuple[float, ...]:
    """For each of GRAIN_SIGMAS, how much of blurred white noise's texture is in the detail
    meter's band: the variance of _fine over the variance of long_take_seams.high_pass."""
    import cv2
    from backend.services import long_take_seams
    white = np.random.default_rng(GRAIN_SEED).standard_normal((256, 256)).astype(np.float32)
    bands = []
    for sigma in GRAIN_SIGMAS:
        noise = cv2.GaussianBlur(white, (0, 0), sigma) if sigma else white
        bands.append(_grain_power(_fine(noise)) / _grain_power(long_take_seams.high_pass(noise)))
    return tuple(bands)


def add_grain(painted, crop, alpha, film_px: Optional[int] = None, frame: int = 0) -> np.ndarray:
    """``painted`` with grain added to its lightness, so the blend shows the fine detail the
    footage has; returned as it came when it already does.

    Detail is read where the report reads it: _fine over L* at the size the crop has in the film
    (``film_px``; None is the crop's own size), on skin inside the paste (``alpha`` above the
    meters' ring level) where the blend and the footage show the same thing, so an opened mouth
    is not taken for texture; and as _grain_power reads it, so a crease is not either, though
    never past what the meter's plain variance is short of. The grain
    is white noise blurred to the size of the footage's own (the nearest of GRAIN_SIGMAS by how
    its texture is spread over the meter's two bands), with nothing slow left in it, made at the
    film's size, stronger where the paste is partial, and scaled so that the blend reads what
    the footage reads. It is never taken away, and it is new on every frame: grain
    that holds still is a texture on the face. ``frame`` seeds it, so a rerun gives the same
    picture.
    """
    import cv2
    from backend.services import long_take_seams

    painted, crop = np.asarray(painted, np.float32), np.asarray(crop)
    side = int(crop.shape[0])
    film = max(1, min(int(film_px or side), side))
    weight = np.asarray(alpha, np.float32)[..., None]

    def at_film(image):
        return image if film == side else cv2.resize(image, (film, film), interpolation=cv2.INTER_AREA)

    footage = _lab(at_film(crop))[..., 0]
    blend = _lab(at_film(painted * weight + crop.astype(np.float32) * (1 - weight)))[..., 0]
    coarse = cv2.GaussianBlur(np.abs(blend - footage), (0, 0), long_take_seams.HIGH_PASS_SIGMA)
    skin = (at_film(weight[..., 0]) > _RING_MASK_LEVEL) & (coarse <= GRAIN_SAME_L)
    if int(skin.sum()) < long_take_seams.ZONE_MIN_PX:
        return painted
    theirs, mine = _fine(footage)[skin], _fine(blend)[skin]
    want, have = _grain_power(theirs), _grain_power(mine)
    short = float(theirs.var()) - float(mine.var())
    if want <= have or short <= 0:
        return painted
    spread = _grain_power(long_take_seams.high_pass(footage)[skin])
    bands = _grain_bands()
    sigma = GRAIN_SIGMAS[int(np.argmin([abs(np.log(max(want, 1e-9) / max(spread, 1e-9)) - np.log(band)) for band in bands]))]
    noise = np.random.default_rng([GRAIN_SEED, int(frame)]).standard_normal((film, film)).astype(np.float32)
    if sigma:
        noise = cv2.GaussianBlur(noise, (0, 0), sigma)
    # Grain has no slow part: left in, it moves the skin's mean lightness from frame to frame.
    noise -= cv2.GaussianBlur(noise, (0, 0), GRAIN_FLOOR_SIGMA)
    grain = noise if film == side else cv2.resize(noise, (side, side), interpolation=cv2.INTER_CUBIC)
    # Where the paste is partial the footage's own grain shows through at 1 - alpha, and the two
    # add as variances: the paint needs sqrt((2 - alpha) / alpha) times the grain for the blend
    # to read the same across the feather as in the middle.
    grain = grain * np.sqrt((2 - weight[..., 0]) / np.maximum(weight[..., 0], _GRAIN_ALPHA_FLOOR))
    # What one unit of it adds to the blend's L* at the film's size; the two add as variances.
    added = _fine(at_film(grain * weight[..., 0]))[skin]
    power, plain = _grain_power(added), float(added.var())
    if power <= 0 or plain <= 0:
        return painted
    amount = float(np.sqrt((want - have) / power))
    # Never more than brings the meter's own reading, edges and all, level with the footage's.
    tied = float(np.mean((mine - mine.mean()) * (added - added.mean())))
    amount = min(amount, (-tied + float(np.sqrt(tied * tied + plain * short))) / plain)
    lab = _lab(painted)
    lab[..., 0] += amount * grain
    return np.clip(cv2.cvtColor(lab, cv2.COLOR_Lab2BGR) * 255, 0, 255)


def composite_frame(crop, marks, weights: Mapping[str, float], shapes: Mapping[str, Any], *,
                    film_px: Optional[int] = None, frame: int = 0,
                    ) -> Tuple[Optional[np.ndarray], Optional[np.ndarray], np.ndarray]:
    """One frame's crop with its painted shapes laid in: ``(painted, alpha, shown)``.

    ``marks`` are the frame's 106 marks in the crop's pixels, ``weights`` one row of
    shape_weights(), ``shapes`` a set at the crop's size: ``key`` (the still), ``key_marks``,
    ``images`` and ``areas`` by shape name, and ``skins`` where load_shapes gave them. Each
    area is held to the frame's own face (face_limit). ``film_px`` is the side the crop has in the film
    (None: its own) and ``frame`` the frame's number; both are for the grain (add_grain).
    ``painted`` is the mix of the weighted shapes as float32 BGR, grain included, meaningful
    where ``alpha`` (float32, 0 to 1) is above zero; ``shown`` is the uint8 crop with it blended
    in. With nothing to show, no marks or no fit the answer is ``(None, None, crop)``. A weight
    on a shape the set does not hold counts as footage.
    """
    import cv2
    images, areas = shapes.get("images") or {}, shapes.get("areas") or {}
    held = {name: float(w) for name, w in (weights or {}).items()
            if w >= MIN_WEIGHT and name in images and name in areas}
    matrix = fit_still(shapes["key_marks"], marks) if held and marks is not None else None
    if matrix is None:
        return None, None, crop
    crop = np.asarray(crop)
    size = (crop.shape[1], crop.shape[0])

    def picture(image):
        return cv2.warpAffine(np.asarray(image), matrix, size, flags=cv2.INTER_AREA, borderMode=cv2.BORDER_REFLECT)

    light = frame_light(crop, picture(shapes["key"]), LIGHT_SIGMA * size[1])
    face, _ = face_limit(marks, size[1])
    skins = shapes.get("skins") or {}
    crop_lab = _lab(crop)
    mixed = np.zeros(crop.shape, np.float32)
    cover = np.zeros(crop.shape[:2], np.float32)
    for name, weight in held.items():
        lit = _lab(picture(images[name])) + light
        if name in skins:
            skin = np.clip(cv2.warpAffine(skins[name], matrix, size, flags=cv2.INTER_LINEAR), 0, 1)
            fine = FINE_LIGHT_SIGMA * size[1]
            left = cv2.GaussianBlur((crop_lab - lit) * skin[..., None], (0, 0), fine)
            lit += left / np.maximum(cv2.GaussianBlur(skin, (0, 0), fine), 1e-3)[..., None] * skin[..., None]
        lit = cv2.cvtColor(lit, cv2.COLOR_Lab2BGR) * 255
        # Past the picture's edge an area claims nothing, so the reflected border is never shown.
        area = np.clip(cv2.warpAffine(np.asarray(areas[name], np.float32), matrix, size, flags=cv2.INTER_LINEAR), 0, 1) * face
        mixed += weight * area[..., None] * lit
        cover += weight * area
    painted = np.clip(mixed / np.maximum(cover, 1e-6)[..., None], 0, 255)
    alpha = np.clip(cover, 0, 1)
    painted = add_grain(painted, crop, alpha, film_px, frame)
    shown = painted * alpha[..., None] + crop.astype(np.float32) * (1 - alpha[..., None])
    return painted, alpha, np.clip(shown + 0.5, 0, 255).astype(np.uint8)


# --- The pass over a video --------------------------------------------------------------------

SHAPES_SCHEMA = "mouth_shapes/1"
# The blend weight a frame may carry on its crop's border. Above it the painted area runs off the
# crop, which happens when the face sits at the frame's edge, and the frame is left as shot.
# The same level the paste mask counts as untouched under.
EDGE_ALPHA = 0.02
# Under this weight a pixel of the mix is the footage: the mix divides by the weight, and has
# no color of its own where nothing was laid.
_PAINT_FLOOR = 1e-3
_SHAPES_UNREAD = "The painted mouth shapes could not be read."


def _sized(image, px: int):
    import cv2
    return image if image.shape[0] == px and image.shape[1] == px else cv2.resize(image, (px, px), interpolation=cv2.INTER_AREA)


def load_shapes(folder: str, pass_px: int = PASS_PX) -> Dict[str, Any]:
    """A kept set of painted shapes (``mouth_shapes/1``) as the composite reads it.

    ``{"table", "key", "key_marks", "images", "areas", "skins", "passed", "painter"}``: ``images``,
    ``areas`` and ``skins`` hold only the painted shapes that passed their checks, by name, and ``passed``
    lists those names. The key crop, the shapes and their areas are kept at the size they were
    painted at and are reduced here to ``pass_px``, and each shape's skin is brought to the
    key crop's tone (skin_to_still); ``key_marks`` are in those pixels. Raises
    ValueError when the record or one of its pictures cannot be read.
    """
    import cv2
    try:
        with open(os.path.join(folder, "shapes.json"), encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError):
        raise ValueError(_SHAPES_UNREAD) from None
    if not isinstance(record, dict) or record.get("schema") != SHAPES_SCHEMA or not isinstance(record.get("shapes"), dict):
        raise ValueError(_SHAPES_UNREAD)
    key = cv2.imread(os.path.join(folder, "key.png"), cv2.IMREAD_COLOR)
    try:
        key_marks = np.asarray(record.get("key_marks"), np.float32).reshape(106, 2)
    except (TypeError, ValueError):
        key_marks = None
    if key is None or key_marks is None:
        raise ValueError(_SHAPES_UNREAD)
    images, areas = {}, {}
    for name, row in record["shapes"].items():
        if not isinstance(row, dict) or not row.get("ok") or row.get("from") != "paint":
            continue
        picture = cv2.imread(os.path.join(folder, str(row.get("file") or "")), cv2.IMREAD_COLOR)
        area = cv2.imread(os.path.join(folder, str(row.get("area") or "")), cv2.IMREAD_GRAYSCALE)
        if picture is None or area is None:
            raise ValueError(_SHAPES_UNREAD)
        images[name] = picture
        areas[name] = np.clip(_sized(area.astype(np.float32) / 255.0, pass_px), 0, 1)
    # The record's marks are in the pixels of a crop PASS_PX across, whatever size it was painted at.
    key, key_marks = _sized(key, pass_px), key_marks * (pass_px / float(PASS_PX))
    skins = {}
    for name, picture in images.items():
        images[name], skins[name] = skin_to_still(_sized(picture, pass_px), key, key_marks)
    return {"table": record.get("table"), "key": key, "key_marks": key_marks, "skins": skins,
            "images": images, "areas": areas, "passed": sorted(images), "painter": record.get("painter")}


def paste(frame, painted, box, alpha) -> Tuple[np.ndarray, int]:
    """A copy of ``frame`` with a painted crop blended into its box, and the largest level
    change outside the box.

    ``painted`` (the crop's picture, at the pass's size) and ``alpha`` (its weight, 0 to 1) are
    both reduced to the box's size before the blend. Nothing outside the box is written, so the
    count is 0; it is taken from the pixels so a paste that breaks that shows in the report.
    """
    import cv2
    x, y, side = int(box[0]), int(box[1]), int(box[2])
    region = frame[y:y + side, x:x + side]
    size = (region.shape[1], region.shape[0])
    small = cv2.resize(np.asarray(painted, np.float32), size, interpolation=cv2.INTER_AREA)
    weight = np.clip(cv2.resize(np.asarray(alpha, np.float32), size, interpolation=cv2.INTER_AREA), 0, 1)[..., None]
    out = frame.copy()
    out[y:y + side, x:x + side] = np.clip(small * weight + region.astype(np.float32) * (1 - weight) + 0.5, 0, 255).astype(np.uint8)
    gone = cv2.absdiff(out, frame)
    gone[y:y + side, x:x + side] = 0
    return out, int(gone.max())


def painted_frames(video: str, track: Dict[str, Any], cues: Dict[str, Any], shapes: Dict[str, Any], plan: Dict[str, Any],
                   spans: Optional[Sequence[Sequence[int]]] = None,
                   ) -> Iterator[Tuple[np.ndarray, Optional[np.ndarray], Optional[np.ndarray], int, Optional[str]]]:
    """The frames of ``video`` with their mouths painted, in one reading of it.

    Per frame ``(frame, painted, alpha, outside change, why)``. ``track`` is the video's face
    track, ``cues`` its cue track (``frames``, ``open``, ``narrow``), ``shapes`` what
    load_shapes() returned and ``plan`` a crop plan of the track. ``spans`` are the ``[first,
    end)`` frame ranges to paint; None is every frame. The cross-fade between shapes is worked
    out over the whole cue track before the spans are applied, so a stretch painted alone moves
    as it would in the whole.

    For a painted frame, ``painted`` is the crop's picture before blending (float32 BGR at the
    pass's size, the footage where no shape reaches) and ``alpha`` the weight it was pasted
    with. A frame is handed back as it was read, with None for both, when it is outside the
    spans, past the end of the cues or the track, or shows the footage (at rest, a closure the
    footage already has, a shape the set does not hold). Of the frames a shape was due on, one
    with no face, or no fit of the still on its face, is left with ``why`` "noface", and one
    whose alpha is above EDGE_ALPHA on the crop's border with "edge".
    """
    from backend.services import long_take_seams

    codes = list(cues.get("frames") or [])
    table = shapes.get("table") or {}
    n = min(len(codes), len(cues.get("open") or []), len(cues.get("narrow") or []))
    weights = (shape_weights(codes[:n], cues["open"][:n], cues["narrow"][:n], table, float(cues.get("fps") or FADE_FPS))
               if n and table else [])
    rows, boxes = track.get("frames") or [], plan.get("boxes") or []
    pass_px = int(plan.get("pass_px") or PASS_PX)
    held = set(shapes.get("images") or {}) & set(shapes.get("areas") or {})
    wanted = None if spans is None else [(int(a), int(b)) for a, b in spans]
    for i, frame in enumerate(long_take_seams._frames(video)):
        due = i < len(weights) and any(name in held for name in weights[i])
        if not due or (wanted is not None and not any(a <= i < b for a, b in wanted)):
            yield frame, None, None, 0, None
            continue
        row = rows[i] if i < len(rows) else None
        if not row or not row.get("marks") or i >= len(boxes):
            yield frame, None, None, 0, "noface"
            continue
        box = boxes[i]
        crop = cut_crop(frame, box, pass_px)
        mixed, alpha, _ = composite_frame(crop, to_crop(row["marks"], box, pass_px), weights[i], shapes,
                                          film_px=int(box[2]), frame=i)
        if alpha is None:
            yield frame, None, None, 0, "noface"
            continue
        if max(alpha[0].max(), alpha[-1].max(), alpha[:, 0].max(), alpha[:, -1].max()) > EDGE_ALPHA:
            yield frame, None, None, 0, "edge"
            continue
        painted = np.where(alpha[..., None] > _PAINT_FLOOR, mixed, crop.astype(np.float32))
        out, outside = paste(frame, painted, box, alpha)
        yield out, painted, alpha, outside, None


def paint_take(video: str, out: str, track: Dict[str, Any], cues: Dict[str, Any], shapes: Dict[str, Any], *,
               plan: Optional[Dict[str, Any]] = None, spans: Optional[Sequence[Sequence[int]]] = None,
               patch_out: Optional[str] = None, alpha_out: Optional[str] = None) -> Dict[str, Any]:
    """Write ``video`` with its mouths painted to ``out``: one encode, at the video's own rate.

    ``plan`` defaults to the track's mouth-anchored crop plan; a track with no face raises
    ValueError. ``patch_out`` names a video of each frame's crop before blending (the crop as
    shot on frames that were left), and ``alpha_out`` a lossless gray video, at the pass's size,
    of the weight each frame was pasted with (black on frames that were left): the mask a report
    measures the pass through. A cue track shorter or longer than the video paints the frames
    both have.

    Returns ``{"video", "patch", "alpha", "frames", "painted", "painted_frames": [frames],
    "left": {"noface": [frames], "edge": [frames]}, "outside_change_max", "plan"}``; ``painted``
    counts the frames that were pasted into and ``painted_frames`` names them.
    """
    from backend.services import long_take_seams

    if plan is None:
        plan = crop_plan(track, anchor="mouth")
    if plan is None:
        raise ValueError("The track holds no face.")
    pass_px = int(plan.get("pass_px") or PASS_PX)
    width, height = long_take_seams._frame_size(video)
    fps = long_take_seams._fps(video)
    boxes = plan.get("boxes") or []
    black = np.zeros((pass_px, pass_px, 3), np.uint8)
    writers = {"the painted take": long_take_seams._Writer(out, width, height, fps)}
    summary = {"video": out, "patch": patch_out or None, "alpha": alpha_out or None, "frames": 0, "painted": 0,
               "painted_frames": [], "left": {"noface": [], "edge": []}, "outside_change_max": 0, "plan": plan}
    try:
        if patch_out:
            writers["the painted crops"] = long_take_seams._Writer(patch_out, pass_px, pass_px, fps)
        if alpha_out:
            writers["the pasted weights"] = long_take_seams._Writer(alpha_out, pass_px, pass_px, fps, lossless=True)
        source = long_take_seams._frames(video) if patch_out else None
        frames = painted_frames(video, track, cues, shapes, plan, spans)
        for i, (frame, painted, alpha, outside, why) in enumerate(frames):
            shot = next(source, None) if source is not None else None
            writers["the painted take"].write(frame)
            if patch_out:
                if painted is not None:
                    crop = np.clip(painted + 0.5, 0, 255).astype(np.uint8)
                elif shot is not None and i < len(boxes):
                    crop = cut_crop(shot, boxes[i], pass_px)
                else:
                    crop = black
                writers["the painted crops"].write(crop)
            if alpha_out:
                gray = black if alpha is None else np.repeat(np.round(alpha * 255).astype(np.uint8)[..., None], 3, axis=2)
                writers["the pasted weights"].write(gray)
            summary["frames"] = i + 1
            if alpha is not None:
                summary["painted"] += 1
                summary["painted_frames"].append(i)
            summary["outside_change_max"] = max(summary["outside_change_max"], int(outside))
            if why:
                summary["left"].setdefault(why, []).append(i)
    finally:
        failed = None
        for what, writer in writers.items():
            try:
                writer.close(what)
            except long_take_seams.SeamError as error:
                failed = failed or error
    if failed is not None:
        raise failed
    return summary


def _main(argv) -> int:
    """``cues``: write the cue track of a vocal from its aligned lines and their phonemes."""
    import argparse
    import sys

    parser = argparse.ArgumentParser(prog="python -m backend.services.mouth_pass")
    commands = parser.add_subparsers(dest="command", required=True)
    cues = commands.add_parser("cues", help="write the per-frame mouth-shape cue track of a vocal")
    cues.add_argument("--vocals", required=True, help="the vocal stem")
    cues.add_argument("--letters", required=True, help="JSON: the aligned lines, or an object with them under lines")
    cues.add_argument("--phonemes", required=True, help="JSON: the phonemes of those lines, as phonemes() returns them")
    cues.add_argument("--t0", type=float, required=True, help="where the first frame starts in the vocal, in seconds")
    cues.add_argument("--frames", type=int, required=True)
    cues.add_argument("--fps", type=float, required=True)
    cues.add_argument("--line-start-rule-only", action="store_true",
                      help="leave a weakly placed word inside a line on its letter times")
    cues.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    if args.frames < 1 or args.fps <= 0:
        print("The frame count and the frame rate must be above zero.", file=sys.stderr)
        return 2
    try:
        with open(args.letters, encoding="utf-8") as handle:
            lines = json.load(handle)
        with open(args.phonemes, encoding="utf-8") as handle:
            phones = json.load(handle)
    except (OSError, ValueError) as error:
        print(f"The letters or phonemes file could not be read: {error}", file=sys.stderr)
        return 2
    if isinstance(lines, dict):
        lines = lines.get("lines")
    if not isinstance(lines, list) or not isinstance(phones, dict) or not isinstance(phones.get("lines"), list):
        print("The letters file must hold a list of aligned lines and the phonemes file an object with lines.",
              file=sys.stderr)
        return 2
    from backend.services.music_video_performance import read_mono
    try:
        samples = read_mono(args.vocals, LOUD_RATE)
    except (OSError, subprocess.SubprocessError):
        print(f"The vocal could not be read: {args.vocals}", file=sys.stderr)
        return 2
    track = cue_track(samples, lines, phones, t0=args.t0, t1=args.t0 + args.frames / args.fps, fps=args.fps,
                      timing="aligner" if any(line.get("letters") for line in lines) else "loose",
                      inline_low_score=not args.line_start_rule_only)
    out = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(track, handle, indent=1, ensure_ascii=False)
    print(json.dumps({"cues": out, "frames_total": track["frames_total"],
                      "low_score_words": len(track["words"]["low_score_words"])}))
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(_main(sys.argv[1:]))
