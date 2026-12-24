"""Whether the mouth in a singing or talking clip moves with the voice it was given.

Wan 2.2 S2V's mouth timing depends on the seed: with the same still, voice and
settings one seed renders the mouth in step and another about a second late.
So each such clip is measured after it renders. The mouth's opening per frame
(inner-lip gap over face width, InsightFace 2d106 landmarks) is correlated
with the voice's loudness per frame, at no shift and at every shift within
MAX_SHIFT_S; the best shift says how far the mouth runs behind or ahead.

InsightFace lives in ComfyUI's environment, so the measuring runs there
(lip_sync_worker.py) on the CPU, as likeness_score does. No score is given
when that environment or the antelopev2 pack is missing, or while
Commercial-safe models refuses the pack's license; the render is unaffected.

The shape checks (shape_checks) read a mouth against its cue track instead:
whether the lips shut on m, b and p, the teeth rest on the lip on f and v, the
mouth opens on open vowels and narrows on rounded ones, and holds still in
pauses. They do not use loudness, but they are not independent of the cue
track: they show that the picture carried out its cues, not that the cues
match the voice. Every line they judge by is provisional.
"""

from __future__ import annotations

import json
import logging
import math
import os
import random
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

FPS = 16
# The widest shift searched. The largest offset measured was 1.06 s (below).
MAX_SHIFT_S = 1.2
TIMEOUT_S = 180

# Measured 2026-12-11 on music video 21 and controlled renders of its cut 10
# (Wan 2.2 S2V, Lightning, 832x480, 61 frames, one keyframe, one 3.9 s vocal
# slice). The numbers are Pearson r of mouth opening against voice loudness
# at 16 fps.
#   In step (seed 1234, three renders, and a spoken calibration line):
#     r at no shift 0.66, 0.70, 0.70, 0.77; best shift within 0.25 s, gaining
#     0.04-0.05 over no shift.
#   A second late (seed 777, three renders): r at no shift 0.33, 0.33, 0.46;
#     best r 0.86, 0.86, 0.91 at 1.06 s, gaining 0.45-0.53.
#   The finished video, which its owner judged "not very good at all": 4 of 20
#     singing cuts reached 0.6 at no shift.
# MIN_R: a clip follows its voice from this r up.
MIN_R = 0.6
# MIN_GAIN: a best shift is believed only when it beats no shift by this much;
# the in-step renders' small gains are the measure's own wobble.
MIN_GAIN = 0.25
# The mouth counts as open from this opening up. On the renders above the mean
# opening was 0.055-0.093 on quiet frames and 0.125-0.155 on loud ones.
OPEN_GAP = 0.10
# Fewer face frames than this share and the clip is not judged.
MIN_FACE_SHARE = 0.5

# Spare footage after the cut on the check's second and third renders, in
# place of the 0.3 s a singing cut renders with. Of the nine cuts of music video 21
# whose mouth followed the voice at some shift (best r from 0.6), four ran
# 0.75-1.0 s late and the controlled seed-777 renders 1.06 s late; none ran
# more than 0.31 s early, which the 0.5 s pre-roll already covers. The first
# render keeps the usual length, so a seed that is in step costs nothing more
# (61 frames 82 s, 73 frames 100 s on a 16 GB card, Lightning); the frame count
# is part of what a seed renders, so the same seed is not the same take at
# another length (seed 777: 1.0 s late at 61 frames, in step at 73).
CHECK_POSTROLL_S = 1.1
# Renders of one cut before the best is kept. Unmeasured: how many seeds it
# takes is what the first checked videos will show.
MAX_TRIES = 3

IN_SYNC = "in_sync"
CORRECTABLE = "correctable"
OFFSET = "offset"
LOW = "low"
UNREADABLE = "no_face"
# The check was asked for and no score could be made (record carries "reason").
NOT_SCORED = "not_scored"
# States a person may want rendered again: the mouth does not follow the voice.
OFF_VOICE = (OFFSET, LOW)
# Best first, for choosing among several renders of one cut.
_RANK = {IN_SYNC: 3, CORRECTABLE: 2, OFFSET: 1, LOW: 0, UNREADABLE: 0}

