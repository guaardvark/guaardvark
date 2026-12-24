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
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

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