_WORKER = Path(__file__).with_name("lip_sync_worker.py")
_PACK = "pulid-antelopev2"

# Time allowed per frame of a face track or re-read; it only stops a hung
# worker. Measured 2026-12-23 on a 6-core CPU: detection 0.094 s and landmarks
# 0.008 s a frame with the machine lightly loaded, and over 0.75 s a frame
# (a 241-frame track not done in 180 s) at a load average of 60.
TRACK_SECONDS_PER_FRAME = 3.0
# Time allowed per frame whose identity is compared: two ArcFace embeddings
# (the source's face and the result's) at 0.70 s each in the same measurement,
# times five.
IDENTITY_SECONDS_PER_FRAME = 7.0


def _model_root() -> Optional[str]:
    from backend.services.video_model_registry import (
        VIDEO_MODEL_REGISTRY, commercial_block_reason, resolve_entry_dir,
    )
    entry = VIDEO_MODEL_REGISTRY.get(_PACK)
    if not entry or commercial_block_reason(_PACK):
        return None
    folder = resolve_entry_dir(entry)
    from backend.utils.model_file_integrity import file_complete
    weights = [folder / name for name in ("scrfd_10g_bnkps.onnx", "2d106det.onnx")]
    if not all(w.is_file() and file_complete(w) for w in weights):
        return None
    # FaceAnalysis reads <root>/models/antelopev2.
    return str(folder.parent.parent)


def unavailable_reason() -> Optional[str]:
    """Why no lip-sync score can be made on this machine, in a sentence for
    the person, or None when it can."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, commercial_block_reason
    name = (VIDEO_MODEL_REGISTRY.get(_PACK) or {}).get("name") or _PACK
    blocked = commercial_block_reason(_PACK)
    if blocked:
        return f"The lip-sync check reads faces with {name}. {blocked}"
    if _model_root() is None:
        return (f"The lip-sync check reads faces with {name}, which is not installed. "
                "Install it from Manage Video Models.")
    return None


def correlate(openings: List[Optional[float]], voice: List[Optional[float]], pad: int,
              fps: int = FPS, word_frames: Optional[List[bool]] = None) -> Optional[Dict[str, Any]]:
    """The score for one clip from the worker's two series, or None when there
    is nothing to score. ``voice[pad + i]`` is the loudness while frame ``i``
    shows. ``offset_s`` is how far the mouth runs behind the voice (negative:
    ahead). ``word_frames`` marks the frames inside a sung word, when known."""
    import numpy as np

    o = np.array([np.nan if v is None else float(v) for v in openings], dtype=float)
    v = np.array([np.nan if x is None else float(x) for x in voice], dtype=float)
    n = len(o)
    if n == 0:
        return None
    faces = int((~np.isnan(o)).sum())
    out: Dict[str, Any] = {"frames": n, "face_frames": faces, "fps": fps}
    if faces:
        seen = o[~np.isnan(o)]
        out["mean_open"] = round(float(seen.mean()), 3)
        out["open_share"] = round(float((seen >= OPEN_GAP).mean()), 2)
        if word_frames and len(word_frames) == n:
            on_words = o[np.array(word_frames, dtype=bool) & ~np.isnan(o)]
            if len(on_words):
                out["open_on_words"] = round(float((on_words >= OPEN_GAP).mean()), 2)

    def r_at(k: int) -> Optional[float]:
        lo = pad - k
        if lo < 0 or lo + n > len(v):
            return None
        b = v[lo:lo + n]
        ok = ~np.isnan(o) & ~np.isnan(b)
        if ok.sum() < 8 or np.std(o[ok]) == 0 or np.std(b[ok]) == 0:
            return None
        return float(np.corrcoef(o[ok], b[ok])[0, 1])

    reach = min(pad, int(round(MAX_SHIFT_S * fps)))
    found = {k: r_at(k) for k in range(-reach, reach + 1)}
    found = {k: r for k, r in found.items() if r is not None}
    if 0 not in found:
        return out
    best = max(found, key=lambda k: found[k])
    out.update(r=round(found[0], 2), best_r=round(found[best], 2), offset_s=round(best / float(fps), 3))
    return out


def _read_series(clip_path: str, voice_path: str, voice_seek_s: float) -> Optional[Dict[str, Any]]:
    root = _model_root()
    if root is None:
        return None
    pad = int(round(MAX_SHIFT_S * FPS))
    job = {"root": root, "clip": os.path.abspath(clip_path), "voice": os.path.abspath(voice_path),
           "voice_seek_s": float(voice_seek_s or 0.0), "fps": FPS, "pad_frames": pad}
    return _run_worker(job, TIMEOUT_S)


def _run_worker(job: Dict[str, Any], timeout_s: float) -> Optional[Dict[str, Any]]:
    """What the worker printed for one job, or None when it did not finish,
    failed or printed something unreadable."""
    from backend.services.comfyui_update_service import comfyui_python
    try:
        done = subprocess.run(
            [str(comfyui_python()), "-I", str(_WORKER)], input=json.dumps(job),
            capture_output=True, text=True, timeout=timeout_s, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning("lip sync: measuring did not finish: %s", e)
        return None
    if done.returncode != 0:
        logger.warning("lip sync: measuring failed: %s", done.stderr.strip()[-500:])
        return None
    try:
        series = json.loads(done.stdout)
    except ValueError:
        logger.warning("lip sync: unreadable measuring output: %s", done.stdout[-300:])
        return None
    return series


def _frame_count(video: str) -> int:
    try:
        import cv2
        capture = cv2.VideoCapture(video)
        try:
            return max(1, int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0))
        finally:
            capture.release()
    except Exception:  # an unreadable clip fails in the worker, with its reason logged there
        return 1


def _worker_file(job: Dict[str, Any], timeout_s: float) -> Optional[Dict[str, Any]]:
    """Run a job that writes ``job["out"]`` and return that file's content.
    None, with no file left at that path, when the job failed."""
    out = job["out"]
    content = None
    if _run_worker(job, timeout_s) is not None:
        try:
            with open(out) as f:
                content = json.load(f)
        except (OSError, ValueError) as e:
            logger.warning("lip sync: unreadable worker file %s: %s", out, e)
    if content is None:
        for leftover in (out, out + ".part"):
            try:
                os.remove(leftover)
            except OSError:
                pass
    return content


def track_faces(video: str, out_path: str, *, pad: int = 0) -> Optional[Dict[str, Any]]:
    """Follow one face through ``video`` at the clip's own size and rate and
    write the track to ``out_path`` (``face_track/1``: per frame the box, five
    points and 106 landmarks in the clip's pixels, or null). ``pad`` pixels of
    repeated border are added before detection, for a face at the frame's
    edge. Returns the track, or None when faces cannot be read here
    (unavailable_reason) or the reading failed; then no file is left."""
    root = _model_root()
    if root is None:
        return None
    video = os.path.abspath(video)
    job = {"job": "track", "root": root, "video": video, "out": os.path.abspath(out_path), "pad": int(pad)}
    return _worker_file(job, 60 + TRACK_SECONDS_PER_FRAME * _frame_count(video))


def identity_unavailable_reason() -> Optional[str]:
    """Why identity cannot be compared on this machine, in a sentence for the
    person, or None when it can."""
    from backend.services.video_model_registry import (
        VIDEO_MODEL_REGISTRY, commercial_block_reason, resolve_entry_dir,
    )
    from backend.utils.model_file_integrity import file_complete
    entry = VIDEO_MODEL_REGISTRY.get(_PACK)
    if not entry or commercial_block_reason(_PACK):
        return unavailable_reason()
    weights = resolve_entry_dir(entry) / "glintr100.onnx"
    if not (weights.is_file() and file_complete(weights)):
        return (f"Identity is read with {entry.get('name') or _PACK}'s recognition file, which is not installed. "
                "Install it from Manage Video Models.")
    return unavailable_reason()


def reface(source: str, result: str, track_path: str, out_path: str, *, pad: int = 0, marks: bool = True,
           identity_every: int = 5, identity_frames: Sequence[int] = ()) -> Optional[Dict[str, Any]]:
    """Read ``result``, a changed copy of ``source``, where ``track_path``
    (from track_faces on ``source``) found the face, and write ``out_path``
    (``face_reface/1``): per frame the result's 106 landmarks when ``marks``,
    and on every ``identity_every``-th frame and on ``identity_frames`` the
    cosine between the two clips' face embeddings. ``identity_every`` 0
    compares no identity; so does a machine without the recognition file
    (identity_unavailable_reason), where every ``id_cos`` is null. Returns the
    file's content, or None when faces cannot be read here or the reading
    failed; then no file is left."""
    root = _model_root()
    if root is None:
        return None
    every = max(0, int(identity_every or 0))
    extra = sorted({int(i) for i in identity_frames}) if every else []
    if every and identity_unavailable_reason():
        logger.info("lip sync: identity not compared: %s", identity_unavailable_reason())
        every, extra = 0, []
    source = os.path.abspath(source)
    frames = _frame_count(source)
    compared = (-(-frames // every) + len(extra)) if every else 0
    job = {"job": "reface", "root": root, "source": source, "result": os.path.abspath(result),
           "track": os.path.abspath(track_path), "out": os.path.abspath(out_path), "pad": int(pad),
           "marks": bool(marks), "identity_every": every, "identity_frames": extra}
    return _worker_file(job, 60 + TRACK_SECONDS_PER_FRAME * frames + IDENTITY_SECONDS_PER_FRAME * compared)


# Shape checks: a mouth read against its cue track (one shape code per frame).
# The closed line and the open line, as shares of the way from the take's
# closed level to its open level. Provisional: no judged pair of takes
# supports either number.
SHAPE_CLOSED_SHARE = 0.25
SHAPE_OPEN_SHARE = 0.5
# A take whose mouth opens less than this, over the face's width, never opened:
# landmark jitter is about one film pixel, 0.01 of a 95 px face.
SHAPE_MIN_SWING = 0.01
# A rest this long is a pause. Provisional.
SHAPE_PAUSE_S = 0.3
OPEN_CUES = ("AH", "EH", "OH")
ROUND_CUES = ("OO", "OH")
CLOSURE_CUES = ("MBP",)

_SHAPE_RATES = ("closure_hit", "fv_hit", "open_vowel_hit", "rounding_hit")


def cue_runs(codes: Sequence[Optional[str]]) -> List[Tuple[Optional[str], int, int]]:
    """``(shape, first, end)`` for each run of equal codes, ``end`` exclusive."""
    runs: List[Tuple[Optional[str], int, int]] = []
    first = 0
    for i in range(1, len(codes) + 1):
        if i == len(codes) or codes[i] != codes[first]:
            runs.append((codes[first], first, i))
            first = i
    return runs


def _share(hits: Sequence[bool]) -> Optional[float]:
    return (sum(1 for h in hits if h) / len(hits)) if len(hits) else None


def _shape_rates(codes: Sequence[Optional[str]], opening: Sequence[Optional[float]],
                 width: Sequence[Optional[float]], teeth: Sequence[Optional[float]],
                 closed_line: float, open_line: float, median_width: Optional[float]) -> Dict[str, Any]:
    """The four rates of one cue sequence against one mouth, with the frames
    behind each miss. A frame or run whose mouth was not read is not counted."""
    out: Dict[str, Any] = {"closure_runs": 0, "closures_missed": [], "shut": [], "fv": [], "flat": []}
    closed = [opening[i] <= closed_line for i, c in enumerate(codes) if c in CLOSURE_CUES and opening[i] is not None]
    open_runs: List[bool] = []
    for shape, first, end in cue_runs(codes):
        read = [opening[i] for i in range(first, end) if opening[i] is not None]
        if shape in CLOSURE_CUES:
            out["closure_runs"] += 1
            if read and min(read) > closed_line:
                out["closures_missed"].append(first)
                out["shut"].extend(range(first, end))
        elif shape in OPEN_CUES and read:
            open_runs.append(max(read) >= open_line)
            if not open_runs[-1]:
                out["flat"].extend(range(first, end))
    fv: List[bool] = []
    for i, c in enumerate(codes):
        if c == "FV" and teeth[i] is not None:
            fv.append(teeth[i] > 0 and opening[i] is not None and opening[i] < open_line)
            if not fv[-1]:
                out["fv"].append(i)
    rounded = [width[i] < median_width for i, c in enumerate(codes)
               if c in ROUND_CUES and median_width is not None and width[i] is not None
               and opening[i] is not None and opening[i] > closed_line]
    out.update(closure_hit=_share(closed), fv_hit=_share(fv), fv_read=len(fv),
               open_vowel_hit=_share(open_runs), rounding_hit=_share(rounded))
    return out


def shape_checks(rows: Sequence[Mapping[str, Any]], fps: float, *,
                 closed_level: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """How far a mouth carried out its cue track. ``rows`` are a mouth report's
    frames in order, each with ``cue``, ``opening``, ``width`` and
    ``teeth_frac`` (any of them None where it was not read). None when no row
    has both a cue and an opening.

    ``closed_level`` is the opening of the take's shut mouth; when not given
    it is read from the rest frames. The closed and open lines sit between it
    and the opening the take reaches on its vowels. Each rate is None when it
    has nothing to count:

    - ``closure_hit``: share of read MBP frames at or under the closed line.
    - ``fv_hit``: share of the FV frames whose inner mouth was read
      (``fv_read`` of them) that show teeth with the mouth under the open line.
    - ``open_vowel_hit``: share of AH, EH and OH runs that reach the open line.
    - ``rounding_hit``: share of open OO and OH frames narrower than the
      take's median mouth.
    - ``silence_mad``: how much the opening wanders inside a pause.

    ``shifted`` (the cues a second late) and ``shuffled`` (their runs in
    another order) are the same rates for cues the mouth was not given, and
    ``margins`` is each rate less the larger of the two: a mouth that never
    opens shuts on every closure, and its margin of 0 says so. ``flags`` lists
    the frames behind each miss, by position in ``rows``."""
    import numpy as np
    from backend.services.mouth_pass import VOWELS

    codes = [r.get("cue") for r in rows]
    opening = [None if r.get("opening") is None else float(r["opening"]) for r in rows]
    if not any(c is not None and o is not None for c, o in zip(codes, opening)):
        return None
    width = [None if r.get("width") is None else float(r["width"]) for r in rows]
    teeth = [None if r.get("teeth_frac") is None else float(r["teeth_frac"]) for r in rows]
    n = len(rows)

    read = [o for o in opening if o is not None]
    if closed_level is None:
        rest = [o for c, o in zip(codes, opening) if c == "REST" and o is not None]
        closed_level = float(np.percentile(rest or read, 10))
    closed_level = float(closed_level)
    on_vowels = [o for c, o in zip(codes, opening) if c in VOWELS and o is not None]
    open_ref = float(np.percentile(on_vowels, 90)) if on_vowels else closed_level
    swing = max(open_ref - closed_level, SHAPE_MIN_SWING)
    closed_line = closed_level + SHAPE_CLOSED_SHARE * swing
    open_line = closed_level + SHAPE_OPEN_SHARE * swing
    widths_read = [w for w in width if w is not None]
    median_width = float(np.median(widths_read)) if widths_read else None

    def rates(sequence: Sequence[Optional[str]]) -> Dict[str, Any]:
        return _shape_rates(sequence, opening, width, teeth, closed_line, open_line, median_width)

    got = rates(codes)
    step = int(round(fps)) % n
    shifted = rates(codes[n - step:] + codes[:n - step])
    runs = cue_runs(codes)
    random.Random(0).shuffle(runs)
    shuffled = rates([shape for shape, first, end in runs for _ in range(end - first)])

    def null(rate: str) -> Optional[float]:
        seen = [c[rate] for c in (shifted, shuffled) if c[rate] is not None]
        return max(seen) if seen else None

    def margin(rate: str) -> Optional[float]:
        return None if got[rate] is None or null(rate) is None else got[rate] - null(rate)

    pause = math.ceil(round(SHAPE_PAUSE_S * float(fps), 6))
    wander = []
    for shape, first, end in cue_runs(codes):
        still = [opening[i] for i in range(first, end) if opening[i] is not None]
        if shape == "REST" and end - first >= pause and still:
            wander.append(float(np.median(np.abs(np.array(still) - np.median(still)))))

    return {
        **{rate: got[rate] for rate in _SHAPE_RATES},
        "fv_read": got["fv_read"],
        "silence_mad": float(np.median(wander)) if wander else None,
        "shifted": {rate: shifted[rate] for rate in _SHAPE_RATES},
        "shuffled": {rate: shuffled[rate] for rate in _SHAPE_RATES},
        "closure_hit_null": null("closure_hit"),
        "margins": {"closure": margin("closure_hit"), "fv": margin("fv_hit"),
                    "open_vowel": margin("open_vowel_hit"), "rounding": margin("rounding_hit")},
        "closure_runs": got["closure_runs"],
        "closures_missed": got["closures_missed"],
        "closed_line": closed_line,
        "open_line": open_line,
        "counts": {"MBP": sum(1 for c in codes if c in CLOSURE_CUES), "FV": codes.count("FV"),
                   "open_runs": sum(1 for shape, _, _ in cue_runs(codes) if shape in OPEN_CUES),
                   "round": sum(1 for c in codes if c in ROUND_CUES)},
        "provisional": True,
        "flags": {"shut": got["shut"], "fv": got["fv"], "flat": got["flat"]},
    }


def singing_verdict(clip_path: str, vocals: str, seek_s: float, *, preroll_s: float,
                    duration_s: float, correct: bool) -> Optional[Dict[str, Any]]:
    """Compare only the retained picture with the corresponding original vocal.
    A timing correction moves the picture window, never the vocal window."""
    series = _read_series(clip_path, vocals, seek_s)
    if not series:
        return None
    openings = series["openings"]
    pad = series["pad_frames"]
    start = round(preroll_s * FPS)
    count = round(duration_s * FPS)
    if len(openings) < count or count <= 0:
        return None
    start = min(start, len(openings) - count)

    def score(first):
        return correlate(openings[first:first + count], series["voice"], pad)

    raw = score(start)
    # Offsets in correlate are rounded to milliseconds. Match that precision
    # at both ends so a correction exactly on the boundary still fits.
    result = judge(raw, round(start / FPS, 3), round((len(openings) - count - start) / FPS, 3))
    if not result:
        return None
    if result["state"] == CORRECTABLE:
        shift = round(result["correction_s"] * FPS)
        moved = judge(score(start + shift)) if correct else None
        if moved and moved["state"] == IN_SYNC and moved["r"] > result["r"]:
            start += shift
            result = dict(moved, correction_s=shift / FPS, original_r=result["r"])
        else:
            result = judge(raw)
    result.update(trim_start_s=start / FPS, scored_window="kept")
    return result


def measure(clip_path: str, voice_path: str, voice_seek_s: float = 0.0,
            word_spans: Optional[List[List[float]]] = None) -> Optional[Dict[str, Any]]:
    """Score ``clip_path`` against the voice it was rendered to. ``voice_seek_s``
    is where the clip's first frame sits in ``voice_path``; ``word_spans`` are
    the sung words' ``[start_s, end_s]`` on the clip's own clock. None when no
    score can be made (unavailable_reason, or the measuring failed)."""
    series = _read_series(clip_path, voice_path, voice_seek_s)
    if not series:
        return None
    pad = series["pad_frames"]
    frames = len(series.get("openings") or [])
    word_frames = None
    if word_spans:
        word_frames = [any(a <= (i + 0.5) / FPS < b for a, b in word_spans) for i in range(frames)]
    return correlate(series.get("openings") or [], series.get("voice") or [], pad, FPS, word_frames)


def judge(score: Optional[Dict[str, Any]], early_margin_s: float = 0.0,
          late_margin_s: float = 0.0) -> Optional[Dict[str, Any]]:
    """``score`` with its verdict: ``state`` and, for a clip whose offset fits
    the spare footage (``early_margin_s`` before the cut, ``late_margin_s``
    after it), the ``correction_s`` to add to the trim. None for no score."""
    if not score:
        return None
    out = dict(score)
    frames, faces = int(score.get("frames") or 0), int(score.get("face_frames") or 0)
    r, best, offset = score.get("r"), score.get("best_r"), score.get("offset_s")
    if not frames or faces < MIN_FACE_SHARE * frames:
        out["state"] = UNREADABLE
    elif r is None or best is None:
        out["state"] = LOW
    elif best >= MIN_R and best - r >= MIN_GAIN:
        # A believed offset comes first: a late clip can still reach MIN_R at
        # no shift (a 2.3 s cut of the seed-777 render: 0.62 as cut, 0.90 at
        # 0.875 s; 0.87 once trimmed by its offset).
        if -float(early_margin_s) <= float(offset) <= float(late_margin_s):
            out["state"] = CORRECTABLE
            out["correction_s"] = float(offset)
        else:
            out["state"] = OFFSET
    elif r >= MIN_R:
        out["state"] = IN_SYNC
    else:
        out["state"] = LOW
    return out


def passes(verdict: Optional[Dict[str, Any]]) -> bool:
    """True when a render needs no other try: it follows the voice as it is or
    once corrected, or it could not be judged at all."""
    return not verdict or verdict.get("state") in (IN_SYNC, CORRECTABLE, UNREADABLE)


def better(a: Optional[Dict[str, Any]], b: Optional[Dict[str, Any]]) -> bool:
    """Whether verdict ``a`` is a better render than ``b``."""
    if b is None:
        return True
    if a is None:
        return False
    ka = (_RANK.get(a.get("state"), 0), a.get("best_r") if a.get("state") == CORRECTABLE else a.get("r") or -1)
    kb = (_RANK.get(b.get("state"), 0), b.get("best_r") if b.get("state") == CORRECTABLE else b.get("r") or -1)
    return ka > kb


def describe(record: Optional[Dict[str, Any]]) -> str:
    """One plain line for a log or a tool's answer."""
    if not record:
        return ""
    state = record.get("state")
    if state == IN_SYNC:
        return f"lip sync in step (r {record.get('r')})"
    if state == CORRECTABLE:
        return f"lip sync {abs(record.get('offset_s') or 0):.2f} s off, fits the spare footage (r {record.get('best_r')} once moved)"
    if state == OFFSET:
        return f"lip sync {abs(record.get('offset_s') or 0):.2f} s off, more than the spare footage (r {record.get('r')})"
    if state == UNREADABLE:
        return "lip sync not judged: no face in most frames"
    if state == NOT_SCORED:
        return f"lip sync not scored: {record.get('reason') or 'no measurement'}"
    return f"lip sync weak (r {record.get('r')}, best {record.get('best_r')})"
