"""Long shots: one unbroken camera move longer than a single clip.

A video model renders a few seconds at a time (Wan 2.2 14B: 81 frames at
16 fps, about 5 s). A long shot is built as a chain of first/last-frame clips:
keyframe K0 opens segment 0, K1 ends it and opens segment 1, and so on, so
neighbouring segments meet on the same picture and the join needs no cut.

Stages, each started on its own so a person can look before the GPU is spent:

1. plan       the choreographer (a local chat model) turns a brief into one
              camera move from MOVES, a keyframe description every segment
              length, and the motion of each segment.
2. keyframes  built the way the move allows (KEYFRAME_BUILDERS). A push-in
              renders its destination first and nests it backwards: each
              earlier keyframe is the next one shrunk into the frame with the
              new border painted around it, so every keyframe holds the next
              and nothing is ever enlarged. A pull-back nests forwards from its
              first keyframe. A pan or crane is built forwards too: each
              keyframe is the one before slid along, with the strip that came
              into view painted. Other moves render each keyframe on its own.
              Any keyframe may be a supplied picture.
3. render     the take (render_take): by default one pass of the video model
              over the whole take with every keyframe pinned at its frame,
              then a temporal tone correction; segment engines are kept for
              comparison.
4. join       segment engines only: the clips joined without repeating the
              shared frames. Every take is measured for seams.

A project lives in one folder under OUTPUT_DIR/long_shots/<id>/ with its
state in project.json; there is no database table.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from backend.services import long_take_bridge_points as bridge_points, long_take_history as history, long_take_timeline as timeline

logger = logging.getLogger(__name__)

SEGMENT_MODEL = "wan22-14b-i2v"
KEYFRAME_MODEL = "moss-image"
# The model that paints the surroundings of a nested keyframe (masked
# sampling around a kept middle), whichever model rendered the middle.
NEST_MODEL = "moss-image"
# What makes a picture from the one before it (settings.picture_editor), and
# the image LoRA family that loads on each.
PICTURE_EDITORS = {
    "moss-image-edit": {"label": "MOSS-Image Edit", "lora_family": "moss-image"},
    "qwen-image-edit": {"label": "Qwen-Image-Edit", "lora_family": "qwen-image-edit"},
}
PICTURE_EDITOR = "moss-image-edit"
# Camera moves the choreographer may pick, and how their keyframes are built.
# Measured 2026-12-04 on a 30 s push-in (dead forest to faces on a tree):
# MOSS-Image Edit asked to "move the viewpoint forward" painted a new scene
# from the first keyframe on, and crop-and-refine kept the world but blurred
# and never changed the subject; nesting from the destination held both. A
# pan or crane is built forward from its opening: each keyframe keeps the part
# of the one before that is still in view and paints the strip that came into
# view (10 s pan and crane, 832x480, 2026-12-09: one world from end to end).
# Static and other moves render keyframes independently until a builder for
# them is measured.
MOVES = ("push_in", "pull_back", "pan_left", "pan_right", "crane_up", "crane_down", "track_left", "track_right",
         "follow", "static", "other")
KEYFRAME_BUILDERS = {
    "push_in": "nest_from_last", "pull_back": "nest_from_first",
    "pan_left": "shift_from_first", "pan_right": "shift_from_first",
    "crane_up": "shift_from_first", "crane_down": "shift_from_first",
    "track_left": "track_from_first", "track_right": "track_from_first",
}
# A track is a pan that keeps its character: the camera slides sideways beside
# someone walking with it. Each keyframe slides the background as a pan does
# and keeps the character, cut out of the first keyframe, where it stands; a
# thin ring round it is painted again so its edge meets the new background.
# Measured 2026-12-15 (640x352, 10 s, a cartoon duck marching along a
# hallway): the pan builder slid the duck out of frame by 9 s; the track
# builder kept the same duck stepping in place while the hallway slid past.
# Cutting the character from the keyframe before each time built a dark
# outline up round it; cutting it from the first keyframe with the ring
# repainted left only a thin line.
SHIFT_BUILDERS = ("shift_from_first", "track_from_first")
TRACK_RING_PX = 6
# How the keyframes of a move with no builder (static, other) are made:
# "draw" renders each one from its own words; "edit" makes each one a
# MOSS-Image Edit of the keyframe before it. Measured 2026-12-15 with a cartoon
# duck walking toward a camera through three rooms (640x352, Lightning): drawn
# keyframes gave a different duck every 5 s; edited ones gave the same duck in
# all three rooms.
KEYFRAME_CHAINS = ("auto", "draw", "edit")
# "auto" edits, when the editor is installed, where a character must stay the
# same: in a follow, in a take that opens on a supplied picture and in one with
# a cast. Drawn from words beside a supplied opening picture, the next picture
# was another woman, and the clip morphed the first into her (2026-12-24: face
# cosine 0.95 on the first frame, 0.47-0.60 from the middle on). The keyframes
# of any other static or other move are drawn.
# Keyframes made from the keyframe before them: nested (zoom, pan, crane) or edited.
BUILT_SOURCES = ("nest", "edit", "hold")
# In a clip-by-clip take a picture can also be "carry": the last frame of the
# clip before it, so that clip runs on freely and the next one goes straight on
# from it. It is taken when that clip is ready, not drawn (_carry_picture).
EDIT_KINDS = ("place", "pose", "object", "expression", "other")
# An edit asked to change the place that comes back this close to its source
# (mean gray difference, 0-255, both pictures 128 px wide) was ignored; it is
# made again on another seed, up to EDIT_TRIES times. Measured on the same
# tests: two ignored room changes 6.9 and 8.4, five real ones 52-67. A changed
# pose or held object moves too little of the frame to judge this way (7-16),
# so those edits are not checked.
EDIT_PLACE_MIN_DIFFERENCE = 25.0
EDIT_TRIES = 3

# Whether a picture or a clip still shows the character of the opening picture:
# the cosine of its face to that picture's (likeness_score.score_over). Measured
# 2026-12-24 on one woman at 1344x768: edits that changed the place 0.88-0.94,
# two other women in the same costume 0.64-0.65, edits that changed her pose
# 0.22-0.38. A face narrower than LIKENESS_MIN_FACE_PX or turned further than
# LIKENESS_MAX_TURN reads low whoever it is and is not judged.
LIKENESS_HOLDS = 0.70
# The same against photos of a cast member, taken on other days and at other
# angles: the "strong" line of likeness_score.LIKENESS_BANDS.
LIKENESS_PHOTOS = 0.55
LIKENESS_MIN_FACE_PX = 70
LIKENESS_MAX_TURN = 0.45
# The narrowest face in the opening picture (or a cast photo) others are
# compared with. The same two pictures of one woman against an opening face of
# 38 px read 0.85 and 0.79, of 24 px 0.63 and 0.55 (2026-12-25).
LIKENESS_MIN_REFERENCE_PX = 38
# Frames of a clip read for likeness.
LIKENESS_CLIP_FRAMES = 6

# Scale between neighbouring nested keyframes: 1.63 per 5 s took the measured
# push from a forest to a close-up of the tree's faces in six steps
# (2026-12-04). It is the only rate that has been rendered.
DEFAULT_NEST_ZOOM = 1.63
# What the nesting arithmetic allows, not a measured quality range: below 1.1
# the painted border is thinner than its feather, and above 4 the kept middle
# is under a sixteenth of the frame.
NEST_ZOOM_RANGE = (1.1, 4.0)
NEST_FEATHER = 48
# HD canvas a 16 GB card rendered cleanly for flf2v on this model
# (1280x736, 81 frames, Lightning, 2026-10-17).
DEFAULT_CANVAS = (1280, 736)
# How far the frame travels over the world between the keyframes of a pan or
# crane, as a fraction of the frame. Measured 2026-12-09 on 10 s takes: a pan
# at half a frame kept one world from end to end. A crane at half a frame did
# not: the painter stacked a second scene above the first, with its own
# horizon; at three tenths it continued the scene upward.
DEFAULT_SHIFT_STEPS = {"pan_left": 0.5, "pan_right": 0.5, "crane_up": 0.3, "crane_down": 0.3,
                       "track_left": 0.3, "track_right": 0.3}
# What the arithmetic allows: under a tenth leaves a painted strip thinner than
# its feather, and past nine tenths neighbours share almost nothing for the
# video model to move through.
SHIFT_STEP_RANGE = (0.1, 0.9)
# Which way the frame travels for each such move, across and down.
SHIFT_DIRECTIONS = {"pan_right": (1, 0), "pan_left": (-1, 0), "crane_up": (0, -1), "crane_down": (0, 1),
                    "track_right": (1, 0), "track_left": (-1, 0)}
PROMPT_SCHEDULES = ("take", "stretches")
MIN_DURATION_S = 4.0

# A frame-to-frame change this many times the median change around it is
# flagged. Measured on the single-pass takes of 2026-12-04 to 12-09 after tone
# correction: every keyframe join sat at 0.75-1.31x, and the hardest jump
# anywhere in a take at 1.78-2.02x (1.78 and 1.89 in the two 30 s takes, both
# at the same frame). 1.5 leaves the joins unmarked and marks those jumps.
SEAM_FLAG_RATIO = 1.5
SEAM_WINDOW = 8

STAGES = ("plan", "keyframes", "segments", "join")
# How long a stage that was claimed but never picked up by a worker keeps its
# claim (it may be waiting behind other work in the queue). A plan waits while
# a render or training job holds the GPU (gpu_check.TASKS_THAT_WAIT_THEIR_TURN).
STAGE_TTL_S = {"plan": 3 * 3600, "keyframes": 3 * 3600, "segments": 12 * 3600, "join": 1800}
# A running stage writes a heartbeat this often; one that has been silent for
# HEARTBEAT_DEAD_S lost its worker and gives the take back.
HEARTBEAT_S = 10
HEARTBEAT_DEAD_S = 120


class LongShotError(RuntimeError):
    pass


class LongShotNeedsModel(LongShotError):
    """A stage refused before it was claimed because a model it would use is
    not installed. ``model`` is the catalog key; ``install`` is how a page
    installs it (``{"kind", "body"}`` as frontend/src/stores/useModelDownloadsStore.js
    names the downloaders), or None when installing from the page would not help."""

    def __init__(self, message: str, model: str, install: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.model = model
        self.install = install


class LongShotNeedsComfyUI(LongShotError):
    """A stage refused before it was claimed because its renders run on ComfyUI
    and ComfyUI is not installed. ``missing`` is
    comfyui_update_service.not_installed's answer, so a page can offer the
    install and send the press again."""

    def __init__(self, missing: Dict[str, Any]):
        super().__init__(str(missing.get("message") or ""))
        self.missing = dict(missing)


class LongShotStopped(LongShotError):
    """The stage was stopped, or lost its claim on the take, while it ran."""


# ── storage ──────────────────────────────────────────────────────────────

def root_dir() -> Path:
    from backend.config import OUTPUT_DIR
    d = Path(OUTPUT_DIR) / "long_shots"
    d.mkdir(parents=True, exist_ok=True)
    return d


def project_dir(project_id: str) -> Path:
    if not re.fullmatch(r"ls_[0-9a-f]{12}", project_id or ""):
        raise LongShotError("unknown long shot")
    return root_dir() / project_id


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load(project_id: str) -> Dict[str, Any]:
    path = project_dir(project_id) / "project.json"
    if not path.exists():
        raise LongShotError("unknown long shot")
    return json.loads(path.read_text())


def save(project: Dict[str, Any]) -> Dict[str, Any]:
    project["updated_at"] = _now()
    d = project_dir(project["id"])
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "project.json.tmp"
    tmp.write_text(json.dumps(project, indent=2))
    os.replace(tmp, d / "project.json")
    return project


_LOCK_STATE = threading.local()


@contextmanager
def _locked(project_id: str):
    """Hold the take's file lock (re-entrant per thread): a render writing a
    finished clip back and a person editing the take meanwhile each load,
    change and save under it."""
    import fcntl
    d = project_dir(project_id)
    if not d.is_dir():
        raise LongShotError("unknown long shot")
    held = getattr(_LOCK_STATE, "held", None)
    if held is None:
        held = {}
        _LOCK_STATE.held = held
    key = str(d.resolve())
    depth = held.get(key, 0)
    if depth > 0:
        held[key] = depth + 1
        try:
            yield
        finally:
            held[key] -= 1
        return
    with open(d / "project.lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        held[key] = 1
        try:
            yield
        finally:
            held.pop(key, None)
            fcntl.flock(handle, fcntl.LOCK_UN)


def _stage_running_error(p: Dict[str, Any]) -> str:
    stage = p.get("stage")
    if is_clips(p):
        if stage == "keyframes":
            return "pictures are already running"
        if stage == "segments":
            return "clips are already running"
    return f"the {stage} stage is running"


def list_projects(limit: int = 50) -> List[Dict[str, Any]]:
    out = []
    for p in sorted(root_dir().glob("ls_*/project.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]:
        try:
            data = json.loads(p.read_text())
        except Exception:  # noqa: BLE001 — a damaged file is skipped, not fatal
            continue
        if data.get("parent"):
            continue  # a queued render belongs to its take, not to the list
        row = {k: data.get(k) for k in ("id", "title", "brief", "duration_s", "status", "stage",
                                        "created_at", "updated_at", "final_path")}
        clips = is_clips(data)
        row["method"] = "clips" if clips else "smooth"
        if clips:
            segs = (data.get("plan") or {}).get("segments") or []
            row["clips_total"] = len(segs)
            row["clips_ready"] = sum(
                1 for s in segs
                if (s.get("own") and s["own"].get("path"))
                or (s.get("status") == "done" and s.get("path"))
            )
        out.append(row)
    return out


def under_way() -> Optional[str]:
    """The name of a take, or of a render queued from one, that is working or
    waiting for its turn, or None. A stage whose worker is gone does not count."""
    for path in root_dir().glob("ls_*/project.json"):
        try:
            p = json.loads(path.read_text())
        except Exception:  # noqa: BLE001 — a damaged file is skipped, not fatal
            continue
        finish = p.get("finish") or {}
        stitching = (finish.get("status") == "running"
                     and time.time() - float(finish.get("started_at") or 0) < STAGE_TTL_S["join"])
        if stitching or (p.get("status") == "running" and not _lost(p)):
            return p.get("title") or "Long Take"
    return None


# ── segment arithmetic ───────────────────────────────────────────────────

def max_duration_s(model: str = SEGMENT_MODEL) -> float:
    """The longest take ``model`` samples: whole segments inside the
    long_take max_frames it declares."""
    from backend.services.video_model_registry import model_capabilities
    caps = model_capabilities(model)
    clip = int(caps.get("max_frames") or 81)
    fps = int(caps.get("native_fps") or 16)
    ceiling = int((caps.get("long_take") or {}).get("max_frames") or clip)
    return max(1, (ceiling - 1) // (clip - 1)) * (clip - 1) / fps


def render_estimate(settings: Dict[str, Any], total_frames: int) -> Optional[Dict[str, Any]]:
    """Wall-clock estimate for one single-pass render, from the takes the model
    records as measured: interpolated between them by frames times pixels, and
    in proportion to the nearest one outside them. None when the model records
    none. ``measured`` is true only for a recorded length, canvas and speed.
    The Standard speed has no long-take timing; it is the Lightning figure
    times the model's ``standard_slowdown``."""
    from backend.services.video_model_registry import model_capabilities
    model = settings.get("segment_model") or SEGMENT_MODEL
    caps = model_capabilities(model)
    spec = caps.get("long_take") or {}
    points = [m for m in [spec.get("measured") or {}, *(spec.get("measured_more") or [])]
              if m.get("seconds") and m.get("frames") and m.get("width") and m.get("height")]
    if not points:
        return None
    speed = _speed_profile(model, settings.get("speed_profile")) or "standard"
    timed = sorted((m for m in points if m.get("speed_profile") == speed),
                   key=lambda m: m["frames"] * m["width"] * m["height"])
    slowdown = 1.0
    if not timed:
        slowdown = float(spec.get("standard_slowdown") or 0)
        timed = sorted((m for m in points if m.get("speed_profile") != "standard"),
                       key=lambda m: m["frames"] * m["width"] * m["height"])
        if speed != "standard" or not slowdown or not timed:
            return None

    def work(m):
        return m["frames"] * m["width"] * m["height"]

    w, h = int(settings.get("width") or timed[-1]["width"]), int(settings.get("height") or timed[-1]["height"])
    asked = total_frames * w * h
    lo = max((m for m in timed if work(m) <= asked), key=work, default=None)
    hi = min((m for m in timed if work(m) >= asked), key=work, default=None)
    if lo and hi and work(lo) != work(hi):
        seconds = lo["seconds"] + (hi["seconds"] - lo["seconds"]) * (asked - work(lo)) / (work(hi) - work(lo))
    else:
        near = lo or hi
        seconds = near["seconds"] * asked / work(near)
    basis = min(timed, key=lambda m: abs(work(m) - asked))
    fps = int(caps.get("native_fps") or 16)
    return {
        "seconds": int(round(seconds * slowdown)),
        "speed_profile": speed,
        "measured": bool(slowdown == 1.0 and any(
            (m["frames"], m["width"], m["height"]) == (total_frames, w, h) for m in timed)),
        "card_vram_gb": basis.get("card_vram_gb"),
        "basis": {"seconds": basis["seconds"], "frames": basis["frames"], "take_s": round(basis["frames"] / fps),
                  "width": basis["width"], "height": basis["height"], "speed_profile": basis.get("speed_profile")},
    }


def duration_choices(settings: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Every length a take can have on the model, with the render estimate at
    each offered shape and size and each speed the model declares:
    ``estimates[ratio][size][speed]``. Lightning without its LoRAs renders at
    standard steps, and is estimated as such."""
    s = {**default_settings(), **(settings or {})}
    model = s.get("segment_model") or SEGMENT_MODEL
    step_s = segment_layout(MIN_DURATION_S, model)["segment_s"]
    rows = []
    for n in range(1, int(round(max_duration_s(model) / step_s)) + 1):
        layout = segment_layout(n * step_s, model)
        est = {ratio: {size: {speed: render_estimate({**s, "width": wh[0], "height": wh[1], "speed_profile": speed},
                                                     layout["total_frames"])
                              for speed in ("lightx2v-4", "standard")}
                       for size, wh in sizes.items()}
               for ratio, sizes in canvases(model).items()}
        rows.append({"segments": n, "duration_s": round(n * step_s, 3), "total_frames": layout["total_frames"],
                     "estimates": est})
    return rows


# How long this machine's own clips took, once each had the GPU: the recorded
# timings are one 16 GB card's, and another 16 GB card took 788 s for a clip
# they put at 478 s (1280x736, Lightning, 2026-12-25).
CLIP_TIMES_FILE = "clip_times.json"
CLIP_TIMES_KEPT = 5


def _clip_time_key(settings: Dict[str, Any], frames: int, model: Optional[str] = None) -> str:
    model = model or settings.get("segment_model") or SEGMENT_MODEL
    speed = _speed_profile(model, settings.get("speed_profile")) or "standard"
    return f"{model}|{speed}|{int(frames)}|{int(settings['width'])}x{int(settings['height'])}"


def _clip_times() -> Dict[str, List[float]]:
    try:
        times = json.loads((root_dir() / CLIP_TIMES_FILE).read_text())
        return {str(k): [float(x) for x in v] for k, v in times.items() if v}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def _note_clip_time(settings: Dict[str, Any], frames: int, model: str, seconds: float) -> None:
    """Keep how long a clip took here. An estimate only: failing to write it fails nothing."""
    try:
        times, key = _clip_times(), _clip_time_key(settings, frames, model)
        times[key] = [*times.get(key, []), round(seconds, 1)][-CLIP_TIMES_KEPT:]
        tmp = root_dir() / f"{CLIP_TIMES_FILE}.tmp"
        tmp.write_text(json.dumps(times, indent=1))
        os.replace(tmp, root_dir() / CLIP_TIMES_FILE)
    except Exception as e:  # noqa: BLE001
        logger.debug("long shot: clip time not kept: %s", e)


def clip_estimate(settings: Dict[str, Any], frames: int) -> Optional[Dict[str, Any]]:
    """render_estimate for one clip, from this machine's own clips once it has
    made any: at this size, else the recorded figure times how much slower or
    faster this machine was at the nearest size it has made. ``here`` is true
    when the figure comes from this machine."""
    from statistics import median
    said = render_estimate(settings, frames)
    if not said or not settings.get("width") or not settings.get("height"):
        return said
    times, key = _clip_times(), _clip_time_key(settings, frames)
    if key in times:
        return {**said, "seconds": int(round(median(times[key]))), "measured": True, "here": True}
    group, pixels = key.rsplit("|", 1)[0], int(settings["width"]) * int(settings["height"])
    near = []
    for other, took in times.items():
        head, size = other.rsplit("|", 1)
        width, height = (int(x) for x in size.split("x"))
        there = render_estimate({**settings, "width": width, "height": height}, frames) if head == group else None
        if there and there["seconds"]:
            near.append((abs(width * height - pixels), median(took) / there["seconds"]))
    if not near:
        return said
    return {**said, "seconds": int(round(said["seconds"] * min(near)[1])), "measured": False, "here": True}


def segment_layout(duration_s: float, model: str = SEGMENT_MODEL) -> Dict[str, Any]:
    """How many segments a shot of ``duration_s`` takes on ``model``.

    Each segment is the model's longest clip. Neighbours share a frame, so
    ``n`` segments of ``f`` frames make ``n * (f - 1) + 1`` frames."""
    from backend.services.video_model_registry import model_capabilities
    caps = model_capabilities(model)
    frames = int(caps.get("max_frames") or 81)
    fps = int(caps.get("native_fps") or 16)
    step_s = (frames - 1) / fps
    duration_s = float(duration_s)
    longest = max_duration_s(model)
    if not MIN_DURATION_S <= duration_s <= longest:
        raise LongShotError(
            f"A long take on this model runs from {MIN_DURATION_S:g} to {longest:g} seconds; "
            f"{duration_s:g} was asked for.")
    n = max(1, math.ceil(round(duration_s / step_s, 3)))
    return {
        "segments": n,
        "keyframes": n + 1,
        "frames_per_segment": frames,
        "fps": fps,
        "segment_s": round(step_s, 3),
        "total_frames": n * (frames - 1) + 1,
        "total_s": round((n * (frames - 1) + 1) / fps, 2),
    }


def is_clips(project: Dict[str, Any]) -> bool:
    """Whether a take (or its settings) is made clip by clip: one stored clip
    per picture, each landing on the next picture, the last running free."""
    settings = project.get("settings") if isinstance(project.get("settings"), dict) else project
    return (settings or {}).get("engine") == "clips"


def clip_layout(pictures: int, model: str = SEGMENT_MODEL) -> Dict[str, Any]:
    """The layout of a clip-by-clip take of ``pictures`` pictures on ``model``:
    every picture opens one clip of the model's longest length, so the take is
    as long as its pictures and has no upper limit. Joined clips share the
    picture between them, as in segment_layout."""
    from backend.services.video_model_registry import model_capabilities
    caps = model_capabilities(model)
    frames = int(caps.get("max_frames") or 81)
    fps = int(caps.get("native_fps") or 16)
    n = int(pictures)
    if n < 1:
        raise LongShotError("a take needs at least one picture")
    return {
        "segments": n,
        "keyframes": n,
        "frames_per_segment": frames,
        "fps": fps,
        "segment_s": round((frames - 1) / fps, 3),
        "total_frames": n * (frames - 1) + 1,
        "total_s": round((n * (frames - 1) + 1) / fps, 2),
    }


def _row_id() -> str:
    return uuid.uuid4().hex[:8]


def _clip_row(index: int, motion: str = "") -> Dict[str, Any]:
    """A clip not made yet. ``id`` names the row through reorders and through
    a render that finishes after the row has moved."""
    return {"id": _row_id(), "index": index, "motion": motion, "path": None, "status": "pending", "error": None,
            "seed": None, "render_s": None, "by_hand": False, "versions": []}


# ── choreographer ────────────────────────────────────────────────────────

CHOREOGRAPHER_SYSTEM = """You are the choreographer for ONE continuous, unbroken film shot. There are no cuts.
A video model will animate the shot a few seconds at a time, between keyframes you describe.
Neighbouring keyframes are joined by the model, so each keyframe must be reachable from the one
before it by the camera move and the action alone, in the seconds between them.

Rules:
- One camera move for the whole shot, at one steady speed (for example a slow push forward, a slow
  crane up, a slow orbit left). Name it once in "camera". Never cut, never jump, never change lens.
- The world, light, palette, weather and art style stay the same in every keyframe. Put them in "look".
- Each keyframe "frame" describes the picture at that moment, in one or two plain sentences, as a
  still image prompt: subject, where it sits in the frame, how big, what is around it. Describe the
  picture, not the camera ("A dead forest seen from low among the trunks...", not "The camera is...").
  Write each frame complete on its own; do not say "same as before".
- Anything the camera reaches later must already be in the earlier keyframes: small in the distance,
  or partly hidden behind something nearer. A keyframe never shows a large thing that was not in the
  one before it. New things arrive by getting closer, coming out from behind something, or moving in.
- Between neighbouring keyframes the change must be modest: what the camera move covers in the
  segment's seconds, plus small action. Big reveals are spread across several keyframes.
- Pick the camera move in "move", one of: push_in (the camera travels toward one point, which stays near
  the middle of the frame), pull_back (the opposite), pan_left, pan_right, crane_up, crane_down, track_left, track_right, follow, static, other.
  push_in and pull_back are for a camera that travels toward or away from something that stays where it is.
  follow is for a camera that travels WITH a character who goes somewhere: it backs away in front of the
  character or trails behind it while the places around them change (a walk from room to room, a run down a
  street). Whenever the character itself walks, runs, flies or drives from one place to another, the move is
  follow, even if the camera "backs away" or "pulls back" in front of it. track_left and track_right are for a
  camera that slides sideways alongside a character walking the same way, the character staying in the
  middle of the frame while the place slides past behind it; a track keeps its character at the same size
  and place in every keyframe. A sideways camera with no character walking along beside it (a street, a
  landscape, a room) is pan_left or pan_right, never a track. For push_in, the last keyframe is the destination: describe it with the
  most care.
- Each segment gets "motion": what moves during that segment, camera first, in the present tense,
  one or two sentences (for example "The camera keeps gliding forward through the fog; the
  branches sway slightly and one face slowly opens its eyes."). Use the same camera wording in
  every segment so the speed carries across the joins.
- When a character walks, runs or climbs, the motion of every segment they do it in says so in full, however
  the place changes: that they keep stepping without stopping, what their legs and arms do, and the pace
  ("She keeps walking toward the camera with long steady steps, one foot after the other, her arms swinging,
  while the camera moves backward in front of her at her pace"). The video model lets a character it is not
  told about stand still or glide.
- When the person asks for the camera to turn quickly (suddenly, in a flash) to look at something else,
  give that segment "turn": true; the keyframe at its end shows the new view, and its motion says the
  turn in plain words ("the camera turns quickly to the right to the fireplace"), never "whip pan".
  Leave "turn" out of every other segment.
- Write only what is seen. No sound, no text on screen, no story narration.

Answer with JSON only:
{"title": "...", "move": "push_in", "camera": "...", "look": "...",
 "keyframes": [{"t": 0, "frame": "..."}, {"t": 5.0, "frame": "..."}],
 "segments": [{"motion": "...", "turn": false}]}"""


def _choreographer_user(brief: str, layout: Dict[str, Any], style: Optional[str],
                        start_caption: Optional[str], end_caption: Optional[str] = None,
                        kept: Optional[Dict[int, str]] = None, from_opening: bool = False,
                        ending: bool = False) -> str:
    times = layout.get("keyframe_times") or [round(i * layout["segment_s"], 2) for i in range(layout["keyframes"])]
    lines = [
        f"Brief: {brief.strip()}",
        f"Length: {layout['total_s']} seconds, one continuous shot.",
        f"Keyframes: exactly {layout['keyframes']}, at t = {', '.join(str(t) for t in times)} seconds.",
        f"Segments: exactly {layout['segments']}, from keyframe i to keyframe i+1 at the listed times.",
    ]
    if style:
        lines.append(f"Look the person asked for: {style.strip()}")
    if start_caption:
        lines.append(f"The shot must open on this existing picture (keyframe 0 describes it): {start_caption.strip()}")
    if from_opening:
        lines.append("The later keyframes are made out of that picture, so whoever is in it stays the same: the same "
                     "person in the same clothes, at the same size and distance, seen from the same side, while the "
                     "place around them changes. Do not use push_in. Every frame says the time of day, the weather "
                     "and the light.")
    if end_caption:
        lines.append(f"The shot must end on this existing picture (the last keyframe describes it): {end_caption.strip()}")
    for i, text in sorted((kept or {}).items()):
        lines.append(f"Keyframe {i} is an existing picture that stays in the shot"
                     + (f" (keyframe {i} describes it): {text.strip()}" if text.strip() else "."))
    if ending:
        lines.append('The video runs on after the last keyframe, with no keyframe after it. Add "ending" to the JSON, '
                     'beside "segments": the motion of that stretch, written like the others. It carries on the same '
                     "action and the same camera move at the same pace, and brings in nothing new.")
    return "\n".join(lines)


def _chat_json(model: str, system: str, user: str) -> str:
    import ollama
    from backend.services.director_service import SCENE_NUM_CTX, make_room
    from backend.utils.ollama_resource_manager import request_options, think_payload
    last = None
    for attempt in range(3):
        try:
            # The window the model is sized at (loaded or about to be): a fixed
            # one made Ollama reload a model Keep ready had pinned, and the
            # request then hung with every later one (Ollama 0.40.22, 2026-12-16).
            options = request_options(model, temperature=0.6, num_predict=4096)
            make_room(model, options.get("num_ctx") or SCENE_NUM_CTX)
            resp = ollama.chat(
                model=model, format="json",
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                options=options,
                **think_payload(model),
            )
            return resp["message"]["content"]
        except Exception as e:  # noqa: BLE001 — connection refused while Ollama starts
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise LongShotError(f"the chat model did not answer: {last}")


def _validate_plan(data: Any, layout: Dict[str, Any]) -> List[str]:
    problems = []
    if not isinstance(data, dict):
        return ["the answer is not a JSON object"]
    kfs, segs = data.get("keyframes"), data.get("segments")
    if not isinstance(kfs, list) or len(kfs) != layout["keyframes"]:
        problems.append(f"keyframes must be a list of exactly {layout['keyframes']}, got "
                        f"{len(kfs) if isinstance(kfs, list) else 'none'}")
    if not isinstance(segs, list) or len(segs) != layout["segments"]:
        problems.append(f"segments must be a list of exactly {layout['segments']}, got "
                        f"{len(segs) if isinstance(segs, list) else 'none'}")
    for i, k in enumerate(kfs if isinstance(kfs, list) else []):
        if not isinstance(k, dict) or not str(k.get("frame") or "").strip():
            problems.append(f"keyframe {i} has no frame description")
    for i, s in enumerate(segs if isinstance(segs, list) else []):
        if not isinstance(s, dict) or not str(s.get("motion") or "").strip():
            problems.append(f"segment {i} has no motion")
    if not str(data.get("camera") or "").strip():
        problems.append("camera is empty")
    return problems


CONTINUITY_SYSTEM = """You check the keyframes of ONE continuous camera shot for continuity, like a script
supervisor. The camera never cuts, so a keyframe can only show what the keyframe before it already
showed, seen closer or from a little further along the move. Fix the plan:

1. Make a list of every important thing in the LAST keyframe and in the middle keyframes.
2. Each of them must already be present in keyframe 0: tiny in the far distance, seen between nearer
   things, or partly hidden. If keyframe 0 does not show it, rewrite keyframe 0 (and the keyframes up to
   where it was first mentioned) so it is there, small and far away, and grows steadily keyframe by keyframe.
3. Things may also enter by moving into frame (a bird flying in) when the motion of the segment says so.
4. Rewrite every "frame" as a picture description for an image generator. Never write "the camera".
5. Keep the same number of keyframes and segments, the same move, camera and look.
6. When you are told that keyframe 0 is an existing picture, copy its "frame" as it is, whatever it leaves out.
   What it does not show comes into view on the way: from behind something nearer, or from the side.

Answer with the corrected plan as JSON only, in the same shape you were given."""


def _continuity_pass(chat_model: str, data: Dict[str, Any], layout: Dict[str, Any],
                     opens_on_picture: bool = False) -> Optional[Dict[str, Any]]:
    """One review of a valid plan for things that appear from nowhere. Returns
    the corrected plan, or None when the review is unusable (the draft stands)."""
    user = json.dumps(data, indent=1)
    if opens_on_picture:
        user = "Keyframe 0 is an existing picture.\n\n" + user
    raw = _chat_json(chat_model, CONTINUITY_SYSTEM, user)
    try:
        fixed = json.loads(raw)
    except ValueError:
        return None
    if _validate_plan(fixed, layout):
        return None
    return fixed


def _edit_installed() -> bool:
    try:
        from backend.services.comfyui_image_generator import ComfyUIImageGenerator
        return ComfyUIImageGenerator().moss_edit_installed()
    except Exception as e:  # noqa: BLE001 — not known to be installed
        logger.debug("long shot: MOSS-Image Edit check failed: %s", e)
        return False


def _editor_installed(editor: str) -> bool:
    try:
        from backend.services.comfyui_image_generator import ComfyUIImageGenerator
        gen = ComfyUIImageGenerator()
        return gen.qwen_edit_installed() if editor == "qwen-image-edit" else gen.moss_edit_installed()
    except Exception as e:  # noqa: BLE001 — not known to be installed
        logger.debug("long shot: %s check failed: %s", editor, e)
        return False


def picture_editor(settings: Optional[Dict[str, Any]]) -> str:
    """The editor a take makes a picture from the one before with."""
    editor = (settings or {}).get("picture_editor")
    return editor if editor in PICTURE_EDITORS else PICTURE_EDITOR


def picture_editors() -> List[Dict[str, Any]]:
    """Every picture editor a take can be set to, and whether it is installed."""
    from backend.services.image_lora_choices import family_label
    return [{"id": eid, "label": row["label"], "installed": _editor_installed(eid),
             "lora_family": {"id": row["lora_family"], "label": family_label(row["lora_family"])}}
            for eid, row in PICTURE_EDITORS.items()]


def image_lora_families(settings: Dict[str, Any]) -> List[str]:
    """The model families a take's image LoRAs may be made for: the model that
    draws its pictures, the editor that makes one from the one before, and the
    model that paints between two and redraws."""
    from backend.services import image_lora_choices as choices
    families = [choices.model_lora_family(settings.get("keyframe_model") or KEYFRAME_MODEL),
                PICTURE_EDITORS[picture_editor(settings)]["lora_family"], choices.model_lora_family(NEST_MODEL)]
    return [f for f in dict.fromkeys(families) if f]


def resolve_chain(setting: Optional[str], move: str, character: bool = False) -> str:
    """How a move's keyframes are made from the take's keyframe_chain setting:
    "edit" or "draw". A move with a builder ignores it. ``character``: the take
    has someone to keep the same (keeps_character)."""
    if KEYFRAME_BUILDERS.get(move):
        return "draw"
    setting = setting or "auto"
    if setting == "auto":
        return "edit" if (move == "follow" or character) and _edit_installed() else "draw"
    return setting


def keeps_character(p: Dict[str, Any]) -> bool:
    """Whether the take has a character given to it: an opening picture someone
    supplied, or a cast."""
    keys = (p.get("plan") or {}).get("keyframes") or []
    return bool(p.get("start_image") or (p.get("settings") or {}).get("subject_ids")
                or (keys and keys[0].get("source") == "file"))


TURN_PLACE_SYSTEM = """A continuous shot has keyframes described in order. Somewhere in it the camera
turns quickly to look at something else. Which keyframe is the FIRST one that shows the view the camera
turns to? Not a keyframe of the turn in progress: the first that shows the new view itself.
Answer with JSON only: {"keyframe": <index>}"""


def place_turn(chat_model: str, data: Dict[str, Any]) -> Optional[int]:
    """Put a planned quick turn where the view changes, and return the index
    of the first keyframe that shows the view turned to; None leaves the plan
    as drawn. The chat model is asked only which keyframe that is: asked for
    the whole plan, it put the turn a stretch early or late, or drew the turn
    in progress as a keyframe of its own, in two plans of three (2026-12-16).
    The stretch that ends on that keyframe takes the turn; the keyframes before
    it hold the opening picture."""
    kfs = data.get("keyframes") or []
    if len(kfs) < 2:
        return None
    user = json.dumps({"keyframes": [{"index": i, "frame": str(k.get("frame") or "")} for i, k in enumerate(kfs)]},
                      indent=1)
    try:
        found = json.loads(_chat_json(chat_model, TURN_PLACE_SYSTEM, user)).get("keyframe")
        at = int(found)
    except (ValueError, TypeError, AttributeError, LongShotError) as e:
        logger.info("long shot: where the turn lands was not found (%s); the plan stands", e)
        return None
    if not 1 <= at < len(kfs):
        return None
    for i, seg in enumerate(data["segments"]):
        if isinstance(seg, dict):
            seg["turn"] = i == at - 1
    # A held keyframe shows the opening picture, so its words say so.
    for i in range(1, at):
        kfs[i]["frame"] = str(kfs[0].get("frame") or "")
    return at


def keyframe_sources(move: str, count: int, chain: str = "draw") -> List[str]:
    """How each keyframe of a move is made: render (a still of its own),
    nest (built from its neighbour toward the anchor), edit (an edit of the
    keyframe before it, for a move with no builder when ``chain`` is "edit")
    or file (supplied)."""
    builder = KEYFRAME_BUILDERS.get(move)
    if builder == "nest_from_last":
        return ["nest"] * (count - 1) + ["render"]
    if builder == "nest_from_first":
        return ["render"] + ["nest"] * (count - 1)
    if builder in SHIFT_BUILDERS:
        return ["render"] + ["nest"] * (count - 1)
    if chain == "edit":
        return ["render"] + ["edit"] * (count - 1)
    return ["render"] * count


def choreograph(brief: str, layout: Dict[str, Any], *, style: Optional[str] = None,
                start_caption: Optional[str] = None, end_caption: Optional[str] = None,
                model: Optional[str] = None, chain: str = "draw",
                kept: Optional[Dict[int, str]] = None, character: bool = False,
                ending: bool = False) -> Dict[str, Any]:
    """Ask a local chat model for the shot plan; one corrective retry, then an
    honest error. ``kept`` maps a keyframe slot between the first and the last
    to the description of a picture that stays there. ``character``: the take
    has someone to keep the same (keeps_character). ``ending``: the plan's
    ``ending`` is the note of a clip that runs on from the last keyframe."""
    from backend.services.music_video_director import _director_candidates
    chat_model = _director_candidates(model)[0]
    # A push-in is built back from its destination, which nobody supplied here:
    # it would be drawn from words, with someone else in it.
    from_opening = bool(start_caption) and not end_caption and resolve_chain(chain, "other", character) == "edit"
    user = _choreographer_user(brief, layout, style, start_caption, end_caption, kept, from_opening, ending)
    raw = _chat_json(chat_model, CHOREOGRAPHER_SYSTEM, user)
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    problems = _validate_plan(data, layout)
    if from_opening and isinstance(data, dict) and str(data.get("move") or "").strip().lower() == "push_in":
        problems.append('move cannot be push_in when the shot opens on an existing picture: use follow, static or '
                        'another move, and say so in "camera" and in every "motion"')
    if problems:
        logger.info("long shot choreographer retry (%s): %s", chat_model, "; ".join(problems))
        fix = (user + "\n\nYour previous answer had these problems: " + "; ".join(problems)
               + ". Answer again with the full JSON, fixing them.")
        raw = _chat_json(chat_model, CHOREOGRAPHER_SYSTEM, fix)
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        problems = _validate_plan(data, layout)
        if problems:
            raise LongShotError(f"the choreographer ({chat_model}) returned an unusable plan: {'; '.join(problems)}")
    # The review may drop the ending; the draft's stands then. With none at all
    # the last stretch's note is carried on, never an empty one: the video
    # model has only the note to go by after the last picture.
    runs_on = str(data.get("ending") or "").strip()
    # Turns are the person's choice: the continuity review may rewrite the
    # pictures, but the stretches the draft turned in keep their turn.
    turns = [isinstance(seg, dict) and seg.get("turn") is True for seg in data["segments"]]
    # The review puts everything the camera reaches into the keyframes before
    # it, which is right for a travelling camera and wrong for a turn: it drew
    # the view turned to into the opening, and the change of view then came a
    # stretch before the turn (2026-12-16). A plan with a turn is not reviewed.
    reviewed = None if any(turns) else _continuity_pass(chat_model, data, layout, bool(start_caption))
    if reviewed is None:
        logger.info("long shot continuity review %s; keeping the draft plan",
                    "skipped for a plan with a quick turn" if any(turns) else "unusable")
    else:
        data = reviewed
        runs_on = str(data.get("ending") or "").strip() or runs_on
        for seg, turned in zip(data["segments"], turns):
            if turned and isinstance(seg, dict):
                seg["turn"] = True
    if start_caption:
        # What the picture shows, not what the plan would like it to show.
        data["keyframes"][0]["frame"] = start_caption
    times = layout.get("keyframe_times") or [round(i * layout["segment_s"], 2) for i in range(layout["keyframes"])]
    turned_to = place_turn(chat_model, data) if any(turns) else None
    move = str(data.get("move") or "other").strip().lower()
    move = move if move in MOVES else "other"
    if KEYFRAME_BUILDERS.get(move) and any(isinstance(seg, dict) and seg.get("turn") is True
                                           for seg in data["segments"]):
        # A turn lands on a view of its own; a zoom, pan or track builds each
        # keyframe out of the one before, so the view after the turn would be
        # more of the place the camera turned away from.
        move = "other"
    if from_opening and move == "push_in":
        move = "other"
    sources = keyframe_sources(move, layout["keyframes"], resolve_chain(chain, move, character))
    if turned_to:
        # Before the turn the shot holds on its opening picture.
        sources[1:turned_to] = ["hold"] * (turned_to - 1)
    return {
        "chat_model": chat_model,
        "continuity_reviewed": reviewed is not None,
        "title": str(data.get("title") or "").strip()[:120],
        "move": move,
        "camera": str(data["camera"]).strip(),
        "look": str(data.get("look") or style or "").strip(),
        "keyframes": [
            {
                "index": i, "t": times[i],
                "frame": str(k["frame"]).strip(),
                "source": sources[i],
                "path": None, "status": "pending", "error": None,
            }
            for i, k in enumerate(data["keyframes"])
        ],
        "segments": [
            {"index": i, "motion": str(s["motion"]).strip(), "path": None, "status": "pending",
             "error": None, "seed": None, "render_s": None,
             # The wand keeps a note the person wrote (by_hand True); a take
             # planned before the mark existed has none, which reads as unknown.
             "by_hand": False,
             # A quick turn the person asked for gets the measured timing (TURN_DEFAULT).
             **({"turn": dict(TURN_DEFAULT)} if s.get("turn") is True else {})}
            for i, s in enumerate(data["segments"])
        ],
        **({"ending": runs_on or str(data["segments"][-1]["motion"]).strip()} if ending else {}),
    }


# ── a described video: separate shots joined by cuts ─────────────────────

# The most shots one plan holds: their fields fill the window the Director's models are sized at (SCENE_NUM_CTX).
SHOTS_MAX = 12
SHOTS_MAX_PLACES = 4
SHOTS_RULES = """This film is made of separate shots joined by straight cuts. Each shot is one clip of {seconds} seconds that opens on a
still picture of its own, which a video model then sets in motion.

- The shots tell the brief from its beginning to its end, one step each, and no step twice. The first shot shows where
  we are and who is there; the last one shows how the brief ends, in the place it ends in.
- "framing" changes from shot to shot: wide to show a place, close for what a face or a pair of hands says. Never the
  same framing three times in a row.
- "action" is the moment the shot opens on, written as a still: never "the camera", never "then".
- "motion" is what happens in the {seconds} seconds after it, in one or two sentences in the present tense. First what the
  people and things do: one small, physical thing that can be done in that time. Someone who walks or runs keeps going, step
  after step. Then what the camera does: one slow move, or "The camera holds still."
- The film has no voices. People who talk are shown talking, with their faces and hands; what they say is never written."""


def _shot_problems(data: Dict[str, Any]) -> List[str]:
    shots, problems = data.get("shots") or [], []
    seen = [i + 1 for i, s in enumerate(shots)
            if re.search(r"\bcamera\b", f"{s.get('action')} {s.get('around')} {s.get('detail')}", re.IGNORECASE)]
    if seen:
        problems.append(f"shot {', '.join(map(str, seen))} speaks of the camera in its picture: keep the camera in \"motion\"")
    framed = [s.get("framing") for s in shots]
    if any(a == b == c for a, b, c in zip(framed, framed[1:], framed[2:])):
        problems.append("three shots in a row have the same framing: change one of them")
    told = [" ".join(str(s.get("action") or "").lower().split()) for s in shots]
    if len(set(told)) < len(told):
        problems.append("two shots show the same action: give each its own step of the story")
    return problems


def plan_shots(brief: str, layout: Dict[str, Any], *, style: Optional[str] = None, **_: Any) -> Dict[str, Any]:
    """The plan of a described video: the Director's shots as a take's rows. Every picture is drawn on
    its own and, after the first, marked ``cut``, so no clip travels from one shot into the next."""
    from backend.services import director_service as director
    n = int(layout["keyframes"])
    seconds = f"{float(layout['segment_s']):g}"
    motion = {"type": "string", "minLength": 30, "maxLength": 320}
    result = director.plan(director.DirectorBrief(
        mode=director.DirectorMode.SCENE, concept=brief, num_shots=n, style=style or "",
        scene=director.SceneForm(rules=SHOTS_RULES.format(seconds=seconds), shot_fields={"motion": motion},
                                 max_places=SHOTS_MAX_PLACES, check=_shot_problems)))
    told = result.diagnostics or {}
    if len(result.shots) != n:
        raise LongShotError("The shots were not written: " + str(
            told.get("error") or f"the planner gave {len(result.shots)} of {n}. Press Plan again."))
    data, people = result.raw, result.raw.get("people") or []
    return {
        "chat_model": told.get("model"),
        # The small planner wrote it because this computer's card cannot hold the larger one.
        "small_planner": told.get("model") == director.DIRECTOR_MODELS[-1]["name"],
        "title": str(data.get("title") or "").strip()[:120], "move": "other", "camera": "",
        "look": (style or "").strip() or director.named_text(data.get("look"), people),
        "keyframes": [{"index": i, "t": round(i * float(layout["segment_s"]), 2), "frame": shot.prompt, "source": "render",
                       # What the row says while the picture is not drawn; ``frame`` opens with who is in it.
                       "says": f"{str(data['shots'][i].get('framing') or '').capitalize()}. "
                               f"{director.named_text(data['shots'][i].get('action'), people)}",
                       "path": None, "status": "pending", "error": None, **({"cut": True} if i else {})}
                      for i, shot in enumerate(result.shots)],
        "segments": [_clip_row(i, director.named_text(s.get("motion"), people)) for i, s in enumerate(data["shots"])],
    }


# ── project lifecycle ────────────────────────────────────────────────────

def default_settings() -> Dict[str, Any]:
    return {
        "segment_model": SEGMENT_MODEL,
        # "lightx2v-4" (Lightning) or "standard"; Lightning falls back to
        # standard when its LoRAs are not installed.
        "speed_profile": "lightx2v-4",
        "width": DEFAULT_CANVAS[0],
        "height": DEFAULT_CANVAS[1],
        "interpolation_multiplier": 2,
        "keyframe_model": KEYFRAME_MODEL,
        # KEYFRAME_CHAINS: for a follow, static or other move, draw each
        # keyframe, or edit each one from the keyframe before it; "auto"
        # edits a follow's (resolve_chain).
        "keyframe_chain": "auto",
        # PICTURE_EDITORS: what makes a picture from the one before it.
        "picture_editor": PICTURE_EDITOR,
        # Cast Library members whose LoRAs render the keyframes; each needs a
        # LoRA for keyframe_model (check_keyframe_choice).
        "subject_ids": [],
        # Stills are made at the video canvas: the video model scales a pinned
        # picture to the clip and crops what does not fit, which cut the edges
        # off a nested keyframe made at another size.
        "keyframe_width": DEFAULT_CANVAS[0],
        "keyframe_height": DEFAULT_CANVAS[1],
        "nest_zoom": DEFAULT_NEST_ZOOM,
        # Where the travelled-to point sits, as fractions of the frame.
        "nest_anchor": [0.5, 0.5],
        # How far a pan or crane travels between keyframes, as a fraction of
        # the frame; None is the measured default of the move (shift_step).
        "shift_step": None,
        # "take": one prompt for the whole single pass. "stretches": each
        # context window is given the note of the stretch its middle falls in.
        # Compared 2026-12-09 on a 20 s push with an event written for each
        # stretch (832x480, Lightning, same keyframes and seed): the two
        # renders matched nearly frame for frame, and the events appeared where
        # the keyframes showed them, not where the notes timed them. "take"
        # stays the default; "stretches" has shown no gain.
        "prompt_schedule": "take",
        # Temporal tone correction after the render, in frames (Gaussian
        # sigma); 0 turns it off. 16 removed the brightness snap at pinned
        # keyframes (56 -> 63 -> 68 became 60 -> 61 -> 61) without adding
        # flicker, measured 2026-12-04 on a single-pass take.
        "tone_sigma": 16,
        # Keyframes built from their neighbours (zoom, pan, crane): add halfway
        # pins up to the model's long_take.max_pin_gap, and retime a zoom to
        # one rate (single_pass only).
        "even_push": True,
        # How the take is made (ENGINES): clips renders one stored clip per
        # picture, each landing on the next picture and the last running free,
        # and joins what is stored (no length limit; a clip is remade only when
        # its own pictures or note change). single_pass samples the whole take
        # at once in overlapping context windows with every keyframe pinned;
        # handoff renders segment by segment, each starting on the last
        # handoff_frames of the one before; chain renders segments between
        # keyframes only. Measured 2026-12-20 on five pictures at 832x480: the
        # single pass melted its subject between pictures and re-sampled the
        # whole take on every change; clip by clip kept it whole.
        "engine": "clips",
        # The S2V build singing clips render on (any wan_s2v row); None is SONG_MODEL.
        "singer_model": None,
        # A singing clip followed by a different picture ends by travelling to it (SONG_TRAVEL_FRAMES).
        # Off by default: travelling uses an audio-less ordinary pass, which mutes singing and can morph
        # across differing scenes/costumes (measured 2026-12-22). Switch on explicitly when pictures match closely.
        "sing_travel": False,
        # Compare the face in each picture and clip with the opening picture's, make again
        # what lost it, and mark what still differs (_hold_face, _hold_clip_face).
        "hold_face": True,
        # Measure lip sync and retry/trim off-voice singing clips (shared lip_sync_score loop).
        "lip_sync_check": False,
        "lip_sync_max_tries": 3,
        # Playback pace of a singing clip's motion lead-in (0.25..1.0). Values below 1.0
        # smoothly slow the lead-in motion guide before S2V while keeping vocal audio at 1x.
        "lead_in_pace": 1.0,
        # Smooth the joined clip-by-clip video to twice its frame rate (32 fps) with RIFE. On by
        # default: a walk joined at the clips' own 16 fps was seen as stop motion (2026-12-25).
        # The clips themselves stay at 16 fps, and a video that cannot be smoothed is still joined
        # (_smooth_joined).
        "post_rife": True,
        "handoff_frames": 9,
        # Context-window overrides for single_pass; the model's declared
        # long_take window otherwise.
        "window": None,
        # One seed for every segment unless a segment row carries its own.
        "seed": None,
        "blend_frames": 0,
        # Work on the joins at pinned keyframes (JOIN_SETTINGS). A new take
        # pins the keyframes between its first and last at 0.7: in both join
        # lab runs (a zoom, and a take of separately drawn keyframes) that
        # lowered the change at the joins most and still landed on the
        # keyframes. The others are off at the value here; 1.0 pins exactly,
        # as takes did before. scripts/long_take_join_lab.py renders one take
        # through each; see docs/long-take/DIAGNOSIS.md.
        "pin_strength": 0.7,
        "pin_strength_low": None,
        "pin_soften": 0.0,
        "pin_grain": 0.0,
        "detail_sigma": 0,
        # Every render's seam report includes long_take_seams.measure (detail
        # and motion at the joins); it used to be a setting, "seam_report",
        # which a client may still send and which is ignored like any unknown key.
    }


# Settings that work on the joins of a single-pass take: (type, least, most),
# what the arithmetic allows and not a measured quality range.
#   pin_strength        how hard the keyframes between the first and the last
#                       are pinned: 1 is exact; lower lets the model depart
#                       from the picture there.
#   pin_strength_low    the same for the low-noise expert alone (it draws the
#                       detail; the high-noise expert lays out the frame).
#                       None: as pin_strength. 0: that expert is not shown the
#                       keyframes between the first and the last at all.
#   pin_soften, pin_grain
#                       each keyframe blurred (sigma, pixels at the video's
#                       size) and given noise (gray levels) before it is
#                       pinned, toward the look of the frames the model
#                       renders around it.
#   detail_sigma        after the render, hold each frame's fine detail to its
#                       course smoothed over this many frames (as tone_sigma
#                       holds brightness and color).
JOIN_SETTINGS = {
    "pin_strength": (float, 0.05, 1.0),
    "pin_strength_low": (float, 0.0, 1.0),
    "pin_soften": (float, 0.0, 2.0),
    "pin_grain": (float, 0.0, 8.0),
    "detail_sigma": (float, 0.0, 48.0),
}


# What a take's "window" setting may override of the model's declared context
# window. The fuse and schedule names are the ones ComfyUI's Wan context
# window node lists; lengths and overlaps follow the model's frame rule (four
# frames to a latent step after the first).
WINDOW_FUSES = ("pyramid", "relative", "flat", "overlap-linear")
WINDOW_SCHEDULES = ("standard_static", "standard_uniform")


def _window(value: Any, model: str = SEGMENT_MODEL) -> Optional[Dict[str, Any]]:
    """A checked "window" setting: None (the model's own window) or the keys
    of it to override. Applied where a take's window is changed (update_plan);
    a window given when the take is created is kept as given, as it always was."""
    if value in (None, "", {}):
        return None
    if not isinstance(value, dict):
        raise LongShotError("window is a set of context-window overrides, or nothing")
    unknown = set(value) - {"length", "overlap", "fuse", "schedule", "freenoise"}
    if unknown:
        raise LongShotError(f"window does not take {', '.join(sorted(unknown))}")
    from backend.services.video_model_registry import model_capabilities
    caps = model_capabilities(model)
    declared = (caps.get("long_take") or {}).get("window") or {}
    clip = int(caps.get("max_frames") or 81)
    out: Dict[str, Any] = {}
    try:
        length = int(value.get("length", declared.get("length", clip)))
        overlap = int(value.get("overlap", declared.get("overlap", 0)))
    except (TypeError, ValueError):
        raise LongShotError("window length and overlap are whole numbers of frames") from None
    if not 17 <= length <= clip or length % 4 != 1:
        raise LongShotError(f"window length is 17 to {clip} frames, one more than a multiple of four")
    if "overlap" not in value and overlap > length - 5:
        raise LongShotError(f"the model's window overlap of {overlap} frames does not fit a {length}-frame "
                            f"window; give an overlap of at most {length - 5} frames with it")
    if overlap < 0 or overlap % 4 or overlap > length - 5:
        raise LongShotError(f"window overlap is a multiple of four from 0 to {length - 5} frames")
    if "length" in value:
        out["length"] = length
    if "overlap" in value:
        out["overlap"] = overlap
    for key, allowed in (("fuse", WINDOW_FUSES), ("schedule", WINDOW_SCHEDULES)):
        if key in value:
            if value[key] not in allowed:
                raise LongShotError(f"window {key} is one of {', '.join(allowed)}")
            out[key] = value[key]
    if "freenoise" in value:
        out["freenoise"] = bool(value["freenoise"])
    return out or None


def join_setting_ranges() -> Dict[str, Dict[str, Any]]:
    """Each join setting's range and the value a new take starts with ("off",
    which an emptied field returns to), for a page that offers them:
    {setting: {"min", "max", "off", "whole"}}."""
    off = default_settings()
    return {key: {"min": lo, "max": hi, "off": off[key], "whole": kind is int}
            for key, (kind, lo, hi) in JOIN_SETTINGS.items()}


def _store_join_settings(settings: Dict[str, Any], asked: Dict[str, Any]) -> bool:
    """Check the join settings ``asked`` names and keep them in ``settings``.
    True when a stored value changed."""
    off = default_settings()
    changed = False
    for key, (kind, lo, hi) in JOIN_SETTINGS.items():
        if key not in asked:
            continue
        value = asked[key]
        if value is None or value == "":
            value = off[key]
        else:
            try:
                value = kind(value)
            except (TypeError, ValueError):
                raise LongShotError(f"{key} must be a number") from None
            if not lo <= value <= hi:
                raise LongShotError(f"{key} runs from {lo:g} to {hi:g}; {value:g} was asked for")
        if settings.get(key, off[key]) != value:
            changed = True
        settings[key] = value
    return changed


def installed_picture_models() -> List[Dict[str, str]]:
    """The installed image models a take's pictures can be drawn with, in the
    catalog's order: ``[{"id", "label"}]``. Reads the disk only."""
    from backend.services.cast_lora_selection import AUTO_MODELS
    from backend.services.offline_image_generator import get_image_generator
    meta = get_image_generator().get_available_models() or {}
    return [
        {"id": mid, "label": info.get("label") or mid}
        for mid, info in sorted(meta.items(), key=lambda kv: kv[1].get("order", 99))
        if info.get("availability") == "ready" and mid not in AUTO_MODELS
    ]


def keyframe_choices() -> Dict[str, Any]:
    """What a take's keyframes can be rendered with: the installed image models
    and the Cast Library members that hold a LoRA, each with the models it has
    a LoRA for. Needs an app context (reads the Cast Library)."""
    from backend.models import Subject
    from backend.services.cast_lora_selection import AUTO_MODELS, load_subject_lora_rows, member_options
    from backend.services.media_model_registry import lora_compatible_with_inference
    from backend.services.offline_image_generator import get_image_generator

    models = installed_picture_models()
    subjects = Subject.query.order_by(Subject.name).all()
    rows = load_subject_lora_rows([s.id for s in subjects])
    cast = []
    for subject in subjects:
        bases = list(member_options(subject, rows.get(subject.id) or []))
        if not bases:
            continue
        cast.append({
            "id": subject.id, "name": subject.name, "kind": subject.kind,
            "models": [m["id"] for m in models if any(lora_compatible_with_inference(b, m["id"]) for b in bases)],
        })
    return {"models": models, "cast": cast}


def default_keyframe_model(choices: Optional[Dict[str, Any]] = None) -> str:
    """The picture model a new take draws with unless it names one:
    KEYFRAME_MODEL when that is installed, else the first installed image
    model, else KEYFRAME_MODEL again (nothing here can stand in for it, and
    the first picture drawn is refused with its install)."""
    try:
        installed = [m["id"] for m in (choices["models"] if choices else installed_picture_models())]
    except Exception as e:  # noqa: BLE001 — the catalog could not be read; the stage's own check still names what is missing
        logger.debug("long shot: installed picture models not read: %s", e)
        return KEYFRAME_MODEL
    if KEYFRAME_MODEL in installed or not installed:
        return KEYFRAME_MODEL
    return installed[0]


def keyframe_model_wanted(choices: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, str]]:
    """``{"id", "label"}`` of KEYFRAME_MODEL when it is not installed, else None."""
    try:
        installed = [m["id"] for m in (choices["models"] if choices else installed_picture_models())]
        if KEYFRAME_MODEL in installed:
            return None
        from backend.services.offline_image_generator import get_image_generator
        label = (get_image_generator().model_meta.get(KEYFRAME_MODEL) or {}).get("label") or KEYFRAME_MODEL
    except Exception as e:  # noqa: BLE001 — unknown is not "missing"
        logger.debug("long shot: stock picture model not checked: %s", e)
        return None
    return {"id": KEYFRAME_MODEL, "label": label}


def picture_model_need(model: str) -> Optional[Dict[str, Any]]:
    """Why ``model`` cannot draw a picture on this machine, or None:
    ``{"message", "model", "install"}`` as character_still_pipeline.still_base_need gives it."""
    from backend.services.character_still_pipeline import still_base_need
    from backend.services.offline_image_generator import get_image_generator
    if get_image_generator().is_comfy_only_model(model):
        return still_base_need(comfy_tag=model)
    return still_base_need(offline_key=model)


def _editor_need(editor: str) -> Optional[Dict[str, Any]]:
    if _editor_installed(editor):
        return None
    label = PICTURE_EDITORS.get(editor, {}).get("label") or editor
    return {"message": f"{label} is not installed. Install it in Manage Image Models, then try again.",
            "model": editor, "install": None}


def picture_need(project_id: str, task: str, *args) -> Optional[Dict[str, Any]]:
    """What the pictures a keyframes-stage task is about to make need and do
    not have, or None: the first of the take's picture model (pictures drawn
    from words), MOSS-Image (pictures painted into the one before, and a
    picture painted between two) and the take's picture editor (pictures made
    from the one before, and a picture redrawn in the take's look). Pictures
    that are files, carried from a clip or already done ask for nothing."""
    p = load(project_id)
    settings = p.get("settings") or {}
    editor = settings.get("picture_editor") or next(iter(PICTURE_EDITORS))
    if task == "long_shot.between":
        return picture_model_need(NEST_MODEL)
    if task == "long_shot.restyle":
        return _editor_need(next(iter(PICTURE_EDITORS)))
    if task != "long_shot.keyframes":
        return None
    only = args[1] if len(args) > 1 else None
    rows = (p.get("plan") or {}).get("keyframes") or []
    todo = [k for i, k in enumerate(rows) if (i in only if only is not None else k.get("status") != "done")]
    sources = {k.get("source") for k in todo}
    if "render" in sources:
        need = picture_model_need(settings.get("keyframe_model") or KEYFRAME_MODEL)
        if need:
            return need
    if "nest" in sources:
        need = picture_model_need(NEST_MODEL)
        if need:
            return need
    if "edit" in sources:
        return _editor_need(editor)
    return None


def pictures_need_comfyui(project_id: str, task: str, *args) -> Optional[Dict[str, Any]]:
    """comfyui_update_service.not_installed's answer when the pictures a
    keyframes-stage task is about to make render on ComfyUI and ComfyUI is not
    installed, else None. Nested, edited, restyled and in-between pictures
    always render there; pictures drawn from words do when the take's picture
    model is a ComfyUI one. A check that cannot run refuses nothing."""
    try:
        p = load(project_id)
        on_comfyui = task in ("long_shot.between", "long_shot.restyle")
        if task == "long_shot.keyframes":
            only = args[1] if len(args) > 1 else None
            rows = (p.get("plan") or {}).get("keyframes") or []
            sources = {k.get("source") for i, k in enumerate(rows)
                       if (i in only if only is not None else k.get("status") != "done")}
            on_comfyui = bool(sources & {"nest", "edit"})
            if not on_comfyui and "render" in sources:
                from backend.services.offline_image_generator import get_image_generator
                model = (p.get("settings") or {}).get("keyframe_model") or KEYFRAME_MODEL
                on_comfyui = get_image_generator().is_comfy_only_model(model)
        if not on_comfyui:
            return None
        from backend.services.comfyui_update_service import not_installed
        return not_installed()
    except LongShotError:
        raise
    except Exception as e:  # noqa: BLE001 - the render says what is missing
        logger.debug("long shot: ComfyUI install state not checked: %s", e)
        return None


def check_keyframe_choice(model: str, subject_ids: List[int]) -> None:
    """Refuse a keyframe model that is not installed, a cast member without a
    LoRA, and a member whose LoRAs do not fit the model, before any render."""
    choices = keyframe_choices()
    labels = {m["id"]: m["label"] for m in choices["models"]}
    if model not in labels:
        raise LongShotError(f"{model} is not an installed image model")
    cast = {c["id"]: c for c in choices["cast"]}
    for sid in subject_ids:
        member = cast.get(sid)
        if member is None:
            raise LongShotError(f"cast member {sid} has no trained LoRA")
        if model not in member["models"]:
            have = ", ".join(labels[m] for m in member["models"]) or "no installed model"
            raise LongShotError(f"{member['name']} has no LoRA for {labels[model]}; its LoRAs fit {have}")


def _subject_ids(value: Any) -> List[int]:
    if value in (None, ""):
        return []
    if not isinstance(value, (list, tuple)):
        raise LongShotError("subject_ids must be a list of Cast Library ids")
    try:
        ids = [int(v) for v in value]
    except (TypeError, ValueError):
        raise LongShotError("subject_ids must be a list of Cast Library ids") from None
    return list(dict.fromkeys(ids))


def _nest_zoom(value: Any) -> float:
    lo, hi = NEST_ZOOM_RANGE
    try:
        zoom = float(value)
    except (TypeError, ValueError):
        raise LongShotError("the zoom per keyframe must be a number") from None
    if not lo <= zoom <= hi:
        raise LongShotError(f"the zoom per keyframe runs from {lo:g} to {hi:g}; {zoom:g} was asked for")
    return round(zoom, 4)


def _shift_step(value: Any) -> float:
    lo, hi = SHIFT_STEP_RANGE
    try:
        step = float(value)
    except (TypeError, ValueError):
        raise LongShotError("the travel per keyframe must be a number") from None
    if not lo <= step <= hi:
        raise LongShotError(f"the travel per keyframe runs from {lo:g} to {hi:g} of the frame; {step:g} was asked for")
    return round(step, 3)


def shift_step(settings: Dict[str, Any], move: str) -> float:
    """The travel per keyframe of a pan or crane: as typed, else the move's measured default."""
    typed = settings.get("shift_step")
    return float(typed) if typed else DEFAULT_SHIFT_STEPS.get(move, 0.5)


SIZES = ("full", "draft", "quick")


def canvases(model: str = SEGMENT_MODEL) -> Dict[str, Dict[str, List[int]]]:
    """The video sizes a long take is offered at: {ratio: {"full": [w, h],
    "draft": [w, h], "quick": [w, h]}}, as the model records them."""
    from backend.services.video_model_registry import model_capabilities
    spec = model_capabilities(model).get("long_take") or {}
    return {ratio: {size: list(wh) for size, wh in sizes.items()}
            for ratio, sizes in (spec.get("canvases") or {}).items()} or {"16:9": {"full": list(DEFAULT_CANVAS)}}


def canvas_for(ratio: str, size: Optional[str] = None, model: str = SEGMENT_MODEL) -> List[int]:
    """The video size of ``ratio`` at ``size``; with no size, the largest one
    the shape is offered at."""
    offered = canvases(model)
    if ratio not in offered:
        raise LongShotError(f"a long take on this model is offered at {', '.join(offered)}; {ratio} was asked for")
    if size is None:
        size = next(name for name in SIZES if name in offered[ratio])
    if size not in offered[ratio]:
        raise LongShotError(f"a {ratio} take is offered at {', '.join(offered[ratio])} size; {size} was asked for")
    return offered[ratio][size]


def stills_canvas(ratio: str, model: str = SEGMENT_MODEL) -> List[int]:
    """The size a shape's keyframe stills are made at: the model's recorded
    size for it, else the largest video size of the shape."""
    from backend.services.video_model_registry import model_capabilities
    spec = model_capabilities(model).get("long_take") or {}
    recorded = (spec.get("stills") or {}).get(ratio)
    return list(recorded) if recorded else canvas_for(ratio, None, model)


def _canvas_names(settings: Dict[str, Any]) -> tuple:
    """(ratio, size) of the take's video canvas among the offered ones, or
    (None, None) for a size that was set by hand."""
    wh = [int(settings.get("width") or 0), int(settings.get("height") or 0)]
    # A take made from a song records the singer model as its own; its shape and
    # sizes are those of the model its ordinary clips render on.
    for ratio, sizes in canvases(_ordinary_model(settings)).items():
        for size, canvas in sizes.items():
            if canvas == wh:
                return ratio, size
    return None, None


def _nest_anchor(value: Any) -> List[float]:
    try:
        x, y = (float(v) for v in value)
    except (TypeError, ValueError):
        raise LongShotError("the travel point is two fractions of the frame, across and down") from None
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise LongShotError("the travel point must lie inside the frame (0 to 1 across and down)")
    return [round(x, 3), round(y, 3)]


def _store_video_choices(settings: Dict[str, Any], asked: Dict[str, Any]) -> bool:
    """Check the LoRAs and text encoder ``asked`` names for the take's video
    model (video_adapter_choices) and keep them in ``settings``. True when the
    stored choice changed."""
    from backend.services import video_adapter_choices as choices
    keys = (choices.ADAPTERS_KEY, choices.ENCODER_KEY)
    if not any(k in asked for k in keys):
        return False
    adapters, encoder = (asked.get(k, settings.get(k)) for k in keys)
    problem = choices.problem(adapters, encoder, [settings.get("segment_model") or SEGMENT_MODEL])
    if problem:
        raise LongShotError(problem)
    before = [settings.get(k) for k in keys]
    choices.store(settings, adapters, encoder)
    return before != [settings.get(k) for k in keys]


def _store_image_loras(settings: Dict[str, Any], asked: Dict[str, Any]) -> bool:
    """Check the image LoRAs ``asked`` names for the models that make the
    take's pictures (image_lora_families) and keep them in ``settings``. True
    when the stored choice changed."""
    from backend.services import image_lora_choices as choices
    key = choices.IMAGE_LORAS_KEY
    if key not in asked:
        return False
    problem = choices.problem(asked.get(key), image_lora_families(settings))
    if problem:
        raise LongShotError(problem)
    before = settings.get(key)
    choices.store(settings, asked.get(key))
    return before != settings.get(key)


def _check_picture_editor(editor: Any) -> str:
    if editor not in PICTURE_EDITORS:
        raise LongShotError(f"picture_editor is one of {', '.join(PICTURE_EDITORS)}")
    if editor != PICTURE_EDITOR and not _editor_installed(editor):
        raise LongShotError(f"{PICTURE_EDITORS[editor]['label']} is not installed. Install it under Models.")
    return editor


def _lip_sync_limit(value):
    from backend.services.lip_sync_score import MAX_TRIES
    if type(value) is not int or not 1 <= value <= MAX_TRIES:
        raise LongShotError(f"lip_sync_max_tries must be an integer from 1 to {MAX_TRIES}")
    return value


def _lead_in_pace(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise LongShotError("lead_in_pace must be a number from 0.25 to 1.0")
    v = round(float(value), 2)
    if not 0.25 <= v <= 1.0:
        raise LongShotError("lead_in_pace must be a number from 0.25 to 1.0")
    return v


def create(brief: str = "", duration_s: Optional[float] = None, *, style: Optional[str] = None,
           start_image: Optional[str] = None, end_image: Optional[str] = None,
           settings: Optional[Dict[str, Any]] = None, title: Optional[str] = None,
           pictures: Optional[List[str]] = None, song: Optional[str] = None,
           lyrics: Optional[str] = None, lyrics_from: str = "pasted", shots: bool = False,
           media: Optional[List[Dict[str, str]]] = None) -> Dict[str, Any]:
    """A new take. From a ``brief`` it waits to be planned; from ``pictures``
    alone (clip by clip only) it is ready for its clips, one per picture.
    With a ``song`` (an audio file) the pictures sing it: one clip for each
    stretch of the song (see song_cuts), or one per picture when there are
    more pictures than stretches. Picture i opens clip i; clips past the last
    picture open on it again and carry on from the clip before. ``lyrics``
    are the song's written words, kept with it as set_song keeps them. With
    ``shots`` the brief describes a whole video: it is planned as separate
    shots joined by cuts (plan_shots), not as one camera move.

    ``media`` in place of ``pictures`` is the take's row in order, each entry
    ``{"picture": path}`` or ``{"video": path}``: a video comes in as a clip
    of its own (bring_in_video) that cuts straight to whatever follows it,
    so a take can start from videos alone. A take whose first entry is a
    video and that names no shape takes the offered shape nearest the video's."""
    brief = (brief or "").strip()
    pictures = [str(x) for x in (pictures or []) if x]
    row = []
    for entry in media or []:
        kinds = [kind for kind in ("picture", "video") if entry.get(kind)]
        if len(kinds) != 1:
            raise LongShotError("each entry of media is a picture or a video")
        row.append({kinds[0]: str(entry[kinds[0]])})
    if row and pictures:
        raise LongShotError("give pictures or media, not both")
    if row and not any("video" in entry for entry in row):
        pictures, row = [entry["picture"] for entry in row], []
    s = default_settings()
    given = settings or {}
    for k, v in given.items():
        if k in s and v is not None:
            s[k] = v
    if not given.get("keyframe_model"):
        # A take that names no picture model draws with one that is installed.
        s["keyframe_model"] = default_keyframe_model()
    _lip_sync_limit(s["lip_sync_max_tries"])
    s["lead_in_pace"] = _lead_in_pace(s["lead_in_pace"])
    if s["engine"] not in ENGINES:
        raise LongShotError(f"unknown engine {s['engine']}")
    clips = s["engine"] == "clips"
    if pictures and not clips:
        raise LongShotError("a take that starts from pictures is made clip by clip")
    if shots:
        if not clips or pictures or row or not brief:
            raise LongShotError("Describe the video first.")
        if given.get("hold_face") is None:
            # Each shot shows who it shows; the face check holds every clip to the first picture's.
            s["hold_face"] = False
    if row and not clips:
        raise LongShotError("a take that starts from videos is made clip by clip")
    if row and song:
        raise LongShotError("A song goes under a take that starts from a video once the take is made.")
    if not brief and not pictures and not row:
        raise LongShotError("a brief or a picture is required" if clips else "a brief is required")
    for entry in row:
        src = Path(entry.get("picture") or entry["video"])
        if not src.is_file():
            raise LongShotError(f"file not found: {src.name}")
        if "video" in entry and src.suffix.lower() not in OWN_VIDEO_EXT:
            raise LongShotError(f"not a video file: {src.name}")
    if row and "video" in row[0] and not given.get("aspect_ratio"):
        given = {**given, "aspect_ratio": _nearest_shape(row[0]["video"], s["segment_model"])}
        if given.get("size") not in canvases(s["segment_model"])[given["aspect_ratio"]]:
            given.pop("size", None)
    for src in pictures:
        if not Path(src).is_file():
            raise LongShotError(f"picture not found: {Path(src).name}")
    song_s = None
    if song:
        from backend.services.film_talking_shots import lip_sync_problem
        from backend.services.video_model_registry import is_plan_installed
        if not clips or not pictures:
            raise LongShotError("a singer take is made clip by clip from pictures of the person who sings")
        if not Path(song).is_file() or Path(song).suffix.lower() not in SONG_AUDIO_EXT:
            raise LongShotError(f"not a song file: {Path(song).name}")
        if not is_plan_installed(singer_model(s)):
            raise LongShotError(lip_sync_problem({"aspect_ratio": "16:9"}, model=singer_model(s))
                                or f"{singer_model(s)} is not installed")
        lyrics = _checked_lyrics(lyrics, lyrics_from)
        song_s = _audio_seconds(song)
        s["segment_model"] = SONG_MODEL
        # A singer take is 16:9 at the size asked for, draft when none is; a clip
        # larger than the singer model takes is rendered at SONG_CANVAS and scaled (_sing_canvas).
        s["width"], s["height"] = SONG_CANVAS
        if given.get("size"):
            s["width"], s["height"] = canvas_for("16:9", given["size"], SEGMENT_MODEL)
        given = {k: v for k, v in given.items() if k not in ("aspect_ratio", "size")}
    if given.get("aspect_ratio") or given.get("size"):
        ratio = given.get("aspect_ratio") or next(iter(canvases(s["segment_model"])))
        s["width"], s["height"] = canvas_for(ratio, given.get("size") or None, s["segment_model"])
    # The stills are made at the size recorded for the take's shape, so a
    # draft can be rendered again larger from the same pictures; a video size
    # set by hand is the stills' size too, unless one was asked for them.
    if given.get("keyframe_width") is None and given.get("keyframe_height") is None:
        ratio, _ = _canvas_names(s)
        s["keyframe_width"], s["keyframe_height"] = stills_canvas(ratio, _ordinary_model(s)) if ratio \
            else (s["width"], s["height"])
    s["subject_ids"] = _subject_ids(s["subject_ids"])
    _store_video_choices(s, given)
    s["picture_editor"] = _check_picture_editor(s["picture_editor"])
    _store_image_loras(s, given)
    s["nest_zoom"] = _nest_zoom(s["nest_zoom"])
    s["nest_anchor"] = _nest_anchor(s["nest_anchor"])
    if s["shift_step"] is not None:
        s["shift_step"] = _shift_step(s["shift_step"])
    if s["prompt_schedule"] not in PROMPT_SCHEDULES:
        raise LongShotError(f"prompt_schedule is one of {', '.join(PROMPT_SCHEDULES)}")
    if s["keyframe_chain"] not in KEYFRAME_CHAINS:
        raise LongShotError(f"keyframe_chain is one of {', '.join(KEYFRAME_CHAINS)}")
    _store_join_settings(s, {k: s[k] for k in JOIN_SETTINGS})
    if s["keyframe_model"] != KEYFRAME_MODEL or s["subject_ids"]:
        check_keyframe_choice(s["keyframe_model"], s["subject_ids"])
    if s["seed"] is None:
        s["seed"] = int.from_bytes(os.urandom(4), "big") & 0x7FFFFFFF
    if song_s:
        cuts = song_cuts(song_s, count=max(len(pictures), len(song_cuts(song_s)) - 1))
        layout = _song_layout(cuts, _song_fps())
    elif pictures or row:
        layout = clip_layout(len(pictures) or 1, s["segment_model"])
    elif clips:
        step_s = clip_layout(1, s["segment_model"])["segment_s"]
        longest = max_duration_s(s["segment_model"])
        duration_s = float(duration_s or 30)
        if not MIN_DURATION_S <= duration_s <= longest:
            raise LongShotError(
                f"A long take planned from a brief runs from {step_s:g} to {longest:g} seconds; "
                f"{duration_s:g} was asked for. A take grows past that by adding pictures.")
        layout = clip_layout(max(1, round(duration_s / step_s)), s["segment_model"])
        if shots and layout["keyframes"] > SHOTS_MAX:
            raise LongShotError(f"A described video has up to {SHOTS_MAX} shots, {SHOTS_MAX * step_s:g} seconds; "
                                f"{duration_s:g} was asked for. Add shots to the row afterwards to make it longer.")
    else:
        layout = segment_layout(duration_s, s["segment_model"])
    if song_s:
        duration_s = layout["total_s"]
    elif clips:
        duration_s = round(layout["segments"] * layout["segment_s"], 3)
    pid = "ls_" + uuid.uuid4().hex[:12]
    d = project_dir(pid)
    (d / "keyframes").mkdir(parents=True, exist_ok=True)
    (d / "segments").mkdir(parents=True, exist_ok=True)
    def _keep(path: Optional[str], name: str) -> Optional[str]:
        if not path:
            return None
        src = Path(path)
        if not src.is_file():
            raise LongShotError(f"{name} image not found: {src.name}")
        dst = str(d / "keyframes" / f"{name}{src.suffix.lower() or '.png'}")
        shutil.copyfile(src, dst)
        return dst

    start = _keep(start_image, "start")
    end = _keep(end_image, "end")
    project = {
        "id": pid, "created_at": _now(), "updated_at": _now(),
        "brief": brief, "style": style, "duration_s": float(duration_s),
        "start_image": start, "end_image": end, "layout": layout, "settings": s,
        "status": "new", "stage": None, "stage_started_at": None, "error": None,
        "plan": None, "final_path": None, "seams": None, "title": None,
        **({"shots": True} if shots else {}),
    }
    if (title or "").strip():
        # A name given by a person is kept through every plan made after it.
        project.update(title=title.strip()[:120], title_by_hand=True)
    if song_s:
        # Clips past the last picture open on it again; one may be replaced to
        # change what that stretch shows.
        (d / "song").mkdir(parents=True, exist_ok=True)
        kept = d / "song" / f"song{Path(song).suffix.lower()}"
        shutil.copyfile(song, kept)
        project["song"] = {"path": str(kept), "name": Path(song).name, "duration_s": round(song_s, 3),
                           "cuts": cuts, "vocals": None, "offset_s": 0.0,
                           "lyrics": lyrics or None, "lyrics_from": lyrics_from if lyrics else None}
        pictures = pictures + [pictures[-1]] * (layout["segments"] - len(pictures))
    if pictures:
        keyframes = []
        # A song take keeps one file per picture given, so the clips that open on
        # the same picture carry on from each other (song_timeline).
        shared: Dict[str, Path] = {}
        for i, src in enumerate(pictures):
            if song_s and src in shared:
                dst = shared[src]
            else:
                dst = d / "keyframes" / f"k_file_{time.time_ns()}{Path(src).suffix.lower() or '.png'}"
                shutil.copyfile(src, dst)
                shared[src] = dst
            t = cuts[i] if song_s else round(i * layout["segment_s"], 2)
            keyframes.append({"id": _row_id(), "index": i, "t": t, "frame": "",
                              "source": "file", "path": str(dst), "status": "done", "error": None})
        project["title"] = project["title"] or (Path(song).stem if song_s else "Untitled take")
        segments = [_clip_row(i) for i in range(len(pictures))]
        if song_s:
            for i, seg in enumerate(segments):
                seg.update(sing=True, span_s=round(cuts[i + 1] - cuts[i], 3), voice=[cuts[i], cuts[i + 1]])
        project["plan"] = {
            "title": project["title"], "move": "other", "camera": "", "look": (style or "").strip(),
            "keyframes": keyframes, "segments": segments,
            "notes": [], "motion": "", "motion_whole": False, "who": None,
        }
        project["status"] = "keyframes_ready"
        _settle_clips(project)
    if row:
        project["title"] = project["title"] or "Untitled take"
        project["plan"] = {
            "title": project["title"], "move": "other", "camera": "", "look": (style or "").strip(),
            "keyframes": [], "segments": [],
            "notes": [], "motion": "", "motion_whole": False, "who": None,
        }
        project["status"] = "keyframes_ready"
        try:
            for entry in row:
                have = len(project["plan"]["keyframes"])
                video = entry.get("video")
                project = _edit_clip_row(project, [*range(have), None], "", entry.get("picture"), None, video=video)
        except Exception:
            # A file that cannot be read leaves no half-made take behind.
            shutil.rmtree(d, ignore_errors=True)
            raise
        return project
    return save(project)


def _nearest_shape(video: str, model: str) -> str:
    """The shape a take on ``model`` is offered at that is nearest the video's own, so a take that
    starts from a video crops as little of it as it can."""
    try:
        seen = _probe(video)
        aspect = seen["width"] / seen["height"]
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, KeyError, IndexError, ValueError, ZeroDivisionError):
        raise LongShotError(f"could not read {Path(video).name} as a video") from None

    def distance(ratio: str) -> float:
        w, h = (float(x) for x in ratio.split(":"))
        return abs(math.log(aspect / (w / h)))
    return min(canvases(model), key=distance)


# ── claiming a take, heartbeat, stop ─────────────────────────────────────
#
# A stage claims the take by writing status "running" with the time it began
# (stage_started_at); that time names the run. While the stage works it writes
# run.json beside the project every HEARTBEAT_S. A run whose heartbeat stops,
# or that is stopped by a person, loses the claim: stage_started_at is cleared,
# and the worker, finding the run it holds is no longer the one on disk, writes
# nothing more.

_phases: Dict[str, str] = {}


def _beat_path(project_id: str) -> Path:
    return project_dir(project_id) / "run.json"


def heartbeat(project: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The last heartbeat of the run that holds the take, or None when that
    run has not written one (no worker has picked it up yet)."""
    if project.get("status") != "running":
        return None
    try:
        beat = json.loads(_beat_path(project["id"]).read_text())
    except (OSError, ValueError):
        return None
    return beat if beat.get("run") == project.get("stage_started_at") else None


def _lost(project: Dict[str, Any]) -> bool:
    """Whether the running stage has lost its worker."""
    if project.get("status") != "running":
        return False
    beat = heartbeat(project)
    if beat:
        return time.time() - float(beat.get("at") or 0) > HEARTBEAT_DEAD_S
    started = float(project.get("stage_started_at") or 0)
    return time.time() - started > STAGE_TTL_S.get(project.get("stage") or "", 3600)


def _set_phase(project_id: str, phase: str) -> None:
    _phases[project_id] = phase


@contextmanager
def _beating(project: Dict[str, Any]):
    """Write the run's heartbeat until the block ends."""
    pid, run = project["id"], project.get("stage_started_at")
    path, done = _beat_path(pid), threading.Event()
    _phases[pid] = "starting"

    def write():
        while True:
            try:
                tmp = path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps({"run": run, "at": time.time(), "phase": _phases.get(pid)}))
                os.replace(tmp, path)
            except OSError as e:
                logger.debug("long shot %s: heartbeat not written: %s", pid, e)
            if done.wait(HEARTBEAT_S):
                return

    thread = threading.Thread(target=write, name=f"long-shot-beat-{pid}", daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join(timeout=2)
        _phases.pop(pid, None)


# A finish claims no stage, so it has no run.json: while it works it writes its
# own beat beside the take, which is how the page tells a finish that takes
# minutes (a mouth pass, smoothing) from one whose worker died.

def _finish_beat_path(project_id: str) -> Path:
    return project_dir(project_id) / "finish_beat.json"


def finish_beat(project: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The last beat ({"at", "phase"}) of the finish that is running, or None:
    no finish is running, or no worker has picked this one up yet (a beat from
    before it was asked for is an earlier finish's)."""
    done = project.get("finish") or {}
    if done.get("status") != "running":
        return None
    try:
        beat = json.loads(_finish_beat_path(project["id"]).read_text())
        at = float(beat.get("at") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return beat if at >= float(done.get("started_at") or 0) else None


@contextmanager
def _finish_beating(project_id: str):
    """Write a finish's beat until the block ends. Inside a stage of the same
    process (the stitch that ends a clip run) the phase is that stage's, and
    is left as it is found; a finish by itself starts and clears its own."""
    path, done = _finish_beat_path(project_id), threading.Event()
    inside_stage = project_id in _phases
    if not inside_stage:
        _phases[project_id] = "stitching"

    def write():
        while True:
            try:
                tmp = path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps({"at": time.time(), "phase": _phases.get(project_id)}))
                os.replace(tmp, path)
            except OSError as e:
                logger.debug("long shot %s: finish beat not written: %s", project_id, e)
            if done.wait(HEARTBEAT_S):
                return

    thread = threading.Thread(target=write, name=f"long-shot-finish-beat-{project_id}", daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join(timeout=2)
        if not inside_stage:
            _phases.pop(project_id, None)


def finish_view(p: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The last finish as a page sees it: {status, clips, of, seconds, at,
    error?, mouth?, unsmoothed?} without the clip paths and the song mark it was made from,
    and, while it runs and a worker has it, ``phase`` and ``beat_age_s`` (the
    seconds since its last beat). None for a take never finished."""
    view = {k: v for k, v in (p.get("finish") or {}).items() if k not in ("paths", "song")}
    beat = finish_beat(p)
    if beat:
        view["phase"] = beat.get("phase")
        view["beat_age_s"] = round(max(0.0, time.time() - float(beat["at"])), 1)
    return view or None


def _owns(project: Dict[str, Any]) -> bool:
    """Whether the run this process holds is still the one on disk."""
    try:
        disk = load(project["id"])
    except LongShotError:
        return False
    return disk.get("status") == "running" and disk.get("stage_started_at") == project.get("stage_started_at")


STITCH_FIELDS = ("finish", "final_path", "raw_path", "final_stale", "seams", "render")


def _keep_stitch(project: Dict[str, Any]) -> None:
    """A clip-by-clip take can be stitched (finish_clips) while a stage works
    on a copy read earlier. Before that copy is saved, take the stitch as it is
    on disk, so the stage does not write an older one back over it."""
    if not is_clips(project):
        return
    try:
        disk = load(project["id"])
    except LongShotError:
        return
    for key in STITCH_FIELDS:
        if key in disk:
            project[key] = disk[key]
        else:
            project.pop(key, None)


def _checkpoint(project: Dict[str, Any]) -> None:
    """Save progress from inside a running stage, unless the run was stopped."""
    if not _owns(project):
        raise LongShotStopped("stopped")
    _keep_stitch(project)
    save(project)


def _reset_running_rows(project: Dict[str, Any]) -> None:
    """Rows a stage left marked running go back to waiting for their work."""
    plan = project.get("plan") or {}
    for k in plan.get("keyframes") or []:
        if k.get("status") == "running":
            k["status"] = "stale" if k.get("path") else "pending"
    for seg in plan.get("segments") or []:
        if seg.get("status") == "running":
            seg["status"] = "stale" if seg.get("path") else "pending"


def _stop_renders(project_id: str) -> None:
    """Stop the ComfyUI prompts this take queued; nobody else's."""
    try:
        from backend.services.comfyui_prompt_owner import job_owner
        from backend.services.comfyui_video_generator import get_video_generator
        get_video_generator().interrupt(owner=job_owner("long_shot", project_id))
    except Exception as e:  # noqa: BLE001 — the take is released either way
        logger.warning("long shot %s: could not stop its render: %s", project_id, e)


def current(project_id: str) -> Dict[str, Any]:
    """The project, with a stage whose worker is gone marked failed so the
    take can be worked on again."""
    p = load(project_id)
    if _lost(p):
        logger.warning("long shot %s: the %s stage lost its worker; releasing the take", project_id, p.get("stage"))
        _stop_renders(project_id)
        _reset_running_rows(p)
        p.update(status="failed", stage_started_at=None,
                 error=f"The {p.get('stage')} stage stopped without finishing: the worker running it went away. "
                       "Start it again.")
        save(p)
    if p.get("queue"):
        p = collect_queue(p)
    return p


def _begin(project: Dict[str, Any], stage: str, task_id: Optional[str] = None) -> None:
    if project.get("status") == "running":
        raise LongShotError(f"the {project['stage']} stage is still running")
    if project.get("plan"):
        history.remember_render(project, project["updated_at"])
        if stage in ("plan", "keyframes"):
            history.record(project)
        else:
            project["redo"] = []
    project.update(status="running", stage=stage, stage_started_at=time.time(), error=None, task_id=task_id)
    save(project)


def _end(project: Dict[str, Any], *, error: Optional[str] = None, status: Optional[str] = None) -> bool:
    """Finish the stage. Writes nothing, and answers False, when the run was
    stopped or released while it worked."""
    if not _owns(project):
        logger.info("long shot %s: the %s stage ended after it was stopped; result not kept",
                    project["id"], project.get("stage"))
        return False
    if error:
        _reset_running_rows(project)
    _keep_stitch(project)
    project["status"] = "failed" if error else (status or "ready")
    project["error"] = error
    project["stage_started_at"] = None
    if not error and status == "done":
        history.remember_render(project, _now())
    save(project)
    return True


def mark_running(project_id: str, stage: str, task_id: Optional[str] = None) -> Dict[str, Any]:
    """Claim a stage before its task is dispatched, so a second click is refused."""
    if stage not in STAGES:
        raise LongShotError(f"unknown stage {stage}")
    p = current(project_id)
    if stage != "plan" and not p.get("plan"):
        raise LongShotError("plan the shot first")
    _begin(p, stage, task_id)
    return p


def claimed_by(project_id: str, task_id: Optional[str]) -> bool:
    """Whether the task ``task_id`` still holds the take: it is running under
    the claim start_stage recorded for that task. A task run without an id
    (called directly, not through Celery) is not checked."""
    if not task_id:
        return True
    try:
        p = load(project_id)
    except LongShotError:
        return False
    return p.get("status") == "running" and p.get("task_id") == task_id


def render_refusal(project_id: str) -> Optional[str]:
    """Why this take's clips cannot render right now, or None: the check the
    Video page makes before it queues a batch. It starts ComfyUI when that is
    all that is missing, and names the model to install when its files are."""
    settings = load(project_id).get("settings") or {}
    return render_refusal_for(settings.get("segment_model") or SEGMENT_MODEL)


def render_refusal_for(model: str) -> Optional[str]:
    """render_refusal for a named video model (a bridge between two clips has no take)."""
    from backend.services.video_model_registry import prepare_video_model
    ready, why = prepare_video_model(model)
    # ``why`` is returned as it came: it is a str, and a ComfyUI that is not
    # installed rides on it (video_model_registry.comfyui_not_installed_failure).
    return None if ready else (why or "the video model is not ready")


def start_stage(project_id: str, stage: str, task: str, *args) -> str:
    """Claim ``stage`` and queue its Celery task; returns the task id. The id
    is chosen here so the claim records it before a worker can start.

    A render is refused here, before the take is claimed, when its video model
    cannot run (render_refusal), and so is a pictures stage whose picture model
    or editor is not installed (picture_need), with what to install. Either
    stage is refused when it renders on a ComfyUI that is not installed."""
    from backend.celery_app import celery
    if stage == "segments":
        refused = render_refusal(project_id)
        if refused:
            missing = getattr(refused, "comfyui", None)
            if missing:
                raise LongShotNeedsComfyUI(missing)
            raise LongShotError(str(refused))
    elif stage == "keyframes":
        need = picture_need(project_id, task, *args)
        if need:
            raise LongShotNeedsModel(str(need["message"]), need["model"], need.get("install"))
        missing = pictures_need_comfyui(project_id, task, *args)
        if missing:
            raise LongShotNeedsComfyUI(missing)
    elif stage == "plan" and load(project_id).get("shots"):
        from backend.services.director_service import model_need
        need = model_need()
        if need:
            raise LongShotNeedsModel(need["message"], need["model"], need["install"])
    task_id = uuid.uuid4().hex
    mark_running(project_id, stage, task_id)
    try:
        celery.send_task(task, args=list(args), task_id=task_id)
    except Exception as e:  # noqa: BLE001 — the claim must not outlive a failed dispatch
        release(project_id, f"could not start the {stage} stage: {e}")
        raise
    return task_id


def run_all(project_id: str) -> Dict[str, Any]:
    """Plan, make the keyframes and render, one after the other; stops where
    a stage fails or is stopped."""
    p = run_plan(project_id)
    if p.get("status") == "planned":
        p = run_keyframes(project_id)
    if p.get("status") == "keyframes_ready":
        # A take made clip by clip draws any picture still missing itself.
        p = run_clips(project_id) if is_clips(p) else run_segments(project_id)
    return p


def release(project_id: str, error: str) -> None:
    """Undo mark_running when the task could not be dispatched."""
    p = load(project_id)
    _end(p, error=error)


def stop(project_id: str) -> Dict[str, Any]:
    """Stop the running stage and give the take back: its queued task is
    revoked, its ComfyUI prompt is stopped, and the claim is cleared so the
    worker keeps nothing it finishes afterwards. A keyframe picture that is
    being made ends at its next step (_make_keyframe watches the claim)."""
    with _locked(project_id):
        p = load(project_id)
        if p.get("status") != "running":
            return p
        stage = p.get("stage")
        task_id = p.get("task_id")
        _reset_running_rows(p)
        p.update(status="stopped", stage_started_at=None, error=None)
        save(p)
    if task_id:
        try:
            from backend.celery_app import celery
            celery.control.revoke(task_id)
        except Exception as e:  # noqa: BLE001 — the claim is cleared either way
            logger.warning("long shot %s: could not revoke task %s: %s", project_id, task_id, e)
    if stage in ("segments", "keyframes"):
        _stop_renders(project_id)
    return p


def delete(project_id: str) -> None:
    """Delete the take and its folder: plan, keyframes and rendered video,
    with its queued renders, which are stopped first."""
    p = current(project_id)
    if p.get("status") == "running":
        raise LongShotError(f"the {p.get('stage')} stage is running; stop it first")
    for entry in p.get("queue") or []:
        _drop_queued(entry["id"])
    shutil.rmtree(project_dir(project_id))


# ── render queue ─────────────────────────────────────────────────────────
#
# A queued render is the take as it stood when Queue was pressed, copied into
# a hidden take of its own (``parent`` names the take) and rendered by the
# same segments stage, one after another on the render worker. The take itself
# is never claimed, so it can be changed and queued again while renders wait
# and run. A finished copy is collected the next time the take is read: its
# video files move into the take's folder, it becomes the take's newest render
# and the render before it stays a version, then the copy is removed.

QUEUE_LIMIT = 8


def _queued_state(child_id: str) -> Optional[Dict[str, Any]]:
    try:
        return current(child_id)
    except LongShotError:
        return None


def queue_render(project_id: str) -> Dict[str, Any]:
    """Queue a render of the take as it stands now; answers with the take."""
    p = current(project_id)
    if p.get("parent"):
        raise LongShotError("a queued render cannot queue another")
    plan = p.get("plan")
    if not plan:
        raise LongShotError("plan the shot first")
    if p.get("status") == "running":
        raise LongShotError(f"the {p.get('stage')} stage is running")
    if any(k.get("status") != "done" or not k.get("path") for k in plan["keyframes"]):
        raise LongShotError("make the keyframe pictures first")
    waiting = [e for e in p.get("queue") or [] if not e.get("version_id") and not e.get("ended")]
    if len(waiting) >= QUEUE_LIMIT:
        raise LongShotError(f"{QUEUE_LIMIT} renders are already queued for this take")
    _settle_motion(plan)
    # Made the way its take is made; a take from before the method was recorded is a single pass.
    child = create(p["brief"], float(p["duration_s"]), style=p.get("style"),
                   settings={"engine": p["settings"].get("engine") or "single_pass"})
    from copy import deepcopy
    child_plan = deepcopy(plan)
    for seg in child_plan["segments"]:
        seg.update(status="pending", path=None, error=None, render_s=None)
    child.update(parent=project_id, title=p.get("title"), layout=deepcopy(p["layout"]),
                 settings=deepcopy(p["settings"]), plan=child_plan, start_image=p.get("start_image"),
                 end_image=p.get("end_image"), status="keyframes_ready")
    save(child)
    number = int(p.get("queue_number") or 0) + 1
    p["queue_number"] = number
    p.setdefault("queue", []).append({"id": child["id"], "number": number, "created_at": _now()})
    save(p)
    try:
        start_stage(child["id"], "segments", "long_shot.segments", child["id"], None, True)
    except Exception:
        _forget_queued(project_id, child["id"])
        raise
    return current(project_id)


def _forget_queued(project_id: str, child_id: str) -> Dict[str, Any]:
    p = load(project_id)
    p["queue"] = [e for e in p.get("queue") or [] if e["id"] != child_id]
    _drop_queued(child_id)
    return save(p)


def _drop_queued(child_id: str) -> None:
    """Stop a queued render if it runs or waits, and remove its folder."""
    try:
        stop(child_id)
        shutil.rmtree(project_dir(child_id), ignore_errors=True)
    except LongShotError:
        pass


def stop_queued(project_id: str, child_id: str) -> Dict[str, Any]:
    """Stop one queued render; it stays in the list as stopped."""
    p = load(project_id)
    if not any(e["id"] == child_id for e in p.get("queue") or []):
        raise LongShotError("unknown queued render")
    stop(child_id)
    return current(project_id)


def remove_queued(project_id: str, child_id: str) -> Dict[str, Any]:
    """Take a render off the list, stopping it first if it waits or runs.
    A render already collected stays a version of the take."""
    p = load(project_id)
    if not any(e["id"] == child_id for e in p.get("queue") or []):
        raise LongShotError("unknown queued render")
    _forget_queued(project_id, child_id)
    return current(project_id)


def collect_queue(p: Dict[str, Any]) -> Dict[str, Any]:
    """Bring finished queued renders into the take, oldest first."""
    pending = [e for e in p.get("queue") or [] if not e.get("version_id") and not e.get("ended")]
    if not pending:
        return p
    with _locked(p["id"]):
        p = load(p["id"])
        changed = False
        for entry in p.get("queue") or []:
            if entry.get("version_id") or entry.get("ended"):
                continue
            child = _queued_state(entry["id"])
            if child is None:
                entry.update(ended="missing")
                changed = True
                continue
            if child.get("status") in ("failed", "stopped"):
                entry.update(ended=child["status"], error=child.get("error"))
                changed = True
                continue
            if child.get("status") != "done" or not child.get("final_path"):
                continue
            try:
                _collect(p, entry, child)
            except OSError as e:
                logger.exception("long shot %s: could not collect queued render %s", p["id"], entry["id"])
                entry.update(ended="failed", error=f"could not bring the render into the take: {e}")
            changed = True
        return save(p) if changed else p


def _collect(p: Dict[str, Any], entry: Dict[str, Any], child: Dict[str, Any]) -> None:
    dst = project_dir(p["id"]) / "segments"
    dst.mkdir(parents=True, exist_ok=True)
    raw = Path(child.get("raw_path") or child["final_path"])
    moved: Dict[str, str] = {}
    for f in raw.parent.glob(raw.stem + "*"):
        if f.is_file():
            target = dst / f.name
            shutil.copyfile(f, target)
            moved[str(f)] = str(target)
    final = moved.get(child["final_path"])
    if not final:
        raise OSError("the finished video was not found")
    # The render the take shows now stays a version before the new one replaces it.
    history.remember_render(p, p["updated_at"])
    state = history.snapshot(child)
    state.update(final_path=final, raw_path=moved.get(child.get("raw_path"), final), final_stale=False)
    number = int(p.get("version_number", len(p.get("versions", [])))) + 1
    version_id = uuid.uuid4().hex
    p.setdefault("versions", []).append({"id": version_id, "number": number, "created_at": _now(),
                                         "state": state, "queued": entry["number"]})
    p["version_number"] = number
    same_plan = _render_inputs(child.get("plan") or {}, child.get("settings") or {}) \
        == _render_inputs(p.get("plan") or {}, p.get("settings") or {})
    p.update(final_path=final, raw_path=state["raw_path"], render=child.get("render"), seams=child.get("seams"),
             final_stale=not same_plan)
    entry.update(version_id=version_id, version_number=number, seconds=(child.get("render") or {}).get("seconds"))
    shutil.rmtree(project_dir(child["id"]), ignore_errors=True)


def _render_inputs(plan: Dict[str, Any], settings: Dict[str, Any]) -> List[Any]:
    """What a render is made from: the keyframe pictures, the motion text, the
    camera and look lines and the settings, and each stretch's note when the
    render reads the notes one by one. A finished render made from other
    inputs than the take's is out of date."""
    out = [[(k.get("path"), k.get("frame"), k.get("t")) for k in plan.get("keyframes") or []],
           _take_motion(plan), (plan.get("camera") or "").strip(), (plan.get("look") or "").strip(), settings]
    if not _one_prompt(settings):
        out.append([(seg.get("motion") or "").strip() for seg in plan.get("segments") or []])
    return out


def _keep_seen(project_id: str, plan: Dict[str, Any], seen: Dict[int, str]) -> None:
    """Keep fresh picture descriptions on the keyframes they were read from."""
    if not seen:
        return
    fresh = load(project_id)
    keys = (fresh.get("plan") or {}).get("keyframes") or []
    for i, text in seen.items():
        k = keys[i] if i < len(keys) else None
        if k and k.get("path") and k.get("path") == plan["keyframes"][i].get("path"):
            k["seen"] = {"path": k["path"], "text": text}
    save(fresh)


def _wand_take(project_id: str) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[Dict[str, Any]]]:
    """(take, the plan the wand reads, the ending row). A clip-by-clip take
    has one more note than it has pairs of pictures, for the clip that runs on
    from the last picture: the ending, given to the wand apart."""
    p = current(project_id)
    plan = p.get("plan")
    if not plan:
        raise LongShotError("plan the shot first")
    _settle_motion(plan)
    ending = None
    if is_clips(p):
        rows = list(plan["segments"])
        fps = float((p.get("layout") or {}).get("fps") or 16)
        frames = [int((p.get("layout") or {}).get("frames_per_segment") or 0)] * len(rows)
        if _timed(p):
            # A clip that sings runs from its own picture; the wand is told so (``sings``). A brought-in
            # video carries ``own`` on its row.
            line = song_timeline(p)
            rows = [{**seg, "sings": True, "travels": bool(line[i]["travel"])} if line[i]["sing"] else seg
                    for i, seg in enumerate(rows)]
            frames = [int(e["frames"]) for e in line]
        # A clip whose neighbour before it is made is told how that one ends (``after``: "still" or "moving").
        rows = [{**seg, "after": "still" if ends_still(before) else "moving"}
                if i and (before := motion_mark(rows[i - 1])) and clip_state(p, i - 1) == "ready" else seg
                for i, seg in enumerate(rows)]
        plan = {**plan, "segments": rows[:-1]}
        if plan["keyframes"]:
            ending = {**rows[-1], "seconds": round(frames[-1] / fps, 2)}
    return p, plan, ending


def suggest_note(project_id: str, index: int, instruction: Optional[str] = None,
                 note: Optional[str] = None) -> Dict[str, Any]:
    """The wand's note for stretch ``index``, from the same whole-take pass
    as write_notes; ``note`` is the person's unsaved draft for that stretch and
    counts as their words. Suggests only: the note is kept when the person
    saves it. A fresh reading of a picture is kept on its keyframe."""
    from backend.services import long_take_wand
    p, plan, ending = _wand_take(project_id)
    try:
        out = long_take_wand.write_note(plan, int(index), instruction=instruction, note=note, ending=ending,
                                        brief=p.get("brief") or "", motion_whole=motion_whole(plan))
    except long_take_wand.WandError as e:
        raise LongShotError(str(e)) from e
    _keep_seen(project_id, plan, out["seen"])
    return {"index": int(index), "note": out["note"], "pictures_read": out["pictures_read"], "status": out["status"]}


def write_notes(project_id: str) -> Dict[str, Any]:
    """Every stretch note written by the wand from the person's words and the
    whole row of keyframe pictures (long_take_wand.write_notes), saved as one
    edit: one undo step, the same staleness and motion text as notes typed by
    hand. Answers with the take, its ``wand`` key saying how they were written."""
    from backend.services import long_take_wand
    p, plan, ending = _wand_take(project_id)
    if p.get("status") == "running":
        raise LongShotError(f"the {p.get('stage')} stage is running")
    try:
        out = long_take_wand.write_notes(plan, brief=p.get("brief") or "", motion_whole=motion_whole(plan),
                                         ending=ending)
    except long_take_wand.WandError as e:
        raise LongShotError(str(e)) from e
    now = current(project_id)
    if [k.get("path") for k in (now.get("plan") or {}).get("keyframes") or []] != [k.get("path") for k in plan["keyframes"]]:
        raise LongShotError("The keyframes changed while the notes were being written. Press the wand again.")
    _keep_seen(project_id, plan, out["seen"])
    # An ending note that is there already stays: only an empty one is written.
    keep = len(plan["segments"]) if ending and (ending.get("motion") or "").strip() else None
    own = {i for i, seg in enumerate([*plan["segments"], *([ending] if ending else [])]) if seg.get("own")}
    p = update_plan(project_id, {"segments": [{"index": i, "motion": note} for i, note in enumerate(out["notes"])
                                              if i != keep and i not in own]},
                    notes_by_hand=False)
    return {**p, "wand": {"pictures_read": out["pictures_read"], "status": out["status"], "method": out["method"]}}


def queue_view(p: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Each queued render as the page lists it, newest first."""
    rows = []
    for entry in reversed(p.get("queue") or []):
        row = {"id": entry["id"], "number": entry["number"], "created_at": entry["created_at"],
               "version_id": entry.get("version_id"), "version_number": entry.get("version_number"),
               "seconds": entry.get("seconds"), "error": entry.get("error")}
        if entry.get("version_id"):
            row["status"] = "done"
        elif entry.get("ended"):
            row["status"] = entry["ended"]
        else:
            child = _queued_state(entry["id"])
            if child is None:
                row["status"] = "missing"
            else:
                beat = heartbeat(child) if child.get("status") == "running" else None
                row.update(status="rendering" if child.get("status") == "running" and beat else
                           "queued" if child.get("status") == "running" else child.get("status"),
                           started_at=child.get("stage_started_at"), phase=(beat or {}).get("phase"))
        rows.append(row)
    return rows


def _out_of_date(project: Dict[str, Any]) -> None:
    """The plan no longer matches the rendered video; the file stays."""
    if project.get("final_path"):
        project["final_stale"] = True


def _caption(path: str) -> Optional[str]:
    try:
        from backend.services.batch_video_generator import _caption_image_for_i2v
        return _caption_image_for_i2v(path) or None
    except Exception as e:  # noqa: BLE001 — the plan still works without it
        logger.info("long shot: start image caption failed: %s", e)
        return None


WHO_PROMPT = """Who is this picture about? Describe the one main character (a person, an animal or a figure), or
both when it is about two, so that someone who never saw the picture could pick them out anywhere.
Give what stays the same wherever they go: what they are and about how old, the hair's color and how it is worn,
marks of the face, and each piece of clothing with its color, its material and how it fastens.
Name a streak or a second color in the hair. A shine or a tint from the light is not the hair's color: hair that is
nearly black is black.
Name only what is plainly visible. Leave out the pose, what they are doing, their expression, the place, the light and
the camera. Answer with one phrase of at most 45 words that starts with "the" and could follow the word "Keep".
Answer NONE when the picture is not about a character."""


def describe_character(path: str) -> Optional[str]:
    """Who the picture at ``path`` is about, as one phrase; "" when it is about
    nobody, None when no vision model could look.

    Read at temperature 0: the picture editor paints what the words say. At 0.3
    one reading in seven of a black-haired woman with a teal streak said "dark
    blue-black hair" and no streak, and every picture made from it had blue hair
    without the streak (gemma4:12b, 2026-12-25)."""
    try:
        from PIL import Image
        from backend.utils.vision_analyzer import VisionAnalyzer
        with Image.open(path) as im:
            res = VisionAnalyzer().analyze(im.convert("RGB"), WHO_PROMPT, think=False, temperature=0.0)
    except Exception as e:  # noqa: BLE001 — the take is made without the words
        logger.info("long shot: the character was not described: %s", e)
        return None
    text = " ".join((getattr(res, "description", "") or "").split()).strip(" .\"'*")
    if not getattr(res, "success", False) or not text:
        return None
    text = re.sub(r"^keep\s+(?=the\b)", "", text, flags=re.I)
    if re.match(r"none\b", text, re.I):
        return ""
    return (text[0].lower() + text[1:] if text.startswith("The ") else text)[:400]


def _who_pending(p: Dict[str, Any]) -> bool:
    """Whether the opening picture still has to be looked at for who is in
    it: a new take, or one whose words were read from another picture
    (``who_of``). Words typed by hand carry no such mark and stay."""
    plan = p.get("plan") or {}
    first = (plan.get("keyframes") or [{}])[0]
    if "who" not in plan or first.get("status") != "done" or not first.get("path") \
            or not Path(first["path"]).is_file():
        return False
    return plan["who"] is None or bool(plan.get("who_of")) and plan["who_of"] != _picture_mark(first["path"])


def _picture_mark(path: str) -> str:
    """A picture by its content, which a copy of the take keeps."""
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def _read_who(p: Dict[str, Any]) -> Dict[str, str]:
    """``who`` and ``who_of`` for the plan, from its opening picture."""
    path = p["plan"]["keyframes"][0]["path"]
    mark, text = _picture_mark(path), describe_character(path)
    return {"who": (p["plan"].get("subject") or "") if text is None else text, "who_of": mark}


def _frame_fits_picture(k: Dict[str, Any]) -> bool:
    """Whether keyframe ``k``'s text was written for the picture it holds now:
    typed by the person, or read from it, while this picture was there
    (``frame_of``). A picture uploaded or picked over a planned keyframe keeps
    the planner's text for the picture it replaced, which does not fit."""
    return bool(k.get("path")) and k.get("frame_of") == k.get("path") and bool((k.get("frame") or "").strip())


def _known_picture_text(k: Dict[str, Any]) -> str:
    """Words for a kept picture that are known to be about it: the wand's
    reading of this very picture, else its text when that fits it; else ""."""
    seen = k.get("seen") or {}
    if seen.get("path") == k.get("path") and seen.get("text"):
        return seen["text"]
    return (k.get("frame") or "").strip() if _frame_fits_picture(k) else ""


def run_plan(project_id: str) -> Dict[str, Any]:
    p = load(project_id)
    if p.get("status") != "running" or p.get("stage") != "plan":
        _begin(p, "plan")
    with _beating(p):
        return _run_plan(p)


def _run_plan(p: Dict[str, Any]) -> Dict[str, Any]:
    project_id = p["id"]
    try:
        old = p.get("plan") or {}
        kept: Dict[int, Dict[str, Any]] = {}
        if old.get("keyframes"):
            # A plan made again starts from the take as it stands: the look as
            # edited, and every picture a person put in the row (uploaded or
            # picked: source "file"), each at its slot with its text and the
            # wand's reading of it. Drawn and built keyframes are planned again.
            p["style"] = (old.get("look") or "").strip() or p.get("style")
            kept = {i: k for i, k in enumerate(old["keyframes"]) if k.get("source") == "file" and k.get("path")}
            last_slot = len(old["keyframes"]) - 1
            p["start_image"] = kept[0]["path"] if 0 in kept else None
            p["end_image"] = kept[last_slot]["path"] if last_slot > 0 and last_slot in kept else None
        caption = _caption(p["start_image"]) if p.get("start_image") else None
        end_caption = _caption(p["end_image"]) if p.get("end_image") else None
        # A kept picture between the ends is described from itself: the wand's
        # reading or its own text when known, else a caption read now, as the
        # ends are.
        between = {}
        for i, k in kept.items():
            if 0 < i < len(old["keyframes"]) - 1 and i < int(p["layout"]["keyframes"]) - 1:
                between[i] = _known_picture_text(k) or _caption(k["path"]) or ""
        clips = is_clips(p)
        plan_layout = p["layout"]
        if clips and not p.get("shots"):
            # The planner writes a note between each pair of pictures; the
            # clip that runs free from the last picture is added below. A take
            # of one picture is planned as a pair and keeps the first.
            m = max(int(p["layout"]["keyframes"]), 2)
            plan_layout = {**p["layout"], "keyframes": m, "segments": m - 1}
        write = plan_shots if p.get("shots") else choreograph
        plan = write(p["brief"], plan_layout, style=p.get("style"), chain=_chain(p), start_caption=caption,
                     end_caption=end_caption, kept=between, character=keeps_character(p),
                     ending=clips and int(p["layout"]["keyframes"]) > 1)
        runs_on = plan.pop("ending", "")
        # A take planned before ``who`` existed goes on without it: its clips were made from their text as it is.
        if "who" in old:
            plan.update(who=old["who"], who_of=old.get("who_of"))
        elif not old.get("keyframes") and not p.get("shots"):
            # A described video has no one character all its clips are of: each picture shows who is in its shot.
            plan["who"] = describe_character(p["start_image"]) if caption else None
            plan["who_of"] = _picture_mark(p["start_image"]) if plan["who"] is not None else None
        if clips:
            n = int(p["layout"]["keyframes"])
            if n < len(plan["keyframes"]):
                plan["keyframes"], plan["segments"] = plan["keyframes"][:n], plan["segments"][:n]
            elif len(plan["segments"]) < n:
                plan["segments"].append(_clip_row(len(plan["segments"]), runs_on))
            for row in plan["keyframes"] + plan["segments"]:
                row.setdefault("id", _row_id())
            for seg in plan["segments"]:
                seg.setdefault("versions", [])
        notes = []
        if p.get("start_image"):
            plan["keyframes"][0].update(source="file", path=p["start_image"], status="done")
            plan["start_caption"] = caption
            if plan["move"] == "push_in":
                notes.append("The supplied opening picture is not nested: keyframe 0 does not hold "
                             "keyframe 1, so the first segment may not join it cleanly. A push-in nests "
                             "best from a supplied destination.")
        if p.get("end_image"):
            plan["keyframes"][-1].update(source="file", path=p["end_image"], status="done")
            plan["end_caption"] = end_caption
            if plan["move"] == "pull_back":
                notes.append("The supplied closing picture is not nested; a pull-back nests from its opening.")
            elif KEYFRAME_BUILDERS.get(plan["move"]) in SHIFT_BUILDERS:
                notes.append(f"The supplied closing picture is not built from the keyframe before it: a "
                             f"{plan['move'].replace('_', ' ')} is built forward from its opening, so the last "
                             "stretch may not join it cleanly.")
        for i, k in kept.items():
            if i < len(plan["keyframes"]):
                slot = plan["keyframes"][i]
                slot.update(source="file", path=k["path"], status="done", error=None)
                # The new plan's text at the ends was written from the caption;
                # a picture between them takes the words it was described by.
                # The old text stays only when it was written for this picture.
                if _frame_fits_picture(k):
                    slot.update(frame=k["frame"].strip(), frame_of=k["path"])
                elif between.get(i):
                    slot.update(frame=between[i], frame_of=k["path"])
                if k.get("seen"):
                    slot["seen"] = k["seen"]
        if clips and old.get("keyframes"):
            # A clip-by-clip take planned again keeps what exists: every
            # picture that has a file, every note that has words, the look and
            # camera its clips were made with. Only the gaps are filled.
            for i, was in enumerate(old["keyframes"][:len(plan["keyframes"])]):
                if _carries([was]) or (was.get("path") and Path(was["path"]).is_file()):
                    plan["keyframes"][i] = {**was, "index": i}
                else:
                    plan["keyframes"][i]["id"] = was.get("id") or plan["keyframes"][i]["id"]
            for i, was in enumerate(old["segments"][:len(plan["segments"])]):
                note = (was.get("motion") or "").strip() or plan["segments"][i].get("motion") or ""
                plan["segments"][i] = {**was, "motion": note, "index": i}
            for key in ("look", "camera"):
                if key in old:
                    plan[key] = old[key]
        if any(k["source"] == "edit" for k in plan["keyframes"]):
            fill_edit_changes(plan)
        plan["notes"] = notes
        # The take's text is made from the stretch notes until someone writes it as a whole.
        _set_motion_from_notes(plan)
        if old and timeline.custom(old):
            for prev, new in zip(old["segments"], plan["segments"]):
                if "frames" in prev:
                    new["frames"] = prev["frames"]
            timeline.apply_time({**p, "plan": plan})
        p["plan"] = plan
        if p.get("title_by_hand") and p.get("title"):
            plan["title"] = p["title"]
        else:
            p["title"] = plan.get("title") or p["brief"][:60]
        _out_of_date(p)
        ready = False
        if clips:
            _settle_clips(p)
            ready = all(_carries([k]) or (k.get("status") == "done" and k.get("path")) for k in plan["keyframes"])
        _end(p, status="keyframes_ready" if ready else "planned")
    except Exception as e:  # noqa: BLE001
        logger.exception("long shot %s: plan failed", project_id)
        _end(p, error=str(e))
    return p


def update_plan(project_id: str, patch: Dict[str, Any], *, notes_by_hand: bool = True,
                dry_run: bool = False) -> Dict[str, Any]:
    """Change the brief, plan text, keyframe sources, the keyframe model and
    cast, the zoom of a nested move, the speed profile or the video size
    (quick, draft or full). A changed keyframe
    goes back to pending with the segments on both sides of it; a changed
    stretch note sends only its own segment back; a changed motion, camera,
    look, speed, size, video LoRA or text encoder sends every segment back; changed image LoRAs send
    back every keyframe the keyframe model draws; a changed keyframe model or cast
    sends back every keyframe that is not a supplied picture; a changed zoom
    or travel point sends back every nested keyframe. The brief is what the
    next plan is made from and changes nothing else. A stretch note saved
    here is marked as the person's (``by_hand``), which the wand keeps, unless
    ``notes_by_hand`` is False (the wand saving its own). On a take with a
    song, a segment row's ``sing`` (true or false) switches whether that clip
    sings its stretch of the song (see song_timeline).

    With ``dry_run`` nothing is saved and the answer is what the change would
    send back: ``{"clips_to_remake": [...], "pictures_to_remake": [...]}``,
    the clips and pictures that are ready now and would not be, with
    ``clips_kept``, the ready clips it leaves as they are, and ``next``, what
    making each clip sent back would do (next_make). It is for the choices that
    touch a whole take; a picture file in the patch is not read."""
    with nullcontext() if dry_run else _locked(project_id):
        return _update_plan_body(project_id, patch, notes_by_hand=notes_by_hand, dry_run=dry_run)


def _update_plan_body(project_id: str, patch: Dict[str, Any], *, notes_by_hand: bool = True,
                      dry_run: bool = False) -> Dict[str, Any]:
    p = current(project_id)
    if p.get("status") == "running":
        raise LongShotError(_stage_running_error(p))
    if dry_run:
        patch = {**patch, "keyframes": [{k: v for k, v in row.items() if k != "path"}
                                        for row in patch.get("keyframes") or []]}
        ready_before = _ready_rows(p)
    history.remember_render(p, p["updated_at"])
    history.record(p)
    if isinstance(patch.get("brief"), str) and patch["brief"].strip():
        p["brief"] = patch["brief"].strip()
    plan = p.get("plan") or {}
    if isinstance(patch.get("title"), str) and patch["title"].strip():
        # The list of takes reads the take's title; the plan keeps its own copy,
        # and a plan made later keeps a name a person gave.
        p.update(title=patch["title"].strip()[:120], title_by_hand=True)
        if plan:
            plan["title"] = p["title"]
    if not plan:
        if "brief" in patch or "title" in patch:
            return save(p)
        raise LongShotError("plan the shot first")
    clips = is_clips(p)
    if clips:
        asked_settings = patch.get("settings") or {}
        rows = patch.get("segments") or []
        if (any(k in patch for k in ("motion", "motion_from_notes"))
                or any(k in asked_settings for k in ("prompt_schedule", "window", *JOIN_SETTINGS))
                or any(k in row for row in rows for k in ("frames", "direction", "ease", "turn"))):
            raise LongShotError(CLIP_ONLY_REFUSAL)
    stale_kf, stale_seg = set(), set()
    if patch.get("reset_lengths"):
        # Every stretch back to the model's own clip length, as a take is planned.
        if clips:
            raise LongShotError(CLIP_ONLY_REFUSAL)
        for seg in plan["segments"]:
            seg.pop("frames", None)
        layout = layout_for_segments(len(plan["segments"]), p["settings"].get("segment_model") or SEGMENT_MODEL)
        p["layout"] = layout
        p["duration_s"] = round(layout["segments"] * layout["segment_s"], 3)
        for i, k in enumerate(plan["keyframes"]):
            k["t"] = round(i * layout["segment_s"], 2)
        stale_seg.update(range(len(plan["segments"])))
    _settle_motion(plan)
    before_motion = _take_motion(plan)
    for key in ("camera", "look"):
        if isinstance(patch.get(key), str) and patch[key].strip() != (plan.get(key) or ""):
            plan[key] = patch[key].strip()
            stale_seg.update(range(len(plan["segments"])))
    if patch.get("motion_from_notes"):
        _set_motion_from_notes(plan)
    elif isinstance(patch.get("motion"), str) and patch["motion"].strip() != before_motion:
        text = patch["motion"].strip()
        if not text or text == _notes_motion(plan):
            _set_motion_from_notes(plan)
        else:
            # Written as a whole: kept until the notes are chosen again. How many
            # stretches it was written for tells when the row has changed under it.
            plan.update(motion=text, motion_whole=True, motion_stretches=len(plan["segments"]))
    speed = (patch.get("settings") or {}).get("speed_profile")
    if speed is not None and speed != p["settings"].get("speed_profile"):
        if speed != "standard":
            from backend.services.video_model_registry import speed_profile_for
            if speed_profile_for(p["settings"].get("segment_model") or SEGMENT_MODEL, speed) is None:
                raise LongShotError(f"unknown speed profile {speed}")
        p["settings"]["speed_profile"] = speed
        stale_seg.update(range(len(plan["segments"])))
    asked = patch.get("settings") or {}
    if "sing_travel" in asked:
        if asked["sing_travel"] not in (True, False):
            raise LongShotError("sing_travel is true or false")
        p["settings"]["sing_travel"] = asked["sing_travel"]
    if "lip_sync_max_tries" in asked:
        p["settings"]["lip_sync_max_tries"] = _lip_sync_limit(asked["lip_sync_max_tries"])
    if "lead_in_pace" in asked:
        p["settings"]["lead_in_pace"] = _lead_in_pace(asked["lead_in_pace"])
    if "lip_sync_check" in asked:
        if asked["lip_sync_check"] not in (True, False):
            raise LongShotError("lip_sync_check is true or false")
        p["settings"]["lip_sync_check"] = asked["lip_sync_check"]
    if "hold_face" in asked:
        if asked["hold_face"] not in (True, False):
            raise LongShotError("hold_face is true or false")
        p["settings"]["hold_face"] = asked["hold_face"]
    if "post_rife" in asked:
        if asked["post_rife"] not in (True, False):
            raise LongShotError("post_rife is true or false")
        if asked["post_rife"] != bool(p["settings"].get("post_rife")):
            p["settings"]["post_rife"] = asked["post_rife"]
            _out_of_date(p)
    if "singer_model" in asked:
        sm = asked["singer_model"]
        if sm in ("", None):
            p["settings"]["singer_model"] = None
        else:
            from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
            if (VIDEO_MODEL_REGISTRY.get(sm) or {}).get("type") != "wan_s2v":
                raise LongShotError(f"unknown singer model {sm}")
            p["settings"]["singer_model"] = sm
    if _store_video_choices(p["settings"], asked):
        stale_seg.update(range(len(plan["segments"])))
    editor_asked = asked.get("picture_editor")
    if editor_asked is not None and editor_asked != picture_editor(p["settings"]):
        _check_picture_editor(editor_asked)
        if "image_loras" not in asked and p["settings"].get("image_loras"):
            from backend.services import image_lora_choices
            misfit = image_lora_choices.problem(
                p["settings"]["image_loras"], image_lora_families({**p["settings"], "picture_editor": editor_asked}))
            if misfit:
                raise LongShotError(f"{misfit} Take it off this take first.")
        p["settings"]["picture_editor"] = editor_asked
        # Every picture made from the one before it is made again by the new editor.
        for i, k in enumerate(plan["keyframes"]):
            if k["source"] == "edit":
                if k["status"] == "done":
                    k["status"] = "stale"
                stale_kf.add(i)
    if "keyframe_model" in asked or "subject_ids" in asked:
        model = str(asked.get("keyframe_model") or p["settings"].get("keyframe_model") or KEYFRAME_MODEL)
        ids = _subject_ids(asked["subject_ids"]) if "subject_ids" in asked else list(p["settings"].get("subject_ids") or [])
        if model != p["settings"].get("keyframe_model") or ids != list(p["settings"].get("subject_ids") or []):
            check_keyframe_choice(model, ids)
            if "image_loras" not in asked and p["settings"].get("image_loras"):
                # The take's image LoRAs must fit the model its keyframes move to.
                from backend.services import image_lora_choices
                misfit = image_lora_choices.problem(
                    p["settings"]["image_loras"], image_lora_families({**p["settings"], "keyframe_model": model}))
                if misfit:
                    raise LongShotError(f"{misfit} Take it off this take first.")
            p["settings"].update(keyframe_model=model, subject_ids=ids)
            made = keyframe_sources(plan.get("move") or "other", len(plan["keyframes"]),
                                    resolve_chain(_chain(p), plan.get("move") or "other", keeps_character(p)))
            for i, k in enumerate(plan["keyframes"]):
                if k["source"] == "render" and made[i] == "edit":
                    # With a character chosen, its pictures are made from the first (keyframe_chain "auto").
                    k["source"] = "edit"
                if k["source"] not in ("file", "carry"):
                    if k["status"] == "done":
                        k["status"] = "stale"
                    stale_kf.add(i)
    if _store_image_loras(p["settings"], asked):
        # Every keyframe the keyframe model draws is drawn again, and every one
        # edited from the keyframe before it (the editor loads the LoRAs too);
        # supplied pictures, nested ones and held ones are not.
        for i, k in enumerate(plan["keyframes"]):
            if k["source"] == "edit" or k["source"] not in ("file", "carry", *BUILT_SOURCES):
                if k["status"] == "done":
                    k["status"] = "stale"
                stale_kf.add(i)
    move_asked = str(patch.get("move") or "").strip().lower()
    chain_asked = asked.get("keyframe_chain")
    if chain_asked is not None and chain_asked not in KEYFRAME_CHAINS:
        raise LongShotError(f"keyframe_chain is one of {', '.join(KEYFRAME_CHAINS)}")
    if move_asked and move_asked not in MOVES:
        raise LongShotError(f"move is one of {', '.join(MOVES)}")
    if (move_asked and move_asked != plan.get("move")) or (chain_asked and chain_asked != _chain(p)):
        # Each keyframe that is not a supplied picture is made the way the
        # move and the setting now say; one made another way is made again.
        old_move = plan.get("move") or "other"
        if chain_asked:
            p["settings"]["keyframe_chain"] = chain_asked
        plan["move"] = move_asked or old_move
        if old_move != plan["move"]:
            for seg in plan["segments"]:
                seg.pop("direction", None)
                seg.pop("ease", None)
        sources = keyframe_sources(plan["move"], len(plan["keyframes"]), resolve_chain(_chain(p), plan["move"], keeps_character(p)))
        for i, k in enumerate(plan["keyframes"]):
            if k["source"] in ("file", "carry"):
                continue
            # A nested keyframe follows the move's direction, so any new move remakes it.
            if k["source"] != sources[i] or (plan["move"] != old_move and sources[i] == "nest"):
                k["source"] = sources[i]
                if k["status"] == "done":
                    k["status"] = "stale"
                stale_kf.add(i)
        if plan["move"] != old_move:
            stale_seg.update(range(len(plan["segments"])))
    if "who" in patch:
        # Every ordinary clip says who is in it, so its clips follow the words.
        who = patch["who"]
        if not isinstance(who, str) or len(who.strip()) > 400:
            raise LongShotError("Describe who is in the take in up to 400 characters")
        plan.update(who=" ".join(who.split()), who_of=None)
        stale_seg.update(range(len(plan["segments"])))
    if "follow_subject" in patch:
        subject = patch["follow_subject"]
        if plan["move"] != "follow" or not isinstance(subject, str) or not 1 <= len(subject.strip()) <= 200:
            raise LongShotError("Describe the Follow character in 1 to 200 characters")
        subject = " ".join(subject.split())
        if subject != plan.get("subject"):
            plan["subject"] = subject
            plan["subject_by_hand"] = True
            for i, key in enumerate(plan["keyframes"]):
                if key["source"] == "edit":
                    stale_kf.add(i)
                    key.pop("edit_check", None)
                    if key["status"] == "done":
                        key["status"] = "stale"
    if "nest_zoom" in asked or "nest_anchor" in asked:
        zoom = _nest_zoom(asked["nest_zoom"]) if "nest_zoom" in asked else p["settings"].get("nest_zoom")
        anchor = _nest_anchor(asked["nest_anchor"]) if "nest_anchor" in asked else p["settings"].get("nest_anchor")
        if zoom != p["settings"].get("nest_zoom") or list(anchor or []) != list(p["settings"].get("nest_anchor") or []):
            p["settings"].update(nest_zoom=zoom, nest_anchor=anchor)
            for i, k in enumerate(plan["keyframes"]):
                if k["source"] == "nest":
                    if k["status"] == "done":
                        k["status"] = "stale"
                    stale_kf.add(i)
    if asked.get("size"):
        ratio, size = _canvas_names(p["settings"])
        if ratio is None:
            raise LongShotError("this take's video size was set by hand and has no draft or full size")
        if asked["size"] != size:
            p["settings"]["width"], p["settings"]["height"] = canvas_for(
                ratio, asked["size"], _ordinary_model(p["settings"]))
            stale_seg.update(range(len(plan["segments"])))
            # Stills made smaller than the new video would be enlarged into it;
            # they are made again at its size.
            if int(p["settings"].get("keyframe_width") or 0) < p["settings"]["width"]:
                p["settings"].update(keyframe_width=p["settings"]["width"], keyframe_height=p["settings"]["height"])
                for i, k in enumerate(plan["keyframes"]):
                    if k["source"] != "file":
                        if k["status"] == "done":
                            k["status"] = "stale"
                        stale_kf.add(i)
    if "shift_step" in asked:
        step = _shift_step(asked["shift_step"])
        if step != shift_step(p["settings"], plan.get("move") or ""):
            p["settings"]["shift_step"] = step
            for i, k in enumerate(plan["keyframes"]):
                if k["source"] == "nest":
                    if k["status"] == "done":
                        k["status"] = "stale"
                    stale_kf.add(i)
    if _store_join_settings(p["settings"], asked):
        stale_seg.update(range(len(plan["segments"])))
    if "window" in asked:
        window = _window(asked["window"], p["settings"].get("segment_model") or SEGMENT_MODEL)
        if window != (p["settings"].get("window") or None):
            p["settings"]["window"] = window
            stale_seg.update(range(len(plan["segments"])))
    if "prompt_schedule" in asked and asked["prompt_schedule"] != p["settings"].get("prompt_schedule", "take"):
        if asked["prompt_schedule"] not in PROMPT_SCHEDULES:
            raise LongShotError(f"prompt_schedule is one of {', '.join(PROMPT_SCHEDULES)}")
        p["settings"]["prompt_schedule"] = asked["prompt_schedule"]
        stale_seg.update(range(len(plan["segments"])))
    for row in patch.get("keyframes") or []:
        i = int(row.get("index", -1))
        if not 0 <= i < len(plan["keyframes"]):
            raise LongShotError(f"no keyframe {i}")
        k = plan["keyframes"][i]
        if isinstance(row.get("cut"), bool):
            k.pop("cut", None)
            if row["cut"]:
                k["cut"] = True
            if set(row) <= {"index", "cut"}:
                continue  # the picture itself stays as it is
        if isinstance(row.get("frame"), str) and row["frame"].strip() != k.get("frame"):
            k["frame"] = row["frame"].strip()
            # An edit's change and a track's background are written from the
            # frame text; a new text gets new ones unless a change is given.
            k.pop("change", None)
            k.pop("change_kind", None)
            k.pop("manual_change", None)
            k.pop("background", None)
            k.pop("says", None)
        if isinstance(row.get("change"), str):
            k["change"] = row["change"].strip() or None
            k["manual_change"] = bool(k["change"])
            if row.get("change_kind") in EDIT_KINDS:
                k["change_kind"] = row["change_kind"]
        if row.get("source") == "carry":
            _check_can_carry(p, i)
            k.update(source="carry", path=None)
            for key in ("change", "change_kind", "manual_change", "carried_from", "likeness", "cut"):
                k.pop(key, None)
        if row.get("source") in ("nest", "render", "file", "edit"):
            if row["source"] == "nest" and _nest_neighbour(plan, i) is None:
                raise LongShotError(f"keyframe {i} has no neighbour to nest from")
            if row["source"] == "edit" and i == 0:
                raise LongShotError("the first keyframe has no keyframe before it to edit")
            k["source"] = row["source"]
        if row.get("path"):
            src = Path(row["path"])
            if not src.is_file():
                raise LongShotError(f"keyframe {i}: file not found")
            # Named by time, not only by slot: keyframes move between slots.
            dst = (project_dir(p["id"]) / "keyframes"
                   / f"k{i:02d}_file_{time.time_ns()}{src.suffix.lower() or '.png'}")
            shutil.copyfile(src, dst)
            k.update(source="file", path=str(dst))
        if isinstance(row.get("frame"), str) and k.get("frame"):
            # Typed for the picture there now (or uploaded with it); a picture
            # put in later makes this text the old picture's (_frame_fits_picture).
            k["frame_of"] = k.get("path")
        if k["source"] != "nest":
            leg = i if plan.get("move") == "push_in" else i - 1
            if 0 <= leg < len(plan["segments"]):
                plan["segments"][leg].pop("direction", None)
                plan["segments"][leg].pop("ease", None)
        if k["source"] == "file" and k.get("path"):
            k["status"] = "done"
        else:
            k.update(status="pending", error=None)
        k.pop("edit_check", None)
        stale_kf.add(i)
        if i + 1 < len(plan["keyframes"]) and ("frame" in row or row.get("path")):
            _forget_transition(plan["keyframes"][i + 1])
    for row in patch.get("segments") or []:
        i = int(row.get("index", -1))
        if not 0 <= i < len(plan["segments"]):
            raise LongShotError(f"no segment {i}")
        if isinstance(row.get("motion"), str) and row["motion"].strip() != (plan["segments"][i].get("motion") or ""):
            plan["segments"][i]["motion"] = row["motion"].strip()
            # The wand rewriting a note leaves its mark alone: the person's
            # stays theirs (the wand was told to keep its meaning), a planner
            # note stays the planner's, and an unmarked one stays unknown.
            if notes_by_hand:
                plan["segments"][i]["by_hand"] = True
            # A note typed on the row is meant for the render: the take's text
            # is made from the notes again, even after it was written whole.
            if _one_prompt(p["settings"]):
                _set_motion_from_notes(plan)
        if "turn" in row:
            turn = check_turn(row["turn"], float(p["layout"]["segment_s"]))
            if turn != plan["segments"][i].get("turn"):
                plan["segments"][i]["turn"] = turn
                stale_seg.add(i)
        if any(field in row for field in ("frames", "direction", "ease")):
            timeline.edit(p, row, stale_kf, stale_seg)
        if "seed" in row:
            plan["segments"][i]["seed"] = int(row["seed"]) if row["seed"] not in (None, "") else None
        if "heading" in row or "bridge_point" in row:
            _direct_clip(p, i, row, stale_seg, stale_kf)
        if ("sing" in row or "span_s" in row) and _row_own(plan["segments"][i]):
            raise LongShotError("This clip is a video you brought in; it plays as it is.")
        if "sing" in row:
            if not is_song(p):
                raise LongShotError("This take has no song; put one under it before a clip can sing.")
            if row["sing"] not in (True, False):
                raise LongShotError("sing is true or false")
            seg = plan["segments"][i]
            if row["sing"] and not _row_sings(seg):
                _check_can_sing(p)
            if "sing" not in seg:
                _place_song(p)  # a row from before the switch: its stretch is kept
            seg["sing"] = row["sing"]
        if "span_s" in row and not (is_song(p) and _row_sings(plan["segments"][i])):
            # How long an ordinary clip shows; it is made again at that length from the seed it has,
            # and the clips after it start later or sooner.
            if not is_clips(p):
                raise LongShotError("A clip's length is set on a take made clip by clip.")
            _set_clip_length(p, plan["segments"][i], row["span_s"])
            if not is_song(p):
                # Also when the last set length is cleared, which brings the even layout back.
                _place_line(p, song_timeline(p))
        elif "span_s" in row:
            # How long a singing clip's stretch of the song is; the clips after it start later or sooner.
            seg = plan["segments"][i]
            try:
                span = round(float(row["span_s"]) / SONG_GRID_S) * SONG_GRID_S
            except (TypeError, ValueError):
                raise LongShotError("span_s is a number of seconds") from None
            low, high = span_limits(p)
            if not math.isfinite(span) or not low <= span <= high:
                raise LongShotError(f"A singing clip runs from {low:g} to {high:g} seconds.")
            if "sing" not in seg:
                _place_song(p)
            seg["span_s"] = round(span, 3)
            p["song"]["cuts_by_hand"] = True
        # A stretch-by-stretch render reads each note on its own; a single pass
        # reads the take's one text, checked for the whole take below.
        if not _one_prompt(p["settings"]) or "seed" in row:
            stale_seg.add(i)
    if _take_motion(plan) != before_motion:
        stale_seg.update(range(len(plan["segments"])))
    if timeline.custom(plan) or "keyframe_times" in p["layout"]:
        if not _one_prompt(p["settings"]):
            raise LongShotError("Camera timing requires a single prompt")
        timeline.apply_time(p)
        for seg in plan["segments"]:
            if seg.get("turn") and (seg.get("direction") or seg.get("ease")):
                raise LongShotError("Remove the direction or easing override before adding a turn")
    # A nested keyframe is built from its neighbour, so it changes when that one does.
    changed = True
    while changed:
        changed = False
        for j, k in enumerate(plan["keyframes"]):
            if j not in stale_kf and k["source"] in BUILT_SOURCES and _built_from(plan, j) in stale_kf:
                if clips and k.get("path") and Path(k["path"]).is_file():
                    # A clip-by-clip take keeps a picture that exists: it is not
                    # sent back because the one it was built from changed.
                    continue
                if k["status"] == "done":
                    k["status"] = "stale"
                stale_kf.add(j)
                changed = True
    for i in stale_kf:
        stale_seg.update({i - 1, i})
    for i in stale_seg:
        if 0 <= i < len(plan["segments"]) and plan["segments"][i]["status"] == "done":
            plan["segments"][i]["status"] = "stale"
    if stale_kf or stale_seg:
        _out_of_date(p)
    if clips:
        _settle_clips(p)
    if dry_run:
        clips_now, pictures_now = _ready_rows(p)
        again = sorted(ready_before[0] - clips_now)
        line = clip_line(p) if clips else None
        return {"clips_to_remake": again, "clips_kept": sorted(ready_before[0] & clips_now),
                "pictures_to_remake": sorted(ready_before[1] - pictures_now),
                "next": [{"index": i, **made} for i in again for made in [next_make(p, i, line)] if made] if clips else []}
    return save(p)


def _ready_rows(p: Dict[str, Any]) -> Tuple[set, set]:
    """The indices of the clips and of the pictures that are ready as the take stands."""
    plan = p.get("plan") or {}
    segs = plan.get("segments") or []
    if is_clips(p):
        line = clip_line(p) if segs else None
        clips = {i for i in range(len(segs)) if clip_state(p, i, line) == "ready"}
    else:
        clips = {i for i, seg in enumerate(segs) if seg.get("status") == "done"}
    return clips, {i for i, k in enumerate(plan.get("keyframes") or []) if k.get("status") == "done"}


# ── changing the keyframe row ─────────────────────────────────────────────

def layout_for_segments(segments: int, model: str = SEGMENT_MODEL) -> Dict[str, Any]:
    """The layout of a take with exactly ``segments`` segments on ``model``."""
    step_s = segment_layout(MIN_DURATION_S, model)["segment_s"]
    layout = segment_layout(segments * step_s, model)
    if segments < 1 or layout["segments"] != segments:
        raise LongShotError(
            f"a take on this model runs from {MIN_DURATION_S:g} to {max_duration_s(model):g} seconds")
    return layout


def _drop_picture(p: Dict[str, Any], path: Optional[str]) -> bool:
    """Delete a keyframe picture inside the project folder that nothing in the
    project points at any more. True when a file was deleted."""
    if not path:
        return False
    target, base = Path(path).resolve(), project_dir(p["id"]).resolve()
    if base not in target.parents or not target.is_file():
        return False
    used = {k.get("path") for k in p["plan"]["keyframes"]} | {p.get("start_image"), p.get("end_image")}
    if any(u and Path(u).resolve() == target for u in used):
        return False
    history.preserve_picture(p, target, base)
    target.unlink()
    return True


def _check_can_carry(p: Dict[str, Any], at: int, new_row: bool = False) -> None:
    """Raise when picture ``at`` cannot be the last frame of the clip before it.
    ``new_row``: the picture is a row being inserted at ``at``, not the one there now."""
    if not is_clips(p):
        raise LongShotError("Only a take made clip by clip can carry on from the clip before.")
    if at < 1:
        raise LongShotError("There is no clip before the first picture to carry on from.")
    segs = p["plan"]["segments"]
    if not new_row and at < len(segs) and _row_own(segs[at]):
        raise LongShotError("This clip is a video you brought in; it opens on its own first frame.")


def edit_keyframes(project_id: str, *, order: Optional[List[int]] = None, insert: Optional[Dict[str, Any]] = None,
                   delete: Optional[int] = None, dry_run: bool = False) -> Dict[str, Any]:
    """Reorder, insert or delete keyframes; exactly one of the three per call.

    ``order`` lists the current indices in their new order. ``insert`` is
    ``{"at": i, "frame": text, "path": picture?}``; the new keyframe takes slot
    ``i``. ``delete`` is an index, and its picture file is deleted with it.

    In a clip-by-clip take ``insert`` may carry ``video`` instead of a picture:
    a finished video brought in as the clip of the new row (bring_in_video).
    With ``then_last_frame`` its last frame is added as the next picture, so
    the clip after it carries straight on from where the video ends. ``carry``
    true instead of a picture: the new clip goes on from the last frame of the
    clip before it.

    The take is as long as its keyframes: one segment between each pair, so the
    layout and duration follow the count. A segment whose two keyframes are
    still neighbours keeps its motion and clip; every other stretch takes the
    motion of the segment that touched one of its keyframes and goes back to
    pending. A nested keyframe whose neighbour changed goes stale, as does
    every keyframe nested from it."""
    if sum(x is not None for x in (order, insert, delete)) != 1:
        raise LongShotError("give exactly one of order, insert or delete")
    with _locked(project_id):
        return _edit_keyframes(project_id, order, insert, delete, dry_run)


def _edit_keyframes(project_id: str, order: Optional[List[int]], insert: Optional[Dict[str, Any]],
                    delete: Optional[int], dry_run: bool = False) -> Dict[str, Any]:
    """With ``dry_run`` (a clip-by-clip take only) nothing is changed and the
    answer is the clips that are ready now and would not be afterwards, by
    their present number: ``{"clips_to_remake": [...], "clips_kept": [...], "pictures_to_remake": []}``."""
    p = current(project_id)
    plan = p.get("plan") or {}
    clips = is_clips(p)
    if p.get("status") == "running":
        # A clip-by-clip take grows while its clips render: a picture may be
        # added at the end, which the render picks up when it next looks.
        appending = (clips and p.get("stage") == "segments" and insert is not None
                     and int(insert.get("at", len(plan.get("keyframes") or []))) == len(plan.get("keyframes") or []))
        if not appending:
            raise LongShotError(f"the {p.get('stage')} stage is running")
    if not plan:
        raise LongShotError("plan the shot first")
    history.remember_render(p, p["updated_at"])
    history.record(p)
    _settle_motion(plan)
    old_kf, old_seg = plan["keyframes"], plan["segments"]
    n = len(old_kf)
    model = p["settings"].get("segment_model") or SEGMENT_MODEL

    # ``row`` holds old indices in their new order; None is the new keyframe.
    removed = None
    frame, picture, video, carry = "", None, None, False
    try:
        if order is not None:
            row = [int(i) for i in order]
            if sorted(row) != list(range(n)):
                raise LongShotError(f"order must list each of the {n} keyframes once")
        elif delete is not None:
            i = int(delete)
            if not 0 <= i < n:
                raise LongShotError(f"no keyframe {i}")
            if clips and n <= 1:
                raise LongShotError("a take needs at least one picture")
            if not clips and n <= 2:
                raise LongShotError("a take needs at least two keyframes")
            removed = old_kf[i]
            row = [j for j in range(n) if j != i]
        else:
            at = int(insert.get("at", n))
            if not 0 <= at <= n:
                raise LongShotError(f"cannot insert at {at}")
            frame = str(insert.get("frame") or "").strip()
            picture = insert.get("path")
            video = insert.get("video")
            carry = bool(insert.get("carry"))
            if carry:
                _check_can_carry(p, at, new_row=True)
                if picture or video:
                    raise LongShotError("give a picture, a video or carry, not two of them")
            if video and not clips:
                raise LongShotError("A video is brought into a take made clip by clip.")
            if not (frame or picture or video or carry):
                raise LongShotError("a new keyframe needs a description or a picture")
            if picture and not Path(picture).is_file():
                raise LongShotError("new keyframe: file not found")
            if video and (not Path(video).is_file() or Path(video).suffix.lower() not in OWN_VIDEO_EXT):
                raise LongShotError(f"not a video file: {Path(str(video)).name}")
            row = list(range(n))
            row.insert(at, None)
            if video and insert.get("then_last_frame"):
                row.insert(at + 1, None)
    except (TypeError, ValueError):
        raise LongShotError("keyframe positions must be whole numbers") from None
    if row == list(range(n)):
        return p
    if dry_run:
        if not clips:
            raise LongShotError("a dry run of the row is for a take made clip by clip")
        from copy import deepcopy
        ready_ids = {seg["id"] for i, seg in enumerate(old_seg) if clip_state(p, i) == "ready"}
        after = _edit_clip_row(deepcopy(p), row, frame, picture, removed, write=False, video=video, carry=carry)
        still = {seg["id"] for i, seg in enumerate(after["plan"]["segments"]) if clip_state(after, i) == "ready"}
        # A clip whose picture is removed leaves the take; it is not one to remake.
        kept = {seg["id"] for seg in after["plan"]["segments"]}
        return {"clips_to_remake": [i for i, seg in enumerate(old_seg) if seg["id"] in (ready_ids & kept) - still],
                "clips_kept": [i for i, seg in enumerate(old_seg) if seg["id"] in ready_ids & still],
                "pictures_to_remake": []}
    if clips:
        return _edit_clip_row(p, row, frame, picture, removed, video=video, carry=carry)
    layout = layout_for_segments(len(row) - 1, model)

    old_neighbour = {j: _nest_neighbour(plan, j) for j in range(n)}
    chain_edit = effective_chain(p) == "edit"
    keyframes = []
    for j in row:
        if j is not None:
            keyframes.append(old_kf[j])
            continue
        k = {"index": 0, "t": 0.0, "frame": frame, "source": "render", "path": None,
             "status": "pending", "error": None}
        if picture:
            src = Path(picture)
            dst = (project_dir(project_id) / "keyframes"
                   / f"k_file_{time.time_ns()}{src.suffix.lower() or '.png'}")
            shutil.copyfile(src, dst)
            k.update(source="file", path=str(dst), status="done")
            if frame:
                k["frame_of"] = k["path"]  # the person's words for this picture
        keyframes.append(k)

    def motion_from(a: Optional[int], b: Optional[int]) -> Optional[Dict[str, Any]]:
        # The segment that left the first keyframe, else one that touched either.
        for idx in (a, None if b is None else b - 1, b, None if a is None else a - 1):
            if idx is not None and 0 <= idx < len(old_seg):
                return old_seg[idx]
        return None

    segments = []
    for pos in range(len(row) - 1):
        a, b = row[pos], row[pos + 1]
        if a is not None and b == a + 1:
            seg = old_seg[a]
        else:
            source = motion_from(a, b) or {}
            seg = {"motion": source.get("motion") or "", "path": None, "status": "pending",
                   "error": None, "seed": None, "render_s": None}
            # Whose words the note is travels with it, for the wand.
            if "by_hand" in source:
                seg["by_hand"] = source["by_hand"]
        seg["index"] = pos
        segments.append(seg)

    plan["keyframes"], plan["segments"] = keyframes, segments
    stale = set()
    for pos, k in enumerate(keyframes):
        k["index"], k["t"] = pos, round(pos * layout["segment_s"], 2)
        j = row[pos]
        neighbour = _nest_neighbour(plan, pos)
        if j is None:
            # A generated keyframe nests where the move does, and is an edit
            # of the one before it in a take whose keyframes are edited.
            if k["source"] != "file" and neighbour is not None:
                k["source"] = "nest"
            elif k["source"] != "file" and chain_edit and pos > 0:
                k["source"] = "edit"
            stale.add(pos)
        elif k["source"] == "edit":
            if pos == 0:
                _forget_transition(k)
                # The first keyframe has nothing to be edited from: its
                # picture stands on its own.
                k["source"] = "render"
                if k["status"] == "stale" and k.get("path"):
                    k["status"] = "done"
            elif row[pos - 1] is None or row[pos - 1] != j - 1:
                _forget_transition(k)
                stale.add(pos)
        elif k["source"] == "nest":
            if neighbour is None:
                # It now sits in the anchor slot, which has nothing to nest
                # from: its picture stands on its own.
                k["source"] = "render"
                if k["status"] == "stale" and k.get("path"):
                    k["status"] = "done"
            elif row[neighbour] is None or row[neighbour] != old_neighbour[j]:
                stale.add(pos)
    changed = True
    while changed:
        changed = False
        for pos, k in enumerate(keyframes):
            if pos not in stale and k["source"] in BUILT_SOURCES and _built_from(plan, pos) in stale:
                stale.add(pos)
                changed = True
    for pos in stale:
        k = keyframes[pos]
        if k["source"] in BUILT_SOURCES and k["status"] == "done":
            k["status"] = "stale"
        for i in (pos - 1, pos):
            if 0 <= i < len(segments) and segments[i]["status"] == "done":
                segments[i]["status"] = "stale"

    p["layout"] = layout
    p["duration_s"] = round(layout["segments"] * layout["segment_s"], 3)
    if timeline.custom(plan):
        timeline.apply_time(p)
    if removed is not None:
        for key in ("start_image", "end_image"):
            if p.get(key) and p[key] == removed.get("path"):
                p[key] = None
        _drop_picture(p, removed.get("path"))
    _out_of_date(p)
    if is_clips(p):
        _settle_clips(p)
    return save(p)


def _edit_clip_row(p: Dict[str, Any], row: List[Optional[int]], frame: str, picture: Optional[str],
                   removed: Optional[Dict[str, Any]], write: bool = True,
                   video: Optional[str] = None, carry: bool = False) -> Dict[str, Any]:
    """edit_keyframes for a clip-by-clip take. ``row`` holds the old picture
    indices in their new order, None for the new picture. Each clip travels
    with the picture it opens on, with its note, file and versions; which
    clips are out of date afterwards follows from what each was made from.
    With ``video`` the new row is that video brought in as its clip, and a
    second None after it is the video's last frame as the next picture."""
    plan = p["plan"]
    old_kf, old_seg = plan["keyframes"], plan["segments"]
    layout = clip_layout(len(row), p["settings"].get("segment_model") or SEGMENT_MODEL)
    own = None
    # A picture described in words is made the way the take makes its pictures.
    described = keyframe_sources(plan.get("move") or "other", 2, effective_chain(p))[1]
    described = described if described == "edit" else "render"
    if video:
        # ``write`` False: the row as it would be; the video is read where it is and nothing is copied.
        own = bring_in_video(p, video) if write else {
            "path": str(video), "name": Path(video).name, "frames": max(OWN_MIN_FRAMES, int(_probe(str(video))["frames"])),
            "first": str(video), "last": str(video)}
    keyframes, segments = [], []
    for pos, j in enumerate(row):
        if j is not None:
            k, seg = old_kf[j], old_seg[j]
            # A picture built from its neighbour stands on its own once the row
            # changes: it keeps its file instead of waiting to be built again.
            if k.get("source") in BUILT_SOURCES and k.get("path") and Path(k["path"]).is_file():
                if (k["source"], k.get("change_kind")) == ("edit", "place"):
                    k["made_as"] = "place"  # still an edit of the opening picture to the ones added after it
                _forget_transition(k)
                k.update(source="render", status="done")
        elif own and not any(_row_own(x) and x["own"] is own for x in segments):
            k = {"id": _row_id(), "index": pos, "t": 0.0, "frame": "", "source": "file", "path": own["first"],
                 "status": "done", "error": None}
            seg = _clip_row(pos)
            seg.update(own=own, path=own["path"], status="done", made_from={"own": own["path"]}, made_at=_now())
        elif own:
            k = {"id": _row_id(), "index": pos, "t": 0.0, "frame": "", "source": "file", "path": own["last"],
                 "status": "done", "error": None}
            seg = _clip_row(pos)
        else:
            k = {"id": _row_id(), "index": pos, "t": 0.0, "frame": frame, "source": described, "path": None,
                 "status": "pending", "error": None}
            if picture:
                src = Path(picture)
                dst = project_dir(p["id"]) / "keyframes" / f"k_file_{time.time_ns()}{src.suffix.lower() or '.png'}"
                if write:
                    shutil.copyfile(src, dst)
                k.update(source="file", path=str(dst if write else src), status="done")
                if frame:
                    k["frame_of"] = k["path"]
            elif carry:
                k["source"] = "carry"
            seg = _clip_row(pos)
            if carry and segments:
                # It goes on with what the clip before it was doing until someone says otherwise.
                seg["motion"] = segments[-1].get("motion") or ""
        if pos == 0 and k.get("source") in ("edit", "hold"):
            # There is no picture before the first to make it from.
            _forget_transition(k)
            k["source"] = "render"
        if pos == 0 and _carries([k]):
            # Nor a clip to carry on from: the frame it has stands as a picture.
            has = bool(k.get("path")) and Path(k["path"]).is_file()
            k.update(source="file" if has else "render", status="done" if has else "pending")
            k["frame"] = k.get("frame") or old_kf[0].get("frame") or ""
            k.pop("carried_from", None)
        k.setdefault("id", _row_id())
        seg.setdefault("id", _row_id())
        k["index"], k["t"] = pos, round(pos * layout["segment_s"], 2)
        seg["index"] = pos
        keyframes.append(k)
        segments.append(seg)
    if is_song(p):
        # A new picture's clip sings when the clip it is put after sings (the one after, at the start).
        for pos, j in enumerate(row):
            if j is None:
                beside = old_seg[row[pos - 1]] if pos and row[pos - 1] is not None else \
                    (old_seg[row[pos + 1]] if pos + 1 < len(row) and row[pos + 1] is not None else {})
                segments[pos]["sing"] = (_row_sings(beside) if beside else False) and not _row_own(segments[pos])
    plan["keyframes"], plan["segments"] = keyframes, segments
    p["layout"] = layout
    p["duration_s"] = round(layout["segments"] * layout["segment_s"], 3)
    _place(p)  # the stretches under the clips follow the new row
    if own and is_song(p):
        _fit_song_end(p)
    if not write:
        return p  # ``write`` False: the row as it would be, on a copy; no file or take is touched
    if removed is not None:
        for key in ("start_image", "end_image"):
            if p.get(key) and p[key] == removed.get("path"):
                p[key] = None
        _drop_picture(p, removed.get("path"))
    _settle_clips(p)
    return save(p)


# ── keyframes ────────────────────────────────────────────────────────────

def _keyframe_prompt(plan: Dict[str, Any], k: Dict[str, Any]) -> str:
    look = (plan.get("look") or "").strip()
    return f"{k['frame']} {look}".strip()


def _nest_neighbour(plan: Dict[str, Any], i: int) -> Optional[int]:
    """The keyframe a nested keyframe ``i`` is built from, or None."""
    builder = KEYFRAME_BUILDERS.get(plan.get("move") or "")
    n = len(plan["keyframes"])
    if builder == "nest_from_last" and i < n - 1:
        return i + 1
    if builder in ("nest_from_first", *SHIFT_BUILDERS) and i > 0:
        return i - 1
    return None


def _keyframe_canvas(s: Dict[str, Any]) -> tuple:
    from backend.services.image_render_limits import resolve_canvas
    w, h, _ = resolve_canvas(int(s["keyframe_width"]), int(s["keyframe_height"]), s["keyframe_model"])
    return w, h


def _still_session(p: Dict[str, Any], label: str):
    from backend.services.gpu_resource_policy import gpu_session_when_free
    from backend.services.image_render_limits import still_vram_mb
    from backend.services.job_types import JobKind
    s = p["settings"]
    w, h = _keyframe_canvas(s)
    return gpu_session_when_free(
        JobKind.VIDEO_RENDER, f"long_shot_{p['id']}_{label}", wait_s=600,
        evict_ollama=True, free_comfyui=True,
        vram_estimate_mb=min(still_vram_mb(s["keyframe_model"], default=10000, width=w, height=h), 14000),
        require_fit=True, cross_process=True)


def _render_still(p: Dict[str, Any], prompt: str, out: str, seed: int) -> str:
    """One keyframe on the take's keyframe model, as the Images page renders
    that model; with a cast, through the Cast still pipeline, which loads each
    member's LoRA for the model and puts its identity words in the prompt."""
    s = p["settings"]
    w, h = _keyframe_canvas(s)
    ids = list(s.get("subject_ids") or [])
    extras = []
    if s.get("image_loras"):
        from backend.services import image_lora_choices
        family = image_lora_choices.model_lora_family(s["keyframe_model"])
        extras, lora_err = image_lora_choices.resolved(s["image_loras"], family)
        if lora_err:
            raise LongShotError(lora_err)
        prompt = image_lora_choices.with_trigger_words(prompt, s["image_loras"], family)
    with _still_session(p, "still"):
        if ids or extras:
            from backend.services.character_still_pipeline import render_character_still
            still = render_character_still(
                prompt, subject_ids=ids or None, image_model=s["keyframe_model"], source="video",
                width=w, height=h, seed=seed, output_path=out, keep_pipeline=False,
                extra_loras=extras or None,
            )
        else:
            from backend.services.stills_pipeline import run_stills_pipeline
            still = run_stills_pipeline(
                [prompt], model=s["keyframe_model"], width=w, height=h, seed=seed, source="video",
                enhance="none", verbatim=True, output="path", output_dir=Path(out).parent, hold_gpu=False,
            )[0]
    if not still.success or not still.image_path:
        raise LongShotError(still.error or "the keyframe did not render")
    made = Path(still.image_path)
    if made.resolve() != Path(out).resolve():
        # A file the pipeline wrote beside the keyframes is ours to rename; one
        # in its own output folder stays there.
        (shutil.move if made.parent.resolve() == Path(out).parent.resolve() else shutil.copy2)(str(made), out)
    return out


def nest_canvas(inner_path: str, size: tuple, zoom: float, anchor, feather: int = NEST_FEATHER):
    """The picture ``inner_path`` shrunk by ``zoom`` at ``anchor`` (fractions
    of the frame) over a blurred stretch of itself, and the mask of what is
    to be painted (white), feathered into the kept middle."""
    from PIL import Image, ImageDraw, ImageFilter
    w, h = size
    inner = Image.open(inner_path).convert("RGB").resize((w, h), Image.LANCZOS)
    iw, ih = int(round(w / zoom)), int(round(h / zoom))
    x = min(max(int(round(anchor[0] * w - iw / 2)), 0), w - iw)
    y = min(max(int(round(anchor[1] * h - ih / 2)), 0), h - ih)
    canvas = inner.filter(ImageFilter.GaussianBlur(24))
    canvas.paste(inner.resize((iw, ih), Image.LANCZOS), (x, y))
    mask = Image.new("L", (w, h), 255)
    ImageDraw.Draw(mask).rectangle((x + feather, y + feather, x + iw - feather, y + ih - feather), fill=0)
    return canvas, mask.filter(ImageFilter.GaussianBlur(feather / 2))


def shift_canvas(prev_path: str, size: tuple, direction, step: float, feather: int = NEST_FEATHER):
    """The picture ``prev_path`` slid out of the frame by ``step`` of it, the
    frame travelling in ``direction`` (across, down), over a blur of itself,
    and the mask of the strip that came into view (white), feathered into the
    kept part."""
    from PIL import Image, ImageDraw, ImageFilter
    w, h = size
    prev = Image.open(prev_path).convert("RGB").resize((w, h), Image.LANCZOS)
    ox, oy = int(round(-direction[0] * step * w)), int(round(-direction[1] * step * h))
    canvas = prev.filter(ImageFilter.GaussianBlur(24))
    canvas.paste(prev, (ox, oy))
    x0, x1, y0, y1 = max(ox, 0), min(ox + w, w), max(oy, 0), min(oy + h, h)
    # Only the edge that faces the new strip is feathered.
    if ox < 0:
        x1 -= feather
    elif ox > 0:
        x0 += feather
    if oy < 0:
        y1 -= feather
    elif oy > 0:
        y0 += feather
    mask = Image.new("L", (w, h), 255)
    ImageDraw.Draw(mask).rectangle((x0, y0, x1, y1), fill=0)
    return canvas, mask.filter(ImageFilter.GaussianBlur(feather / 2))


TRACK_BACKGROUND_SYSTEM = """You rewrite picture descriptions for a painter that fills in the background
behind a character that is already in the picture. For each keyframe, write one sentence that describes
ONLY the place: the room or landscape, its things and its light, continuing in the direction the camera
travels. Name no character, person or animal, and nothing they wear or hold.

Answer with JSON only: {"backgrounds": [{"keyframe": 1, "background": "..."}]}"""


def fill_track_backgrounds(plan: Dict[str, Any], model: Optional[str] = None) -> Dict[str, Any]:
    """Write ``background`` for every built keyframe of a track that has none:
    its description with the character taken out. A track paints its new strip
    and the place the character's slid copy left; told the whole description,
    the painter put a second figure there, which the video model walked into
    the take (2026-12-16, 640x352). A keyframe the answer leaves out is
    painted from the look alone."""
    todo = [k for k in plan["keyframes"] if k.get("source") == "nest" and not k.get("background")]
    if not todo:
        return plan
    from backend.services.music_video_director import _director_candidates
    chat_model = _director_candidates(model)[0]
    user = json.dumps({"camera": plan.get("camera") or "", "keyframes": [
        {"keyframe": k["index"], "frame": k["frame"]} for k in todo]}, indent=1)
    try:
        data = json.loads(_chat_json(chat_model, TRACK_BACKGROUND_SYSTEM, user))
    except (ValueError, LongShotError) as e:
        logger.info("long shot: track backgrounds not written by %s: %s", chat_model, e)
        data = {}
    written = {}
    for row in (data.get("backgrounds") if isinstance(data, dict) else None) or []:
        if isinstance(row, dict) and str(row.get("background") or "").strip():
            try:
                written[int(row.get("keyframe"))] = " ".join(str(row["background"]).split())
            except (TypeError, ValueError):
                continue
    for k in todo:
        k["background"] = written.get(k["index"]) or "The same place continues, with nobody in it."
    return plan


def _built_prompt(plan: Dict[str, Any], k: Dict[str, Any]) -> str:
    """What paints a keyframe built from its neighbour: a track's background
    text, else its whole description, each with the look."""
    if KEYFRAME_BUILDERS.get(plan.get("move") or "") == "track_from_first" and k.get("background"):
        return f"{k['background']} {(plan.get('look') or '').strip()}".strip()
    return _keyframe_prompt(plan, k)


def track_canvas(prev_path: str, subject_path: str, size: tuple, direction, step: float,
                 ring: int = TRACK_RING_PX, feather: int = NEST_FEATHER):
    """A track keyframe's canvas and two paint masks: ``prev_path`` slid as a
    pan slides it, with the character cut out of ``subject_path`` (the first
    keyframe) put back where it stands. The first mask is the strip that came
    into view; the second is where the slid copy of the character stood, with
    a ``ring`` of pixels round the character."""
    from PIL import Image, ImageChops, ImageFilter
    from backend.services.background_removal import BackgroundRemovalNotInstalled, predict_mask
    w, h = size
    canvas, strip = shift_canvas(prev_path, size, direction, step, feather)
    subject = Image.open(subject_path).convert("RGB").resize((w, h), Image.LANCZOS)
    try:
        cut = predict_mask(subject)
    except BackgroundRemovalNotInstalled as e:
        raise LongShotError(f"a track keeps its character by cutting it out of the first keyframe: {e}") from e
    m = cut.point(lambda v: 255 if v > 128 else 0).filter(ImageFilter.MaxFilter(9))
    ox, oy = int(round(-direction[0] * step * w)), int(round(-direction[1] * step * h))
    slid = Image.new("L", (w, h), 0)
    slid.paste(m, (ox, oy))
    canvas.paste(subject, (0, 0), m)
    keep = m.filter(ImageFilter.MinFilter(2 * ring + 1)) if ring else m.filter(ImageFilter.MinFilter(5))
    # Where the slid copy stood is first filled with the colors around it, so
    # the painter does not start from the character's pixels: started from
    # them it painted a white object where the duck's head had been. A padded
    # box instead of the character's outline gave the painter so much room
    # that it painted a new place (snow outside a house) into a hallway
    # (2026-12-16, 640x352).
    ghost = ImageChops.subtract(slid.filter(ImageFilter.MaxFilter(31)), m)
    import cv2
    import numpy as np
    hard = ghost.point(lambda v: 255 if v > 0 else 0)
    filled = cv2.inpaint(cv2.cvtColor(np.array(canvas), cv2.COLOR_RGB2BGR), np.array(hard), 15, cv2.INPAINT_TELEA)
    canvas.paste(Image.fromarray(cv2.cvtColor(filled, cv2.COLOR_BGR2RGB)), (0, 0), hard)
    hole = ghost.filter(ImageFilter.GaussianBlur(8))
    hole = ImageChops.subtract(hole, keep)
    if ring:
        band = ImageChops.subtract(m.filter(ImageFilter.MaxFilter(2 * ring + 1)), keep)
        hole = ImageChops.lighter(hole, band.filter(ImageFilter.GaussianBlur(2)))
    return canvas, ImageChops.subtract(strip, keep), hole


# Words for the place a track's character stood in the keyframe before, once
# the background has slid: a plain continuation, so the painter does not put
# a figure into a hole shaped like the character. Painted from the keyframe's
# background text, it filled the hole with a wreath shaped like the duck, which
# the video model walked along beside it (2026-12-16, 640x352).
TRACK_HOLE_WORDS = ("The same place simply continues here, matching what is around it: the same floor, walls and "
                    "light, plain and empty; nothing stands in this spot.")


def _nest_still(p: Dict[str, Any], inner_path: str, prompt: str, out: str, seed: int) -> str:
    """A keyframe built from its neighbour ``inner_path``: for a zoom it holds
    the neighbour in its middle, for a pan or crane it keeps the part of the
    neighbour still in view, for a track it also keeps the character where it
    stands. The rest is painted by the stills model (masked sampling) and the
    kept part stays pixel for pixel. A track paints in two passes: the place
    the character left in plain words, then the strip that came into view
    from ``prompt``."""
    from backend.services.image_render_limits import resolve_canvas
    s = p["settings"]
    w, h, _ = resolve_canvas(int(s["keyframe_width"]), int(s["keyframe_height"]), NEST_MODEL)
    plan = p.get("plan") or {}
    move = plan.get("move") or ""
    work = Path(out).with_suffix("")
    if KEYFRAME_BUILDERS.get(move) == "track_from_first":
        first = (plan.get("keyframes") or [{}])[0].get("path") or inner_path
        canvas, strip, hole = track_canvas(inner_path, first, (w, h), SHIFT_DIRECTIONS[move], shift_step(s, move))
        filled = f"{work}_hole.png"
        look = (plan.get("look") or "").strip()
        _paint(canvas, hole, f"{TRACK_HOLE_WORDS} {look}".strip(), filled, seed, (w, h), f"{work}_a")
        from PIL import Image
        return _paint(Image.open(filled).convert("RGB"), strip, prompt, out, seed + 1, (w, h), f"{work}_b")
    if KEYFRAME_BUILDERS.get(move) == "shift_from_first":
        canvas, mask = shift_canvas(inner_path, (w, h), SHIFT_DIRECTIONS[move], shift_step(s, move))
    else:
        canvas, mask = nest_canvas(inner_path, (w, h), float(s.get("nest_zoom") or DEFAULT_NEST_ZOOM),
                                   s.get("nest_anchor") or (0.5, 0.5))
    return _paint(canvas, mask, prompt, out, seed, (w, h), str(work))


def _painter_loras(settings: Dict[str, Any], text: str, family: Optional[str] = None) -> tuple:
    """The take's image LoRAs that load on ``family`` (MOSS-Image when none is
    given, which paints and redraws its pictures whatever model draws them):
    ``([{"path", "strength"}], text)`` with the LoRAs' trigger words put in
    front of ``text``. A pick made for another model's family is left out; one
    that cannot load is an error."""
    picks = settings.get("image_loras")
    if not picks:
        return [], text
    from backend.services import image_lora_choices
    family = family or image_lora_choices.model_lora_family(NEST_MODEL)
    loras, err = image_lora_choices.resolved(picks, family)
    if err:
        raise LongShotError(err)
    return loras, image_lora_choices.with_trigger_words(text, picks, family) if loras else text


def painter_lora_ids(settings: Dict[str, Any]) -> List[str]:
    """Which of the take's image LoRAs reach edited, painted or redrawn pictures."""
    if not settings.get("image_loras"):
        return []
    from backend.services import image_lora_choices
    families = (PICTURE_EDITORS[picture_editor(settings)]["lora_family"], image_lora_choices.model_lora_family(NEST_MODEL))
    return [row["id"] for row in image_lora_choices.clean(settings["image_loras"])
            if any(image_lora_choices.for_family([row], f) for f in dict.fromkeys(families))]


def _paint(canvas, mask, prompt: str, out: str, seed: int, size: tuple, work: str,
           loras: Optional[List[Dict[str, Any]]] = None) -> str:
    """Paint the white of ``mask`` over ``canvas`` with the stills model
    (MOSS-Image, masked sampling); everything else stays pixel for pixel.
    ``loras`` ({"path", "strength"}) load on the model for the painted part."""
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    from backend.services.stills_defaults import resolve_stills_defaults
    w, h = size
    canvas_path, mask_path = f"{work}_canvas.png", f"{work}_mask.png"
    canvas.save(canvas_path)
    mask.convert("RGB").save(mask_path)
    gen = ComfyUIImageGenerator()
    if not gen._registry_installed(NEST_MODEL):
        raise LongShotError("nested keyframes are painted by MOSS-Image, which is not installed")
    img_name = gen._upload_image_to_comfyui(canvas_path)
    mask_name = gen._upload_image_to_comfyui(mask_path)
    if not img_name or not mask_name:
        raise LongShotError("could not upload the keyframe canvas to ComfyUI")
    sampling = resolve_stills_defaults(NEST_MODEL, width=w, height=h)
    stack = gen._edit_lora_stack(loras)
    gen.lora_strengths.update({Path(name).name: strength for name, strength in stack})
    wf = gen._build_moss_workflow(prompt=prompt, negative="", width=w, height=h, seed=seed,
                                  steps=sampling["steps"], cfg=sampling["guidance"],
                                  lora_names=[name for name, _ in stack])
    wf["load"] = {"class_type": "LoadImage", "inputs": {"image": img_name}}
    wf["load_mask"] = {"class_type": "LoadImageMask", "inputs": {"image": mask_name, "channel": "red"}}
    wf["encode"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["load", 0], "vae": ["vae_loader", 0]}}
    wf["latent"] = {"class_type": "SetLatentNoiseMask", "inputs": {"samples": ["encode", 0], "mask": ["load_mask", 0]}}
    wf["composite"] = {"class_type": "ImageCompositeMasked", "inputs": {
        "destination": ["load", 0], "source": ["vae", 0], "x": 0, "y": 0, "resize_source": False,
        "mask": ["load_mask", 0]}}
    wf["save"]["inputs"]["images"] = ["composite", 0]
    from backend.services.comfyui_image_generator import _registry_vram
    return gen._run_edit_graph(wf, out, job="long_shot_nest", vram_mb=_registry_vram(NEST_MODEL),
                               timeout=900, gpu_wait={"wait_s": 900})


def _chain(p: Dict[str, Any]) -> str:
    return (p.get("settings") or {}).get("keyframe_chain") or "draw"


def effective_chain(project: Dict[str, Any]) -> str:
    """The actual recipe survives changes in what models are installed."""
    plan = project.get("plan") or {}
    sources = {k["source"] for k in plan.get("keyframes", [])[1:]} & {"render", "edit"}
    if len(sources) == 1:
        return "edit" if "edit" in sources else "draw"
    return resolve_chain(_chain(project), plan.get("move") or "other", keeps_character(project))


def plan_notes(plan: Dict[str, Any]) -> List[str]:
    """The plan's notes to show. Older projects stored chain advice that went
    stale on edit or restore; a take text written as a whole for another number
    of stretches is pointed out."""
    notes = [note for note in plan.get("notes") or [] if not (
        note.startswith(("Each keyframe after the first is an edit of the one before it,",
                         "A follow keeps its character the same by editing each keyframe"))
        or "has no keyframe builder yet: each keyframe is rendered on its own" in note)]
    written_for = plan.get("motion_stretches")
    stretches = len(plan.get("segments") or [])
    if motion_whole(plan) and written_for and written_for != stretches:
        notes.append(f"The take's motion text was written as a whole for {written_for} stretches; the take now has "
                     f"{stretches}. Make it from the notes again, or rewrite it.")
    return notes


def _edited_from(plan: Dict[str, Any], i: int) -> int:
    """The keyframe an edited one starts from: the one before it, which carries
    a pose or an object on. In a take with a character, a run of new places is
    made from the picture the run began on instead, the opening or a supplied
    one: an edit of an edit wears the character away (face cosine to the opening
    picture 0.90 after one edit, 0.80 after two, 2026-12-24)."""
    keys = plan["keyframes"]
    j = i
    if plan.get("who") and keys[i].get("change_kind") == "place":
        while j > 1 and ((keys[j - 1].get("source"), keys[j - 1].get("change_kind")) == ("edit", "place")
                         or (keys[j - 1].get("source"), keys[j - 1].get("made_as")) == ("render", "place")):
            j -= 1
    return j - 1


def _built_from(plan: Dict[str, Any], i: int) -> Optional[int]:
    """The keyframe keyframe ``i`` is made from (nested, edited or held), or None."""
    source = plan["keyframes"][i].get("source")
    if source == "edit" and i > 0:
        return _edited_from(plan, i)
    if source == "hold":
        return i - 1 if i > 0 else None
    if source == "nest":
        return _nest_neighbour(plan, i)
    return None


# ── the mouth pass: the painter ──────────────────────────────────────────

# The name the mouth report and the shape cache carry for the painter. It is
# ``_paint`` as it stands: MOSS-Image, a latent noise mask, full denoise, the
# result composited back through the mask. Measured on ten shapes of one key
# crop at 960 px: every pixel outside the mask stayed identical and the mouths
# read as natural, at about 34 s a shape on a 16 GB card. A whole-face edit of
# the same crop by MOSS-Image Edit opened and redirected the eyes, smoothed the
# skin, painted lipstick and exaggerated every shape, so it is not used.
MOUTH_PAINTER = "moss-image-masked"


def mouth_painter_problem() -> Optional[str]:
    """Why the mouth shapes cannot be painted on this install, or None."""
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    if ComfyUIImageGenerator()._registry_installed(NEST_MODEL):
        return None
    return "The mouth pass paints its shapes with MOSS-Image, which is not installed. Install it under Models."


def paint_mouth_shape(key_png: str, mask_png: str, shape: str, out: str, seed: int, *, scene: str = "",
                      settings: Dict[str, Any]) -> str:
    """Paint mouth shape ``shape`` on the key crop ``key_png`` inside the white
    of ``mask_png``, to ``out``. The take's MOSS-Image LoRAs ride along, their
    trigger words in front of the prompt.

    ``scene`` describes the crop itself, a face close up; "" is the neutral
    description. Never pass what a take's keyframe shows: with the wide
    picture's words (a hooded cloak, a snowy forest) the painter put a collar
    and cloth into the face crop on two shapes, where the same seeds painted
    clean mouths without them."""
    from PIL import Image
    from backend.services import mouth_pass
    loras, prompt = _painter_loras(settings, mouth_pass.shape_prompt(shape, scene))
    with Image.open(key_png) as key, Image.open(mask_png) as mask:
        canvas, mask = key.convert("RGB"), mask.convert("L")
    return _paint(canvas, mask, prompt, out, seed, canvas.size, str(Path(out).with_suffix("")), loras=loras)


# ── the mouth pass: a take's shapes ──────────────────────────────────────

# Seeds tried for one shape. In the painter trial AH passed on its second seed
# and OH failed on two; since each shape also has a largest opening, more
# pictures are refused and a shape gets more seeds to pass on.
SHAPE_TRIES = 6
SHAPES_SCHEMA = "mouth_shapes/1"
_SHAPE_SHEET_PX = 240
_NOT_TALLEST = "the mouth opens less than a smaller vowel"


def _mouth_lora_ids(settings: Dict[str, Any]) -> List[str]:
    """The take's LoRAs the mouth painter loads, in order, each with the
    strength it was picked at: what a painted set depends on besides its crop
    and words."""
    if not settings.get("image_loras"):
        return []
    from backend.services import image_lora_choices
    family = image_lora_choices.model_lora_family(NEST_MODEL)
    try:
        rows = image_lora_choices.for_family(image_lora_choices.clean(settings["image_loras"]), family)
    except ValueError as e:
        raise LongShotError(str(e)) from None
    return [f"{row['id']}@{row['strength']}" if row.get("strength") is not None else str(row["id"]) for row in rows]


def _kept_shapes(folder: Path) -> Optional[Dict[str, Any]]:
    """The record of a painted set whose pictures are all there, or None."""
    try:
        record = json.loads((folder / "shapes.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if record.get("schema") != SHAPES_SCHEMA or not isinstance(record.get("shapes"), dict):
        return None
    needed = ["key.png", "shapes.png"]
    for row in record["shapes"].values():
        if row.get("ok") and row.get("from") == "paint":
            needed += [row.get("file") or "", row.get("area") or ""]
    return record if all(name and (folder / name).is_file() for name in needed) else None


def _shape_sheet(cells: List[tuple], dst: Path) -> None:
    """One row of pictures, each over the lines of text that go with it."""
    import cv2
    import numpy as np
    px, line = _SHAPE_SHEET_PX, 16
    rows = max(len(lines) for _, lines in cells)
    sheet = np.zeros((px + line * rows + 6, px * len(cells), 3), np.uint8)
    for n, (picture, lines) in enumerate(cells):
        if picture is not None:
            sheet[:px, n * px:(n + 1) * px] = cv2.resize(picture, (px, px), interpolation=cv2.INTER_AREA)
        for row, text in enumerate(lines):
            cv2.putText(sheet, str(text), (n * px + 4, px + line * (row + 1)), cv2.FONT_HERSHEY_SIMPLEX, 0.4,
                        (255, 255, 255), 1, cv2.LINE_AA)
    cv2.imwrite(str(dst), sheet)


def mouth_shapes(project_id: str, video: str, track: Dict[str, Any], plan: Dict[str, Any], first: int, end: int, *,
                 settings: Optional[Dict[str, Any]] = None, seed: Optional[int] = None) -> Dict[str, Any]:
    """The take's painted mouth shapes (``mouth_shapes/1``), painted or read back.

    ``track`` is the face track of ``video`` and ``plan`` its mouth-anchored
    crop plan. The shapes are painted on one crop: the sharpest of the closed,
    frontal frames of ``[first, end)`` whose mask clears the crop's border.
    Each shape is painted through its mask, read back and checked
    (mouth_pass.shape_check); one that fails is painted again on the next seed,
    up to SHAPE_TRIES seeds, and the first picture that passes is kept, its
    lips pulled to the crop's own lip color. A shape that never passes is left
    out and ``table`` sends its cues to the nearest shape that did. A key crop
    whose mouth is closed is the closure itself, so MBP is not painted.

    The set is kept in the take's ``mouth`` folder as ``shapes_<key>``: the key
    covers the key crop, the painter, the words and the LoRAs, so a set is
    painted once. ``settings`` None is the take's own; ``seed`` None is the
    take's. The painter is told nothing about the take's pictures: the crop
    is a face close up, whatever the keyframe around it shows.
    The painting takes the GPU, under one lease. Returns the record with
    ``folder`` added; ``key_marks`` are the key frame's marks from ``track``,
    in pass pixels.
    """
    import cv2
    import numpy as np
    from backend.services import gpu_resource_policy, lip_sync_score, long_take_seams, mouth_pass
    from backend.services import video_consistency_metrics as vcm
    from backend.services.comfyui_image_generator import _registry_vram
    from backend.services.job_types import JobKind

    problem = mouth_painter_problem()
    if problem:
        raise LongShotError(problem)
    p = load(project_id)
    if settings is None:
        settings = p.get("settings") or {}
    if seed is None:
        seed = settings.get("seed")
    seed = 42 if seed is None else int(seed)
    paint_px, pass_px = mouth_pass.PAINT_PX, mouth_pass.PASS_PX

    # The key frame: the sharpest of the closed, frontal ones.
    held_back = {int(i) for i in plan.get("edge_frames") or []}
    wanted = [i for i in mouth_pass.key_frames(track, first, end) if i not in held_back and i < len(plan["boxes"])]
    best = None
    if wanted:
        whole = np.ones((paint_px, paint_px), bool)
        for index, frame in enumerate(long_take_seams._frames(video)):
            if index > max(wanted):
                break
            if index not in wanted:
                continue
            crop = mouth_pass.cut_crop(frame, plan["boxes"][index], paint_px)
            sharp = long_take_seams.detail(vcm.lab_image(crop)[..., 0], whole) or 0.0
            if best is None or sharp > best[0]:
                best = (sharp, index, crop)
    if best is None:
        raise LongShotError("No frame of this stretch shows the face closed and facing the camera.")
    _, key_frame, key = best
    box = plan["boxes"][key_frame]
    track_marks = track["frames"][key_frame]["marks"]
    paint_marks = mouth_pass.to_crop(track_marks, box, paint_px)
    key_marks = mouth_pass.to_crop(track_marks, box, pass_px)
    closed = (mouth_pass.opening(key_marks) or 0.0) < long_take_seams.ID_CLOSED_OPENING

    encoded, key_bytes = cv2.imencode(".png", key)
    if not encoded:
        raise LongShotError("The key crop could not be written.")
    key_bytes = key_bytes.tobytes()
    # The prompt's frame and the number of seeds a shape gets; the shapes' own words and limits
    # are in the key already.
    words = hashlib.sha256(f'{mouth_pass.shape_prompt("AH")}|{SHAPE_TRIES}'.encode("utf-8")).hexdigest()
    name = mouth_pass.shapes_key(hashlib.sha256(key_bytes).hexdigest(), MOUTH_PAINTER, words, _mouth_lora_ids(settings))
    folder = project_dir(project_id) / MOUTH_DIR / f"shapes_{name}"
    kept_record = _kept_shapes(folder)
    if kept_record is not None:
        return {**kept_record, "folder": str(folder)}

    folder.mkdir(parents=True, exist_ok=True)
    key_png = folder / "key.png"
    key_png.write_bytes(key_bytes)
    masks = {}
    kind_of = {shape: mouth_pass.SHAPE_MASKS[shape] for shape in mouth_pass.PAINTED}
    for shape, kind in kind_of.items():
        if kind not in masks:
            masks[kind] = mouth_pass.paint_mask(paint_marks, shape, paint_px)
            cv2.imwrite(str(folder / f"mask_{kind}.png"), np.round(masks[kind] * 255).astype(np.uint8))
    key_small = cv2.resize(key, (pass_px, pass_px), interpolation=cv2.INTER_AREA)

    painted = [shape for shape in mouth_pass.PAINTED if not (closed and shape == "MBP")]
    tries: Dict[str, List[Dict[str, Any]]] = {shape: [] for shape in painted}
    last: Dict[str, Dict[str, Any]] = {}     # each shape's latest picture and what its check read
    passed: Dict[str, Dict[str, Any]] = {}   # the first of them that may be used

    def read_round(n: int, pictures: List[Any]) -> List[Any]:
        """The marks of the key crop and each of this round's pictures, read as one strip."""
        strip = folder / f"strip_{n}.mp4"
        writer = long_take_seams._Writer(str(strip), pass_px, pass_px, 16, lossless=True)
        for picture in [key_small, *pictures]:
            writer.write(picture)
        try:
            writer.close("the strip of painted shapes")
            got = lip_sync_score.track_faces(str(strip), str(folder / f"strip_{n}.json"), pad=pass_px // 2)
        except long_take_seams.SeamError as e:
            raise LongShotError(str(e)) from None
        rows = (got or {}).get("frames") or []
        if len(rows) != len(pictures) + 1:
            raise LongShotError(lip_sync_score.unavailable_reason() or "The painted shapes could not be read.")
        return [np.asarray(row["marks"], np.float32) if row and row.get("marks") else None for row in rows]

    with gpu_resource_policy.gpu_session_when_free(
            JobKind.VIDEO_RENDER, f"long_shot_{project_id}_mouth", wait_s=1800, evict_ollama=True, free_comfyui=True,
            vram_estimate_mb=_registry_vram(NEST_MODEL), cross_process=True,
            slot_id=f"video_render:long_shot_{project_id}_mouth", lease_seconds=3600):
        for n in range(SHAPE_TRIES):
            todo = [shape for shape in painted if shape not in passed]
            if not todo:
                break
            this_seed = seed + n
            pictures = []
            for shape in todo:
                out = folder / f"{shape}_s{this_seed}.png"
                paint_mouth_shape(str(key_png), str(folder / f"mask_{kind_of[shape]}.png"), shape, str(out), this_seed,
                                  settings=settings)
                picture = cv2.imread(str(out))
                if picture is None:
                    raise LongShotError("The painter returned no picture.")
                if picture.shape[:2] != (paint_px, paint_px):
                    picture = cv2.resize(picture, (paint_px, paint_px), interpolation=cv2.INTER_AREA)
                pictures.append(picture)
            small = [cv2.resize(picture, (pass_px, pass_px), interpolation=cv2.INTER_AREA) for picture in pictures]
            read = read_round(n, small)
            # The painter leaves the rest of the face alone, so the key's reading stands for the
            # face and only the lips of each picture's reading are used.
            face = read[0] if read[0] is not None else np.asarray(key_marks, np.float32)
            ellipse = mouth_pass.paste_mask(pass_px, face[52:72].mean(0))
            for shape, picture, reduced, marks in zip(todo, pictures, small, read[1:]):
                inner = None
                if marks is not None:
                    lips = face.copy()
                    lips[52:72] = marks[52:72]
                    zone = mouth_pass.zones(ellipse, face, lips)
                    lab = vcm.lab_image(reduced)
                    inner = vcm.inner_mouth(lab, zone["inner"], vcm.zone_mean(lab, zone["ring"]))
                outside = mouth_pass.outside_change(picture, key, masks[kind_of[shape]])
                check = mouth_pass.shape_check(shape, marks, face, inner, outside)
                tries[shape].append({"seed": this_seed, "why": check["why"]})
                last[shape] = {"seed": this_seed, "picture": picture, "check": check}
                if check["ok"]:
                    passed[shape] = last[shape]
            for shape in mouth_pass.tallest({shape: got["check"]["opening"] for shape, got in passed.items()}):
                passed.pop(shape)
                last[shape]["check"] = {**last[shape]["check"], "ok": False, "why": _NOT_TALLEST}
                tries[shape][-1]["why"] = _NOT_TALLEST

    shapes: Dict[str, Dict[str, Any]] = {}
    cells = [(key, ["key", f"frame {key_frame}"])]
    for shape in mouth_pass.PAINTED:
        if shape not in tries:
            shapes[shape] = {"file": None, "area": None, "ok": True, "why": None, "seed": None, "mask": None,
                             "tries": [], "from": "footage", "opening": None, "width": None, "shift": None,
                             "lip_shift": None}
            continue
        got, check = last[shape], last[shape]["check"]
        row = {"file": None, "area": None, "ok": shape in passed, "why": check["why"], "seed": got["seed"],
               "mask": kind_of[shape], "tries": tries[shape], "from": "paint", "opening": check["opening"],
               "width": check["width"], "shift": check["shift"], "lip_shift": None}
        picture = got["picture"]
        if row["ok"]:
            area = mouth_pass.change_area(picture, key, paint_marks)
            picture, row["lip_shift"] = mouth_pass.pull_lips_to_still(picture, key, paint_marks,
                                                                      mouth_pass.paint_reach(picture, key))
            row["file"], row["area"] = f"{shape}.png", f"{shape}_area.png"
            cv2.imwrite(str(folder / row["area"]), np.round(np.clip(area, 0, 1) * 255).astype(np.uint8))
            cv2.imwrite(str(folder / row["file"]), picture)
        shapes[shape] = row
        cells.append((picture, [shape, f"{row['mask']} mask, seed {row['seed']}", "ok" if row["ok"] else row["why"]]))
    _shape_sheet(cells, folder / "shapes.png")

    record = {"schema": SHAPES_SCHEMA, "key": name, "painter": MOUTH_PAINTER, "frame": int(key_frame),
              "paint_px": paint_px, "key_marks": np.asarray(key_marks, np.float32).round(3).tolist(), "shapes": shapes,
              "passed": len(passed), "of": len(painted),
              "table": mouth_pass.shape_table(passed, closed_source=closed)}
    tmp = folder / "shapes.json.tmp"
    tmp.write_text(json.dumps(record, indent=2), encoding="utf-8")
    os.replace(tmp, folder / "shapes.json")
    return {**record, "folder": str(folder)}


# ── edited keyframes ─────────────────────────────────────────────────────
#
# The chat model writes what changes between neighbouring keyframes; code
# writes the rest of each edit instruction: keep the subject as it is, and say
# the style and the light, without which MOSS-Image Edit turned a clay duck
# into a photograph (2026-12-15).

EDIT_CHANGES_SYSTEM = """You turn the keyframes of ONE continuous shot into picture edits. Keyframe 0 is drawn
first. Every later keyframe is made by EDITING the keyframe before it with an image editor, so the main
subject stays exactly the same character from start to end.

How the editor behaves (measured, follow it):
- It makes ONE change well: the place around the subject, OR the subject's pose, OR what it holds, OR its
  expression. Ask for two and one of them is ignored.
- It cannot move the camera, and it keeps the subject where it is in the frame and as large as it is. Never write
  that the subject or the camera is closer, farther, larger or smaller, even when the keyframe says so: write only
  the place, the pose, the object or the expression.
- A change of place must be said completely, or the editor returns the same place: say what is gone and
  what is there now ("The hallway is gone; behind the duck are wooden kitchen cabinets, a stove and a
  window with snow outside.").

- It lights a new place as it likes, so every edit has a "light": the time of day, the weather and the light in a
  few words, without colors ("a snowy night under a full moon"). It is the same as in the keyframe before it,
  unless the shot changes it.
- A change of pose or expression draws a person's face again, and it can come out as someone else. When the
  main character is a person whose face is seen, write the change of place and leave their action to the video.

For each keyframe after the first, compare it with the keyframe before it and write the one change that
turns the earlier picture into the later one. If nothing needs to change, write a small change in the
surroundings.

Answer with JSON only:
{"subject": "the main character or thing that must stay the same, as a short phrase such as 'the white
cartoon duck with a red scarf'; empty when the shot has none",
 "edits": [{"keyframe": 1, "kind": "place" or "pose" or "object" or "expression" or "other",
            "light": "...", "change": "one or two sentences: the change, for the editor"}]}"""


FOLLOW_EDITS = """
This is a follow shot. Maintain a single recognizable character as the camera travels with them.
Describe permanent appearance, proportions, clothing and distinctive details in subject. Omit the room,
position and action. Respect an existing subject description and any hand-written changes.
For each requested transition use the actual previous picture description. When the character enters
a new place, prioritize replacing the surroundings over changing the pose. When staying in one place,
advance the action with one visible change. A jump onto furniture or a step up is a pose change.
Do not ask the still editor to move the camera. Use the motion and times only to understand the action.
"""


def _forget_transition(key):
    """A generated instruction describes one specific pair, not just its destination."""
    if key.get("source") != "edit":
        return
    key.pop("edit_check", None)
    if not key.get("manual_change"):
        key.pop("change", None)
        key.pop("change_kind", None)


def fill_edit_changes(plan: Dict[str, Any], model: Optional[str] = None) -> Dict[str, Any]:
    """Write the change of every edited keyframe that has none, and the
    subject the edits keep, with the chat model. A keyframe the answer leaves
    out is given its own frame text as the change."""
    todo = [k for k in plan["keyframes"] if k.get("source") == "edit" and not k.get("change")]
    if not todo:
        return plan
    from backend.services.music_video_director import _director_candidates
    chat_model = _director_candidates(model)[0]
    context = {"look": plan.get("look") or "", "camera": plan.get("camera") or "",
               "keyframes": [{"keyframe": k["index"], "frame": k["frame"]} for k in plan["keyframes"]]}
    system = EDIT_CHANGES_SYSTEM
    if plan.get("move") == "follow":
        system += FOLLOW_EDITS
        context.update(subject=plan.get("subject", ""), motion=_take_motion(plan),
                       requested=[k["index"] for k in todo])
        for row, key in zip(context["keyframes"], plan["keyframes"]):
            row.update(seconds=key.get("t"), source=key["source"], change=key.get("change"))
    try:
        data = json.loads(_chat_json(chat_model, system, json.dumps(context, indent=1)))
    except (ValueError, LongShotError) as e:
        logger.info("long shot: edit changes not written by %s: %s", chat_model, e)
        data = {}
    data = data if isinstance(data, dict) else {}
    if not plan.get("subject") and isinstance(data.get("subject"), str):
        plan["subject"] = data["subject"].strip()[:200]
    written = {}
    for row in data.get("edits") or []:
        if isinstance(row, dict) and str(row.get("change") or "").strip():
            try:
                written[int(row.get("keyframe"))] = row
            except (TypeError, ValueError):
                continue
    for k in todo:
        row = written.get(k["index"])
        if row:
            k["change"] = " ".join(str(row["change"]).split())
            kind = str(row.get("kind") or "other").strip().lower()
            k["change_kind"] = kind if kind in EDIT_KINDS else "other"
            light = " ".join(str(row.get("light") or "").split()).rstrip(".")
            if light and kind == "place":
                k["change"] = f"{k['change'].rstrip('.')}. It is {light}."
        else:
            k["change"] = f"Change the picture so that it shows: {k['frame']}"
            k["change_kind"] = "other"
    return plan


_DRAWN = re.compile(r"\b(cartoon\w*|anime|animat\w*|clay\w*|paint\w*|illustrat\w*|drawn|drawing\w*|sketch\w*|comic\w*|3d|"
                    r"pixel\w*|water ?colou?r\w*|puppet\w*|stop[- ]motion|cel[- ]shaded|manga|storybook)\b", re.I)
_PHOTOGRAPHIC = re.compile(r"\b(photo\w*|realistic|photoreal\w*|live[- ]action|film still|footage|documentary)\b", re.I)


def edit_instruction(subject: str, change: str, kind: str, look: str) -> str:
    """The whole instruction for one edited keyframe: keep the subject, make
    the change, keep the style and the light."""
    subject = " ".join((subject or "").split()).rstrip(".")
    if subject:
        pose = "" if kind == "pose" else "the same pose and "
        keep = (f"Keep {subject} exactly as it is: the same character in every detail of face, hair and clothing, "
                f"the same size, {pose}the same place in the frame, the same camera distance and height. ")
    else:
        keep = "Keep everything the change does not name exactly as it is, at the same camera height. "
    look = " ".join((look or "").split()).rstrip(".")
    if not look:
        return (keep + " ".join((change or "").split()).rstrip()
                + " The light, the colors, the exposure and the style stay exactly as they are in the picture.")
    style = f" Everything stays in the same style as the picture: {look}, lit by the same light"
    style += "; not a photograph." if _DRAWN.search(look) and not _PHOTOGRAPHIC.search(look) else "."
    return keep + " ".join((change or "").split()).rstrip() + style


def keyframe_instruction(plan: Dict[str, Any], key: Dict[str, Any]) -> str:
    """The same instruction for Studio review and for the actual image editor."""
    follow = plan.get("move") == "follow"
    # The person's own words for a follow's character come first (follow_subject), then
    # the opening picture's description, which says more than the planner's short phrase.
    subject = (plan.get("subject") if plan.get("subject_by_hand") else plan.get("who") or plan.get("subject")) or ""
    change = key.get("change") or key["frame"]
    # The view a clip's heading asks of the picture it opens on (bridge_points.picture_view).
    at = next((i for i, row in enumerate(plan.get("keyframes") or []) if row is key or row.get("id") == key.get("id")), None)
    view = bridge_points.view_wording(plan.get("segments") or [], at) if at is not None else ""
    if view:
        change = f"{change.rstrip()} {view}"
    kind = key.get("change_kind") or "other"
    look = plan.get("look") or ""
    who = plan.get("who") or ""
    if who and not (follow and kind == "pose"):
        # The picture shows its own light and colors: naming them from the look again
        # ("deep greens, cool whites") oversaturated the edit and changed the face
        # (2026-12-24). Only a drawn style is said, or the editor turns it photographic.
        return edit_instruction(subject, change, kind, look if _DRAWN.search(look) else "")
    if not follow:
        return edit_instruction(subject, change, kind, look)
    # A pose change may move the character vertically or across the picture.
    # Requiring the previous screen position would contradict a step or jump.
    keep = f"Keep the identity, proportions and distinctive details of {subject or 'the main character'}. "
    if kind == "place":
        keep += "Keep the character’s pose, size and position in the frame. Replace only the surroundings. "
    elif kind == "pose":
        keep += "Keep the surroundings and camera angle unchanged. Allow the character to move into the new pose. "
    elif kind in ("expression", "object"):
        keep += "Keep the surroundings, framing and body position unchanged. "
    return edit_instruction("", keep + change, kind, look)


def picture_difference(a: str, b: str, width: int = 128) -> float:
    """Mean gray difference (0-255) between two pictures, both scaled to ``width``."""
    from PIL import Image, ImageChops, ImageStat
    pa, pb = Image.open(a).convert("L"), Image.open(b).convert("L")
    h = max(1, int(round(width * pa.height / pa.width)))
    return float(ImageStat.Stat(ImageChops.difference(pa.resize((width, h)), pb.resize((width, h)))).mean[0])


def _fit_to(path: str, size: tuple) -> None:
    """Crop ``path`` to the shape of ``size`` around its middle and scale it to ``size``."""
    from PIL import Image
    im = Image.open(path).convert("RGB")
    w, h = im.size
    tw, th = size
    if (w, h) == (tw, th):
        return
    if abs(w / h - tw / th) > 0.01:
        if w / h > tw / th:
            nw = int(round(h * tw / th))
            im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
        else:
            nh = int(round(w * th / tw))
            im = im.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
    im.resize((tw, th), Image.LANCZOS).save(path)


def _cast_editor_loras(settings: Dict[str, Any], editor: str) -> tuple:
    """The cast's LoRAs that load on the picture editor, and the words that call
    them; ``([], "")`` when a member has none for it (its face is then held by
    _hold_face on the model its LoRA fits)."""
    ids = list(settings.get("subject_ids") or [])
    if not ids or editor != "moss-image-edit":
        return [], ""
    from backend.services.cast_lock import resolve_lora_strength, subjects_to_lock
    from backend.services.cast_lora_selection import CastLoraRefusal, select_cast_loras
    try:
        paths, lock = subjects_to_lock(select_cast_loras(_cast_subjects(ids), NEST_MODEL).subjects, include_bible=False,
                                       include_marks=False)
    except CastLoraRefusal:
        return [], ""
    return [{"path": x, "strength": resolve_lora_strength(NEST_MODEL)} for x in paths], f"It is {lock}." if lock else ""


def _edit_still(p: Dict[str, Any], src_path: str, k: Dict[str, Any], plan: Dict[str, Any], out: str,
                seed: int) -> tuple:
    """Keyframe ``k`` as an edit of ``src_path`` by the take's picture editor,
    at that picture's size. A change of place that comes back too close to its source is made
    again on another seed; the most changed try is kept. Returns the path and
    what the check found."""
    from PIL import Image
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    gen = ComfyUIImageGenerator()
    editor = picture_editor(p["settings"])
    if not _editor_installed(editor):
        raise LongShotError(f"edited keyframes are made by {PICTURE_EDITORS[editor]['label']}, which is not installed. "
                            "Install it under Models, or set the take to draw each keyframe.")
    kind = k.get("change_kind") or "other"
    loras, instruction = _painter_loras(p["settings"], keyframe_instruction(plan, k),
                                        PICTURE_EDITORS[editor]["lora_family"])
    cast_loras, words = _cast_editor_loras(p["settings"], editor)
    loras, instruction = cast_loras + loras, " ".join(x for x in (instruction, words) if x)
    size = Image.open(src_path).size
    tries = EDIT_TRIES if kind == "place" else 1
    best = None
    base = Path(out).with_suffix("")
    for attempt in range(tries):
        if not _owns(p):
            raise LongShotStopped("stopped")
        path = f"{base}_try{attempt}.png"
        if editor == "qwen-image-edit":
            gen.edit_image_qwen(image_paths=[src_path], instruction=instruction, output_path=path,
                                seed=seed + attempt * 7919, gpu_wait={"wait_s": 900}, loras=loras or None)
        else:
            gen.edit_image_moss(image_path=src_path, instruction=instruction, output_path=path,
                                seed=seed + attempt * 7919, gpu_wait={"wait_s": 900}, loras=loras or None)
        _fit_to(path, size)
        diff = picture_difference(src_path, path)
        if best is None or diff > best[1]:
            if best is not None:
                Path(best[0]).unlink(missing_ok=True)
            best = (path, diff)
        else:
            Path(path).unlink(missing_ok=True)
        if kind != "place" or diff >= EDIT_PLACE_MIN_DIFFERENCE:
            break
    shutil.move(best[0], out)
    ignored = kind == "place" and best[1] < EDIT_PLACE_MIN_DIFFERENCE
    if ignored:
        logger.info("long shot %s: keyframe %s edit still close to its source after %d tries (%.1f)",
                    p["id"], k["index"], attempt + 1, best[1])
    return out, {"kind": kind, "difference": round(best[1], 1), "tries": attempt + 1, "ignored": ignored,
                 "instruction": instruction}


def _keyframe_order(plan: Dict[str, Any]) -> List[int]:
    """Anchors first, then each nested keyframe after the one it is built from."""
    n = len(plan["keyframes"])
    if KEYFRAME_BUILDERS.get(plan.get("move") or "") == "nest_from_last":
        return list(range(n - 1, -1, -1))
    return list(range(n))


def run_keyframes(project_id: str, only: Optional[List[int]] = None) -> Dict[str, Any]:
    """Make every keyframe that is not done (or the ones in ``only``) in build
    order, since a nested keyframe needs the one it is built from."""
    p = load(project_id)
    if p.get("status") != "running" or p.get("stage") != "keyframes":
        _begin(p, "keyframes")
    with _beating(p):
        return _run_keyframes(p, only)


# ── the character's face ─────────────────────────────────────────────────

# The model a character's LoRA repaints a face on: the one that loads LoRAs in
# an img2img pass (offline_image_generator.generate_image_from_image).
FACE_MODEL = "zimage-turbo"
FACE_CANVAS = 1024
# The square repainted around a face, in face widths, and how much of the
# picture there the repaint may change. Measured 2026-12-24 on a cast member's
# 78 px face that read 0.38 against her photos: 0.4 gave 0.60 and left her
# expression and the light alone; 0.55 (0.61) and 0.7 (0.64) opened her eyes
# and made them glow.
FACE_CROP = 3.0
FACE_REPAINT = 0.4


def face_check_problem(settings: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """Why faces are not compared with the opening picture's, or None when they are."""
    if not (settings or {}).get("hold_face", True):
        return "Off for this take."
    from backend.services import likeness_score
    return likeness_score.unavailable_reason()


def _cast_subjects(ids: List[int]) -> List[Any]:
    from backend.services.character_still_pipeline import _subjects_from_ids
    return _subjects_from_ids(ids)


def _same_file(a: str, b: str) -> bool:
    """Whether two paths hold the same bytes."""
    import filecmp
    try:
        return filecmp.cmp(a, b, shallow=False)
    except OSError:
        return False


def _face_references(p: Dict[str, Any]) -> List[tuple]:
    """What the character is compared with, each with the score that counts as
    the same face there: the opening picture, and the photos of a cast of one."""
    first = p["plan"]["keyframes"][0]
    out = [(LIKENESS_HOLDS, [first["path"]])] if first.get("status") == "done" and first.get("path") else []
    ids = list(p["settings"].get("subject_ids") or [])
    if len(ids) == 1:
        from backend.services.cast_face_from_photos import reference_photos
        # The opening picture is often one of the photos; as a photo it would
        # be held to the lower line.
        photos = [x for subject in _cast_subjects(ids) for x in reference_photos(subject)
                  if not (out and _same_file(first["path"], x))][:4]
        if photos:
            out.append((LIKENESS_PHOTOS, photos))
    return out


def judge_faces(frames: List[Dict[str, Any]], line: float = LIKENESS_HOLDS) -> Dict[str, Any]:
    """What the face readings of one picture or clip say: ``score``, ``held``
    (at ``line`` or above; None when no face was large and frontal enough to
    tell), ``share`` of the line it reaches, and the ``box`` judged. A clip is
    judged by its second lowest reading: one blink or blurred frame is not a
    change of face, and one face alone, often its opening frame, says nothing
    about the rest of it."""
    near = [f for f in frames if f.get("score") is not None
            and f["box"][2] - f["box"][0] >= LIKENESS_MIN_FACE_PX and f["turn"] <= LIKENESS_MAX_TURN]
    # seen of frames: how many of the frames read show a face large and frontal enough,
    # which a clip's heading is checked against (bridge_points.heading_read).
    counts = {"seen": len(near), "frames": len(frames)}
    if len(near) < min(2, len(frames)) or not near:
        return {"score": None, "held": None, "share": 0.0, **counts}
    row = sorted(near, key=lambda f: f["score"])[1 if len(near) > 2 else 0]
    return {"score": round(row["score"], 2), "held": row["score"] >= line, "share": row["score"] / line,
            "box": row["box"], **counts}


def _likeness(p: Dict[str, Any], paths: List[str], count: int = 1) -> List[Optional[Dict[str, Any]]]:
    """judge_faces for each of ``paths`` against the take's character, by what
    it is most like; None for each when faces cannot be compared here or the
    character shows no face. ``face_unread`` on ``p`` says why nothing could be
    compared although the check is on and installed."""
    from backend.services import likeness_score
    out: List[Optional[Dict[str, Any]]] = [None] * len(paths)
    if not paths or face_check_problem(p["settings"]):
        return out
    compared = failed = False
    for line, references in _face_references(p):
        read = likeness_score.score_over(references, [{"path": x, "count": count} for x in paths],
                                         min_reference_px=LIKENESS_MIN_REFERENCE_PX,
                                         max_reference_turn=LIKENESS_MAX_TURN)
        failed = failed or read is None
        compared = compared or bool((read or {}).get("references"))
        for n, item in enumerate((read or {}).get("items") or []):
            if item.get("frames"):
                found = judge_faces(item["frames"], line)
                if out[n] is None or found["share"] > out[n]["share"]:
                    out[n] = found
    p["face_unread"] = None if compared else (
        "The faces were not compared: the face reader did not run. The log says why." if failed else
        "The faces were not compared: the first picture shows no face large and frontal enough to compare with.")
    return out


def _likeness_mark(path: str, found: Dict[str, Any], **more) -> Dict[str, Any]:
    """What a picture or clip row keeps of its reading; it is about ``path`` only."""
    return {"path": path, "score": found["score"], "held": found["held"], "share": round(found["share"], 3),
            **{key: found[key] for key in ("seen", "frames") if key in found}, **more}


def held_face(row: Dict[str, Any]) -> Optional[bool]:
    """Whether the file the row holds now shows the character's face; None when unread or not to be told."""
    mark = row.get("likeness") or {}
    return mark.get("held") if mark.get("path") and mark["path"] == row.get("path") else None


def _face_lora(p: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The LoRA that knows the character's face on FACE_MODEL: ``{"path",
    "strength", "prompt"}`` from a cast of one, else the take's image LoRA made
    for that model. None when the take has neither."""
    from backend.services import image_lora_choices as choices
    who = (p["plan"].get("who") or "").strip()
    ids = list(p["settings"].get("subject_ids") or [])
    if len(ids) == 1:
        from backend.services.cast_lock import resolve_lora_strength, subjects_to_lock
        from backend.services.cast_lora_selection import CastLoraRefusal, select_cast_loras
        try:
            chosen = select_cast_loras(_cast_subjects(ids), FACE_MODEL).subjects
            paths, lock = subjects_to_lock(chosen, include_bible=False)
        except CastLoraRefusal as e:
            logger.info("long shot %s: the cast has no LoRA for the face repaint: %s", p["id"], e)
            paths, lock = [], ""
        if paths:
            return {"path": paths[0], "strength": resolve_lora_strength(FACE_MODEL),
                    "prompt": ", ".join(x for x in (lock, who) if x)}
    elif not ids:
        family = choices.model_lora_family(FACE_MODEL)
        picks, err = choices.resolved(p["settings"].get("image_loras") or [], family)
        if len(picks) == 1 and not err:
            return {**picks[0], "prompt": choices.with_trigger_words(f"a photo of {who or 'the character'}",
                                                                     p["settings"]["image_loras"], family)}
    return None


def _repaint_face(p: Dict[str, Any], path: str, box: List[float], lora: Dict[str, Any], out: str, seed: int) -> str:
    """``path`` with the face in ``box`` painted again by the character's LoRA,
    blended back into the picture around it."""
    from PIL import Image, ImageDraw, ImageFilter
    from backend.services.offline_image_generator import get_image_generator
    picture = Image.open(path).convert("RGB")
    x0, y0, x1, y1 = box
    w, h, cx, cy = x1 - x0, y1 - y0, (x0 + x1) / 2, (y0 + y1) / 2
    side = int(min(FACE_CROP * max(w, h * 0.75), picture.width, picture.height))
    left = int(min(max(cx - side / 2, 0), picture.width - side))
    top = int(min(max(cy - side / 2, 0), picture.height - side))
    crop = picture.crop((left, top, left + side, top + side)).resize((FACE_CANVAS, FACE_CANVAS), Image.LANCZOS)
    session = {**p, "settings": {**p["settings"], "keyframe_model": FACE_MODEL,
                                 "keyframe_width": FACE_CANVAS, "keyframe_height": FACE_CANVAS}}
    with _still_session(session, "face"):
        made = get_image_generator().generate_image_from_image(
            lora["prompt"], crop, strength=FACE_REPAINT, width=FACE_CANVAS, height=FACE_CANVAS, seed=seed,
            model=FACE_MODEL, loras=[lora["path"]], lora_scale=float(lora["strength"]))
    if not made.success or not made.image_path:
        raise LongShotError(made.error or "the face was not painted")
    with Image.open(made.image_path) as im:
        face = im.convert("RGB").resize((side, side), Image.LANCZOS)
    Path(made.image_path).unlink(missing_ok=True)
    whole = picture.copy()
    whole.paste(face, (left, top))
    mask = Image.new("L", picture.size, 0)
    ImageDraw.Draw(mask).ellipse((cx - w * 0.95, cy - h * 0.95, cx + w * 0.95, cy + h * 0.8), fill=255)
    Image.composite(whole, picture, mask.filter(ImageFilter.GaussianBlur(w * 0.15))).save(out)
    return out


def _hold_face(p: Dict[str, Any], i: int, path: str, seed: int) -> str:
    """Keep the character's face in the edited picture ``i`` at ``path``. An
    edit that changed it is painted again by the character's LoRA; when that
    does not bring it back, or the take has no such LoRA, the picture is edited
    once more on another seed, from the opening picture when the one before it
    had already lost the face. The most like one is kept at ``path``, and
    ``likeness`` on the picture says how like it is."""
    plan = p["plan"]
    k = plan["keyframes"][i]
    k.pop("likeness", None)
    found = _likeness(p, [path])[0]
    if found is None:
        return path
    best = (path, found, False)
    check = k.get("edit_check")
    lora = _face_lora(p) if found["held"] is False else None
    base = Path(path).with_suffix("")
    made: List[str] = []

    def better(candidate: str, painted: bool) -> bool:
        nonlocal best
        made.append(candidate)
        now = _likeness(p, [candidate])[0] or {}
        if now.get("score") is not None and now["share"] > best[1]["share"]:
            best = (candidate, now, painted)
        return bool(best[1]["held"])

    def repainted(source: str, box: Optional[List[float]], name: str) -> bool:
        if not lora or not box:
            return False
        try:
            return better(_repaint_face(p, source, box, lora, f"{base}_{name}.png", seed), True)
        except Exception as e:  # noqa: BLE001 — without the repaint (its model not installed, say) the edit is tried again
            logger.warning("long shot %s: the face of picture %d was not repainted: %s", p["id"], i, e)
            return False

    if found["held"] is False:
        _set_phase(p["id"], f"the face in picture {i + 1}")
        try:
            if not repainted(path, found["box"], "face"):
                before = plan["keyframes"][_built_from(plan, i)]
                lost = held_face(before) is False
                source = plan["keyframes"][0]["path"] if lost else before["path"]
                again, second = _edit_still(p, source, k, plan, f"{base}_again.png", seed + 104729)
                if second.get("ignored") and not (check or {}).get("ignored"):
                    # Nearly the picture it came from: the face is there and the new place is not.
                    made.append(again)
                else:
                    if not better(again, False) and lora:
                        repainted(again, (_likeness(p, [again])[0] or {}).get("box"), "again_face")
                    if best[0].startswith(f"{base}_again"):
                        k["edit_check"] = second
        except LongShotStopped:
            raise
        except Exception as e:  # noqa: BLE001 — the edit stands, marked as not holding the face
            logger.warning("long shot %s: picture %d was not edited again: %s", p["id"], i, e)
    kept, found, painted = best
    if kept != path:
        shutil.copyfile(kept, path)
    for extra in made:
        Path(extra).unlink(missing_ok=True)
    k["likeness"] = _likeness_mark(path, found, lora=painted)
    return path


# What a carried picture gives back. A clip's first frame comes out a little
# darker, redder and softer than the picture it opened on (14 clips at three
# sizes, 2026-12-25: 0.2 to 2 darker, about 1 as a rule, and about 0.5 redder in
# Lab, blurred by 0.5-0.65 px), and handed on from clip to clip that adds up:
# over six clips a gravel road went soft and green (2026-12-24). So the last
# frame is moved by what its own clip lost, up to CARRY_MAX_SHIFT, and sharpened
# to the sharpness of the picture the run began on and no further: a fixed amount every time
# left a white outline round her by the fifth clip.
CARRY_MAX_SHIFT = (3.0, 1.5, 1.5)
# A handoff also pushes reds and greens apart: on the next clip's first frame
# the spread of a is up to 11 % wider, 9 % as a rule, and that of b up to 8 %,
# and both grow a little more inside the clip (17 handoffs of walks, 2026-12-25). Over 30 s that made a 2.5 times and
# turned a blue lock of hair green and hands pink. So the spread is drawn back
# to that of the picture the run began on, by no more than this a handoff: about
# what the next clip adds, so neither the join nor a scene that is really
# getting more colorful shows it.
CARRY_MIN_SPREAD = 0.88
CARRY_BLUR_PX = 0.65
CARRY_SHARPEN_MAX = 1.5
CARRY_SHARPEN_LIMIT = 14.0


def _carry_picture(p: Dict[str, Any], i: int, out: str) -> str:
    """The last frame of the clip before picture ``i``, corrected for what a
    handoff takes away, as the picture the next clip opens on. On the CPU."""
    import cv2
    import numpy as np
    before = p["plan"]["segments"][i - 1]
    video = before.get("path")
    if not video or not Path(video).is_file():
        raise LongShotError("the clip before it is not made yet")
    def lab(img):
        return cv2.cvtColor(img.astype(np.float32) / 255, cv2.COLOR_BGR2LAB)

    def sharpness(img):
        return float(cv2.Laplacian(cv2.cvtColor(np.clip(img, 0, 255).astype(np.uint8), cv2.COLOR_BGR2GRAY),
                                   cv2.CV_64F).var())

    with TemporaryDirectory() as folder:
        last = cv2.imread(_last_frames(video, 1, Path(folder), "carry")[0])

        def as_rendered(path):
            """A picture at the clip's size, as the video model saw it; None when it is gone."""
            if not path or not Path(path).is_file():
                return None
            copy = Path(folder) / "picture.png"
            shutil.copyfile(path, copy)
            _fit_to(str(copy), (last.shape[1], last.shape[0]))
            return cv2.imread(str(copy))

        opened_on = as_rendered((before.get("made_from") or {}).get("start"))
        # The picture this run of carried ones began on: another place in the take may be far sharper or softer.
        began = next((j for j in range(i - 1, 0, -1) if not _carries([p["plan"]["keyframes"][j]])), 0)
        opening = as_rendered(p["plan"]["keyframes"][began].get("path"))
    cap = cv2.VideoCapture(video)
    ok, first = cap.read()
    cap.release()
    picture = last.astype(np.float32)
    if ok and opened_on is not None:
        lost = lab(opened_on).reshape(-1, 3).mean(axis=0) - lab(first).reshape(-1, 3).mean(axis=0)
        limit = np.array(CARRY_MAX_SHIFT, np.float32)
        picture = cv2.cvtColor(lab(last) + np.clip(lost, -limit, limit).astype(np.float32), cv2.COLOR_LAB2BGR) * 255
        picture = np.clip(picture, 0, 255)
    if opening is not None:
        colors = lab(picture)
        mean, spread = colors.reshape(-1, 3).mean(axis=0), colors.reshape(-1, 3).std(axis=0)
        back = np.clip(lab(opening).reshape(-1, 3).std(axis=0) / np.maximum(spread, 1e-3), CARRY_MIN_SPREAD, 1.0)
        back[0] = 1.0  # light keeps its contrast from clip to clip
        colors = ((colors - mean) * back + mean).astype(np.float32)
        picture = np.clip(cv2.cvtColor(colors, cv2.COLOR_LAB2BGR) * 255, 0, 255)
        target = sharpness(opening)
        detail = picture - cv2.GaussianBlur(picture, (0, 0), CARRY_BLUR_PX)

        def sharpened(amount):
            return picture + np.clip(amount * detail, -CARRY_SHARPEN_LIMIT, CARRY_SHARPEN_LIMIT)

        low, high = 0.0, CARRY_SHARPEN_MAX
        if sharpness(sharpened(high)) <= target:
            low = high
        elif sharpness(picture) < target:
            for _ in range(12):
                middle = (low + high) / 2
                low, high = (middle, high) if sharpness(sharpened(middle)) < target else (low, middle)
        picture = sharpened(low)
    if not cv2.imwrite(out, np.clip(np.rint(picture), 0, 255).astype(np.uint8)):
        raise LongShotError("could not save the last frame of the clip before it")
    p["plan"]["keyframes"][i]["carried_from"] = video
    return out


def _make_keyframe(p: Dict[str, Any], i: int, out: str, seed: int) -> str:
    """``_keyframe_picture``, ended at its next step with LongShotStopped once
    the take is stopped."""
    from backend.services.gpu_resource_policy import stop_scope
    with stop_scope(lambda: not _owns(p), every_s=1.0):
        try:
            return _keyframe_picture(p, i, out, seed)
        except Exception as e:
            if _owns(p):
                raise
            raise LongShotStopped("stopped") from e


def _keyframe_picture(p: Dict[str, Any], i: int, out: str, seed: int) -> str:
    """Make keyframe ``i``'s picture at ``out`` the way its source says: drawn
    from its text, or built from the keyframe it is nested in, edited from or
    holds on. Returns the picture's path."""
    plan = p["plan"]
    k = plan["keyframes"][i]
    if k["source"] == "carry":
        return _carry_picture(p, i, out)
    if k["source"] not in BUILT_SOURCES:
        return _render_still(p, _keyframe_prompt(plan, k), out, seed)
    j = _built_from(plan, i)
    src = plan["keyframes"][j] if j is not None else None
    if not src or src["status"] != "done" or not src.get("path"):
        raise LongShotError(f"keyframe {j} is needed before keyframe {i}")
    if k["source"] == "edit":
        path, check = _edit_still(p, src["path"], k, plan, out, seed)
        k["edit_check"] = check
        return _hold_face(p, i, path, seed)
    if k["source"] == "hold":
        return shutil.copyfile(src["path"], out)
    direction = plan["segments"][min(i, j)].get("direction", plan["move"])
    context = {**p, "plan": {**plan, "move": direction}}
    return _nest_still(context, src["path"], _built_prompt(plan, k), out, seed)


def _run_keyframes(p: Dict[str, Any], only: Optional[List[int]]) -> Dict[str, Any]:
    project_id = p["id"]
    plan = p["plan"]
    kdir = project_dir(project_id) / "keyframes"
    want = set(only) if only else None
    try:
        # Edits whose change is not written yet are written now, before the
        # stills take the card from the chat model.
        if any(k["source"] == "edit" and not k.get("change") for k in plan["keyframes"]):
            _set_phase(project_id, "writing the edits")
            fill_edit_changes(plan)
            _checkpoint(p)
        if KEYFRAME_BUILDERS.get(plan.get("move") or "") == "track_from_first" and any(
                k["source"] == "nest" and not k.get("background") for k in plan["keyframes"]):
            _set_phase(project_id, "writing the backgrounds")
            fill_track_backgrounds(plan)
            _checkpoint(p)
        for i in _keyframe_order(plan):
            k = plan["keyframes"][i]
            if k["source"] == "file":
                if not (k.get("path") and Path(k["path"]).exists()):
                    raise LongShotError(f"keyframe {i}: its supplied picture is missing")
                k["status"] = "done"
                continue
            if k["source"] == "carry":
                continue  # taken from the clip before it when that is made
            if want is not None and i not in want:
                continue
            if want is None and k["status"] == "done" and k.get("path") and Path(k["path"]).exists():
                continue
            if i and _who_pending(p):
                _set_phase(project_id, "looking at the opening picture")
                plan.update(_read_who(p))
            k.update(status="running", error=None)
            _checkpoint(p)
            _set_phase(project_id, f"keyframe {i}")
            out = str(kdir / f"k{i:02d}_{time.time_ns()}.png")
            seed = int(p["settings"]["seed"]) + 1000 + i
            started = time.time()
            try:
                path = _make_keyframe(p, i, out, seed)
                k.update(path=path, status="done", render_s=round(time.time() - started, 1))
            except Exception as e:  # noqa: BLE001
                k.update(status="failed", error=str(e)[:500])
                _checkpoint(p)
                raise
            _out_of_date(p)
            # Segments touching this keyframe were made from the old picture.
            for j in (i - 1, i):
                if 0 <= j < len(plan["segments"]) and plan["segments"][j]["status"] == "done":
                    plan["segments"][j]["status"] = "stale"
            # So was a keyframe nested from it; it is remade later in this run
            # unless ``only`` leaves it out.
            for j, other in enumerate(plan["keyframes"]):
                if other["source"] in BUILT_SOURCES and other["status"] == "done" and _built_from(plan, j) == i:
                    other["status"] = "stale"
            _checkpoint(p)
        _end(p, status="keyframes_ready")
    except LongShotStopped:
        logger.info("long shot %s: keyframes stopped", project_id)
    except Exception as e:  # noqa: BLE001
        logger.exception("long shot %s: keyframes failed", project_id)
        _end(p, error=str(e))
    return p


# ── rendering a take ─────────────────────────────────────────────────────

ENGINES = ("single_pass", "handoff", "chain", "clips")


def _speed_profile(model: str, wanted: Optional[str]) -> Optional[str]:
    if not wanted or wanted == "standard":
        return None
    from backend.services.video_model_registry import speed_profile_for
    prof = speed_profile_for(model, wanted)
    if prof is None or not prof.get("lora_installed", True):
        logger.info("long shot: %s profile %s unavailable; rendering at standard steps", model, wanted)
        return None
    return wanted


def _render_clip(*, model: str, prompt: str, frames: int, pinned: List[Dict[str, Any]], settings: Dict[str, Any],
                 seed: int, out_dir: Path, owner: str, label: str, context_window=None,
                 interpolation: int = 1, on_phase=None, should_stop=None, image: Optional[str] = None,
                 guides: Optional[List[Dict[str, Any]]] = None, negative_prompt: str = "") -> str:
    """One generate_video call under the GPU arbiter; returns the clip's path.

    ``image`` is the start picture when nothing is pinned (a singer clip,
    whose ``guides`` carry its voice). ``on_phase`` is told "gpu_wait" and
    "sampling"; ``should_stop`` is asked once the GPU is free, before the
    render is queued."""
    from backend.services.comfyui_prompt_owner import job_owner
    from backend.services.comfyui_video_generator import (
        VideoGenerationRequest, get_video_generator, resolve_generated_video_path,
    )
    from backend.services.gpu_resource_policy import gpu_session_when_free
    from backend.services.job_types import JobKind
    from backend.services import video_adapter_choices
    from backend.services.video_model_registry import admission_vram_mb, model_capabilities

    out_dir.mkdir(parents=True, exist_ok=True)
    # The model's own standard step count: the request's default is another model's.
    steps = int(model_capabilities(model).get("default_steps") or 0)
    req = VideoGenerationRequest(
        model=model, prompt=prompt, negative_prompt=negative_prompt, duration_frames=frames,
        **({"num_inference_steps": steps} if steps else {}),
        fps=int(settings.get("fps") or 16),
        width=int(settings["width"]), height=int(settings["height"]),
        enhance_prompt=False, seed=seed,
        speed_profile=_speed_profile(model, settings.get("speed_profile")),
        pinned_frames=pinned, context_window=context_window, guides=list(guides or []),
        interpolation_multiplier=interpolation, output_dir=out_dir,
        metadata={"image_path": image or pinned[0]["path"], "item_id": f"{owner}_{label}",
                  "comfy_owner": job_owner("long_shot", owner), "batch_controlled": True},
        **video_adapter_choices.effective(settings, model),
    )
    if on_phase:
        on_phase("gpu_wait")
    with gpu_session_when_free(
            JobKind.VIDEO_RENDER, f"long_shot_{owner}_{label}", wait_s=1800,
            evict_ollama=True, free_comfyui=True,
            vram_estimate_mb=admission_vram_mb(model, default=14000),
            require_fit=True, cross_process=True,
            slot_id=f"video_render:long_shot_{owner}_{label}", lease_seconds=3600):
        if should_stop and should_stop():
            raise LongShotStopped("stopped")
        if on_phase:
            on_phase("sampling")
        result = get_video_generator().generate_video(req)
    if should_stop and should_stop():
        raise LongShotStopped("stopped")
    if not result.success or not result.video_path:
        raise LongShotError(result.error or "the render produced no video")
    produced = resolve_generated_video_path(result, out_dir)
    final = out_dir / f"{label}_{time.time_ns()}.mp4"
    shutil.copyfile(produced, final)
    return str(final)


def _last_frames(video: str, count: int, out_dir: Path, label: str) -> List[str]:
    """The last ``count`` frames of a clip as PNGs, oldest first."""
    import cv2
    cap = cv2.VideoCapture(video)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    paths = []
    cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, total - count))
    i = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        path = out_dir / f"{label}_tail{i:02d}.png"
        cv2.imwrite(str(path), frame)
        paths.append(str(path))
        i += 1
    cap.release()
    if len(paths) != count:
        raise LongShotError(f"read {len(paths)} of the last {count} frames of {Path(video).name}")
    return paths


# A quick turn of the camera inside one stretch. The keyframe before it is
# pinned a second time where the turn starts and the keyframe after it where
# the turn ends, so the shot holds, turns in exactly the time given and holds
# again (2026-12-15, 640x352, 5 s: a duck at a window, the camera turning to a
# fireplace across the room in 1.25 s from 1.5 s, as pinned). Pins fall on the
# frames that end a group of four, as the keyframes' own pins do.
TURN_DEFAULT = {"start_s": 1.5, "length_s": 1.25}
TURN_MIN_FRAMES = 4


def turn_frames(turn: Dict[str, Any], step: int, fps: float) -> tuple:
    """(start, end): the frames inside a stretch of ``step`` frames where a
    turn starts and ends, rounded to groups of four, kept off both keyframes."""
    def q(seconds: float) -> int:
        return int(round(seconds * fps / 4.0)) * 4
    start = min(max(q(float(turn["start_s"])), TURN_MIN_FRAMES), step - 2 * TURN_MIN_FRAMES)
    end = q(float(turn["start_s"]) + float(turn["length_s"]))
    end = min(max(end, start + TURN_MIN_FRAMES), step - TURN_MIN_FRAMES)
    return start, end


def check_turn(value: Any, segment_s: float) -> Optional[Dict[str, float]]:
    """A stretch's turn as stored, None for no turn; LongShotError when it
    does not fit inside the stretch."""
    if value in (None, False, {}):
        return None
    if value is True:
        value = dict(TURN_DEFAULT)
    if not isinstance(value, dict):
        raise LongShotError("a turn is {start_s, length_s} or null")
    try:
        start = float(value.get("start_s", TURN_DEFAULT["start_s"]))
        length = float(value.get("length_s", TURN_DEFAULT["length_s"]))
    except (TypeError, ValueError):
        raise LongShotError("a turn's start_s and length_s are seconds") from None
    if start < 0 or length <= 0 or start + length >= segment_s:
        raise LongShotError(f"a turn must start and end inside its {segment_s:g} s stretch")
    return {"start_s": round(start, 3), "length_s": round(length, 3)}


def turn_pins(plan: Dict[str, Any], layout: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The extra pins every stretch's quick turn needs, frames of the whole take."""
    step = int(layout["frames_per_segment"]) - 1
    out = []
    offset = 0
    for seg in plan["segments"]:
        gap = seg.get("frames", step)
        origin, offset = offset, offset + gap
        if not seg.get("turn"):
            continue
        i = int(seg["index"])
        start, end = turn_frames(seg["turn"], gap, float(layout["fps"]))
        out += [{"path": plan["keyframes"][i]["path"], "frame": origin + start},
                {"path": plan["keyframes"][i + 1]["path"], "frame": origin + end}]
    return out


def render_take(*, keyframes: List[str], prompts: List[str], settings: Dict[str, Any], out_dir: Path,
                owner: str, frames_per_segment: int, on_segment=None, only: Optional[List[int]] = None,
                existing: Optional[List[Optional[str]]] = None, on_phase=None, should_stop=None,
                extra_pins: Optional[List[Dict[str, Any]]] = None, pin_frames=None) -> Dict[str, Any]:
    """Render one continuous take through ``keyframes``, one ``prompts`` entry
    per gap between them. Shared by long-shot projects and the production
    pipelines (Film Crew scenes, music-video sections).

    A single pass has one conditioning for the whole take, so its prompt is
    the distinct ``prompts`` joined in order; a caller that wants one text
    gives the same text for every gap.

    ``extra_pins`` ({"path", "frame"} each, frames of the whole take) are
    pinned besides the keyframes in a single pass: a quick turn holds its
    pictures with them (turn_pins). The segment engines do not take them.

    Returns {"engine", "path", "seams" (output frame of each keyframe join),
    "segments" (clip per gap, None for single_pass), "interpolated", "prompt"
    (the single-pass text, else None)}.
    """
    engine = settings.get("engine") or "single_pass"
    if engine not in ENGINES:
        raise LongShotError(f"unknown engine {engine}")
    if engine == "clips":
        raise LongShotError("a take made clip by clip is rendered by run_clips, one stored clip at a time")
    if len(prompts) != len(keyframes) - 1 or len(keyframes) < 2:
        raise LongShotError("a take needs at least two keyframes and one prompt per gap")
    model = settings.get("segment_model") or SEGMENT_MODEL
    seed = int(settings.get("seed") or 0)
    step = frames_per_segment - 1
    n = len(prompts)
    seams = [i * step for i in range(1, n)]

    if engine == "single_pass":
        positions = pin_frames or [i * step for i in range(n + 1)]
        if len(positions) != len(keyframes) or positions[0] != 0 or any(
                b <= a or b % 4 for a, b in zip(positions, positions[1:])):
            raise LongShotError("Invalid keyframe timing")
        total = positions[-1] + 1
        seams = positions[1:-1]
        pinned = [{"path": k, "frame": frame} for k, frame in zip(keyframes, positions)]
        if extra_pins:
            pinned = sorted(pinned + [{**x, "exact": True} for x in extra_pins], key=lambda x: x["frame"])
        shaped = None
        if join_pins_on(settings):
            shaped = shape_pins(pinned, settings, out_dir / "pins")
            pinned = shaped["pinned"]
        prompt = " ".join(dict.fromkeys(p.strip() for p in prompts if p.strip()))
        interp = int(settings.get("interpolation_multiplier") or 1)
        window = settings.get("window") if isinstance(settings.get("window"), dict) else True
        if settings.get("prompt_schedule") == "stretches" and len(set(prompts)) > 1:
            # One prompt per gap, in order: each context window takes the one
            # its middle falls in.
            window = {**(window if isinstance(window, dict) else {}), "prompts": [p.strip() for p in prompts]}
            prompt = " | ".join(dict.fromkeys(p.strip() for p in prompts))
        path = _render_clip(model=model, prompt=prompt, frames=total, pinned=pinned, settings=settings,
                            seed=seed, out_dir=out_dir, owner=owner, label="take", context_window=window,
                            interpolation=interp, on_phase=on_phase, should_stop=should_stop)
        take = {"engine": engine, "path": path, "segments": None, "interpolated": interp > 1,
                "seams": [s * interp for s in seams], "prompt": prompt}
        if shaped:
            take["pins"] = shaped["applied"]
        return take

    if extra_pins:
        logger.info("render_take: %d extra pins dropped; the %s engine pins keyframes only", len(extra_pins), engine)
    # Segment engines render at the model's own rate; frame interpolation of
    # the joined take is not built yet, so these clips are not interpolated.
    hand = int(settings.get("handoff_frames") or 9) if engine == "handoff" else 0
    clips: List[Optional[str]] = list(existing or [None] * n)
    tails_dir = out_dir / "handoff"
    for i in range(n):
        if only is not None and i not in only and clips[i]:
            continue
        if only is None and clips[i] and Path(clips[i]).exists():
            continue
        if hand and i > 0:
            if not clips[i - 1]:
                raise LongShotError(f"segment {i - 1} is needed before segment {i}")
            tails_dir.mkdir(parents=True, exist_ok=True)
            tail = _last_frames(clips[i - 1], hand, tails_dir, f"seg{i:02d}")
            pinned = [{"path": p, "frame": j} for j, p in enumerate(tail)]
        else:
            pinned = [{"path": keyframes[i], "frame": 0}]
        pinned.append({"path": keyframes[i + 1], "frame": frames_per_segment - 1})
        if on_segment:
            on_segment(i, "running", None)
        try:
            clips[i] = _render_clip(model=model, prompt=prompts[i], frames=frames_per_segment, pinned=pinned,
                                    settings=settings, seed=seed + (i if settings.get("seed_per_segment") else 0),
                                    out_dir=out_dir, owner=owner, label=f"seg{i:02d}",
                                    on_phase=on_phase, should_stop=should_stop)
        except Exception as e:  # noqa: BLE001
            if on_segment:
                on_segment(i, "failed", str(e))
            raise
        if on_segment:
            on_segment(i, "done", clips[i])
        # A later handoff segment started from this clip's old tail.
        if hand and only is not None:
            for j in range(i + 1, n):
                if j not in only:
                    clips[j] = None
    out = str(out_dir / f"take_{time.time_ns()}.mp4")
    joined = join_clips([c for c in clips if c], out, blend_frames=int(settings.get("blend_frames") or 0),
                        drop_leading=max(1, hand))
    return {"engine": engine, "path": out, "segments": clips, "interpolated": False, "seams": joined["seams"],
            "prompt": None}


# ── pins shaped for the joins ────────────────────────────────────────────

def join_pins_on(settings: Dict[str, Any]) -> bool:
    """Whether any setting changes how the keyframes are pinned."""
    return bool(float(settings.get("pin_strength") or 1.0) < 1.0
                or settings.get("pin_strength_low") is not None
                or float(settings.get("pin_soften") or 0) > 0
                or float(settings.get("pin_grain") or 0) > 0)



def shape_pins(pinned: List[Dict[str, Any]], settings: Dict[str, Any], out_dir: Path) -> Dict[str, Any]:
    """The pins of a single pass as the join settings ask for them
    (JOIN_SETTINGS): strengths set on the keyframes between the first and the
    last, and every picture prepared at the video's size. Returns {"pinned",
    "applied"}; "applied" records what was done, for the take's render record."""
    from backend.services import long_take_seams
    strength = float(settings.get("pin_strength") or 1.0)
    low = settings.get("pin_strength_low")
    low = None if low is None else float(low)
    soften, grain = float(settings.get("pin_soften") or 0), float(settings.get("pin_grain") or 0)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: List[Dict[str, Any]] = []
    last = len(pinned) - 1
    for i, pin in enumerate(pinned):
        # An "exact" pin (a quick turn's hold) keeps full strength: it is there
        # to land the turn at its time.
        inner = 0 < i < last and not pin.get("exact")
        row = {"path": pin["path"], "frame": pin["frame"]}
        if inner and strength < 1.0:
            row["strength"] = strength
        if inner and low is not None:
            row["strength_low"] = low
        rows.append(row)
    if soften > 0 or grain > 0:
        size = (int(settings["width"]), int(settings["height"]))
        for n, row in enumerate(rows):
            row["path"] = long_take_seams.prepare_pin(
                row["path"], str(out_dir / f"pin{n:03d}_f{row['frame']:04d}.png"), size,
                soften=soften, grain=grain, seed=int(settings.get("seed") or 0) + row["frame"])
    return {"pinned": rows, "applied": {
        "pin_strength": strength, "pin_strength_low": low, "pin_soften": soften, "pin_grain": grain}}


# ── tone ─────────────────────────────────────────────────────────────────

def stabilise_tone(src: str, dst: str, sigma: float) -> str:
    """Hold each frame's brightness and colour to a smoothed course: every
    frame's Lab channel mean and spread are mapped onto those values smoothed
    over time (Gaussian, ``sigma`` frames). Slow changes in the shot stay; a
    sudden step, such as the snap back to a pinned keyframe's tone, goes."""
    import cv2
    import numpy as np
    from scipy.ndimage import gaussian_filter1d

    def lab_frames():
        cap = cv2.VideoCapture(src)
        try:
            while True:
                ok, f = cap.read()
                if not ok:
                    return
                yield cv2.cvtColor(f, cv2.COLOR_BGR2LAB)
        finally:
            cap.release()

    # Two reads of the video, so a take of any length is never held in memory whole.
    cap = cv2.VideoCapture(src)
    fps = cap.get(cv2.CAP_PROP_FPS) or 16
    cap.release()
    means, spreads, h, w = [], [], 0, 0
    for f in lab_frames():
        h, w = f.shape[:2]
        means.append(f.reshape(-1, 3).mean(0))
        spreads.append(f.reshape(-1, 3).std(0))
    if not means:
        raise LongShotError(f"no frames in {Path(src).name}")
    means, spreads = np.array(means), np.array(spreads)
    means_s = gaussian_filter1d(means, sigma, axis=0, mode="nearest")
    spreads_s = gaussian_filter1d(spreads, sigma, axis=0, mode="nearest")
    proc = subprocess.Popen(
        ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps),
         "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-pix_fmt", "yuv420p",
         "-movflags", "+faststart", dst],
        stdin=subprocess.PIPE)
    for f, m, sd, ms, ss in zip(lab_frames(), means, spreads, means_s, spreads_s):
        g = (f.astype(np.float32) - m) / np.maximum(sd, 1e-3) * ss + ms
        proc.stdin.write(cv2.cvtColor(np.clip(g, 0, 255).astype(np.uint8), cv2.COLOR_LAB2BGR).tobytes())
    proc.stdin.close()
    if proc.wait() != 0:
        raise LongShotError("ffmpeg could not write the tone-corrected take")
    return dst


# ── nested keyframes: denser pins and an even zoom ───────────────────────
#
# A push-in or pull-back built from nested keyframes (each one the previous
# zoomed about a fixed point) has an exact geometry the video model only
# approximates: between pins it can rush, then hold the camera and repaint.
# Two fixes, both measured on a 30 s take (registry long_take.max_pin_gap):
# halfway keyframes made from the two neighbours (no new content), so pins sit
# closer; and a retime so the zoom grows at one rate between the pins.

NEST_MATCH_WIDTH = 960
NEST_MIN_INLIERS = 100


def _orb_fit(a, b, mask=None):
    """Similarity (2x3) taking ``a``'s pixels to ``b``'s, and its RANSAC inliers."""
    import cv2
    import numpy as np
    orb = cv2.ORB_create(4000)
    k0, d0 = orb.detectAndCompute(a, mask)
    k1, d1 = orb.detectAndCompute(b, None)
    if d0 is None or d1 is None or len(k0) < 20 or len(k1) < 20:
        return None, 0
    m = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(d0, d1)
    if len(m) < 20:
        return None, 0
    p0 = np.float32([k0[x.queryIdx].pt for x in m])
    p1 = np.float32([k1[x.trainIdx].pt for x in m])
    M, inl = cv2.estimateAffinePartial2D(p0, p1, method=cv2.RANSAC, ransacReprojThreshold=2.0)
    return M, (int(inl.sum()) if inl is not None else 0)


def _sim_parts(M):
    import numpy as np
    s = math.hypot(M[0, 0], M[1, 0])
    ang = math.atan2(M[1, 0], M[0, 0])
    A = np.eye(2) - M[:, :2]
    try:
        c = np.linalg.solve(A, M[:, 2])
    except np.linalg.LinAlgError:
        c = None
    return s, ang, c


def _sim_power(M, f: float):
    """The similarity ``M`` taken a fraction ``f`` of the way, about its fixed point."""
    import numpy as np
    s, ang, c = _sim_parts(M)
    sf, af = s ** f, ang * f
    R = np.array([[sf * math.cos(af), -sf * math.sin(af)], [sf * math.sin(af), sf * math.cos(af)]])
    t = M[:, 2] * f if c is None else c - R @ c
    return np.hstack([R, t.reshape(2, 1)])


def _gray(img, width: int):
    import cv2
    h, w = img.shape[:2]
    return cv2.cvtColor(cv2.resize(img, (width, int(round(h * width / w)))), cv2.COLOR_BGR2GRAY)


def nested_transforms(paths: List[str]) -> Optional[List[Any]]:
    """Full-resolution similarity from each keyframe to the next when the chain
    is a nested zoom (all in one direction, no rotation); otherwise None."""
    import cv2
    import numpy as np
    if len(paths) < 2:
        return None
    imgs = [cv2.imread(p) for p in paths]
    if any(i is None for i in imgs) or len({i.shape for i in imgs}) != 1:
        return None
    k = NEST_MATCH_WIDTH / imgs[0].shape[1]
    out, signs = [], set()
    for a, b in zip(imgs[:-1], imgs[1:]):
        M, n = _orb_fit(_gray(a, NEST_MATCH_WIDTH), _gray(b, NEST_MATCH_WIDTH))
        if M is None or n < NEST_MIN_INLIERS:
            return None
        s, ang, _ = _sim_parts(M)
        if abs(math.log(s)) < math.log(1.05) or abs(ang) > math.radians(1.0):
            return None
        signs.add(s > 1)
        M = M.copy()
        M[:, 2] /= k  # translation back to full resolution
        out.append(M)
    return out if len(signs) == 1 else None


def halfway_keyframe(a_path: str, b_path: str, M, dst: str, feather: int = 24, fraction: float = 0.5) -> str:
    """The view halfway along the zoom from keyframe a to keyframe b: the
    enlarged one fills the frame, the shrunk one (sharper) covers its part."""
    import cv2
    import numpy as np
    a, b = cv2.imread(a_path), cv2.imread(b_path)
    h, w = a.shape[:2]
    Ma = _sim_power(M, fraction)
    Mb = cv2.invertAffineTransform(_sim_power(M, 1 - fraction))
    wa = cv2.warpAffine(a, Ma, (w, h), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REFLECT)
    wb = cv2.warpAffine(b, Mb, (w, h), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REFLECT)
    grows_a = _sim_parts(M)[0] > 1  # a is enlarged on the way to b
    base, top, Mt = (wa, wb, Mb) if grows_a else (wb, wa, Ma)
    cover = cv2.warpAffine(np.full((h, w), 255, np.uint8), Mt, (w, h), flags=cv2.INTER_NEAREST)
    cover = cv2.erode(cover, np.ones((3, 3), np.uint8), iterations=feather)
    alpha = cv2.GaussianBlur(cover, (0, 0), feather / 2).astype(np.float32)[..., None] / 255.0
    out = (top * alpha + base * (1 - alpha)).astype(np.uint8)
    cv2.imwrite(dst, out)
    return dst


def built_nest_transforms(keyframes: List[str], builder: str, zoom: float, anchor) -> Optional[List[Any]]:
    """The similarity from each keyframe to the next for a zoom whose every
    keyframe was nested by nest_canvas: read from how the nest was built, so
    it does not depend on the pictures having features to match (a dark,
    foggy pair matched 66 points against the 100 nested_transforms asks for,
    2026-12-09, which left a 30 s push without halfway pins). None when the
    pictures differ in size."""
    import numpy as np
    from PIL import Image
    sizes = {Image.open(k).size for k in keyframes}
    if len(sizes) != 1:
        return None
    w, h = sizes.pop()
    iw, ih = int(round(w / zoom)), int(round(h / zoom))
    x = min(max(int(round(anchor[0] * w - iw / 2)), 0), w - iw)
    y = min(max(int(round(anchor[1] * h - ih / 2)), 0), h - ih)
    zx = w / iw
    if builder == "nest_from_last":
        # Each keyframe holds the next one shrunk at (x, y).
        M = np.float64([[zx, 0, -x * zx], [0, zx, -y * zx]])
    else:
        # Each keyframe is held, shrunk at (x, y), by the next one.
        M = np.float64([[1 / zx, 0, x], [0, 1 / zx, y]])
    return [M.copy() for _ in keyframes[1:]]


def densify_nested(keyframes: List[str], prompts: List[str], frames_per_segment: int, max_gap: int,
                   out_dir: Path, transforms: Optional[List[Any]] = None) -> Optional[Dict[str, Any]]:
    """Halve the gaps between nested keyframes until no gap exceeds ``max_gap``
    frames. ``transforms`` are the keyframe-to-keyframe similarities when the
    caller knows them; otherwise they are measured from the pictures. None
    when the keyframes are not a nested zoom or already close."""
    step = frames_per_segment - 1
    if not max_gap or step <= max_gap:
        return None
    Ms = transforms or nested_transforms(keyframes)
    if Ms is None:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    kfs, prs, mats = list(keyframes), list(prompts), list(Ms)
    level = 0
    while step > max_gap and step % 2 == 0:
        level += 1
        nk, npr, nm = [kfs[0]], [], []
        for i, M in enumerate(mats):
            mid = halfway_keyframe(kfs[i], kfs[i + 1], M, str(out_dir / f"half{level}_{i:02d}.png"))
            half = _sim_power(M, 0.5)
            nk += [mid, kfs[i + 1]]
            npr += [prs[i], prs[i]]
            nm += [half, half]
        kfs, prs, mats, step = nk, npr, nm, step // 2
    if level == 0:
        return None
    return {"keyframes": kfs, "prompts": prs, "frames_per_segment": step + 1, "transforms": mats,
            "added": len(kfs) - len(keyframes)}


def densify_shifted(keyframes: List[str], prompts: List[str], frames_per_segment: int, max_gap: int,
                    direction, step: float, out_dir: Path) -> Optional[Dict[str, Any]]:
    """Halve the gaps between the keyframes of a pan or crane until no gap
    exceeds ``max_gap`` frames. Each keyframe is its neighbour slid by ``step``
    of the frame in ``direction``, so the view halfway between two of them is
    both pictures laid side by side at half that slide; nothing is painted.
    None when the gaps are already close or the pictures differ in size.

    With a pin only every 80 frames a 10 s pan lurched between pins (one
    frame-to-frame change 4.0x the motion around it, 2026-12-09, 832x480,
    Lightning); the same gap that made a nested zoom surge."""
    from PIL import Image
    gap = frames_per_segment - 1
    if not max_gap or gap <= max_gap or len(keyframes) < 2:
        return None
    sizes = {Image.open(k).size for k in keyframes}
    if len(sizes) != 1:
        return None
    w, h = sizes.pop()
    out_dir.mkdir(parents=True, exist_ok=True)
    kfs, prs = list(keyframes), list(prompts)
    level = 0
    while gap > max_gap and gap % 2 == 0:
        level += 1
        # The slide between neighbours at this level, in pixels, and half of it.
        sx, sy = direction[0] * step * w / 2 ** (level - 1), direction[1] * step * h / 2 ** (level - 1)
        hx, hy = int(round(sx / 2)), int(round(sy / 2))
        nk, npr = [kfs[0]], []
        for i in range(len(kfs) - 1):
            a, b = Image.open(kfs[i]).convert("RGB"), Image.open(kfs[i + 1]).convert("RGB")
            mid = Image.new("RGB", (w, h))
            mid.paste(b, (int(round(sx)) - hx, int(round(sy)) - hy))
            mid.paste(a, (-hx, -hy))
            path = str(out_dir / f"half{level}_{i:02d}.png")
            mid.save(path)
            nk += [path, kfs[i + 1]]
            npr += [prs[i], prs[i]]
        kfs, prs, gap = nk, npr, gap // 2
    if level == 0:
        return None
    return {"keyframes": kfs, "prompts": prs, "frames_per_segment": gap + 1, "transforms": None,
            "added": len(kfs) - len(keyframes)}


def _to_video_scale(transforms: List[Any], keyframe: str, video_width: int) -> List[Any]:
    """Keyframe-to-keyframe transforms, measured in keyframe pixels, with their
    translation in the pixels of a video ``video_width`` wide."""
    import cv2
    img = cv2.imread(keyframe)
    if img is None or img.shape[1] == video_width:
        return transforms
    k = video_width / img.shape[1]
    out = []
    for M in transforms:
        M = M.copy()
        M[:, 2] *= k
        out.append(M)
    return out


def retime_even_zoom(src: str, dst: str, pins: List[int], transforms: List[Any]) -> Dict[str, Any]:
    """Retime a nested push-in or pull-back so its zoom changes at one rate.

    Each frame's zoom step is measured against the next frame on the region the
    camera travels into (the nest's centre), then each leg's steps are shifted
    to add up to that leg's known zoom, since the take hits every pin. Output
    frame j sits where the zoom is j/N of the way; a fractional time is made
    from its two neighbours, each warped part-way and blended."""
    import cv2
    import numpy as np
    cap = cv2.VideoCapture(src)
    fps = cap.get(cv2.CAP_PROP_FPS) or 16
    frames = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        frames.append(f)
    cap.release()
    n = len(frames)
    if n < 3 or len(pins) != len(transforms) + 1 or pins[-1] >= n:
        raise LongShotError("retime: pins do not match the take")
    H, W = frames[0].shape[:2]
    k = NEST_MATCH_WIDTH / W
    gray = [_gray(f, NEST_MATCH_WIDTH) for f in frames]
    gh, gw = gray[0].shape
    s0, _, c0 = _sim_parts(transforms[0])
    zoom = max(s0, 1 / s0)
    cx, cy = (c0 * k) if c0 is not None else (gw / 2, gh / 2)
    bw, bh = gw / zoom, gh / zoom
    x0 = int(min(max(cx - bw / 2, 0), gw - bw)); y0 = int(min(max(cy - bh / 2, 0), gh - bh))
    mask = np.zeros((gh, gw), np.uint8)
    mask[y0:y0 + int(bh), x0:x0 + int(bw)] = 255

    fits, inc = [None] * n, np.zeros(n)
    for i in range(1, n):
        M, _ = _orb_fit(gray[i - 1], gray[i], mask)
        if M is not None:
            M = M.copy(); M[:, 2] /= k
            fits[i] = M
            inc[i] = math.log(_sim_parts(M)[0])
    for (p, q), Mleg in zip(zip(pins[:-1], pins[1:]), transforms):
        leg = math.log(_sim_parts(Mleg)[0])
        seg = inc[p + 1:q + 1]
        inc[p + 1:q + 1] = seg + (leg - seg.sum()) / len(seg)
    direction = 1.0 if sum(math.log(_sim_parts(M)[0]) for M in transforms) >= 0 else -1.0
    logz = np.maximum.accumulate(direction * np.cumsum(inc))  # a measured reversal is held, not replayed
    target = np.linspace(logz[0], logz[-1], n)
    src_t = np.interp(target, logz + np.arange(n) * 1e-9, np.arange(n, dtype=float))

    proc = subprocess.Popen(
        ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(fps),
         "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-pix_fmt", "yuv420p",
         "-movflags", "+faststart", dst],
        stdin=subprocess.PIPE)
    for t in src_t:
        i = min(int(math.floor(t)), n - 2)
        f = t - i
        M = fits[i + 1]
        if f < 1e-3:
            img = frames[i]
        elif f > 1 - 1e-3:
            img = frames[i + 1]
        elif M is None:
            img = cv2.addWeighted(frames[i], 1 - f, frames[i + 1], f, 0)
        else:
            Ma = _sim_power(M, f)  # frame i to the in-between position
            Mb = (np.vstack([Ma, [0, 0, 1]]) @ np.vstack([cv2.invertAffineTransform(M), [0, 0, 1]]))[:2]  # frame i+1 to it
            A = cv2.warpAffine(frames[i], Ma, (W, H), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REFLECT)
            B = cv2.warpAffine(frames[i + 1], Mb, (W, H), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REFLECT)
            img = cv2.addWeighted(A, 1 - f, B, f, 0)
        proc.stdin.write(np.ascontiguousarray(img).tobytes())
    proc.stdin.close()
    if proc.wait() != 0:
        raise LongShotError("ffmpeg could not write the retimed take")
    rate = np.diff(direction * np.cumsum(inc)) * 100
    per_s = [float(rate[int(s * fps):int((s + 1) * fps)].mean()) for s in range(int((n - 1) / fps))]
    return {"path": dst, "rate_pct_per_frame": round(100 * (logz[-1] - logz[0]) / (n - 1), 3),
            "before_per_second_min": round(min(per_s), 3) if per_s else None,
            "before_per_second_max": round(max(per_s), 3) if per_s else None,
            "max_stretch": round(float(np.diff(src_t).max()), 2)}


# ── project stage: render ────────────────────────────────────────────────

def _notes_motion(plan: Dict[str, Any]) -> str:
    """The stretch notes in order, each said once: the take's text when it is
    made from its notes."""
    notes = [(seg.get("motion") or "").strip() for seg in plan.get("segments") or []]
    return " ".join(dict.fromkeys(n for n in notes if n))


def motion_whole(plan: Dict[str, Any]) -> bool:
    """Whether the take's motion text was written as a whole instead of being
    made from the stretch notes. A plan from before the flag counts as written
    whole only when its stored text no longer matches its notes: the planner
    used to store the joined notes, so an untouched plan matches."""
    stored = (plan.get("motion") or "").strip() if isinstance(plan.get("motion"), str) else ""
    if "motion_whole" in plan:
        return bool(plan["motion_whole"]) and bool(stored)
    return bool(stored) and stored != _notes_motion(plan)


def _take_motion(plan: Dict[str, Any]) -> str:
    """The take's one motion text: the stretch notes in order, unless it was
    written as a whole. Measured 2026-12-20 on a five-keyframe take: text frozen
    at plan time never followed the notes, and kept a sentence for a stretch
    deleted since, which every render was given."""
    if motion_whole(plan):
        return plan["motion"].strip()
    return _notes_motion(plan)


def _set_motion_from_notes(plan: Dict[str, Any]) -> None:
    plan["motion"] = ""
    plan["motion_whole"] = False
    plan.pop("motion_stretches", None)


def _settle_motion(plan: Dict[str, Any]) -> None:
    """Write down how a plan from before the flag gets its text, before an edit
    changes its notes or its row: afterwards the stored text no longer matches
    the notes it was joined from and would read as written whole."""
    if "motion_whole" in plan:
        return
    if motion_whole(plan):
        plan["motion_whole"] = True
        plan["motion_stretches"] = len(plan.get("segments") or [])
    else:
        _set_motion_from_notes(plan)


def _prompt(plan: Dict[str, Any], motion: str) -> str:
    """What the video model is given: who is in it (``who``, on takes made since
    it exists), the motion, the camera and the look."""
    camera = (plan.get("camera") or "").strip()
    who = (plan.get("who") or "").strip().rstrip(".")
    parts = [f"{who[0].upper()}{who[1:]}." if who else "", motion, f"Camera: {camera}" if camera else "",
             "One continuous shot, no cuts.", plan.get("look") or ""]
    return " ".join(x.strip() for x in parts if x and x.strip())


def _one_prompt(settings: Dict[str, Any]) -> bool:
    """Whether the render reads the take's one motion text (a single pass on
    the "take" prompt schedule) and not the note of each stretch."""
    return (settings.get("engine", "single_pass") == "single_pass"
            and settings.get("prompt_schedule", "take") != "stretches")


def take_prompt(plan: Dict[str, Any]) -> str:
    """What the video model is given for a single-pass take."""
    return _prompt(plan, _take_motion(plan))


def _segment_prompt(plan: Dict[str, Any], seg: Dict[str, Any]) -> str:
    # A clip's heading and the bridge points at its two ends are read with its note.
    directions = bridge_points.wording(plan.get("segments") or [], seg)
    if not directions:
        return _prompt(plan, seg["motion"])
    if bridge_points.hides_face(seg):
        # Who is in it describes the character from the front (the face, the shirt front); told
        # that, the video model turns a character seen from behind around to show it.
        plan = {**plan, "who": ""}
    return _prompt(plan, f"{(seg['motion'] or '').strip()} {directions}".strip())


# ── a singer for a whole song ────────────────────────────────────────────
#
# A song take is a clip-by-clip take with a song under it. The song lies under
# the take's timeline from ``offset_s`` (the song's time at the take's first
# frame), and each clip says whether it sings (``sing`` on its row). A singing
# clip is rendered by Wan 2.2 S2V from its picture and its stretch of the
# song's vocal: the stretch under it on the timeline (song_timeline). It
# carries on from the last frames of the clip before it (ref_motion, the
# conditioning a chained S2V pass gets from the frames before it) when that
# clip also sings and opens on the same picture file; otherwise it starts
# fresh from its picture, a cut. The face and outfit come from the picture
# every time, never from the clip before, so they cannot drift over the take.
# A singing clip is cut to exactly its stretch, so the song laid under the
# stitched take stays in step. A clip that does not sing is an ordinary clip.
#
# A take made from a song cuts it into stretches at breaths (song_cuts), one
# clip each, every clip singing; each row keeps its stretch length
# (``span_s``). A song put under an existing take changes no clip: each keeps
# its picture and its ordinary length until it is switched to sing.

SONG_MODEL = "wan22-s2v-14b"
SONG_CANVAS = (832, 480)
# The even length a song is split into before each cut moves into a breath.
# With SONG_CUT_REACH_S either side, a clip stays within the five passes
# (398 frames) the model's long_take allows.
SONG_CLIP_S = 21.0
SONG_CUT_REACH_S = 1.75
# Cuts fall on whole latent frames (4 frames at 16 fps), so every clip is a
# whole number of frames long and no rounding adds up over the take.
SONG_GRID_S = 0.25
SONG_AUDIO_EXT = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus"}
# The shortest stretch a song is cut into when a take has many pictures. A
# floor against empty and one-frame clips, not a measured quality limit.
SONG_MIN_CLIP_S = 1.0
# A singing clip followed by a different picture ends by travelling to it: the
# singer model takes no picture to land on, so the last SONG_TRAVEL_FRAMES of
# the clip are the ordinary model's, from the singing's last frame to the next
# picture, and the mouth does not follow the song there. 49 frames is 3 s at
# 16 fps: the length a Lightning clip of a walking figure rendered clean at
# 832x480 on 2026-12-22. Measured between two pictures the same day (640x352,
# a close framing to a wide one of the same figure): no cut, 320 frames for a
# 20 s song, but the change of picture happens within about half a second of
# the travel, as a morph; pictures that are close to each other are what makes
# it read as one walk. A clip keeps at least SONG_TRAVEL_MIN_SUNG sung frames
# or it does not travel. ``sing_travel`` False on a take turns it off.
SONG_TRAVEL_FRAMES = 49
SONG_TRAVEL_MIN_SUNG = 33
_S2V_PASS_FRAMES = 80  # comfyui_video_workflows.S2V_PASS_AUDIO_FRAMES

# ── a finished video brought in as a clip ─────────────────────────────────
#
# A row may hold a video the person already has instead of a clip to render
# (``own`` on the row): an intro with no singing, footage made elsewhere. It is
# conformed once to the take's size and frame rate, its first frame is the
# row's picture, and it is always ready. It lands on no picture, so the clip
# after it shares no frame with it.

OWN_VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".m4v"}
# A floor against one-frame clips and a ceiling against a film dropped in by
# mistake; neither is a quality limit.
OWN_MIN_FRAMES = 2
OWN_MAX_S = 600.0


def _row_own(seg: Dict[str, Any]) -> bool:
    return bool(seg.get("own"))


def _has_own(p: Dict[str, Any]) -> bool:
    return any(_row_own(seg) for seg in (p.get("plan") or {}).get("segments") or [])


def _row_length(seg: Dict[str, Any]) -> Optional[int]:
    """The frames a person set an ordinary clip to render (``clip_frames``), or None for the model's own length."""
    return int(seg["clip_frames"]) if seg.get("clip_frames") and not _row_own(seg) else None


def _has_length(p: Dict[str, Any]) -> bool:
    return any(_row_length(seg) for seg in (p.get("plan") or {}).get("segments") or [])


def _timed(p: Dict[str, Any]) -> bool:
    """Whether the take's clips differ in length or the video cuts between two of them, so its
    timeline is read clip by clip (song_timeline)."""
    return is_song(p) or _has_own(p) or _has_length(p) or any(_cuts([k]) for k in (p.get("plan") or {}).get("keyframes") or [])


def _length_on(model: str, asked: Optional[int], ordinary: int) -> int:
    """The frames an ordinary clip renders on ``model``: its set length held to
    what the model renders and to its frame grid (a take's model can change after
    a length was set), or the model's own clip."""
    if not asked or asked >= ordinary:
        return ordinary
    from backend.services.video_model_registry import snap_frames
    return min(max(snap_frames(model, asked), clip_length_limits(model)[0]), ordinary)


def clip_length_limits(model: str) -> Tuple[int, int]:
    """(shortest, longest) frames an ordinary clip can be set to on ``model``.
    The longest is the model's clip. The shortest is what the model declares
    (``long_take.clip_frames_min``, beside the render it was measured on),
    and half its clip for a model that declares none."""
    from backend.services.video_model_registry import model_capabilities, snap_frames
    caps = model_capabilities(model)
    longest = int(caps.get("max_frames") or 81)
    declared = (caps.get("long_take") or {}).get("clip_frames_min")
    shortest = int(declared) if declared else snap_frames(model, (longest + 1) // 2, up=True)
    return min(shortest, longest), longest


def clip_length_view(p: Dict[str, Any]) -> Dict[str, float]:
    """What a page offers for an ordinary clip's length, in seconds shown: {min_s, max_s, step_s}."""
    from backend.services.video_model_registry import snap_frames
    model, fps = _ordinary_model(p["settings"]), _take_fps(p)
    low, high = clip_length_limits(model)
    step = snap_frames(model, low + 1, up=True) - low
    return {"min_s": round((low - 1) / fps, 3), "max_s": round((high - 1) / fps, 3), "step_s": round(max(1, step) / fps, 3)}


def _set_clip_length(p: Dict[str, Any], seg: Dict[str, Any], seconds: Any) -> None:
    """Set how long an ordinary clip shows, in seconds, on the model's frame grid; the model's own length clears it."""
    from backend.services.video_model_registry import snap_frames
    model, fps = _ordinary_model(p["settings"]), _take_fps(p)
    low, high = clip_length_limits(model)
    try:
        frames = snap_frames(model, int(round(float(seconds) * fps)) + 1)
    except (TypeError, ValueError, OverflowError):
        raise LongShotError("span_s is a number of seconds") from None
    if not low <= frames <= high:
        raise LongShotError(f"A clip on this model runs from {(low - 1) / fps:g} to {(high - 1) / fps:g} seconds.")
    if frames == high:
        seg.pop("clip_frames", None)
    else:
        seg["clip_frames"] = frames


def _take_fps(p: Dict[str, Any]) -> int:
    return int((p.get("layout") or {}).get("fps") or _song_fps())


def bring_in_video(p: Dict[str, Any], src: str) -> Dict[str, Any]:
    """Copy ``src`` into the take as a clip: conformed to the take's size
    (filled and cropped, never stretched) and frame rate, without its sound,
    with its first and last frames saved as pictures. Answers the ``own``
    record of the row: {path, name, frames, first, last, source}, ``source``
    the video it came from, which keeps its own size and sound."""
    source = Path(src)
    if not source.is_file() or source.suffix.lower() not in OWN_VIDEO_EXT:
        raise LongShotError(f"not a video file: {source.name}")
    if _audio_seconds(str(source)) > OWN_MAX_S:
        raise LongShotError(f"{source.name} is longer than {OWN_MAX_S / 60:g} minutes; bring in a shorter video")
    pid, fps = p["id"], _take_fps(p)
    w, h = int(p["settings"]["width"]), int(p["settings"]["height"])
    stamp = time.time_ns()
    folder = project_dir(pid)
    (folder / "segments").mkdir(parents=True, exist_ok=True)
    (folder / "keyframes").mkdir(parents=True, exist_ok=True)
    out = folder / "segments" / f"own_{stamp}.mp4"
    _ffmpeg(["-i", str(source), "-map", "0:v:0", "-an",
             "-vf", f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1",
             "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", str(out)], "bringing in the video")
    frames = int(_probe(str(out))["frames"])
    if frames < OWN_MIN_FRAMES:
        out.unlink(missing_ok=True)
        raise LongShotError(f"{source.name} is too short to be a clip")
    first = folder / "keyframes" / f"k_own_{stamp}_first.png"
    last = folder / "keyframes" / f"k_own_{stamp}_last.png"
    _ffmpeg(["-i", str(out), "-frames:v", "1", str(first)], "reading the video's first frame")
    _ffmpeg(["-i", str(out), "-vf", f"select=eq(n\\,{frames - 1})", "-frames:v", "1", str(last)],
            "reading the video's last frame")
    return {"path": str(out), "name": source.name, "frames": frames, "first": str(first), "last": str(last), "source": str(source.resolve())}


def span_limits(p: Dict[str, Any]) -> Tuple[float, float]:
    """The shortest and longest stretch one singing clip covers, in seconds on
    the cut grid: SONG_MIN_CLIP_S up to what the singer model renders in one
    clip (its long_take ``max_frames``, less the two frames a render is asked over)."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
    entry = VIDEO_MODEL_REGISTRY.get(singer_model(p["settings"])) or {}
    most = int((entry.get("long_take") or {}).get("max_frames") or 81) - 2
    longest = math.floor(most / _take_fps(p) / SONG_GRID_S) * SONG_GRID_S
    return SONG_MIN_CLIP_S, max(SONG_MIN_CLIP_S, longest)


def is_song(project: Dict[str, Any]) -> bool:
    return bool((project.get("song") or {}).get("path"))


def _audio_seconds(path: str) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, timeout=60)
    try:
        return float(out.stdout.strip())
    except ValueError:
        raise LongShotError(f"could not read the length of {Path(path).name}") from None


def song_cuts(duration_s: float, spans: Optional[List[List[float]]] = None,
              count: Optional[int] = None) -> List[float]:
    """Where a song of ``duration_s`` is cut into clips: 0, the cuts, the end.
    The song makes one clip per SONG_CLIP_S, or ``count`` clips when that is
    given (a take with more pictures than the song makes clips). Each cut
    starts at an even split of the song and moves, within SONG_CUT_REACH_S and
    less than half a stretch, to the grid point farthest inside a gap between
    the sung ``spans`` ([start, end] seconds), so a clip starts in a breath."""
    grid = SONG_GRID_S
    end = math.ceil(float(duration_s) / grid - 1e-9) * grid
    n = max(1, int(count) if count else math.ceil(end / SONG_CLIP_S))
    if end / n < SONG_MIN_CLIP_S:
        raise LongShotError(f"a song of {float(duration_s):g} s sings over at most "
                            f"{max(1, int(end // SONG_MIN_CLIP_S))} clips; {n} were asked for")
    # Neighbouring cuts never cross: each stays within its own half of the stretches beside it.
    steps = max(0, min(int(SONG_CUT_REACH_S / grid), int((end / n / 2 - grid) / grid)))
    cuts = [0.0]
    for k in range(1, n):
        even = round(k * end / n / grid) * grid
        best, best_score = even, None
        for d in range(-steps, steps + 1):
            t = even + d * grid
            if spans:
                inside = [min(t - s, e - t) for s, e in spans if s <= t <= e]
                score = -max(inside) if inside else min(min(abs(t - s), abs(t - e)) for s, e in spans)
            else:
                score = 0.0
            # Ties keep the cut nearest the even split.
            key = (round(score, 3), -abs(d))
            if best_score is None or key > best_score:
                best, best_score = t, key
        cuts.append(round(best, 3))
    cuts.append(round(end, 3))
    return cuts


def _song_fps() -> int:
    from backend.services.video_model_registry import model_capabilities
    return int(model_capabilities(SONG_MODEL).get("native_fps") or 16)


def song_frames(voice: List[float], fps: int) -> int:
    """The frames of a clip that covers the stretch ``voice`` [start, end]."""
    return int(round((float(voice[1]) - float(voice[0])) * fps))


def _song_layout(cuts: List[float], fps: int) -> Dict[str, Any]:
    n = len(cuts) - 1
    longest = max(song_frames(cuts[i:i + 2], fps) for i in range(n))
    return {"segments": n, "keyframes": n, "frames_per_segment": longest, "fps": fps,
            "segment_s": round(cuts[-1] / n, 3), "total_frames": int(round(cuts[-1] * fps)),
            "total_s": cuts[-1]}


def _ordinary_model(settings: Dict[str, Any]) -> str:
    """The model a clip that does not sing renders on. A take made from a song
    records the singer model as its own, so its ordinary clips use the default."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
    model = settings.get("segment_model") or SEGMENT_MODEL
    return SEGMENT_MODEL if (VIDEO_MODEL_REGISTRY.get(model) or {}).get("type") == "wan_s2v" else model


def singer_model(settings: Dict[str, Any]) -> str:
    """The S2V build the take's singing clips render on: its ``singer_model``
    when that names a singer row, else SONG_MODEL."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
    asked = settings.get("singer_model")
    return asked if asked and (VIDEO_MODEL_REGISTRY.get(asked) or {}).get("type") == "wan_s2v" else SONG_MODEL


# Words in a note that say the singer or the camera travels. A singer model on a
# speed profile marked ``motion_lead_in`` holds the still's pose whatever the note
# says, so such a clip is started from a clip of the picture moving (lead_in_prompt).
_TRAVEL_WORDS = re.compile(
    r"\b(walk\w*|stride\w*|stroll\w*|wander\w*|step(s|ping)\b|march\w*|run(s|ning)?\b|jog\w*|danc\w*|"
    r"climb\w*|rid(e|es|ing)\b|approach\w*|advanc\w*|cross(es|ing)?\b|"
    r"(camera|shot|view)\s+(\w+\s+){0,3}(track\w*|follow\w*|mov\w*|pull\w*|push\w*|dolli\w*|dolly\w*|pan\w*|"
    r"cran\w*|circl\w*|orbit\w*|glid\w*|travel\w*|retreat\w*|back\w*))", re.I)


def lead_in_prompt(p: Dict[str, Any], seg: Dict[str, Any]) -> Optional[str]:
    """The text of the moving start a singing clip is given, or None when it
    needs none: the take's speed profile on its singer model is marked
    ``motion_lead_in`` and the clip's note says someone or the camera travels."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
    s = p["settings"]
    profiles = (VIDEO_MODEL_REGISTRY.get(singer_model(s)) or {}).get("speed_profiles") or {}
    if not (profiles.get(s.get("speed_profile") or "standard") or {}).get("motion_lead_in"):
        return None
    if not _TRAVEL_WORDS.search(seg.get("motion") or ""):
        return None
    return _segment_prompt(p["plan"], seg)


def _row_sings(seg: Dict[str, Any]) -> bool:
    # Rows of a song take made before clips could choose had a stretch and no switch: they all sang.
    return bool(seg["sing"]) if "sing" in seg else bool(seg.get("voice"))


def _row_span(seg: Dict[str, Any]) -> Optional[float]:
    if seg.get("span_s"):
        return float(seg["span_s"])
    voice = seg.get("voice")
    if "sing" not in seg and voice:
        return float(voice[1]) - float(voice[0])
    return None


def song_timeline(p: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Where each clip of a song take falls, one entry per clip:
    ``sing``; ``frames`` it renders; ``drop``, the frames the join takes off its
    start (1 after a clip that does not sing, which lands on this clip's
    picture; 0 after a singing clip); ``carries``, whether it carries on from
    the clip before; ``start_s``, where its first frame falls in the take; and
    ``voice``, [start, end] of the song under it, in song time.

    A clip that does not sing is the ordinary model's clip, or the shorter
    length a person set for it (``clip_frames``); one that sings is
    its row's stretch (``span_s``), or an ordinary clip's length when it has
    none. Clip i starts where clip i-1 started plus clip i-1's frames, less
    clip i's drop, so a dropped first frame lies under the frame it repeats."""
    plan, s = p["plan"], p["settings"]
    segs, keys = plan["segments"], plan["keyframes"]
    fps = _take_fps(p)
    ordinary = int(clip_layout(1, _ordinary_model(s))["frames_per_segment"])
    offset = float((p.get("song") or {}).get("offset_s") or 0.0)
    out, start, before = [], 0, None
    for i, seg in enumerate(segs):
        own = _row_own(seg)
        sing = not own and is_song(p) and _row_sings(seg)
        span = _row_span(seg)
        if own:
            frames = int(seg["own"]["frames"])
        elif sing:
            frames = int(round(span * fps)) if span else ordinary - 1
        else:
            frames = _length_on(_ordinary_model(s), _row_length(seg), ordinary)
        # ``travel``: frames at the end of a singing clip that go to the next picture, when that is another one.
        travel = 0
        if (sing and s.get("sing_travel", False) and i + 1 < len(keys) and keys[i + 1].get("path") != keys[i].get("path")
                and not _carries(keys[i + 1:i + 2]) and not _cuts(keys[i + 1:i + 2])
                and frames - SONG_TRAVEL_FRAMES + 2 >= SONG_TRAVEL_MIN_SUNG):
            travel = SONG_TRAVEL_FRAMES
            # One frame more: its last frame is the next clip's first, and the stretch of the song stays whole.
            frames += 1
        # ``free``: the clip lands on no picture, so the clip after it shares no frame with it.
        free = (sing and not travel) or own or _cuts(keys[i + 1:i + 2])
        drop = 0 if i == 0 or before["free"] else 1
        if before is not None:
            start += before["frames"] - drop
        same_picture = (before is not None and before["sing"] and i < len(keys)
                        and keys[i - 1].get("path") and keys[i - 1].get("path") == keys[i].get("path"))
        # A singing clip also carries on from a brought-in video when it opens on that video's last frame,
        # and from a singing clip that travelled to its picture.
        from_own = (before is not None and before["own"] and i < len(keys)
                    and keys[i].get("path") and keys[i].get("path") == (segs[i - 1].get("own") or {}).get("last"))
        carries = bool(sing and (same_picture or from_own or (before is not None and before["travel"])))
        # What the clip shows of the take: a clip that lands on the next picture ends on the next clip's first frame.
        shown = frames if free else frames - 1
        entry = {"sing": sing, "own": own, "free": free, "travel": travel, "frames": frames, "drop": drop,
                 "carries": carries, "start_s": round(start / fps, 3),
                 "voice": [round(offset + start / fps, 3), round(offset + (start + shown) / fps, 3)]}
        out.append(entry)
        before = entry
    return out


def _place_song(p: Dict[str, Any]) -> None:
    """Write a song take's timeline into it: each row's ``sing`` and
    ``voice``, each picture's time, the layout and the length. A take where no
    clip sings keeps the layout of an ordinary clip-by-clip take."""
    plan = p["plan"]
    song = p["song"]
    song.setdefault("offset_s", 0.0)
    for seg in plan["segments"]:
        if "sing" not in seg:
            span = _row_span(seg)
            seg["sing"] = _row_sings(seg)
            if span:
                seg["span_s"] = round(span, 3)
    line = song_timeline(p)
    if not line:
        return
    for seg, entry in zip(plan["segments"], line):
        seg["voice"] = entry["voice"]
    _place_line(p, line)


def _place_line(p: Dict[str, Any], line: List[Dict[str, Any]]) -> None:
    """Write each picture's time, the layout and the length from the take's timeline."""
    plan, n = p["plan"], len(line)
    fps = _take_fps(p)
    for k, entry in zip(plan["keyframes"], line):
        k["t"] = entry["start_s"]
    if not any(entry["sing"] or entry["own"] for entry in line) and not _has_length(p):
        layout = clip_layout(n, _ordinary_model(p["settings"]))
        p["layout"], p["duration_s"] = layout, round(layout["segments"] * layout["segment_s"], 3)
        return
    last = line[-1]
    total = int(round(last["start_s"] * fps)) + last["frames"]
    shown = total - (0 if last["free"] else 1)
    p["layout"] = {"segments": n, "keyframes": n, "frames_per_segment": max(e["frames"] for e in line), "fps": fps,
                   "segment_s": round(shown / fps / n, 3), "total_frames": total, "total_s": round(shown / fps, 3)}
    p["duration_s"] = round(shown / fps, 3)


def _fit_song_end(p: Dict[str, Any]) -> None:
    """Cut the song again under the singing clips at the end of a take that
    now runs past the song's end (a video brought in ahead of them moved them
    later), so the last one ends with the song. Only clips not made yet, in a
    take whose cuts nobody set by hand; when the clips cannot cover what is
    left of the song within span_limits, nothing changes."""
    song, segs = p["song"], p["plan"]["segments"]
    if song.get("cuts_by_hand"):
        return
    line = song_timeline(p)
    first = len(segs)
    while first and line[first - 1]["sing"] and not segs[first - 1].get("path"):
        first -= 1
    n = len(segs) - first
    end = float(song["duration_s"])
    if not n or line[-1]["voice"][1] <= end + 1e-6:
        return
    t0 = line[first]["voice"][0]
    shortest, longest = span_limits(p)
    left = math.floor((end - t0) / SONG_GRID_S + 1e-9) * SONG_GRID_S
    if left < n * shortest or left > n * longest:
        return
    sung = [[max(0.0, a - t0), b - t0] for a, b in song.get("sung") or [] if b > t0]
    cuts = song_cuts(left, sung, count=n)
    for seg, a, b in zip(segs[first:], cuts, cuts[1:]):
        seg["span_s"] = round(b - a, 3)
    _place(p)


def _place(p: Dict[str, Any]) -> None:
    """Settle the timeline of a take whose clips differ in length."""
    if not (p.get("plan") or {}).get("segments"):
        return
    if is_song(p):
        _place_song(p)
    elif _has_own(p) or _has_length(p):
        _place_line(p, song_timeline(p))


def song_view(p: Dict[str, Any]) -> Dict[str, Any]:
    """What a page shows of a take's song: its length, where it starts under
    the take, and the edges of the stretches under the clips, in song time."""
    song = p["song"]
    line = song_timeline(p) if (p.get("plan") or {}).get("segments") else []
    cuts = ([line[0]["voice"][0]] + [e["voice"][1] for e in line]) if line else song.get("cuts")
    return {"name": song.get("name"), "duration_s": song.get("duration_s"),
            "offset_s": float(song.get("offset_s") or 0.0), "cuts": cuts,
            "vocals_ready": bool(song.get("vocals")),
            "lyrics": song.get("lyrics") or None, "lyrics_from": song.get("lyrics_from") or None}


def _sing_canvas(settings: Dict[str, Any]) -> List[int]:
    """The size a singing clip renders at: the take's own when the singer
    model takes it (16:9, within its pixel area), else SONG_CANVAS, scaled to
    the take's size when the clips are joined."""
    from backend.services.video_model_registry import model_capabilities
    w, h = int(settings["width"]), int(settings["height"])
    area = int(model_capabilities(singer_model(settings)).get("max_pixel_area") or SONG_CANVAS[0] * SONG_CANVAS[1])
    if w * h <= area and abs(w / h - 16 / 9) < 0.05:
        return [w, h]
    return list(SONG_CANVAS)


def _check_can_sing(p: Dict[str, Any]) -> None:
    """Refuse switching a clip to sing where the singer model cannot render it."""
    from backend.services.film_talking_shots import lip_sync_problem
    from backend.services.video_model_registry import is_plan_installed
    w, h = int(p["settings"]["width"]), int(p["settings"]["height"])
    if abs(w / h - 16 / 9) >= 0.05:
        raise LongShotError("A clip sings in a 16:9 take only; this take has another frame shape.")
    model = singer_model(p["settings"])
    if not is_plan_installed(model):
        raise LongShotError(lip_sync_problem({"aspect_ratio": "16:9"}, model=model) or f"{model} is not installed")


def _song_mark(p: Dict[str, Any]) -> Optional[List[Any]]:
    """The song a stitch lays under the take, from where, and the words
    finish reads; None without one. A song without lyrics keeps the two-part
    mark stitches recorded before lyrics were part of it."""
    song = p.get("song") or {}
    if not song.get("path"):
        return None
    mark: List[Any] = [song["path"], float(song.get("offset_s") or 0.0)]
    if song.get("lyrics"):
        mark.append(hashlib.sha256(str(song["lyrics"]).encode("utf-8")).hexdigest()[:16])
    return mark


def song_prompt(plan: Dict[str, Any], seg: Dict[str, Any], *, fast: bool = False) -> str:
    """What S2V is given for one clip of a song take: the clip's own note and
    the take's look, around the singing, via the shared lip-sync prompt builder."""
    from backend.services.film_talking_shots import lip_sync_prompt
    # The singer model takes the face from its picture on every pass, so the words stay on the singing.
    scene = _segment_prompt({**plan, "who": ""}, seg).strip().rstrip(".")
    return lip_sync_prompt(scene, mode="sing", fast=fast)


def _ensure_song_vocals(pid: str, held) -> None:
    """Split the song's vocal once and, in a take cut from the song whose
    clips are not made yet, move the cuts into the breaths between sung
    lines. The vocal is what the mouth follows; the band would make it sing
    the instruments. Clips that exist are never cut again."""
    p = held()
    song = p["song"]
    if song.get("vocals") and Path(song["vocals"]).is_file():
        return
    held_song = song.get("path")
    _set_phase(pid, "vocals")
    from backend.services.gpu_resource_policy import gpu_session_when_free
    from backend.services.job_types import JobKind
    from backend.services.music_video_performance import read_mono, vocal_activity
    from backend.services.vocal_separation.runner import separate_vocals
    out = project_dir(pid) / "song" / "stems"
    with gpu_session_when_free(JobKind.VIDEO_RENDER, f"long_shot_{pid}_vocals", wait_s=1800, evict_ollama=True,
                               free_comfyui=True, vram_estimate_mb=3000, cross_process=True,
                               slot_id=f"video_render:long_shot_{pid}_vocals", lease_seconds=900):
        result = separate_vocals(str(Path(song["path"]).resolve()), str(out.resolve()))
    spans = vocal_activity(read_mono(result["vocals_path"]))
    with _locked(pid):
        p = held()
        song = p["song"]
        if song.get("path") != held_song:
            return  # the song was replaced while its vocal was split; the next run splits the new one
        song.update(vocals=result["vocals_path"], separator=result.get("separator"), sung=spans)
        segs = p["plan"]["segments"]
        _place_song(p)
        # Only a take cut from this song, still singing every stretch from its start, with no clip made yet.
        cut_for = song.get("cuts") or []
        if (len(cut_for) - 1 == len(segs) and not float(song.get("offset_s") or 0)
                and not song.get("cuts_by_hand")
                and all(seg.get("sing") and seg.get("span_s") for seg in segs)
                and not any(seg.get("path") for seg in segs)):
            cuts = song_cuts(song["duration_s"], spans, count=len(segs))
            song["cuts"] = cuts
            for i, seg in enumerate(segs):
                seg["span_s"] = round(cuts[i + 1] - cuts[i], 3)
        _settle_clips(p)
        save(p)


def _checked_lyrics(lyrics: Optional[str], lyrics_from: str) -> Optional[str]:
    """Lyrics as a take keeps them (trimmed; None stays None), or a refusal."""
    if lyrics is None:
        return None
    from backend.services.music_video_lyrics import MAX_LYRICS_CHARS, lyric_words
    if lyrics_from not in ("pasted", "record"):
        raise LongShotError("lyrics_from is 'pasted' or 'record'")
    lyrics = str(lyrics).strip()
    if len(lyrics) > MAX_LYRICS_CHARS:
        raise LongShotError(f"Lyrics run to {MAX_LYRICS_CHARS:,} characters at most.")
    if lyrics and not lyric_words(lyrics):
        raise LongShotError("Those lyrics hold no words to sing.")
    return lyrics


def set_song(project_id: str, song: Optional[str] = None, offset_s: Optional[float] = None,
             *, sing: Optional[str] = None, lyrics: Optional[str] = None,
             lyrics_from: str = "pasted") -> Dict[str, Any]:
    """Put ``song`` (an audio file) under a clip-by-clip take, or replace the
    one it has, with the song's ``offset_s`` at the take's first frame (0 when
    a song is given without one). Without ``song`` only the offset of the
    song it has changes. ``sing`` may be "all" (every non-video clip sings) or
    "none" (default: no clip sings until switched on). A replaced song keeps
    each clip's switch and length unless ``sing`` is passed. ``lyrics`` are the
    song's written words, kept with it (``lyrics_from`` says whether they were
    "pasted" or read from the song's library "record"): None leaves them as
    they are, "" clears them, and a replaced song starts without any unless
    the call carries them."""
    with _locked(project_id):
        p = current(project_id)
        if p.get("status") == "running":
            raise LongShotError(_stage_running_error(p))
        if not is_clips(p) or not p.get("plan"):
            raise LongShotError("A song goes under a take made clip by clip from its pictures.")
        if not song and not is_song(p):
            raise LongShotError("This take has no song yet; give one.")
        if sing not in (None, "all", "none"):
            raise LongShotError("sing is 'all' or 'none'")
        if sing == "all":
            _check_can_sing(p)
        lyrics = _checked_lyrics(lyrics, lyrics_from)
        history.remember_render(p, p["updated_at"])
        history.record(p)
        if p.get("finish") and "song" not in p["finish"]:
            # The song the last stitch was laid with, so a change makes it out of date.
            p["finish"]["song"] = _song_mark(p)
        if is_song(p):
            _place_song(p)  # rows from before the switch keep their stretches
        if song:
            if not Path(song).is_file() or Path(song).suffix.lower() not in SONG_AUDIO_EXT:
                raise LongShotError(f"not a song file: {Path(song).name}")
            seconds = _audio_seconds(song)
            folder = project_dir(project_id) / "song"
            folder.mkdir(parents=True, exist_ok=True)
            # A new name each time, so the clips made from the song before know it changed.
            kept = folder / f"song_{time.time_ns()}{Path(song).suffix.lower()}"
            shutil.copyfile(song, kept)
            if not is_song(p):
                for seg in p["plan"]["segments"]:
                    seg["sing"] = (sing == "all") and not _row_own(seg)
                    seg.pop("span_s", None)
            elif sing is not None:
                for seg in p["plan"]["segments"]:
                    if not _row_own(seg):
                        seg["sing"] = (sing == "all")
            p["song"] = {"path": str(kept), "name": Path(song).name, "duration_s": round(seconds, 3),
                         "cuts": None, "vocals": None, "offset_s": 0.0,
                         "lyrics": None, "lyrics_from": None}
        if song or offset_s is not None:
            offset = float(offset_s or 0.0)
            if not math.isfinite(offset) or not 0 <= offset < float(p["song"]["duration_s"]):
                raise LongShotError(f"offset_s runs from 0 to the song's length, {p['song']['duration_s']:g} s")
            p["song"]["offset_s"] = round(offset, 3)
        if lyrics is not None:
            p["song"]["lyrics"] = lyrics or None
            p["song"]["lyrics_from"] = lyrics_from if lyrics else None
        _settle_clips(p)
        return save(p)


def remove_song(project_id: str) -> Dict[str, Any]:
    """Take the song from under a take: every clip is an ordinary clip again.
    The song's file stays in the take's folder, for undo and earlier renders."""
    with _locked(project_id):
        p = current(project_id)
        if p.get("status") == "running":
            raise LongShotError(f"the {p.get('stage')} stage is running")
        if not is_song(p):
            raise LongShotError("This take has no song.")
        history.remember_render(p, p["updated_at"])
        history.record(p)
        if p.get("finish") and "song" not in p["finish"]:
            p["finish"]["song"] = _song_mark(p)
        p["song"] = None
        # A take made from a song recorded the singer model as its own.
        p["settings"]["segment_model"] = _ordinary_model(p["settings"])
        for seg in (p.get("plan") or {}).get("segments") or []:
            for key in ("sing", "voice", "span_s"):
                seg.pop(key, None)
        plan = p["plan"]
        layout = clip_layout(len(plan["segments"]), _ordinary_model(p["settings"]))
        p["layout"], p["duration_s"] = layout, round(layout["segments"] * layout["segment_s"], 3)
        for i, k in enumerate(plan["keyframes"]):
            k["t"] = round(i * layout["segment_s"], 2)
        _settle_clips(p)
        return save(p)


# A take's cue track and what it was made from are kept in this folder of the take.
MOUTH_DIR = "mouth"
# A sung span this close to the take's first or last frame is still read, so
# a word that starts just before the take or ends just after it shapes the mouth.
CUE_SPAN_MARGIN_S = 1.0


def song_cues(project_id: str, *, refresh: bool = False, split: bool = False,
              frames: Optional[int] = None, fps: Optional[float] = None) -> Dict[str, Any]:
    """The mouth-shape cue track (``mouth_cues/1``) of the take's own frames,
    from the song under it: one shape per frame, with the words they came from.
    ``{"cues": None, "reason": <sentence>}`` when it cannot be made.

    The take's lyrics are placed on the sung spans under its frames (the words
    heard there, when it has no lyrics or they do not match), timed letter by
    letter, and read as phonemes. Without the letter aligner the heard words
    keep their looser times and the track says ``timing: "loose"``.

    The track is kept in the take's ``mouth`` folder as ``cues_<key>.json``,
    beside the lines (``letters_<key>.json``) and phonemes
    (``phonemes_<key>.json``) it was made from. The key covers the vocal, the
    lyrics, the song's offset, the frame count and rate and the timing rules,
    not which models were installed: ``refresh`` makes it again after the
    aligner or the phoneme package arrives. Nothing is written to the take.

    The vocal must be split already; ``split`` splits it here first, which
    takes the GPU.

    ``frames`` and ``fps``, when given, are the video the cues are for, in
    place of the finished video's or the layout's: a finish asks for the video
    it is making, which may hold fewer clips than the take.
    """
    from backend.services import mouth_pass, music_video_lyrics
    from backend.services.music_video_performance import read_mono

    p = load(project_id)
    if not is_song(p):
        raise LongShotError("This take has no song.")
    if not (p["song"].get("vocals") and Path(p["song"]["vocals"]).is_file()):
        if not split:
            raise LongShotError("The song's vocal is not split yet; it is split when a singing clip renders "
                                "or the take is finished with a mouth pass.")
        _ensure_song_vocals(project_id, lambda: load(project_id))
        p = load(project_id)
    song = p["song"]
    vocals = song["vocals"]
    asked_frames, asked_fps = frames, fps
    fps, frames = float(p["layout"]["fps"]), int(p["layout"]["total_frames"])
    if (asked_frames is None or asked_fps is None) and p.get("final_path") and Path(p["final_path"]).is_file():
        made = _probe(p["final_path"])
        fps, frames = made["fps"], made["frames"]
    if asked_frames is not None:
        frames = int(asked_frames)
    if asked_fps is not None:
        fps = float(asked_fps)
    t0 = float(song.get("offset_s") or 0.0)
    t1 = t0 + frames / fps
    lyrics = song.get("lyrics") or ""

    mark = json.dumps([_file_sha256(vocals), lyrics, t0, frames, fps, mouth_pass.CUE_RULES_VERSION])
    key = hashlib.sha256(mark.encode("utf-8")).hexdigest()[:16]
    folder = project_dir(project_id) / MOUTH_DIR
    kept = folder / f"cues_{key}.json"
    if not refresh and kept.is_file():
        try:
            return json.loads(kept.read_text(encoding="utf-8"))
        except ValueError:
            pass  # a half-written file is made again

    spans = [[float(a), float(b)] for a, b in song.get("sung") or []
             if float(b) > t0 - CUE_SPAN_MARGIN_S and float(a) < t1 + CUE_SPAN_MARGIN_S]
    nothing = {"cues": None, "reason": "Nothing is sung under this take."}
    if not spans:
        return nothing
    heard = music_video_lyrics.transcribe(vocals, spans)
    if heard is None:
        return {"cues": None, "reason": "No speech model is installed, so the words cannot be placed on the song."}
    rows = music_video_lyrics.lines_in_spans(lyrics, heard["words"], spans)
    if not rows:
        return nothing
    aligned = music_video_lyrics.letter_times(vocals, [[*row["span"], row["text"]] for row in rows])
    if aligned is not None and len(aligned.get("lines") or []) == len(rows):
        timing = "aligner"
        lines = [{**line, "source": row["source"]} for line, row in zip(aligned["lines"], rows)]
    else:
        # The heard words on their own times, each in the span lines_in_spans read it in.
        timing = "loose"
        lines = []
        for row in rows:
            a, b = row["span"]
            said = [[str(w[2]), float(w[0]), float(w[1])] for w in heard["words"]
                    if a <= (float(w[0]) + float(w[1])) / 2.0 < b and any(ch.isalnum() for ch in str(w[2]))]
            lines.append({"span": row["span"], "text": " ".join(w[0] for w in said), "source": "heard", "words": said})
    phones = mouth_pass.phonemes([line["text"] for line in lines])
    cues = mouth_pass.cue_track(read_mono(vocals, mouth_pass.LOUD_RATE), lines, phones,
                                t0=t0, t1=t1, fps=fps, timing=timing)

    folder.mkdir(parents=True, exist_ok=True)
    for name, held in (("letters", {"lines": lines}), ("phonemes", phones), ("cues", cues)):
        tmp = folder / f"{name}_{key}.json.tmp"
        tmp.write_text(json.dumps(held), encoding="utf-8")
        tmp.replace(folder / f"{name}_{key}.json")
    return cues


# ── the mouth pass: which clips ──────────────────────────────────────────

# The shortest face, as the height of its box in the video's own pixels, whose
# mouth is painted. Provisional: the one face measured is 129 px tall with a
# mouth 34 px wide, and half that leaves 17 px for ten shapes to differ in.
MOUTH_MIN_FACE_PX = 64
# The fewest sung frames under a clip that are worth a pass: two lip closures'
# worth. Provisional, not measured.
MOUTH_MIN_SUNG_FRAMES = 4
_MOUTH_SETTINGS = ("auto", "on", "off")


def mouth_setting(p: Mapping[str, Any]) -> str:
    """Whether the take's finish paints mouths: "auto" (the facts and the
    decision choose, clip by clip), "on" or "off".

    This is an internal value, not a switch for a person: it is not among the
    default settings and update_plan does not store it, so neither the page
    nor the API can write it. Only the command line and tests set it, on a
    take in memory. A person's own instruction is to arrive through the chat
    control, which is not built yet."""
    value = (p.get("settings") or {}).get("mouth_pass", "auto")
    return value if value in _MOUTH_SETTINGS else "auto"


def _mouth_could_apply(p: Dict[str, Any]) -> bool:
    """Whether a finish of this take could paint a mouth at all: it has a
    song, the mouth setting is not off, and one of the clips a finish would
    join neither sings by itself nor is a brought-in video."""
    if not is_song(p) or mouth_setting(p) == "off":
        return False
    segs = (p.get("plan") or {}).get("segments") or []
    return any(not seg.get("sing") and not _row_own(seg) for seg in segs[:len(_ready_run(p))])


def mouth_facts(line: Sequence[Mapping[str, Any]], seams: Sequence[int], total: int,
                track: Optional[Mapping[str, Any]], cues: Optional[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """What is known of each clip of a joined video before anyone is asked
    whether its mouth should sing, one row per clip.

    ``line`` is the take's song_timeline, ``seams`` the frame each later clip
    starts on and ``total`` the video's frame count; ``track`` is its face
    track and ``cues`` its cue track, either of which may be missing.

    A row: ``clip`` (from 1), ``frames`` [first, end), ``sings`` (the singer
    model made it), ``own`` (a video that was brought in), ``face_share`` (the
    share of its frames with a face), ``face_px`` (the median height of the
    face's box, None with no face), ``sung_frames`` (its frames whose cue is a
    sung shape, None without a cue track) and ``timing`` (how the words were
    timed, None without a cue track)."""
    faces = list((track or {}).get("frames") or [])
    shapes = None if not cues or cues.get("frames") is None else list(cues["frames"])
    timing = ((cues or {}).get("words") or {}).get("timing") if shapes is not None else None
    bounds = [0, *(int(x) for x in seams), int(total)]
    rows = []
    for n, entry in enumerate(line):
        if n + 1 >= len(bounds):
            break
        first, end = bounds[n], bounds[n + 1]
        seen = [f for f in faces[first:end] if f]
        heights = sorted(float(f["box"][3]) - float(f["box"][1]) for f in seen)
        face_px = None
        if heights:
            mid = len(heights) // 2
            face_px = heights[mid] if len(heights) % 2 else (heights[mid - 1] + heights[mid]) / 2.0
        rows.append({
            "clip": n + 1, "frames": [first, end],
            "sings": bool(entry.get("sing")), "own": bool(entry.get("own")),
            "face_share": round(len(seen) / max(1, end - first), 3),
            "face_px": face_px,
            "sung_frames": (None if shapes is None
                            else sum(1 for shape in shapes[first:end] if shape not in ("REST", "BREATH"))),
            "timing": timing,
        })
    return rows


def mouth_rule(facts: Mapping[str, Any]) -> Tuple[str, str]:
    """Whether a clip's mouth is painted, going by its facts alone:
    ("sing" or "leave", the reason as a sentence). The first reason to leave
    that applies is the one given."""
    from backend.services.lip_sync_score import MIN_FACE_SHARE

    if facts.get("sings"):
        return "leave", "This clip already sings through the singer model."
    if facts.get("own"):
        return "leave", "This clip is a video that was brought in."
    face_px = facts.get("face_px")
    if face_px is None or float(facts.get("face_share") or 0.0) < MIN_FACE_SHARE:
        return "leave", "No face was found in most of this clip."
    if face_px < MOUTH_MIN_FACE_PX:
        return "leave", f"The face is too small for mouth shapes to read ({int(round(face_px))} px tall)."
    if (facts.get("sung_frames") or 0) < MOUTH_MIN_SUNG_FRAMES:
        return "leave", "No words are sung under this clip."
    if facts.get("timing") == "loose":
        # Loose times sit about 0.3 s off at line starts, which puts shapes visibly off the voice.
        return "leave", ("The words could not be timed closely: the letter aligner file (wav2vec2-large-english) "
                         "is not installed. Install it from Manage Video Models.")
    return "sing", "A face is in view and words are sung under this clip."


def _mouth_clip_text(plan: Mapping[str, Any], seg: Optional[Mapping[str, Any]]) -> str:
    """What a clip says of itself, as the decision reads it; empty when
    neither the clip nor the take's camera and look say anything."""
    if not seg or not any(str(x or "").strip() for x in (seg.get("motion"), plan.get("camera"), plan.get("look"))):
        return ""
    return _segment_prompt({**plan, "who": ""}, {**seg, "motion": seg.get("motion") or ""})[:600]


def decide_mouth(p: Dict[str, Any], facts: Sequence[Dict[str, Any]], *, run: str = "interactive") -> List[Dict[str, Any]]:
    """Each clip's facts with the answer added: ``choice`` ("sing" or
    "leave"), ``by`` and ``reason``, and ``asked`` where the question was put.

    ``by`` is "facts" where the rule leaves the clip, whatever the setting;
    "person" where the take's mouth setting is on or off; "model" where the
    declared decision mouth_pass_clip answered from a model; and "rule" where
    the rule's own answer stood (the decision is off or could not be asked, or
    the clip has no description to read)."""
    from backend.services import nl_control_plane

    setting = mouth_setting(p)
    plan = p.get("plan") or {}
    segs = plan.get("segments") or []
    rows = []
    for fact in facts:
        row = dict(fact)
        choice, reason = mouth_rule(fact)
        if setting == "off":
            row.update(choice="leave", by="person", reason="The mouth pass is turned off for this take.")
        elif choice == "leave":
            row.update(choice="leave", by="facts", reason=reason)
        elif setting == "on":
            row.update(choice="sing", by="person", reason=reason)
        else:
            n = int(fact["clip"]) - 1
            text = _mouth_clip_text(plan, segs[n] if 0 <= n < len(segs) else None)
            row.update(choice="sing", by="rule", reason=reason)
            if text:
                got = nl_control_plane.decide("mouth_pass_clip", {"clip_text": text}, fallback="sing", run=run)
                row["asked"] = {"source": got.source, "reason": got.reason, "model": got.model}
                if got.answer in ("sing", "leave"):
                    row["choice"] = got.answer
                if got.source == "llm":
                    row["by"] = "model"
                if row["choice"] == "leave":
                    row["reason"] = "Going by the clip's description, the person in view is not the one singing."
        rows.append(row)
    return rows


def _ffmpeg(args: List[str], what: str) -> None:
    proc = subprocess.run(["ffmpeg", "-y", "-v", "error", *args], capture_output=True, text=True, timeout=900)
    if proc.returncode != 0:
        raise LongShotError(f"{what} failed: {(proc.stderr or '').strip()[-300:]}")


LEAD_IN_CACHE_DIR = "_lead_in_cache"


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _lead_in_cache_path(*, model: str, speed_profile: Optional[str], prompt: str,
                        frames: int, fps: int, width: int, height: int, seed: int,
                        image_path: str, adapters: Dict[str, Any]) -> Path:
    """Content-addressed cache path for a singing clip's motion lead-in video.
    Hashes the start picture's bytes (not its path) so preview forks and other
    takes sharing the same picture, prompt, size, model, speed and seed reuse
    the lead-in instead of re-rendering it."""
    payload = {
        "v": 1,
        "model": model,
        "speed": speed_profile or "standard",
        "prompt": prompt,
        "frames": int(frames),
        "fps": int(fps),
        "width": int(width),
        "height": int(height),
        "seed": int(seed),
        "image_sha256": _file_sha256(image_path),
        "adapters": adapters,
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:32]
    return root_dir() / LEAD_IN_CACHE_DIR / f"{digest}.mp4"


def _usable_cached_lead_in(path: Path, expected_frames: int) -> bool:
    if not path.is_file() or path.stat().st_size == 0:
        return False
    try:
        return _probe(str(path))["frames"] >= expected_frames
    except Exception:
        return False


def _save_cached_lead_in(src: str, dest: Path) -> None:
    tmp = None
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.stem}_{time.time_ns()}.tmp.mp4")
        shutil.copyfile(src, tmp)
        os.replace(tmp, dest)
    except OSError as e:
        logger.warning("long_shot: could not cache lead-in %s: %s", dest.name, e)
        if tmp and tmp.exists():
            tmp.unlink(missing_ok=True)


def _render_song_clip(p: Dict[str, Any], seg: Dict[str, Any], inputs: Dict[str, Any], *, on_phase,
                      should_stop) -> str:
    """One clip of a song take via the shared lip-sync pipeline: S2V from the
    clip's picture and its stretch of the vocal (with pre-roll on fresh starts,
    Lightning mouth direction, PERFORMANCE_NEGATIVE, and optional lip-sync
    score trim/retry), carried on from the clip before when there is one, then
    cut to exactly the stretch's frames."""
    from backend.services.film_talking_shots import (
        PREROLL_S, lip_sync_negative, render_scored_s2v_clip,
    )
    pid = p["id"]
    fps = int(p["layout"]["fps"])
    travel = int(inputs.get("travel") or 0)
    # A clip that travels sings up to the frame the travel starts from; that frame is shared.
    whole = int(inputs.get("frames") or song_frames(inputs["voice"], fps))
    frames = whole - travel + 1 if travel else whole
    work = project_dir(pid) / "song" / "work"
    work.mkdir(parents=True, exist_ok=True)
    stamp = time.time_ns()
    carried = inputs.get("after")
    resolved_speed = _speed_profile(inputs["model"], p["settings"].get("speed_profile"))
    if not carried and inputs.get("lead_in") and resolved_speed:
        # The picture set moving on the ordinary model; the singer carries on from it and the lead-in is not kept.
        from backend.services import video_adapter_choices
        ordinary = _ordinary_model(p["settings"])
        lead_frames = int(clip_layout(1, ordinary)["frames_per_segment"])
        lead_speed = _speed_profile(ordinary, p["settings"].get("speed_profile"))
        cached_lead = _lead_in_cache_path(
            model=ordinary, speed_profile=lead_speed, prompt=inputs["lead_in"],
            frames=lead_frames, fps=fps, width=int(inputs["width"]), height=int(inputs["height"]),
            seed=int(inputs["seed"]), image_path=inputs["start"],
            adapters=video_adapter_choices.effective(p["settings"], ordinary),
        )
        if _usable_cached_lead_in(cached_lead, lead_frames):
            logger.info("long_shot %s: reusing cached lead-in %s", pid, cached_lead.name)
            carried = str(cached_lead)
        else:
            carried = _render_clip(
                model=ordinary, prompt=inputs["lead_in"], frames=lead_frames,
                pinned=[{"path": inputs["start"], "frame": 0}],
                settings={**p["settings"], "fps": fps, "width": inputs["width"], "height": inputs["height"]},
                seed=inputs["seed"], out_dir=work, owner=pid, label=f"lead_{seg['id']}", interpolation=1,
                on_phase=on_phase, should_stop=should_stop)
            _save_cached_lead_in(carried, cached_lead)
    motion_guide = None
    if carried:
        before = _probe(carried)["frames"]
        tail = work / f"motion_{seg['id']}_{stamp}.mp4"
        w, h = int(inputs["width"]), int(inputs["height"])
        pace = _lead_in_pace(inputs.get("lead_in_pace", 1.0)) if not inputs.get("after") and inputs.get("lead_in") else 1.0
        if pace < 1.0:
            src_frames = min(before, math.ceil(73 * pace) + 2)
            start_n = max(0, before - src_frames)
            vf = (f"select=gte(n\\,{start_n}),setpts=(N/{fps}/TB)/{pace:.6f},"
                  f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,"
                  f"scale={w}:{h}")
            _ffmpeg(["-i", carried, "-vf", vf, "-frames:v", "73",
                     "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", str(tail)],
                    "slowing the lead-in motion guide")
        else:
            _ffmpeg(["-i", carried, "-vf", f"select=gte(n\\,{max(0, before - 73)}),setpts=N/{fps}/TB,scale={w}:{h}",
                     "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", str(tail)],
                    "taking the clip before's end")
        motion_guide = {"kind": "motion", "path": str(tail)}

    # Fresh-start clips use PREROLL_S (0.5 s) to skip S2V's unstable opening frames;
    # carried clips attach straight to the preceding motion with no pre-roll.
    preroll_s = 0.0 if motion_guide else PREROLL_S
    check = bool(p["settings"].get("lip_sync_check"))
    neg = lip_sync_negative("sing")

    def _attempt(asked_frames: int, guide_wav: str, try_seed: int, attempt_idx: int) -> str:
        guides = [{"kind": "audio", "path": guide_wav, "frame_idx": 0, "seek_s": 0.0, "duration_s": 0.0}]
        if motion_guide:
            guides.append(motion_guide)
        return _render_clip(
            model=inputs["model"], prompt=inputs["prompt"], frames=asked_frames, pinned=[], image=inputs["start"],
            guides=guides, negative_prompt=neg,
            settings={**p["settings"], "fps": fps, "width": inputs["width"], "height": inputs["height"]},
            seed=try_seed, out_dir=work, owner=pid,
            label=f"song_{seg['id']}" + (f"_t{attempt_idx}" if attempt_idx else ""),
            interpolation=1, on_phase=on_phase, should_stop=should_stop)

    rendered, trim_start_s, record = render_scored_s2v_clip(
        vocals_path=str(p["song"]["vocals"]),
        seek_s=float(inputs["voice"][0]),
        target_frames=frames,
        fps=fps,
        model=inputs["model"],
        speed_profile=resolved_speed,
        seed=int(inputs["seed"]),
        work_dir=work,
        label=f"{seg['id']}_{stamp}",
        preroll_s=preroll_s,
        check=check,
        max_tries=p["settings"].get("lip_sync_max_tries"),
        render_attempt=_attempt,
        should_stop=should_stop,
    )
    seg["lip_sync"] = record
    trim_frames = int(round(trim_start_s * fps))
    got = _probe(rendered)["frames"]
    if got < frames:
        raise LongShotError(f"the render came back {got} frames long; the clip needs {frames}")
    # Clamp trim so we always keep at least ``frames`` frames.
    trim_frames = min(trim_frames, max(0, got - frames))
    vf_trim = ["-vf", f"select=gte(n\\,{trim_frames}),setpts=N/{fps}/TB"] if trim_frames > 0 else []
    out = project_dir(pid) / "segments" / f"clip_{seg['id']}_{time.time_ns()}.mp4"
    if not travel:
        _ffmpeg(["-i", rendered, *vf_trim, "-frames:v", str(frames), "-an", "-c:v", "libx264", "-crf", "14",
                 "-pix_fmt", "yuv420p", str(out)], "cutting the clip to its stretch")
        return str(out)
    sung = work / f"sung_{seg['id']}_{stamp}.mp4"
    _ffmpeg(["-i", rendered, *vf_trim, "-frames:v", str(frames), "-an", "-c:v", "libx264", "-crf", "14",
             "-pix_fmt", "yuv420p", str(sung)], "cutting the clip to its stretch")
    leaves = work / f"leaves_{seg['id']}_{stamp}.png"
    _ffmpeg(["-i", str(sung), "-vf", f"select=eq(n\\,{frames - 1})", "-frames:v", "1", str(leaves)],
            "reading the frame the travel starts from")
    ordinary = _ordinary_model(p["settings"])
    moved = _render_clip(
        model=ordinary, prompt=inputs.get("travel_prompt") or inputs["prompt"], frames=travel,
        pinned=[{"path": str(leaves), "frame": 0}, {"path": inputs["end"], "frame": travel - 1}],
        settings={**p["settings"], "fps": fps, "width": inputs["width"], "height": inputs["height"]},
        seed=inputs["seed"], out_dir=work, owner=pid, label=f"travel_{seg['id']}", interpolation=1,
        on_phase=on_phase, should_stop=should_stop)
    w, h = int(inputs["width"]), int(inputs["height"])
    _ffmpeg(["-i", str(sung), "-i", moved, "-filter_complex",
             f"[0:v]scale={w}:{h},setsar=1,fps={fps}[a];"
             f"[1:v]trim=start_frame=1,setpts=PTS-STARTPTS,scale={w}:{h},setsar=1,fps={fps}[b];[a][b]concat=n=2:v=1[v]",
             "-map", "[v]", "-frames:v", str(whole), "-an", "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p",
             str(out)], "joining the singing to its travel")
    if _probe(str(out))["frames"] != whole:
        raise LongShotError(f"the clip came out {_probe(str(out))['frames']} frames long; it needs {whole}")
    return str(out)


def _lay_song(p: Dict[str, Any], video: str) -> str:
    """The stitched take with the song under it, the song's ``offset_s`` at
    the take's first frame, as long as the picture is (silence after a song
    that ends first)."""
    out = str(Path(video).with_name(Path(video).stem + "_song.mp4"))
    offset = float(p["song"].get("offset_s") or 0.0)
    _ffmpeg(["-i", video, "-ss", f"{offset:.3f}", "-i", p["song"]["path"], "-map", "0:v:0", "-map", "1:a:0",
             "-c:v", "copy", "-af", "apad", "-c:a", "aac", "-b:a", "256k", "-shortest", "-movflags", "+faststart",
             out], "laying the song")
    return out


# ── clip by clip: what a clip was made from ──────────────────────────────
#
# A clip-by-clip take never marks its clips out of date by hand. Each stored
# clip records what it was rendered from (made_from); its state is that record
# against what it would be rendered from now. So only a change to a clip's own
# pictures, text or pixels sends it back, and undoing the change brings it back.

CLIP_ONLY_REFUSAL = "This take is made clip by clip; that setting belongs to the smooth render."


def _carries(rows: Sequence[Mapping[str, Any]]) -> bool:
    """Whether the one picture in ``rows`` is the last frame of the clip before it."""
    return bool(rows) and rows[0].get("source") == "carry"


def _cuts(rows: Sequence[Mapping[str, Any]]) -> bool:
    """Whether the one picture in ``rows`` opens a new shot: the clip before it runs free and the video cuts."""
    return bool(rows) and bool(rows[0].get("cut"))


def _runs_free(plan: Dict[str, Any], i: int) -> bool:
    """Whether clip ``i`` lands on no next picture: the last clip, or one the next carries on from or cuts away from."""
    after = plan["keyframes"][i + 1:i + 2]
    return not after or _carries(after) or _cuts(after)


def _carry_current(p: Dict[str, Any], i: int) -> bool:
    """Whether carried picture ``i`` is there and was taken from the clip that is now before it."""
    k, before = p["plan"]["keyframes"][i], p["plan"]["segments"][i - 1]
    return bool(k.get("status") == "done" and k.get("path") and Path(k["path"]).is_file()
                and k.get("carried_from") == before.get("path") and clip_state(p, i - 1) == "ready")


def _waits_on_carried(p: Dict[str, Any], i: int) -> Optional[int]:
    """The carried picture that picture ``i``, still to be drawn, is made from
    when that one is not taken from its clip yet; else None."""
    keys = p["plan"]["keyframes"]
    k, j = keys[i], _built_from(p["plan"], i)
    if j is None or not _carries([keys[j]]) or _carry_current(p, j):
        return None
    return None if k.get("status") == "done" and k.get("path") and Path(k["path"]).exists() else j


def clip_line(p: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """The take's timeline when its clips differ in length, else None. It walks the
    whole take, so a caller asking about every clip builds it once and hands it on
    as ``line`` (clip_state, clip_inputs, next_make)."""
    return song_timeline(p) if _timed(p) else None


def clip_inputs(p: Dict[str, Any], i: int, line: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Everything clip ``i`` is rendered from: its opening picture, the picture
    it lands on (None for a clip the next one carries on from, and for the last
    clip, which runs free unless it was made again to keep the face: see
    _hold_the_end), its text, the video size,
    model, speed, LoRAs and seed."""
    from backend.services import video_adapter_choices
    plan, s = p["plan"], p["settings"]
    seg, keys = plan["segments"][i], plan["keyframes"]
    if _row_own(seg):
        # A brought-in video is made from its own file and nothing else: no setting sends it back.
        return {"own": seg["own"]["path"]}
    model = s.get("segment_model") or SEGMENT_MODEL
    line = line or clip_line(p)
    sings = bool(line and line[i]["sing"])
    if line and not sings:
        model = _ordinary_model(s)
    elif sings:
        model = singer_model(s)
    width, height = _sing_canvas(s) if sings else (int(s["width"]), int(s["height"]))
    fast_sing = sings and bool(s.get("speed_profile") and s.get("speed_profile") != "standard")
    inputs = {
        "start": keys[i].get("path"),
        "end": keys[i + 1].get("path") if i + 1 < len(keys) and (not sings or line[i]["travel"]) else None,
        "prompt": song_prompt(plan, seg, fast=fast_sing) if sings else _segment_prompt(plan, seg),
        "width": int(width), "height": int(height),
        "model": model,
        # As the take asks for it, not as it resolves on this machine today: a
        # speed LoRA installed or removed later must not send finished clips back.
        "speed": s.get("speed_profile") or "standard",
        "adapters": video_adapter_choices.effective(s, model),
        "seed": int(seg["seed"] if seg.get("seed") is not None else s.get("seed") or 0),
    }
    if line and not sings and line[i]["frames"] != int(clip_layout(1, model)["frames_per_segment"]):
        # Only on a clip set to another length than the model's, so clips made before lengths existed stay as they are.
        inputs["frames"] = line[i]["frames"]
    if _carries(keys[i + 1:i + 2]) or _cuts(keys[i + 1:i + 2]):
        inputs["end"] = None
    if not sings:
        # A bridge point that sets off from rest or comes to rest also pins the picture at its join a
        # second time, so the clip holds still there (bridge_points.HOLD_FRAMES). Only on a clip
        # directed so, and the rest only where the clip lands on a picture.
        if i and bridge_points.BRIDGES.get(seg.get("bridge_point") or "", {}).get("holds") == "after":
            inputs["opens_still"] = bridge_points.HOLD_FRAMES
        after = plan["segments"][i + 1] if i + 1 < len(plan["segments"]) else {}
        if inputs["end"] and bridge_points.BRIDGES.get(after.get("bridge_point") or "", {}).get("holds") == "before":
            inputs["rests"] = bridge_points.HOLD_FRAMES
    if seg.get("lands_back") and _runs_free(plan, i) and not sings:
        inputs["end"] = inputs["start"]
    if sings:
        # A singing clip is made from its stretch of the song and, when it
        # carries on, from the clip before it, so a new clip before it sends it back.
        before = plan["segments"][i - 1] if line[i]["carries"] else None
        inputs.update(voice=line[i]["voice"], song=p["song"].get("path"),
                      after=before.get("path") if before else None)
        if line[i]["travel"]:
            # Only on a clip that travels, so clips made before it existed stay as they are.
            inputs.update(frames=line[i]["frames"], travel=line[i]["travel"], travel_prompt=_segment_prompt(plan, seg))
        lead = None if before else lead_in_prompt(p, seg)
        if lead:
            # Only on a clip that has one, so clips made before it existed stay as they are.
            inputs["lead_in"] = lead
            pace = _lead_in_pace(s.get("lead_in_pace", 1.0))
            if pace < 1.0:
                inputs["lead_in_pace"] = pace
    return json.loads(json.dumps(inputs, default=str))


def clip_state(p: Dict[str, Any], i: int, line: Optional[List[Dict[str, Any]]] = None) -> str:
    """"making", "waiting_picture" (a picture it needs is not made),
    "waiting_clip" (it carries on from a clip not ready),
    "ready", "failed", "out_of_date" (a clip exists but was made from
    something else) or "not_made". A clip whose file is gone is not made."""
    plan = p["plan"]
    seg, keys = plan["segments"][i], plan["keyframes"]
    if seg.get("status") == "running":
        return "making"
    line = line or clip_line(p)
    entry = line[i] if line else None
    ends = keys[i:i + 1] if entry and entry["free"] else keys[i:i + 2]
    if _carries(keys[i + 1:i + 2]) or _cuts(keys[i + 1:i + 2]):
        ends = keys[i:i + 1]  # it runs on; the next picture is taken from it, or opens another shot
    if _carries(keys[i:i + 1]) and not _carry_current(p, i):
        return "failed" if keys[i].get("status") == "failed" else "waiting_clip"
    if any(k.get("status") != "done" or not k.get("path") for k in ends):
        return "waiting_picture"
    if entry and entry["carries"] and clip_state(p, i - 1, line) != "ready":
        return "waiting_clip"
    has_file = bool(seg.get("path")) and Path(seg["path"]).is_file()
    if has_file and seg.get("made_from") == clip_inputs(p, i, line):
        return "ready"
    if seg.get("status") == "failed":
        return "failed"
    return "out_of_date" if has_file else "not_made"


def _settle_clips(p: Dict[str, Any]) -> None:
    """Write each clip row's status from its state: the one place a
    clip-by-clip take's clips become done, stale or pending."""
    plan = p.get("plan") or {}
    _place(p)
    for i, seg in enumerate(plan.get("segments") or []):
        state = clip_state(p, i)
        if state in ("making", "failed"):
            continue
        has_file = bool(seg.get("path")) and Path(seg["path"]).is_file()
        seg["status"] = "done" if state == "ready" else "stale" if has_file else "pending"
    _note_shares(p)
    if p.get("final_path"):
        # The stitched video is current while it holds exactly the clips that are ready from the start,
        # with the song and the mouth setting it was made with (a stitch made before either was
        # recorded counts as current).
        finish = p.get("finish") or {}
        setting = mouth_setting(p)
        p["final_stale"] = ((finish.get("paths") or []) != _ready_run(p)
                            or finish.get("song", _song_mark(p)) != _song_mark(p)
                            or finish.get("mouth_pass", setting) != setting
                            or bool(finish.get("post_rife", False)) != bool((p.get("settings") or {}).get("post_rife")))


# ── pictures that share little, and a picture painted between them ────────

# Matched points (ORB inliers at NEST_MATCH_WIDTH) below which two neighbouring
# pictures count as showing different places. Measured 2026-12-21 on a take of
# five pictures and the three painted between them: the seven pairs whose clip
# rendered clean shared 166 to 1118 points; the two pairs whose clip invented
# things between them (whatever the note or seed) shared 4 and 5.
SHARE_MIN_INLIERS = 40

BETWEEN_DIRECTIONS = {"right": (1, 0), "left": (-1, 0), "up": (0, -1), "down": (0, 1)}


def pair_shares(a_path: str, b_path: str) -> Optional[int]:
    """How many matched points two pictures share (see SHARE_MIN_INLIERS).
    None when a picture cannot be read or is too plain to match at all."""
    try:
        import cv2
        a, b = cv2.imread(str(a_path)), cv2.imread(str(b_path))
        if a is None or b is None:
            return None
        a, b = _gray(a, NEST_MATCH_WIDTH), _gray(b, NEST_MATCH_WIDTH)
        orb = cv2.ORB_create(4000)
        if min(len(orb.detect(a, None)), len(orb.detect(b, None))) < 20:
            return None
        return int(_orb_fit(a, b)[1])
    except Exception as e:  # noqa: BLE001 — a hint, never a reason to fail an edit
        logger.debug("long shot: pictures not compared: %s", e)
        return None


def _note_shares(p: Dict[str, Any]) -> None:
    """Keep on each clip row how much its two pictures share, measured once per pair of files."""
    plan = p.get("plan") or {}
    keys = plan.get("keyframes") or []
    for i, seg in enumerate(plan.get("segments") or []):
        ends = [k.get("path") for k in keys[i:i + 2]]
        if len(ends) < 2 or _runs_free(plan, i) or not all(ends) or not all(Path(x).is_file() for x in ends):
            seg.pop("shares", None)
            continue
        seen = seg.get("shares") or {}
        if [seen.get("start"), seen.get("end")] != ends:
            seg["shares"] = {"start": ends[0], "end": ends[1], "inliers": pair_shares(*ends)}


def shares_little(seg: Dict[str, Any]) -> bool:
    inliers = (seg.get("shares") or {}).get("inliers")
    return inliers is not None and inliers < SHARE_MIN_INLIERS


def meet_canvas(a_path: str, b_path: str, size: tuple, direction, strip: float = 0.5):
    """A picture to paint between two that share little: half of each side by
    side, as a camera travelling in ``direction`` (across, down) from A would
    find them, and the mask of the middle ``strip`` of the frame (white, soft at
    its edges) where the two are painted into one place. Outside the mask both
    halves stay pixel for pixel, so the new picture shares half a frame with
    each neighbour."""
    from PIL import Image, ImageDraw, ImageFilter
    w, h = size
    a = Image.open(a_path).convert("RGB").resize((w, h), Image.LANCZOS)
    b = Image.open(b_path).convert("RGB").resize((w, h), Image.LANCZOS)
    dx, dy = direction
    canvas = Image.new("RGB", (w, h))
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    if dx:
        half = w // 2
        first, second = (a.crop((half, 0, w, h)), b.crop((0, 0, half, h))) if dx > 0 \
            else (b.crop((half, 0, w, h)), a.crop((0, 0, half, h)))
        canvas.paste(first, (0, 0))
        canvas.paste(second, (half, 0))
        reach, sigma = strip * w / 4, strip * w / 12
        draw.rectangle((half - reach, 0, half + reach, h), fill=255)
    else:
        half = h // 2
        first, second = (a.crop((0, half, w, h)), b.crop((0, 0, w, half))) if dy > 0 \
            else (b.crop((0, half, w, h)), a.crop((0, 0, w, half)))
        canvas.paste(first, (0, 0))
        canvas.paste(second, (0, half))
        reach, sigma = strip * h / 4, strip * h / 12
        draw.rectangle((0, half - reach, w, half + reach), fill=255)
    # The white core is half the strip; the blur fades it out inside the other half.
    mask = mask.filter(ImageFilter.GaussianBlur(sigma)).point(lambda v: 0 if v < 3 else v)
    return canvas, mask


def run_between(project_id: str, index: int, direction: str = "right") -> Dict[str, Any]:
    """Paint a picture between picture ``index`` and the next (meet_canvas) and
    keep it as a proposal: nothing joins the take until settle_between."""
    p = load(project_id)
    if p.get("status") != "running" or p.get("stage") != "keyframes":
        _begin(p, "keyframes")
    with _beating(p):
        before = "keyframes_ready"
        try:
            plan = p.get("plan") or {}
            keys = plan.get("keyframes") or []
            if not is_clips(p):
                raise LongShotError("this take is not made clip by clip")
            if direction not in BETWEEN_DIRECTIONS:
                raise LongShotError(f"direction is one of {', '.join(BETWEEN_DIRECTIONS)}")
            if not 0 <= int(index) < len(keys) - 1:
                raise LongShotError("a picture is painted between two pictures")
            a, b = keys[int(index)], keys[int(index) + 1]
            if any(k.get("status") != "done" or not k.get("path") for k in (a, b)):
                raise LongShotError("both pictures are needed before one is painted between them")
            if any(k.get("status") != "done" for k in keys):
                before = "planned"
            size = _keyframe_canvas(p["settings"])
            canvas, mask = meet_canvas(a["path"], b["path"], size, BETWEEN_DIRECTIONS[direction])
            sides = [_known_picture_text(k) or (k.get("frame") or "").strip() for k in (a, b)]
            prompt = " ".join(x for x in [
                "One continuous place: the two sides of this picture are the same location and join without a seam.",
                f"On one side: {sides[0]}" if sides[0] else "",
                f"On the other side: {sides[1]}" if sides[1] else "",
                TRACK_HOLE_WORDS, plan.get("look") or ""] if x)
            loras, prompt = _painter_loras(p["settings"], prompt)
            prop_id = _row_id()
            out = str(project_dir(project_id) / "keyframes" / f"between_{prop_id}.png")
            _set_phase(project_id, "painting")
            path = _paint(canvas, mask, prompt, out, int(p["settings"]["seed"]) + 2000 + int(index), size,
                          str(project_dir(project_id) / "keyframes" / f"between_{prop_id}"), loras=loras)
            plan.setdefault("proposals", []).append(
                {"id": prop_id, "after": a["id"], "path": path, "direction": direction, "made_at": _now()})
            _end(p, status=before)
        except LongShotStopped:
            logger.info("long shot %s: painting stopped", project_id)
        except Exception as e:  # noqa: BLE001
            logger.exception("long shot %s: painting a picture between failed", project_id)
            _end(p, error=str(e))
    return p


def restyle_instruction(style: str) -> str:
    """What the editor is told to redraw a picture in ``style`` (the take's
    look, with its LoRAs' trigger words in front) and change nothing else.

    Measured 2026-12-21 on a clay snowman by a campfire with an anime LoRA at
    0.8: with "keep every character ... change only the style" and the trigger
    word at the head of the instruction, the editor dropped the fire and drew
    three people beside the snowman; without the trigger word it drew two.
    This wording, with the trigger word inside the style, kept the snowman,
    the fire and the catapult where they were (the background trees changed)."""
    style = " ".join((style or "").split()).rstrip(".")
    return ("Redraw this exact picture in a different art style. Keep the same scene and the same composition: every "
            "character and object stays where it is, the same size, in the same pose. Add nothing and remove nothing: "
            "no new people, no new objects. Only the rendering style changes"
            + (f", to: {style}." if style else "."))


def run_restyle(project_id: str, index: int) -> Dict[str, Any]:
    """Redraw picture ``index`` in the take's style: the image editor is given
    the picture, the take's look and its image LoRAs. The result waits as a
    proposal that replaces the picture only when settle_between accepts it."""
    p = load(project_id)
    if p.get("status") != "running" or p.get("stage") != "keyframes":
        _begin(p, "keyframes")
    with _beating(p):
        before = "keyframes_ready"
        try:
            plan = p.get("plan") or {}
            keys = plan.get("keyframes") or []
            if not is_clips(p):
                raise LongShotError("this take is not made clip by clip")
            if not 0 <= int(index) < len(keys):
                raise LongShotError(f"no picture {index}")
            k = keys[int(index)]
            if k.get("status") != "done" or not k.get("path") or not Path(k["path"]).is_file():
                raise LongShotError("the picture is needed before it can be redrawn")
            if any(row.get("status") != "done" for row in keys):
                before = "planned"
            loras, style = _painter_loras(p["settings"], (plan.get("look") or "").strip())
            instruction = restyle_instruction(style)
            if not loras and not (plan.get("look") or "").strip():
                raise LongShotError("Set a look or a MOSS-Image LoRA in Take settings first: "
                                    "that is the style the picture is redrawn in.")
            from PIL import Image
            from backend.services.comfyui_image_generator import ComfyUIImageGenerator
            gen = ComfyUIImageGenerator()
            if not gen.moss_edit_installed():
                raise LongShotError("Pictures are redrawn by MOSS-Image Edit, which is not installed. "
                                    "Install it under Models.")
            prop_id = _row_id()
            out = str(project_dir(project_id) / "keyframes" / f"restyle_{prop_id}.png")
            _set_phase(project_id, "painting")
            gen.edit_image_moss(image_path=k["path"], instruction=instruction, output_path=out,
                                seed=int(p["settings"]["seed"]) + 3000 + int(index), gpu_wait={"wait_s": 900},
                                loras=loras or None)
            _fit_to(out, Image.open(k["path"]).size)
            plan.setdefault("proposals", []).append(
                {"id": prop_id, "kind": "restyle", "replaces": k["id"], "path": out, "made_at": _now()})
            _end(p, status=before)
        except LongShotStopped:
            logger.info("long shot %s: redrawing stopped", project_id)
        except Exception as e:  # noqa: BLE001
            logger.exception("long shot %s: redrawing a picture failed", project_id)
            _end(p, error=str(e))
    return p


def settle_between(project_id: str, proposal_id: str, accept: bool) -> Dict[str, Any]:
    """Use a proposal or discard it (its file stays on disk). A picture
    painted between two others joins the row after the one it was painted
    from, adding one clip; a picture redrawn in the take's style takes the
    place of the one it was made from."""
    with _locked(project_id):
        p = current(project_id)
        if p.get("status") == "running":
            raise LongShotError(f"the {p.get('stage')} stage is running")
        plan = p.get("plan") or {}
        prop = _row_by_id(plan.get("proposals") or [], proposal_id)
        if prop is None:
            raise LongShotError("that picture is not there any more")
        plan["proposals"].remove(prop)
        save(p)
        if not accept:
            return p
        if prop.get("kind") == "restyle":
            at = next((i for i, k in enumerate(plan["keyframes"]) if k.get("id") == prop["replaces"]), None)
            if at is None:
                raise LongShotError("The picture it was redrawn from is gone.")
            return update_plan(project_id, {"keyframes": [{"index": at, "path": prop["path"]}]})
        after = next((i for i, k in enumerate(plan["keyframes"]) if k.get("id") == prop["after"]), None)
        if after is None:
            raise LongShotError("The picture it was painted after is gone.")
        return _edit_keyframes(project_id, None, {"at": after + 1, "path": prop["path"]}, None)


_disk_use: Dict[str, Tuple[str, int]] = {}


def disk_use(p: Dict[str, Any]) -> int:
    """Bytes the take's folder holds (pictures, clips, kept versions, stitched
    videos), counted once per saved state."""
    seen = _disk_use.get(p["id"])
    if seen and seen[0] == p.get("updated_at"):
        return seen[1]
    total = sum(f.stat().st_size for f in project_dir(p["id"]).rglob("*") if f.is_file())
    _disk_use[p["id"]] = (p.get("updated_at"), total)
    return total


def clip_counts(p: Dict[str, Any]) -> Dict[str, int]:
    """How many clips a clip-by-clip take has in each state a person acts on."""
    segs = (p.get("plan") or {}).get("segments") or []
    line = clip_line(p) if segs else None
    states = [clip_state(p, i, line) for i in range(len(segs))]
    return {"total": len(states), "ready": states.count("ready"),
            "to_make": sum(s in ("not_made", "waiting_picture", "waiting_clip", "making") for s in states),
            "out_of_date": states.count("out_of_date"), "failed": states.count("failed")}


# ── what a finished clip teaches the take ──────────────────────────────────

# Transitions at each end of a clip that are read as how it opens and closes: half a second at 16 fps.
CLIP_END_TRANSITIONS = 8


def clip_motion(path: str) -> Optional[Dict[str, Any]]:
    """How a clip moves, for its row: the background's speed (pixels a frame
    at long_take_seams.FLOW_WIDTH across) and the zoom rate (percent a frame),
    each as [opening, closing, whole clip]. The opening and closing are its
    first and last CLIP_END_TRANSITIONS transitions. None for a clip too short to read."""
    import numpy as np
    from backend.services import long_take_seams
    s = long_take_seams.scan(path)
    speed, zoom = np.asarray(s["bg_speed"], np.float64), np.abs(np.asarray(s["zoom"], np.float64)) * 100
    n = min(CLIP_END_TRANSITIONS, len(speed))
    if not n:
        return None

    def ends(series) -> List[float]:
        return [round(float(series[:n].mean()), 4), round(float(series[-n:].mean()), 4), round(float(series.mean()), 4)]

    return {"path": path, "speed": ends(speed), "zoom": ends(zoom)}


def motion_mark(seg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The motion read from the file the row holds now, or None."""
    mark = seg.get("moves") or {}
    return mark if mark.get("path") and mark["path"] == seg.get("path") else None


def ends_still(motion: Dict[str, Any]) -> bool:
    """Whether a clip closes under the levels long_take_seams.pace counts as still."""
    from backend.services import long_take_seams as seams
    return motion["speed"][1] < seams.PACE_SPEED_MIN and motion["zoom"][1] < seams.PACE_ZOOM_MIN_PCT


def join_pace(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    """How the later clip opens over how the earlier one closes, by the rules
    long_take_seams.pace uses for whole clips: by zoom when either clip zooms,
    else by background speed; no ratio and no flag between two still ends;
    flagged outside PACE_RATIO_RANGE."""
    from backend.services import long_take_seams as seams
    by_zoom = max(before["zoom"][2], after["zoom"][2]) >= seams.PACE_ZOOM_MIN_PCT
    of, floor = ("zoom", seams.PACE_ZOOM_MIN_PCT) if by_zoom else ("speed", seams.PACE_SPEED_MIN)
    closes, opens = float(before[of][1]), float(after[of][0])
    if max(closes, opens) < floor:
        return {"of": of, "ratio": None, "flagged": False}
    value = opens / closes if closes > 0 else math.inf
    return {"of": of, "ratio": round(value, 3) if math.isfinite(value) else None,
            "flagged": not seams.PACE_RATIO_RANGE[0] <= value <= seams.PACE_RATIO_RANGE[1]}


def join_mark(p: Dict[str, Any], i: int) -> Optional[Dict[str, Any]]:
    """The measured join between clip ``i - 1`` and clip ``i`` as they are now, or None. A cut is not a join."""
    segs = p["plan"]["segments"]
    if _cuts(p["plan"]["keyframes"][i:i + 1]):
        return None
    mark = segs[i].get("join") or {} if 0 < i < len(segs) else {}
    return mark if mark.get("paths") and mark["paths"] == [segs[i - 1].get("path"), segs[i].get("path")] else None


def direction_view(p: Dict[str, Any], i: int, line: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """What the page shows of clip ``i``'s directions against the clip as made:
    ``heading_read`` (what its face reading shows: "toward", "away" or None), ``heading_kept``
    and ``bridge_kept`` (true, false, or None when it has none or cannot be told),
    and ``join``: the measured join, with a change of pace the bridge point asks
    for marked ``planned`` and not flagged."""
    from backend.services import long_take_seams as seams
    segs = p["plan"]["segments"]
    seg, moves, join = segs[i], motion_mark(segs[i]), join_mark(p, i)
    faces = seg.get("likeness") if (seg.get("likeness") or {}).get("path") == seg.get("path") else None
    bridge = seg.get("bridge_point") if i else None
    told = bridge_points.BRIDGES.get(bridge or "", {})
    # The bridge point is judged only on clips made since it was placed, and never on a video brought in.
    directed = [n for n, side in ((i - 1, "before"), (i, "after")) if told.get(side) or told.get("pace") == "even"]
    judged = bool(bridge) and all(clip_state(p, n, line) == "ready" and not _row_own(segs[n]) for n in directed)
    if join and (join.get("pace") or {}).get("flagged") and bridge_points.plans_pace_change(bridge):
        join = {**join, "pace": {**join["pace"], "flagged": False, "planned": True}}
    return {"heading_read": bridge_points.heading_read(faces),
            "heading_kept": bridge_points.heading_kept(seg, faces),
            "bridge_kept": bridge_points.bridge_kept(bridge, join_mark(p, i), motion_mark(segs[i - 1]), moves,
                                                     (seams.PACE_SPEED_MIN, seams.PACE_ZOOM_MIN_PCT)) if judged else None,
            "join": join}


def _measure_join(p: Dict[str, Any], i: int, motions: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Join clip ``i - 1`` and clip ``i`` as the stitch would and read the join:
    the step across it against the frames around it (continuity_report) and the pace across it (join_pace)."""
    segs = p["plan"]["segments"]
    a, b = segs[i - 1]["path"], segs[i]["path"]
    line = song_timeline(p) if _timed(p) else None
    out = project_dir(p["id"]) / "segments" / f"join_check_{time.time_ns()}.mp4"
    try:
        joined = join_clips([a, b], str(out), blend_frames=0, drop_leading=[0, line[i]["drop"] if line else 1],
                            size=(int(p["settings"]["width"]), int(p["settings"]["height"])) if line else None)
        row = continuity_report(str(out), joined["seams"], still_floor=True, joins_only=True)["rows"][0]
    finally:
        out.unlink(missing_ok=True)
    mark = {"paths": [a, b], "ratio": row.get("ratio"), "flagged": bool(row.get("flagged")),
            "motion_jump_rel": row.get("motion_jump_rel"), "brightness_step": row.get("brightness_step")}
    if motions.get(a) and motions.get(b):
        mark["pace"] = join_pace(motions[a], motions[b])
    return mark


def _learn_from_clips(project_id: str, held, only: Optional[str] = None) -> None:
    """Read what the take's ready clips can tell and keep it on their rows:
    how each moves (clip_motion) and each join between two ready neighbours
    (_measure_join). ``only`` is a row id: just that clip and its two joins.
    Nothing is read twice: a reading is kept with the files it was made from.
    On the CPU. A reading that fails is logged and costs the take nothing."""
    try:
        p = load(project_id)
        segs = p["plan"]["segments"]
        ready = [clip_state(p, i) == "ready" for i in range(len(segs))]
        at = next((i for i, seg in enumerate(segs) if seg.get("id") == only), None) if only else None
        if only and at is None:
            return
        pairs = [i for i in range(1, len(segs)) if ready[i - 1] and ready[i] and join_mark(p, i) is None
                 and not _cuts(p["plan"]["keyframes"][i:i + 1])
                 and (at is None or i in (at, at + 1))]
        wanted = {i for i in range(len(segs)) if ready[i] and (at is None or i == at)} | {j for i in pairs for j in (i - 1, i)}
        motions: Dict[str, Dict[str, Any]] = {}
        joins: Dict[int, Dict[str, Any]] = {}
        for i in sorted(wanted):
            try:
                mark = motion_mark(segs[i]) or clip_motion(segs[i]["path"])
            except Exception:  # noqa: BLE001 — one clip that cannot be read leaves the others' readings
                logger.exception("long shot %s: clip %d could not be read for its motion", project_id, i)
                continue
            if mark:
                motions[segs[i]["path"]] = mark
        for i in pairs:
            try:
                joins[i] = _measure_join(p, i, motions)
            except Exception:  # noqa: BLE001
                logger.exception("long shot %s: the join before clip %d could not be read", project_id, i)
        if not motions and not joins:
            return
        with _locked(project_id):
            p = held()
            rows = p["plan"]["segments"]
            for seg in rows:
                if seg.get("path") in motions:
                    seg["moves"] = motions[seg["path"]]
            for i, mark in joins.items():
                if i < len(rows) and mark["paths"] == [rows[i - 1].get("path"), rows[i].get("path")]:
                    rows[i]["join"] = mark
            save(p)
    except LongShotStopped:
        raise
    except Exception:  # noqa: BLE001 — a reading is an extra; the clips stand without it
        logger.exception("long shot %s: reading the finished clips failed", project_id)


def next_make(p: Dict[str, Any], i: int, line: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """What making clip ``i`` would do as the take stands: ``seed`` it starts
    from, ``length_s`` it shows, and ``by``: "render", "version" (an earlier
    version already is that clip) or "cut" (the opening of a longer one is).
    None for a clip that is ready, being made, brought in, or whose pictures
    are not there yet."""
    seg = p["plan"]["segments"][i]
    line = line or clip_line(p)
    if _row_own(seg) or clip_state(p, i, line) not in ("not_made", "out_of_date", "failed"):
        return None
    inputs = clip_inputs(p, i, line)
    entry = line[i] if line else None
    frames = entry["frames"] if entry else int(clip_layout(1, inputs["model"])["frames_per_segment"])
    kept = _shorter_from(seg, inputs, frames)
    return {"seed": inputs["seed"], "length_s": round((frames - (0 if entry and entry["free"] else 1)) / _take_fps(p), 3),
            "by": "render" if not kept else "cut" if kept[1] else "version"}


def made_view(p: Dict[str, Any], seg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The seed the clip there now was made from and how long it shows (``length_s``, None for a singing clip); None without one."""
    made = seg.get("made_from") or {}
    if not seg.get("path") or made.get("seed") is None:
        return None
    frames = made.get("frames") or clip_layout(1, made.get("model") or SEGMENT_MODEL)["frames_per_segment"]
    return {"seed": made["seed"], "length_s": None if "voice" in made else round((int(frames) - 1) / _take_fps(p), 3)}


def version_length_s(p: Dict[str, Any], version: Dict[str, Any]) -> Optional[float]:
    """How long an earlier version of an ordinary clip shows when it was made at a set length; else None."""
    frames = (version.get("made_from") or {}).get("frames")
    if not frames or "voice" in (version.get("made_from") or {}):
        return None
    return round((int(frames) - 1) / _take_fps(p), 3)


def to_make_estimate_s(p: Dict[str, Any], one: Optional[Dict[str, Any]], waiting: int) -> Optional[int]:
    """Seconds for the clips still to make: ``one`` clip's estimate for each
    that waits, or an ordinary clip's own at the length set for it, and nothing
    for a clip taken from one already stored (next_make)."""
    if not one:
        return None
    if not waiting:
        return 0
    line = clip_line(p)
    lengths = line if _has_length(p) else None
    total = 0
    for i, seg in enumerate(p["plan"]["segments"]):
        if _row_own(seg) or clip_state(p, i, line) == "ready":
            continue
        if (next_make(p, i, line) or {}).get("by", "render") != "render":
            continue
        own = clip_estimate(p["settings"], lengths[i]["frames"]) if lengths and not lengths[i]["sing"] else None
        total += (own or one)["seconds"]
    return total


def one_clip(project_id: str, index: int) -> Tuple[Optional[List[int]], Optional[int]]:
    """run_clips' (only, redo) for making clip ``index`` by itself: a clip
    that is ready is made again as another version, any other is made."""
    p = current(project_id)
    count = len((p.get("plan") or {}).get("segments") or [])
    if not 0 <= int(index) < count:
        raise LongShotError(f"This take has clips 1 to {count}." if count else "This take has no clips yet.")
    if clip_state(p, int(index)) == "ready":
        return None, int(index)
    return [int(index)], None


def _ready_run(p: Dict[str, Any]) -> List[str]:
    """The clips that are ready, in order from the first picture up to the first one that is not."""
    paths: List[str] = []
    segs = (p.get("plan") or {}).get("segments") or []
    line = clip_line(p) if segs else None
    for i, seg in enumerate(segs):
        if clip_state(p, i, line) != "ready":
            break
        paths.append(seg["path"])
    return paths


# What a mouth pass that did not run is waiting on, when that lies outside the take and may be cured
# without the take changing: the record's ``waits_on``. A finish that finds one is made again
# (_mouth_try_again); a pass settled by the take's own facts is carried over.
_MOUTH_WAITS = ("render",    # the stitch was made beside the take's own clip run
                "faces",     # the face reader is not installed, or did not run
                "painter",   # the painter's model is not installed
                "speech",    # no speech model to hear the words with
                "aligner",   # the words were timed loosely for want of the letter aligner
                "failure")   # something raised: a service that was down, a file that could not be written
# The one line of the mouth report a painted take may fail and still be kept: skin color has a
# floor and no pass group (long_take_seams._report_clip), so it is named and judges nothing.
_MOUTH_SOFT_LINES = ("skin_color",)


def _mouth_stage(project_id: str, p: Dict[str, Any], video: str, seams: Sequence[int],
                 line: Sequence[Mapping[str, Any]], *, gpu: bool = True, run: str = "interactive",
                 seed: Optional[int] = None) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Paint the mouths of the joined ``video`` of a take with a song, on the
    clips that should sing, and answer the video to carry on with and the
    record of what was done; ``(video, None)`` for a take without a song.

    ``seams`` are the frames each later clip of ``video`` starts on and
    ``line`` the take's song_timeline for those clips. ``gpu`` false leaves
    the stage out (a finish beside the take's own clip run); ``run`` is how
    the decision is asked; ``seed`` None paints the shapes on the take's seed.

    In order: the face is read (CPU), each clip's facts are gathered and a
    take with no face it can paint stops there, the words are timed (the vocal
    split takes the GPU, once), the clips are decided, the shapes are painted
    once (GPU, under their own lease), the frames are painted and pasted
    (CPU), and the result is measured against the video given (CPU). The
    painted video is kept only when nothing outside its box changed, a hard
    line of the report could be read and none failed. In every other case the
    video given is returned and ``reason`` says why in a sentence.

    The record: ``setting``, ``clips`` (decide_mouth's rows), ``ran`` (a
    painted video was made and measured), ``kept``, ``reason``, ``verdict``,
    ``outside_change_max``, ``shape_checks``, ``painter``, ``shapes``
    (``passed``, ``of``, ``sheet``, ``left_out``, ``seeds``), ``painted``
    (the frames pasted into) and ``left`` (the frames a shape was due on and
    that were left as shot, counted by why: ``noface``, ``edge``), both None
    until frames were painted and both also on each chosen clip's row,
    ``waits_on`` (one of _MOUTH_WAITS when the pass did not run for a cause
    outside the take, else None), ``report``, ``sheets`` and ``seconds``;
    paths are relative to the take's folder. A pass that pasted into no frame
    did not run: the video given is returned.

    Nothing raised in here fails a finish, except a stop: the error is logged
    and becomes the reason.
    """
    if not is_song(p):
        return video, None
    from backend.services import lip_sync_score, long_take_seams, mouth_pass, music_video_lyrics

    started = time.time()
    home = project_dir(project_id)
    folder = home / MOUTH_DIR
    record: Dict[str, Any] = {
        "setting": mouth_setting(p), "clips": [], "ran": False, "kept": False, "reason": None, "verdict": None,
        "outside_change_max": None, "shape_checks": None, "painter": None, "shapes": None, "painted": None,
        "left": None, "waits_on": None, "report": None, "sheets": [], "seconds": None}
    # A finish made again because the aligner arrived reads the words afresh: the kept cue track
    # does not know which models made it.
    earlier = (p.get("finish") or {}).get("mouth") or {}
    fresh_words = earlier.get("waits_on") == "aligner"

    def stop(reason: str, waits_on: Optional[str] = None) -> None:
        record.update(reason=reason, waits_on=waits_on)

    def rel(path) -> str:
        return os.path.relpath(str(path), str(home))

    def paint() -> Optional[str]:
        """The painted video when it is kept; None, with the reason recorded, when it is not."""
        if record["setting"] == "off":
            return stop("The mouth pass is turned off for this take.")
        if not gpu:
            return stop(MOUTH_WAITS_FOR_CLIPS, "render")
        if not any(not e.get("sing") and not e.get("own") for e in line):
            return stop("Every clip of this take already sings or was brought in.")

        _set_phase(project_id, "mouth_faces")
        problem = lip_sync_score.unavailable_reason()
        if problem:
            return stop(problem, "faces")
        folder.mkdir(parents=True, exist_ok=True)
        track = lip_sync_score.track_faces(video, str(folder / "track.json"))
        if track is None:
            return stop("The face reader did not run.", "faces")
        plan = mouth_pass.crop_plan(track, anchor="mouth")
        if plan is None:
            return stop("No face was found in this take.")
        made = _probe(video)
        frames, fps = int(made["frames"]), float(made["fps"])
        facts = mouth_facts(line, seams, frames, track, None)
        # A clip the rule would paint if words were sung under it: one whose face can carry shapes.
        # Without one, the vocal is not split and the words are not timed.
        if not any(mouth_rule({**fact, "sung_frames": MOUTH_MIN_SUNG_FRAMES, "timing": None})[0] == "sing"
                   for fact in facts):
            record["clips"] = decide_mouth(p, facts, run=run)
            return stop("No clip of this take shows a face the mouth pass can paint.")
        # Asked before the vocal is split and the words are timed: without the painter neither is spent.
        problem = mouth_painter_problem()
        if problem:
            return stop(problem, "painter")

        _set_phase(project_id, "mouth_words")
        try:
            cues = song_cues(project_id, refresh=fresh_words, split=True, frames=frames, fps=fps)
        except LongShotStopped:
            raise
        except LongShotError as e:
            return stop(str(e), "failure")
        if cues.get("cues") is None:
            return stop(cues.get("reason") or "The words could not be placed on the song.",
                        "speech" if music_video_lyrics.installed_model() is None else None)

        record["clips"] = decide_mouth(p, mouth_facts(line, seams, frames, track, cues), run=run)
        chosen = [row for row in record["clips"] if row["choice"] == "sing"]
        if not chosen:
            # Loose word times leave a clip the rule would otherwise paint: the aligner would cure that.
            loose = ((cues.get("words") or {}).get("timing") == "loose"
                     and any(mouth_rule({**row, "timing": None})[0] == "sing" for row in record["clips"]))
            return stop("No clip of this take was chosen for the mouth pass.", "aligner" if loose else None)

        _set_phase(project_id, "mouth_shapes")
        first, end = chosen[0]["frames"]
        try:
            shapes = mouth_shapes(project_id, video, track, plan, first, end, settings=p["settings"], seed=seed)
        except LongShotStopped:
            raise
        except LongShotError as e:
            return stop(str(e), "failure")
        rows = shapes["shapes"]
        left_out = {shape: row.get("why") for shape, row in rows.items() if not row.get("ok")}
        record["painter"] = MOUTH_PAINTER
        record["shapes"] = {
            "passed": shapes["passed"], "of": shapes["of"], "sheet": rel(Path(shapes["folder"]) / "shapes.png"),
            "left_out": left_out,
            "seeds": {shape: row["seed"] for shape, row in rows.items() if row.get("ok") and row.get("from") == "paint"}}
        if shapes.get("table") is None:
            return stop(f"The painted mouth shapes did not hold the face ({shapes['passed']} of {shapes['of']} passed).")

        _set_phase(project_id, "mouth_paint")
        painted = str(Path(video).with_name(Path(video).stem + "_mouth.mp4"))
        patch, alpha = str(folder / "patch.mp4"), str(folder / "alpha.mp4")
        summary = mouth_pass.paint_take(video, painted, track, cues, mouth_pass.load_shapes(shapes["folder"]),
                                        plan=plan, spans=[row["frames"] for row in chosen],
                                        patch_out=patch, alpha_out=alpha)
        outside = int(summary["outside_change_max"])
        left = {why: len(at) for why, at in summary["left"].items()}
        record.update(outside_change_max=outside, painted=int(summary["painted"]), left=left)
        for row in chosen:
            a, b = row["frames"]
            row["painted"] = sum(1 for i in summary["painted_frames"] if a <= i < b)
            row["left"] = {why: sum(1 for i in at if a <= i < b) for why, at in summary["left"].items()}
        if not record["painted"]:
            # Nothing was pasted, so the painted file is the video given, encoded once more.
            return stop(f"The mouth pass painted no frame: of the frames a mouth shape was due on, "
                        f"{left.get('noface', 0)} showed no face it could fit and {left.get('edge', 0)} had "
                        f"the mouth at the frame's edge; the take keeps the video from before it.")

        _set_phase(project_id, "mouth_check")
        song = load(project_id).get("song") or {}
        voice = song.get("vocals") if song.get("vocals") and Path(song["vocals"]).is_file() else None
        report = long_take_seams.mouth_report(
            painted, video, str(folder), track=track, plan=plan, alpha=alpha, cues=cues, joins=list(seams),
            patch=patch, voice=voice, voice_seek_s=float(song.get("offset_s") or 0.0), take_id=project_id,
            label="paint", outside_change_max=outside,
            engine={"paint": MOUTH_PAINTER, "finish": None, "shapes": shapes["key"], "left_out": left_out,
                    "table": shapes["table"], "painted": record["painted"], "left": left})
        clip = report["clip"]
        failed = [name for name in clip["verdict"] if name not in _MOUTH_SOFT_LINES]
        if outside != 0:
            why = "changed pixels outside its box"
        elif not clip["judged"]:
            why = "could not be judged"
        elif failed:
            why = f"did not pass its checks ({', '.join(failed)})"
        else:
            why = None
        checks = clip.get("shape_checks")
        record.update(
            ran=True, kept=why is None, verdict=list(clip["verdict"]), report=rel(folder / "mouth_report.json"),
            sheets=[rel(folder / name) for name in report["sheets"]],
            shape_checks=None if not checks else {
                name: checks.get(name) for name in ("closure_hit", "closure_hit_null", "open_vowel_hit")},
            reason=None if why is None else f"The painted mouth {why}; the take keeps the video from before it.")
        # The report is written before the choice is made; the choice is added to its file.
        clip.update(rounds=1, kept=record["kept"])
        (folder / "mouth_report.json").write_text(json.dumps(report, indent=1))
        return painted if record["kept"] else None

    try:
        kept = paint()
    except LongShotStopped:
        raise
    except Exception as e:  # noqa: BLE001 — an optional pass never costs a finished join
        logger.exception("long shot %s: the mouth pass failed; the take keeps the video from before it", project_id)
        record.update(ran=False, kept=False, reason=f"The mouth pass failed: {str(e)[:300]}", waits_on="failure")
        kept = None
    record["seconds"] = round(time.time() - started, 1)
    return (kept or video), record


def _mouth_try_again(mouth: Optional[Mapping[str, Any]]) -> bool:
    """Whether a finish should make the mouth pass again though the take is as
    it was: the earlier pass did not run for a cause outside the take
    (``waits_on``), and no check that costs nothing says the cause is still
    there, or it ran under an older pass than this install's
    (mouth_pass.PASS_VERSION). A missing install that is still missing keeps
    the stitch as it is."""
    from backend.services import lip_sync_score, music_video_lyrics

    from backend.services import mouth_pass
    if (mouth or {}).get("ran") and mouth.get("made_by") != mouth_pass.PASS_VERSION:
        return True  # painted, or dropped, by an older pass than this install's
    cause = (mouth or {}).get("waits_on")
    if cause not in _MOUTH_WAITS:
        return False
    still_missing = {"faces": lip_sync_score.unavailable_reason, "painter": mouth_painter_problem,
                     "speech": lambda: music_video_lyrics.installed_model() is None,
                     "aligner": music_video_lyrics.aligner_unavailable_reason}.get(cause)
    return not (still_missing and still_missing())


# What a stitch made beside a clip run says of the steps it left out, and what the stitch of the clips
# ready so far says after a run that made only some of them, when nothing is being made any more.
UNSMOOTHED_WAITS_FOR_CLIPS = "Clips are still being made; the video is smoothed when it is joined after them."
MOUTH_WAITS_FOR_CLIPS = "Clips are still being made; the mouth pass runs when the take is joined after them."
SO_FAR_SAYS = {UNSMOOTHED_WAITS_FOR_CLIPS: "It holds the clips made so far. Press Finish to smooth it.",
               MOUTH_WAITS_FOR_CLIPS: "This video holds the clips made so far. Press Finish to run the mouth pass."}


def finish_clips(project_id: str, *, gpu: bool = True, asked: bool = False, so_far: bool = False) -> Dict[str, Any]:
    """Stitch a clip-by-clip take from its stored clips: the ready ones in
    order, up to the first that is not. It claims no stage, so it can be asked
    for while later clips are still being made, and again whenever more are
    ready. Asking twice with the same clips keeps the video already made,
    unless its mouth pass did not run for a cause outside the take that may
    since be cured (_mouth_try_again).

    The join and its measuring run on the CPU. Two steps after them may take
    the GPU, each under its own lease: on a take with a song, the mouth pass
    (_mouth_stage), whose record is kept as ``finish["mouth"]`` and whose
    painted video, when it holds its lines, is the one that goes on; and the
    smoothing (``post_rife``, on unless a person turned it off), whose reason
    for not running is kept as ``finish["unsmoothed"]``. ``gpu`` false leaves
    both out, for a finish that runs beside the take's own clip run; the
    stitch at the end of that run makes them. ``so_far`` marks the stitch a
    clip run makes of the clips ready when it made only some: it says so in
    place of "clips are still being made", and the next stitch replaces it
    without keeping it as an earlier render. ``asked`` says a person pressed
    Finish, so the decision about each clip's mouth is asked as an interactive
    one, not an unattended one. A take without a song gets no mouth pass and
    no record.

    While it works it writes its beat and phase (_finish_beating), which
    finish_view shows."""
    with _finish_beating(project_id):
        return _finish_clips(project_id, gpu=gpu, asked=asked, so_far=so_far)


def _finish_clips(project_id: str, *, gpu: bool, asked: bool, so_far: bool = False) -> Dict[str, Any]:
    p = load(project_id)
    if not is_clips(p) or not p.get("plan"):
        raise LongShotError("this take is not made clip by clip")
    paths = _ready_run(p)
    if not paths:
        if (p.get("finish") or {}).get("status") == "running":
            # Asked for while a clip was ready, and it no longer is: say so instead of staying "running".
            with _locked(project_id):
                p = load(project_id)
                p["finish"] = {**(p.get("finish") or {}), "status": "failed",
                               "error": "No clip was ready any more when the stitch started."}
                save(p)
        raise LongShotError("Make the first clip before finishing.")
    total = len(p["plan"]["segments"])
    last = p.get("finish") or {}
    mark = _song_mark(p)
    post_rife = bool(p["settings"].get("post_rife"))
    setting = mouth_setting(p)
    same = (last.get("paths") == paths and p.get("final_path") and Path(p["final_path"]).is_file()
            and last.get("song", mark) == mark and bool(last.get("post_rife", False)) == post_rife
            # A stitch from before the setting was recorded is kept only where no mouth could be painted.
            and (last.get("mouth_pass") == setting if "mouth_pass" in last else not _mouth_could_apply(p))
            # A video joined without its smoothing gets it from the finish that can.
            and not (gpu and last.get("unsmoothed") and not _cannot_smooth())
            # A mouth pass that waited on a clip run, an install or a service is made by the finish that can.
            and not (gpu and _mouth_try_again(last.get("mouth"))))
    mouth = last.get("mouth") if same else None
    unsmoothed = last.get("unsmoothed") if same else None
    if same and gpu and unsmoothed and _cannot_smooth():
        unsmoothed = str(_cannot_smooth())  # the reason that holds now, not the one a stitch beside a run left
    line = song_timeline(p)[:len(paths)] if _timed(p) else []
    singing = any(e["sing"] for e in line)
    uneven = any(e["sing"] or e["own"] or e["free"] for e in line)
    started = time.time()
    interpolated = CLIP_INTERPOLATION > 1
    try:
        if not same:
            raw = str(project_dir(project_id) / f"long_take_{time.time_ns()}.mp4")
            # Groups already encoded for an earlier stitch are reused, so a take that grew encodes only its end.
            # Neighbours share a picture frame, dropped once (1); a clip after a singing clip shares none (0),
            # so one that carries on does not repeat the clip before's last frame.
            drop: Any = 1
            size = None
            if uneven:
                drop = [e["drop"] for e in line]
                # A singing clip may render smaller than the take, and a brought-in video keeps the size
                # it came in at; every clip is joined at the take's size.
                size = (int(p["settings"]["width"]), int(p["settings"]["height"]))
            joined = join_clips(paths, raw, blend_frames=0, drop_leading=drop, size=size,
                                cache_dir=project_dir(project_id) / "stitch_parts")
            joins: Dict[str, Any] = {}
            # A clip that runs free often ends nearly still; such a join is not a jump (_still_floor).
            evened = raw
            sigma = float(p["settings"].get("tone_sigma") or 0)
            if singing and sigma > 0:
                # A singer clip can dip in brightness for a frame; the smoothing used on one-pass takes evens it out.
                _set_phase(project_id, "tone")
                evened = stabilise_tone(raw, str(Path(raw).with_name(Path(raw).stem + "_tone.mp4")), sigma)
            # Where a new shot begins, as frames of the joined video: seam n lies before clip n + 1.
            cuts = [s for n, s in enumerate(joined["seams"]) if _cuts(p["plan"]["keyframes"][n + 1:n + 2])]
            final, report = _finish_joins(project_id, p["settings"], raw, evened, joined["seams"], joins,
                                          still_floor=True, joins_only=True, cuts=cuts)
            final, mouth = _mouth_stage(project_id, p, final, joined["seams"], line, gpu=gpu,
                                        run="interactive" if asked else "unattended")
            if mouth and mouth.get("ran"):
                from backend.services import mouth_pass
                mouth["made_by"] = mouth_pass.PASS_VERSION
            if post_rife:
                final, unsmoothed = _smooth_joined(project_id, p, final, gpu=gpu)
                interpolated = interpolated or not unsmoothed
                if cuts and not unsmoothed:
                    final = _clean_cuts(final, cuts)
            if is_song(p):
                final = _lay_song(p, final)
    except Exception as e:  # noqa: BLE001
        with _locked(project_id):
            p = load(project_id)
            p["finish"] = {**(p.get("finish") or {}), "status": "failed", "error": str(e)[:500]}
            save(p)
        raise
    if so_far:
        unsmoothed = SO_FAR_SAYS.get(unsmoothed, unsmoothed)
        if mouth:
            mouth = {k: SO_FAR_SAYS.get(v, v) if isinstance(v, str) else v for k, v in mouth.items()}
    with _locked(project_id):
        p = load(project_id)
        if not same:
            if (p.get("finish") or {}).get("so_far"):
                # A stitch of the clips so far was never asked for as a render: the next one takes its place.
                kept = {v["state"].get(key) for v in p.get("versions") or [] for key in ("final_path", "raw_path")}
                for old in {p.get("final_path"), p.get("raw_path")} - kept - {None, raw, final}:
                    Path(old).unlink(missing_ok=True)
            history.remember_render(p, p["updated_at"])
            p.update(raw_path=raw, final_path=final, seams={"blend_frames": 0, **report})
            p["render"] = {"engine": "clips", "seconds": round(time.time() - started, 1),
                           "interpolated": interpolated, "seam_frames": joined["seams"],
                           "speed_profile": p["settings"].get("speed_profile"), **({"joins": joins} if joins else {})}
        p["finish"] = {"status": "done", "clips": len(paths), "of": total, "paths": paths,
                       "seconds": round(time.time() - started, 1) if not same else last.get("seconds"),
                       "at": _now(), **({"post_rife": True} if post_rife else {}),
                       **({"so_far": True} if so_far or (same and last.get("so_far")) else {}),
                       **({"unsmoothed": unsmoothed} if unsmoothed else {}),
                       **({"song": mark} if mark or "song" in last else {}),
                       **({"mouth_pass": setting} if mark else {}),
                       **({"mouth": mouth} if mouth else {})}
        _settle_clips(p)
        if p.get("status") != "running" and len(paths) == total and not p["final_stale"]:
            p.update(status="done", error=None)
            history.remember_render(p, _now())
        return save(p)


def _register_clip(path: str, name: str, folder: str) -> Optional[Dict[str, Any]]:
    """Put a stored clip in the library where it is (as a render is registered),
    answering its document id and name; None when the library refuses it."""
    from backend.services.output_registration import register_file
    doc = register_file(physical_path=path, folder_name="Videos", subfolder_name=folder, filename=name,
                        file_metadata={"source": "long_take"})
    return {"id": doc.id, "filename": doc.filename} if doc is not None else None


def library_clips(project_id: str, *, clip: Optional[str] = None, register=None) -> List[Dict[str, Any]]:
    """The take's ready clips as library files, in order up to the first that is
    not ready: [{"id", "filename"}]. Each clip is registered where it is, once;
    asking again answers the same files. The take itself is not changed.
    ``clip``, a clip row's id, asks for that one alone, wherever it is in the row."""
    p = load(project_id)
    if not is_clips(p) or not p.get("plan"):
        raise LongShotError("this take is not made clip by clip")
    register = register or _register_clip
    name = (p.get("title") or "Long take").strip()
    ready = list(enumerate(_ready_run(p), start=1))
    if clip is not None:
        at = next((i for i, seg in enumerate(p["plan"]["segments"]) if seg.get("id") == clip), None)
        if at is None or clip_state(p, at) != "ready":
            raise LongShotError("That clip is not ready.")
        ready = [(at + 1, p["plan"]["segments"][at]["path"])]
    docs = []
    for n, path in ready:
        # A video the person brought in was fitted to the take; cut with other footage it is used as it came.
        source = (p["plan"]["segments"][n - 1].get("own") or {}).get("source")
        if source and Path(source).is_file():
            path = source
        doc = register(path, f"{name} clip {n:02d}.mp4", f"Long take {project_id}")
        if not doc:
            raise LongShotError(f"Clip {n} could not be added to the library.")
        docs.append(doc)
    return docs


def clips_among(project_id: str, doc_ids: List[int], *, file_of=None) -> List[Dict[str, Any]]:
    """Which of these library files are clips of the take: [{"id", "clip",
    "current"}], ``clip`` the row's id and ``current`` whether the file is the
    clip the row holds now rather than an earlier version of it. Changes nothing."""
    p = load(project_id)
    if file_of is None:
        from backend.services.document_path_resolver import resolve_by_id as file_of
    rows = {}
    for seg in (p.get("plan") or {}).get("segments") or []:
        if _row_own(seg):
            continue
        for path in [v.get("path") for v in seg.get("versions") or []]:
            if path:
                rows[str(Path(path).resolve())] = {"clip": seg.get("id"), "current": False}
        if seg.get("path"):
            rows[str(Path(seg["path"]).resolve())] = {"clip": seg.get("id"), "current": True}
    found = []
    for doc_id in doc_ids:
        path = file_of(doc_id)
        row = rows.get(str(Path(path).resolve())) if path else None
        if row:
            found.append({"id": doc_id, **row})
    return found


def editor_project(project_id: str, *, store=None, register=None) -> Dict[str, Any]:
    """Hand a clip-by-clip take to the Video Editor: a new editor project named
    after the take, its bin holding the clips that are ready, in order up to
    the first that is not. The clips are registered in the library where they
    are; the take itself is not changed. Answers {"project_id", "name", "clips"}."""
    p = load(project_id)
    if not is_clips(p) or not p.get("plan"):
        raise LongShotError("this take is not made clip by clip")
    if not _ready_run(p):
        raise LongShotError("Make the first clip before opening the take in the Video Editor.")
    if store is None:
        from backend.config import STORAGE_DIR
        from backend.services.video_editor_projects import ProjectStore
        store = ProjectStore(os.path.join(STORAGE_DIR, "video-editor-projects"))
    name = (p.get("title") or "Long take").strip()
    try:
        docs = library_clips(project_id, register=register)
    except LongShotError as e:
        raise LongShotError(f"{str(e).rstrip('.')}, so the project was not made.") from e
    # The shape the Video Editor keeps for a clip in its bin.
    clips = [{"clipId": f"doc{doc['id']}", "documentId": doc["id"], "filename": doc["filename"],
              "kind": "video", "keptRanges": None, "durationSeconds": None} for doc in docs]
    project = store.create(name, editable={"timeline": {"bin": clips, "textElements": []}})
    return {"project_id": project["id"], "name": name, "clips": len(clips)}


def start_finish(project_id: str) -> Dict[str, Any]:
    """Queue the stitch (finish_clips) and mark it running.

    A finish that may take the GPU for minutes (a mouth pass, or the smoothing
    ``post_rife`` asks for) goes to the render worker, where it waits its turn
    behind a running render. While the take's own clips are being made it
    would wait behind them there, so that finish stays on the main worker as a
    stitch without the mouth pass; the stitch that ends the clip run makes it."""
    from backend.celery_app import RENDER_WORKER, celery
    with _locked(project_id):
        p = load(project_id)
        if not is_clips(p) or not p.get("plan"):
            raise LongShotError("this take is not made clip by clip")
        if not _ready_run(p):
            raise LongShotError("Make the first clip before finishing.")
        gpu = p.get("status") != "running"
        heavy = gpu and (bool(p["settings"].get("post_rife")) or _mouth_could_apply(p))
        p["finish"] = {**(p.get("finish") or {}), "status": "running", "error": None, "started_at": time.time()}
        save(p)
    celery.send_task("long_shot.finish", args=[project_id], kwargs={"gpu": gpu, "asked": True},
                     **({"queue": RENDER_WORKER.queue} if heavy else {}))
    return load(project_id)


# Frames RIFE is given per ComfyUI prompt when smoothing a joined take. The
# loader holds every frame it reads as float32, so a whole three-minute song at
# 832x480 would ask for tens of GB of RAM; 240 frames (15 s at 16 fps) is about
# 1.2 GB in and 2.3 GB out. Neighbouring pieces share one frame, and RIFE only
# looks at pairs of frames, so the pieces join into exactly the whole result.
RIFE_PIECE_FRAMES = 240


def _cannot_smooth() -> Optional[str]:
    """Why this install cannot smooth a video at all, or None. Asked before the
    RIFE node runs: without its weights here the node fetches them itself."""
    from backend.services.video_model_registry import interpolation_refusal
    return interpolation_refusal(2)


def _smooth_joined(project_id: str, p: Dict[str, Any], video: str, *, gpu: bool) -> Tuple[str, Optional[str]]:
    """(the video to go on with, why it was not smoothed or None). Smoothing is
    on unless a person turned it off, so what stops it never costs them the
    joined video: they get it as joined, with the reason."""
    if not gpu:
        return video, UNSMOOTHED_WAITS_FOR_CLIPS
    refused = _cannot_smooth()
    if refused:
        return video, str(refused)
    _set_phase(project_id, "smoothing")
    try:
        return _interpolate_stitched(video, int(_take_fps(p)), multiplier=2, owner=project_id), None
    except Exception as e:  # noqa: BLE001 — the reason goes on the take
        logger.warning("long shot %s: joined video not smoothed: %s", project_id, e)
        return video, str(e)[:300]


def _clean_cuts(video: str, cuts: List[int], multiplier: int = 2) -> str:
    """``video``, smoothed to ``multiplier`` times its rate, without the frames the smoothing made
    across a cut, which mix the two shots: the last frame before the cut is shown in their place.
    ``cuts`` are the first frames of the shots after a cut, counted before the smoothing."""
    mixed = "+".join(f"between(n,{c * multiplier - multiplier + 1},{c * multiplier - 1})" for c in cuts)
    out = str(Path(video).with_name(Path(video).stem + "_cuts.mp4"))
    # Dropped frames leave their time empty; fps fills it with the frame before.
    _ffmpeg(["-i", video, "-vf", f"select='not({mixed})',fps={_probe(video)['fps']:g}", "-an", "-c:v", "libx264",
             "-crf", "14", "-pix_fmt", "yuv420p", out], "cleaning the cuts")
    return out


def _interpolate_stitched(video: str, base_fps: int, *, multiplier: int = 2, owner: str) -> str:
    """Smooth a joined clip-by-clip video to ``base_fps * multiplier`` with
    ComfyUI's RIFE VFI node. It runs after the join so the step across a join
    is cut like every step inside a clip (interpolating each clip on its own
    made joins stand out, see CLIP_INTERPOLATION). Returns the smoothed file;
    raises LongShotError when ComfyUI or RIFE cannot do it."""
    from backend.services.comfyui_prompt_owner import job_owner
    from backend.services.comfyui_video_generator import get_video_generator
    from backend.services.gpu_resource_policy import gpu_session_when_free
    from backend.services.job_types import JobKind

    m = int(multiplier)
    out = str(Path(video).with_name(Path(video).stem + f"_rife{m}x.mp4"))
    total = _probe(video)["frames"]
    if total < 2:
        raise LongShotError("The joined video is too short to smooth.")
    gen = get_video_generator()
    if not gen._check_comfyui_connection():
        raise LongShotError(f"Smoothing to {base_fps * m} fps needs ComfyUI running; start ComfyUI or turn smoothing off.")
    work = Path(video).parent / f"rife_{time.time_ns()}"
    work.mkdir(parents=True, exist_ok=True)
    starts = list(range(0, total - 1, RIFE_PIECE_FRAMES))
    pieces: List[str] = []
    with gpu_session_when_free(JobKind.VIDEO_RENDER, f"long_shot_{owner}_rife", wait_s=1800,
                               evict_ollama=True, free_comfyui=True, vram_estimate_mb=4000,
                               cross_process=True, slot_id=f"video_render:long_shot_{owner}_rife",
                               lease_seconds=3600):
        uploaded = gen._upload_input_file(video, "video")
        if not uploaded:
            raise LongShotError("Could not hand the joined video to ComfyUI for smoothing.")
        for n, first in enumerate(starts):
            workflow = {
                "1": {"class_type": "VHS_LoadVideo", "inputs": {
                    "video": uploaded, "force_rate": 0, "custom_width": 0, "custom_height": 0,
                    "frame_load_cap": min(RIFE_PIECE_FRAMES + 1, total - first),
                    "skip_first_frames": first, "select_every_nth": 1}},
                "2": {"class_type": "RIFE VFI", "inputs": {
                    "frames": ["1", 0], "ckpt_name": "rife49.pth", "clear_cache_after_n_frames": 10,
                    "multiplier": m, "fast_mode": True, "ensemble": True, "scale_factor": 1.0,
                    "dtype": "float32", "torch_compile": False, "batch_size": 1}},
                "3": {"class_type": "VHS_VideoCombine", "inputs": {
                    "images": ["2", 0], "frame_rate": int(base_fps * m), "loop_count": 0,
                    "filename_prefix": f"long_take_rife_{owner}_{n}", "format": "video/h264-mp4",
                    "pix_fmt": "yuv420p", "crf": 12, "save_metadata": False, "trim_to_audio": False,
                    "pingpong": False, "save_output": True}},
            }
            prompt_id = gen._queue_prompt(workflow, owner=job_owner("long_shot", owner))
            if not prompt_id:
                raise LongShotError(f"ComfyUI would not take the smoothing job: {gen._last_queue_error or 'no reason given'}")
            try:
                outputs = gen._wait_for_completion(prompt_id, timeout=1800)
            finally:
                gen._forget_prompt(prompt_id)
            if not outputs:
                raise LongShotError("Smoothing failed on ComfyUI (is ComfyUI-Frame-Interpolation installed?).")
            got = [f for f in gen._download_result(outputs, work / str(n)) if f.endswith(".mp4")]
            if not got:
                raise LongShotError("Smoothing returned no video.")
            pieces.append(got[0])
    # Every piece after the first starts on the frame the one before ended on.
    inputs: List[str] = []
    chains = []
    for k, piece in enumerate(pieces):
        inputs += ["-i", piece]
        chains.append(f"[{k}:v]" + ("trim=start_frame=1," if k else "") + f"setpts=PTS-STARTPTS[v{k}]")
    # RIFE gives (n - 1) * m + 1 frames; the last frame is held m - 1 more so the
    # smoothed take lasts exactly as long as the joined one and the song still fits.
    graph = ";".join(chains) + ";" + "".join(f"[v{k}]" for k in range(len(pieces))) + \
        f"concat=n={len(pieces)}:v=1:a=0,tpad=stop={m - 1}:stop_mode=clone[out]"
    _ffmpeg([*inputs, "-filter_complex", graph, "-map", "[out]", "-r", str(int(base_fps * m)),
             "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", out], "joining the smoothed pieces")
    made = _probe(out)["frames"]
    if made != total * m:
        raise LongShotError(f"Smoothing came back {made} frames long; {total * m} were expected.")
    shutil.rmtree(work, ignore_errors=True)
    return out


# Frames a clip-by-clip take's clips are interpolated to, times the model's
# own rate. 1: as rendered (16 fps on Wan). Measured 2026-12-21 on two
# neighbouring clips (832x480, Lightning, same seed): interpolating each clip
# to 32 fps before joining made the join stand out, 2.01x the change around
# it against 1.14x at 16 fps, because the frames inside a clip become half
# steps while the step across the join stays whole. Smoother motion comes from
# post-stitch RIFE (settings.post_rife -> _interpolate_stitched).
CLIP_INTERPOLATION = 1


def _row_by_id(rows: List[Dict[str, Any]], row_id: str) -> Optional[Dict[str, Any]]:
    return next((r for r in rows if r.get("id") == row_id), None)


def run_clips(project_id: str, only: Optional[List[int]] = None, redo: Optional[int] = None) -> Dict[str, Any]:
    """Make the clips of a clip-by-clip take that are not ready: any picture
    still to be drawn first, then each clip from its own picture to the next
    (the last runs free). ``only`` names the clips to make; ``redo`` remakes
    one clip as a new variation and keeps the one it had.

    The take is read again before every clip and written back under its lock
    when the clip is done, so a picture added while a clip renders is found on
    the next look and is not overwritten. A clip that fails is marked and the
    rest are still made."""
    p = load(project_id)
    if p.get("status") != "running" or p.get("stage") != "segments":
        _begin(p, "segments")
    with _beating(p):
        return _run_clips(p, only, redo)


def _run_clips(claim: Dict[str, Any], only: Optional[List[int]], redo: Optional[int]) -> Dict[str, Any]:
    pid, run = claim["id"], claim.get("stage_started_at")

    def held() -> Dict[str, Any]:
        """The take as it is on disk now; raises when this run was stopped."""
        p = load(pid)
        if p.get("status") != "running" or p.get("stage_started_at") != run:
            raise LongShotStopped("stopped")
        return p

    length_only = False            # whether the clip being made differs from the one it replaces in length alone
    redo_seed: Dict[str, int] = {}  # row id -> the seed of the variation asked for
    tried: set = set()             # (row id, what it was made from): once each per run
    failed: Dict[str, str] = {}    # row id -> why
    face_tried: set = set()        # row ids rendered again because the face changed
    made = False                   # whether this run made a clip
    faces_read = False             # whether the pictures as they stand were compared with the first
    p = claim
    try:
        if not is_clips(claim):
            raise LongShotError("this take is not made clip by clip")
        wanted_ids = None
        with _locked(pid):
            p = held()
            segs = p["plan"]["segments"]
            for seg in segs:
                seg.setdefault("id", _row_id())
                seg.setdefault("versions", [])
            for k in p["plan"]["keyframes"]:
                k.setdefault("id", _row_id())
            if redo is not None:
                if not 0 <= int(redo) < len(segs):
                    raise LongShotError(f"no clip {redo}")
                if _row_own(segs[int(redo)]):
                    raise LongShotError("This clip is a video you brought in; there is nothing to render again.")
                # A new variation is a new seed. It is written to the row only with the
                # clip it made: a redo that fails or is stopped leaves the clip it had ready.
                redo_seed[segs[int(redo)]["id"]] = int.from_bytes(os.urandom(4), "big") & 0x7FFFFFFF
                wanted_ids = {segs[int(redo)]["id"]}
            elif only is not None:
                wanted_ids = {segs[int(i)]["id"] for i in only if 0 <= int(i) < len(segs)}
            for i in [i for i, seg in enumerate(segs) if seg["id"] in (wanted_ids or ())]:
                # A clip that carries on is made from the clip before it, so that one is made first when it is not ready.
                while i > 0 and clip_state(p, i) == "waiting_clip":
                    i -= 1
                    wanted_ids.add(segs[i]["id"])
            save(p)

        if is_song(claim) and any(e["sing"] for e in song_timeline(claim)):
            _ensure_song_vocals(pid, held)

        while True:
            if _who_pending(p):
                _set_phase(pid, "looking at the opening picture")
                who = _read_who(p)
                with _locked(pid):
                    p = held()
                    p["plan"].update(who)
                    _settle_clips(p)
                    save(p)

            # A picture still to be drawn, in build order.
            with _locked(pid):
                p = held()
                plan = p["plan"]
                pick = None
                # When clips were named, only the pictures they are made from are drawn.
                needed = _pictures_for(plan, wanted_ids) if wanted_ids else None
                for i in _keyframe_order(plan):
                    k = plan["keyframes"][i]
                    if needed is not None and i not in needed:
                        continue
                    if _carries([k]):
                        if _carry_current(p, i) or clip_state(p, i - 1) != "ready":
                            continue  # taken already, or its clip is made first
                    elif k.get("status") == "done" and k.get("path") and Path(k["path"]).exists():
                        continue
                    elif _waits_on_carried(p, i):
                        continue  # drawn once that clip is made
                    key = (k["id"], k.get("source"), plan["segments"][i - 1].get("path") if _carries([k]) else k.get("frame"))
                    if key in tried:
                        continue
                    tried.add(key)
                    pick = i
                    k.update(status="running", error=None)
                    save(p)
                    break
            if pick is not None:
                _draw_clip_picture(p, pick, held, failed)
                faces_read = False
                continue

            if not faces_read:
                faces_read = True
                marks = _read_pictures(p)
                unread = p.get("face_unread")
                if marks or unread:
                    with _locked(pid):
                        p = held()
                        p["face_unread"] = unread
                        for k in p["plan"]["keyframes"]:
                            if (marks.get(k.get("id")) or {}).get("path") == k.get("path") and k.get("path"):
                                k["likeness"] = marks[k["id"]]
                        save(p)

            with _locked(pid):
                p = held()
                plan = p["plan"]
                pick = None
                for i, seg in enumerate(plan["segments"]):
                    if wanted_ids is not None and seg["id"] not in wanted_ids:
                        continue
                    if _row_own(seg):
                        continue  # a brought-in video is never rendered
                    if seg["id"] not in redo_seed and clip_state(p, i) not in ("not_made", "out_of_date", "failed"):
                        continue
                    if clip_state(p, i) in ("waiting_picture", "waiting_clip", "making"):
                        continue
                    if _carries(plan["keyframes"][i:i + 1]) and not _carry_current(p, i):
                        continue  # the frame it opens on could not be taken
                    inputs = clip_inputs(p, i)
                    if seg["id"] in redo_seed:
                        inputs["seed"] = redo_seed[seg["id"]]
                    if seg["id"] in face_tried and _hold_the_end(p, i):
                        inputs["end"] = inputs["start"]
                    key = (seg["id"], json.dumps(inputs, sort_keys=True))
                    if key in tried:
                        continue
                    tried.add(key)
                    pick = i
                    was = seg.get("status")
                    length_only = _only_length_differs(seg, inputs)
                    seg.update(status="running", error=None)
                    save(p)
                    break
            if pick is None:
                break
            seg_id = plan["segments"][pick]["id"]
            frames = int(p["layout"]["frames_per_segment"] or 0)
            if _timed(p):
                # Such a take's layout is its longest clip; a clip that does not sing is the model's own length.
                frames = (int(inputs.get("frames") or clip_layout(1, inputs["model"])["frames_per_segment"])
                          if "voice" not in inputs else 0)
            pinned = [{"path": inputs["start"], "frame": 0}]
            if inputs.get("opens_still"):
                # Sets off from rest: the opening picture is held for these frames, then the clip moves.
                pinned.append({"path": inputs["start"], "frame": int(inputs["opens_still"])})
            if inputs["end"]:
                if inputs.get("rests"):
                    # Comes to rest: the clip arrives on its landing picture this many frames early and holds it.
                    pinned.append({"path": inputs["end"], "frame": frames - 1 - int(inputs["rests"])})
                pinned.append({"path": inputs["end"], "frame": frames - 1})
            _set_phase(pid, f"clip {pick + 1}")
            started = time.time()
            try:
                lip_sync_rec = None
                if "voice" in inputs:
                    seg_copy = _row_by_id(plan["segments"], seg_id)
                    path = _render_song_clip(
                        p, seg_copy, inputs,
                        on_phase=lambda phase: _set_phase(pid, phase),
                        should_stop=lambda: not _owns({"id": pid, "stage_started_at": run}))
                    lip_sync_rec = seg_copy.get("lip_sync")
                elif kept := _shorter_from(_row_by_id(plan["segments"], seg_id), inputs, frames):
                    path = _cut_clip(pid, seg_id, kept[0], frames) if kept[1] else kept[0]
                else:
                    on_card: List[float] = []  # when it got the GPU: the wait for it is not the clip's time

                    def phase(name: str) -> None:
                        if name == "sampling":
                            on_card.append(time.time())
                        _set_phase(pid, name)

                    path = _render_clip(
                        model=inputs["model"], prompt=inputs["prompt"], frames=frames, pinned=pinned,
                        settings={**p["settings"], "fps": p["layout"]["fps"]}, seed=inputs["seed"],
                        out_dir=project_dir(pid) / "segments", owner=pid, label=f"clip_{seg_id}",
                        interpolation=CLIP_INTERPOLATION, on_phase=phase,
                        should_stop=lambda: not _owns({"id": pid, "stage_started_at": run}))
                    if on_card:
                        _note_clip_time(p["settings"], frames, inputs["model"], time.time() - on_card[-1])
            except LongShotStopped:
                raise
            except Exception as e:  # noqa: BLE001 — one clip failing leaves the others to be made
                logger.exception("long shot %s: clip %d failed", pid, pick)
                failed[seg_id] = str(e)[:500]
                with _locked(pid):
                    p = held()
                    seg = _row_by_id(p["plan"]["segments"], seg_id)
                    if seg is not None:
                        seg.update(status="failed", error=failed[seg_id])
                        if seg_id in redo_seed:
                            # The clip it had is untouched and still the take's clip.
                            seg["status"] = was if was in ("done", "stale") else "pending"
                            _settle_clips(p)
                        save(p)
                redo_seed.pop(seg_id, None)
                if seg_id in face_tried:
                    # Only the second try, for the face, failed; the clip made first stands.
                    failed.pop(seg_id, None)
                continue
            face = None
            if "voice" not in inputs:
                _set_phase(pid, f"the face in clip {pick + 1}")
                face = _clip_face(p, pick, path)
            unread = p.get("face_unread")
            with _locked(pid):
                p = held()
                p["face_unread"] = unread
                seg = _row_by_id(p["plan"]["segments"], seg_id)
                if seg is None:
                    continue  # its picture was removed meanwhile; the file stays on disk
                second = seg_id in face_tried
                first_face = seg.get("likeness") or {}
                if second and face and (first_face.get("share") or 0) >= face["share"]:
                    # The first one kept the face better: it stays, the second is an earlier version.
                    redo_seed.pop(seg_id, None)
                    seg.setdefault("versions", []).insert(0, {
                        "id": _row_id(), "path": path, "made_from": inputs, "seed": inputs["seed"], "made_at": _now(),
                        "render_s": round(time.time() - started, 1), "lip_sync": None, "likeness": face})
                    seg.update(status="done", error=None)
                    _settle_clips(p)
                    save(p)
                    continue
                if seg.get("path") and seg["path"] != path and Path(seg["path"]).is_file():
                    seg.setdefault("versions", []).insert(0, {
                        "id": _row_id(), "path": seg["path"], "made_from": seg.get("made_from"),
                        "seed": (seg.get("made_from") or {}).get("seed"), "made_at": seg.get("made_at"),
                        "render_s": seg.get("render_s"), "lip_sync": seg.get("lip_sync"),
                        "likeness": seg.get("likeness"), "moves": seg.get("moves")})
                # An earlier version taken up again is the clip now, not also a version.
                seg["versions"] = [v for v in seg.get("versions") or [] if v.get("path") != path]
                seg.update(path=path, made_from=inputs, made_at=_now(), status="done", error=None,
                           render_s=round(time.time() - started, 1))
                if lip_sync_rec is not None:
                    seg["lip_sync"] = lip_sync_rec
                else:
                    seg.pop("lip_sync", None)
                if face:
                    seg["likeness"] = face
                else:
                    seg.pop("likeness", None)
                _note_landing(p, seg)
                asked_again = seg_id in redo_seed
                if asked_again:
                    seg["seed"] = redo_seed.pop(seg_id)
                # The second try for the face, when it is the one kept, is said on the row.
                if second:
                    seg["face_second"] = True
                else:
                    seg.pop("face_second", None)
                # A clip made again only for its length keeps the seed it had: the person is timing a clip
                # they chose, so it is not swapped for another try. A face that changed is still marked.
                if (face and face["held"] is False and not asked_again and not second and not length_only
                        and _face_worth_retry(p, pick)):
                    face_tried.add(seg_id)
                    redo_seed[seg_id] = int.from_bytes(os.urandom(4), "big") & 0x7FFFFFFF
                failed.pop(seg_id, None)
                _settle_clips(p)
                save(p)
            made = True
            _set_phase(pid, f"how clip {pick + 1} moves and joins")
            _learn_from_clips(pid, held, only=seg_id)

        if made:
            # Clips made before readings were kept, and joins whose clips changed by a version picked.
            _set_phase(pid, "reading the joins")
            _learn_from_clips(pid, held)
        with _locked(pid):
            p = held()
            plan = p["plan"]
            problems = [f"Clip {seg['index'] + 1} could not be made: {failed[seg['id']]}"
                        for seg in plan["segments"] if seg.get("id") in failed]
            problems += [f"Picture {k['index'] + 1} could not be made: {failed[k['id']]}"
                         for k in plan["keyframes"] if k.get("id") in failed and k.get("status") == "failed"]
            if wanted_ids is not None and not problems:
                for i in range(1, len(plan["keyframes"])):
                    j = _waits_on_carried(p, i)
                    if j and (not wanted_ids or {seg["id"] for seg in plan["segments"][i - 1:i + 1]} & wanted_ids):
                        problems.append(f"Picture {i + 1} is made from picture {j + 1}, which is the last frame of clip "
                                        f"{j}. Make the clips, and it is drawn when that one is ready.")
            _settle_clips(p)
            whole = not problems and len(_ready_run(p)) == len(plan["segments"])
            save(p)
            so_far = made and not whole and bool(_ready_run(p))
        if whole:
            # Every clip is ready: stitch them, so the take can be played whole.
            _set_phase(pid, "stitching")
            try:
                finish_clips(pid)
            except Exception as e:  # noqa: BLE001 — the clips are made; the stitch can be asked for again
                logger.exception("long shot %s: stitch after the last clip failed", pid)
                problems.append(f"The clips are made, but stitching them failed: {str(e)[:300]}")
        elif so_far:
            # Some clips are ready from the start: join those on the CPU, so the take can be watched as far
            # as it goes. Smoothing and the mouth pass are left to Finish and to the stitch of the whole take.
            _set_phase(pid, "stitching what is ready")
            try:
                finish_clips(pid, gpu=False, so_far=True)
            except Exception:  # noqa: BLE001 — the clips are made; Finish joins them when asked
                logger.exception("long shot %s: stitch of the clips ready so far failed", pid)
        with _locked(pid):
            p = held()
            done = whole and not problems and (p.get("finish") or {}).get("status") == "done"
            _end(p, error=" ".join(problems) or None, status="done" if done else "keyframes_ready")
    except LongShotStopped:
        logger.info("long shot %s: clips stopped", pid)
        p = load(pid)
    except Exception as e:  # noqa: BLE001
        logger.exception("long shot %s: clips failed", pid)
        try:
            p = held()
            _end(p, error=str(e))
        except LongShotStopped:
            p = load(pid)
    return p


def _only_length_differs(seg: Dict[str, Any], inputs: Dict[str, Any]) -> bool:
    """Whether the clip the row holds was made from what ``inputs`` asks for, but at another length."""
    made = seg.get("made_from") or {}
    if not seg.get("path") or not Path(seg["path"]).is_file() or made.get("frames") == inputs.get("frames"):
        return False
    return {k: v for k, v in made.items() if k != "frames"} == {k: v for k, v in inputs.items() if k != "frames"}


def _pictures_for(plan: Dict[str, Any], seg_ids: set) -> set:
    """The places of the pictures the clips in ``seg_ids`` are made from: each
    clip's own and the next, and every picture one of those is built from."""
    keys, need = plan["keyframes"], set()
    for i, seg in enumerate(plan["segments"]):
        if seg.get("id") in seg_ids:
            need.update(j for j in (i, i + 1) if j < len(keys))
    todo = list(need)
    while todo:
        j = _built_from(plan, todo.pop())
        if j is not None and j not in need:
            need.add(j)
            todo.append(j)
    return need


def _shorter_from(seg: Optional[Dict[str, Any]], inputs: Dict[str, Any], frames: int) -> Optional[Tuple[str, bool]]:
    """The clip of this row, or an earlier version of it, that already holds
    the clip asked for: an earlier version made from exactly the same things,
    or, for a clip that runs free, one made from them at a greater length,
    whose opening is the clip. A clip that lands on a picture has to be
    rendered at its length to land there, so only its exact version counts.
    Answers (the file, whether it is to be cut to ``frames``)."""
    if seg is None or "voice" in inputs:
        return None
    asked = {k: v for k, v in inputs.items() if k != "frames"}
    for row in [seg, *(seg.get("versions") or [])]:
        made = row.get("made_from") or {}
        if not row.get("path") or not Path(row["path"]).is_file():
            continue
        if made == inputs and row is not seg:
            return row["path"], False
        if not inputs.get("end") and {k: v for k, v in made.items() if k != "frames"} == asked:
            try:
                longer = int(_probe(row["path"])["frames"]) > frames
            except Exception:  # noqa: BLE001 — a file that cannot be read is not one to cut from
                longer = False
            if longer:
                return row["path"], True
    return None


def _cut_clip(pid: str, seg_id: str, source: str, frames: int) -> str:
    """The first ``frames`` frames of ``source`` as a new clip file of the take."""
    out = project_dir(pid) / "segments" / f"clip_{seg_id}_{time.time_ns()}.mp4"
    _ffmpeg(["-i", source, "-frames:v", str(int(frames)), "-an", "-c:v", "libx264", "-crf", "14",
             "-pix_fmt", "yuv420p", str(out)], "cutting the clip to its length")
    return str(out)


def _read_pictures(p: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """The likeness of every picture after the first whose file has not been
    read yet, by row id. Supplied and drawn pictures are read too: a clip
    morphs into whoever stands in the picture it lands on."""
    rows = [k for k in p["plan"]["keyframes"][1:] if k.get("status") == "done" and k.get("path")
            and k["path"] != p["plan"]["keyframes"][0].get("path")
            and (k.get("likeness") or {}).get("path") != k["path"]]
    found = _likeness(p, [k["path"] for k in rows])
    return {k["id"]: _likeness_mark(k["path"], f) for k, f in zip(rows, found) if f}


def _clip_face(p: Dict[str, Any], i: int, path: str) -> Optional[Dict[str, Any]]:
    """The likeness of clip ``i``'s file, for its row, or None when it was not read."""
    found = _likeness(p, [path], LIKENESS_CLIP_FRAMES)[0]
    return _likeness_mark(path, found) if found else None


def _face_worth_retry(p: Dict[str, Any], i: int) -> bool:
    """Whether another seed can bring the face back in clip ``i``: not when a
    picture it opens on or lands on already shows someone else."""
    seg = p["plan"]["segments"][i]
    if bridge_points.turns_from_camera(seg):
        # A clip told to turn, or to show its character from behind or the side, shows less
        # of the face on purpose; another seed would be asked to do the same.
        return False
    return not any(held_face(k) is False for k in p["plan"]["keyframes"][i:i + 2])


def _hold_the_end(p: Dict[str, Any], i: int) -> bool:
    """Whether clip ``i``, made again for its face, lands on its own opening
    picture. Only the last clip: the others land on the next one already.

    Measured 2026-12-25 on the last clip of a take from one photograph, whose
    face rose from looking down to looking ahead (the line is LIKENESS_HOLDS,
    0.70): running free it kept 0.60 and, on another seed, 0.61; landing on
    its own picture 0.74 and 0.76 on the same two seeds."""
    keys = p["plan"]["keyframes"]
    return i + 1 == len(keys) and not (is_song(p) or _has_own(p))


def _note_landing(p: Dict[str, Any], seg: Dict[str, Any]) -> None:
    """Keep on a clip's row whether its file lands on its own opening
    picture, so clip_inputs asks for the clip that is there."""
    made = seg.get("made_from") or {}
    at = next(i for i, row in enumerate(p["plan"]["segments"]) if row is seg)
    if _runs_free(p["plan"], at) and made.get("end") and made["end"] == made.get("start"):
        seg["lands_back"] = True
    else:
        seg.pop("lands_back", None)


def _taken_before(path: str, keyframe_id: str) -> str:
    """The file that already holds this carried picture, so going back to an
    earlier version of a clip finds the one made after it still good; else ``path``."""
    taken = Path(path)
    for other in sorted(taken.parent.glob(f"k_{keyframe_id}_*.png")):
        if other != taken and other.stat().st_size == taken.stat().st_size and other.read_bytes() == taken.read_bytes():
            taken.unlink()
            return str(other)
    return path


def _draw_clip_picture(p: Dict[str, Any], i: int, held, failed: Dict[str, str]) -> None:
    """Draw picture ``i`` of a clip-by-clip take from the copy ``p`` read just
    now, and write it back to its row under the take's lock."""
    pid, plan = p["id"], p["plan"]
    k = plan["keyframes"][i]
    _set_phase(pid, f"picture {i + 1}")
    started = time.time()
    try:
        if k["source"] == "file":
            raise LongShotError("its picture file is missing")
        if k["source"] == "edit" and not k.get("change"):
            fill_edit_changes(plan)
        if KEYFRAME_BUILDERS.get(plan.get("move") or "") == "track_from_first" and k["source"] == "nest" \
                and not k.get("background"):
            fill_track_backgrounds(plan)
        out = str(project_dir(pid) / "keyframes" / f"k_{k['id']}_{time.time_ns()}.png")
        path = _make_keyframe(p, i, out, int(p["settings"]["seed"]) + 1000 + i)
        if _carries([k]):
            path = _taken_before(path, k["id"])
        k.update(path=path, status="done", error=None, render_s=round(time.time() - started, 1))
    except LongShotStopped:
        raise
    except Exception as e:  # noqa: BLE001 — the clips that do not need this picture are still made
        logger.exception("long shot %s: picture %d failed", pid, i)
        failed[k["id"]] = str(e)[:500]
        k.update(status="failed", error=failed[k["id"]])
    with _locked(pid):
        now = held()
        row = _row_by_id(now["plan"]["keyframes"], k["id"])
        if row is not None:
            row.update({key: value for key, value in k.items() if key not in ("index", "t")})
            _settle_clips(now)
            save(now)


def _direct_clip(p: Dict[str, Any], i: int, row: Dict[str, Any], stale_seg: set, stale_kf: set) -> None:
    """Set or clear clip ``i``'s heading and the bridge point where it begins
    (bridge_points). Both are wording the clip is made from, so the clips whose
    wording changes are made again. A picture the take made is drawn again, as
    an edit of the one before it, when the view it should show changes; a
    picture the person brought stays as it is, and so does the first picture."""
    plan = p["plan"]
    segs, keys = plan["segments"], plan["keyframes"]
    seg = segs[i]
    if not is_clips(p):
        raise LongShotError("Headings and bridge points are set on a take made clip by clip.")
    try:
        heading = bridge_points.check_heading(row["heading"]) if "heading" in row else seg.get("heading")
        bridge = bridge_points.check_bridge(row["bridge_point"]) if "bridge_point" in row else seg.get("bridge_point")
    except ValueError as e:
        raise LongShotError(str(e)) from None
    if heading and _row_own(seg):
        raise LongShotError("This clip is a video you brought in; it plays as it is.")
    if "bridge_point" in row and bridge:
        if i == 0:
            raise LongShotError("The first clip begins at no join; a bridge point goes between two clips.")
        told = bridge_points.BRIDGES[bridge]
        if (told.get("after") and _row_own(seg)) or (told.get("before") and _row_own(segs[i - 1])):
            raise LongShotError("That bridge point directs a clip that is a video you brought in; it plays as it is.")
    views = [bridge_points.picture_view(segs, k) for k in range(len(keys))]
    if heading != seg.get("heading"):
        seg.update(heading=heading) if heading else seg.pop("heading", None)
        stale_seg.add(i)
    if bridge != seg.get("bridge_point"):
        seg.update(bridge_point=bridge) if bridge else seg.pop("bridge_point", None)
        stale_seg.update({i - 1, i} if i else {i})
    for k, was in enumerate(views):
        # A picture the take made, as an edit or drawn from its text (which is what a row edit
        # leaves every made picture as), is made again as an edit of the one before it, in the new view.
        if k and keys[k].get("source") in ("edit", "render") and bridge_points.picture_view(segs, k) != was:
            keys[k]["source"] = "edit"
            if keys[k]["status"] == "done":
                keys[k]["status"] = "stale"
            stale_kf.add(k)


def _clip_for_change(project_id: str, index: int) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    p = current(project_id)
    if p.get("status") == "running":
        raise LongShotError(_stage_running_error(p))
    segs = (p.get("plan") or {}).get("segments") or []
    if not is_clips(p) or not 0 <= int(index) < len(segs):
        raise LongShotError(f"no clip {index}")
    return p, segs[int(index)]


def pick_clip(project_id: str, index: int, version_id: str) -> Dict[str, Any]:
    """Make an earlier version of clip ``index`` the clip again; the one it
    replaces takes its place among the versions. Nothing renders."""
    with _locked(project_id):
        p, seg = _clip_for_change(project_id, index)
        chosen = _row_by_id(seg.get("versions") or [], version_id)
        if chosen is None or not Path(chosen["path"]).is_file():
            raise LongShotError("that version is not there any more")
        history.record(p)
        at = seg["versions"].index(chosen)
        seg["versions"][at] = {"id": _row_id(), "path": seg.get("path"), "made_from": seg.get("made_from"),
                               "seed": (seg.get("made_from") or {}).get("seed"), "made_at": seg.get("made_at"),
                               "render_s": seg.get("render_s"), "lip_sync": seg.get("lip_sync"),
                               "likeness": seg.get("likeness"), "moves": seg.get("moves")}
        if not seg["versions"][at]["path"]:
            del seg["versions"][at]
        seg.update(path=chosen["path"], made_from=chosen.get("made_from"), made_at=chosen.get("made_at"),
                   render_s=chosen.get("render_s"), error=None, status="done")
        for key in ("lip_sync", "likeness", "moves"):
            if chosen.get(key):
                seg[key] = chosen[key]
            else:
                seg.pop(key, None)
        # The clip is the one made with that seed; the row asks for it so it reads as ready.
        if (chosen.get("made_from") or {}).get("seed") is not None:
            seg["seed"] = chosen["made_from"]["seed"]
        if "voice" not in (chosen.get("made_from") or {}) and not _row_own(seg):
            # And at that length, which moves the clips after it in time.
            if (chosen.get("made_from") or {}).get("frames"):
                seg["clip_frames"] = int(chosen["made_from"]["frames"])
            else:
                seg.pop("clip_frames", None)
        _note_landing(p, seg)
        _settle_clips(p)
        return save(p)


def delete_clip_version(project_id: str, index: int, version_id: str) -> Dict[str, Any]:
    """Delete an earlier version of clip ``index``. Its file goes with it
    unless an undo step or a kept render still points at it."""
    with _locked(project_id):
        p, seg = _clip_for_change(project_id, index)
        chosen = _row_by_id(seg.get("versions") or [], version_id)
        if chosen is None:
            raise LongShotError("that version is not there any more")
        seg["versions"].remove(chosen)
        save(p)
        kept = json.dumps([p.get("plan"), p.get("undo"), p.get("redo"), p.get("versions")])
        target = Path(chosen["path"]).resolve() if chosen.get("path") else None
        if target and json.dumps(chosen["path"]) not in kept and project_dir(project_id).resolve() in target.parents \
                and target.suffix == ".mp4":
            target.unlink(missing_ok=True)
        return p


def run_segments(project_id: str, only: Optional[List[int]] = None, join_after: bool = True) -> Dict[str, Any]:
    """Render the take with the project's engine, then measure it."""
    p = load(project_id)
    if p.get("status") != "running" or p.get("stage") != "segments":
        _begin(p, "segments")
    with _beating(p):
        return _run_segments(p, only)


def _run_segments(p: Dict[str, Any], only: Optional[List[int]]) -> Dict[str, Any]:
    project_id = p["id"]
    plan, s, layout = p["plan"], p["settings"], p["layout"]
    try:
        missing = [k["index"] for k in plan["keyframes"] if k["status"] != "done" or not k.get("path")]
        if missing:
            raise LongShotError(f"keyframes not ready: {', '.join(str(i) for i in missing)}")

        def on_segment(i, status, value):
            seg = plan["segments"][i]
            if status == "done":
                seg.update(status="done", path=value, error=None)
            elif status == "failed":
                seg.update(status="failed", error=str(value)[:500])
            else:
                seg.update(status=status, error=None)
            _checkpoint(p)

        started = time.time()
        single = s.get("engine", "single_pass") == "single_pass"
        if single:
            for seg in plan["segments"]:
                seg.update(status="running", error=None)
            _checkpoint(p)
        keyframes = [k["path"] for k in plan["keyframes"]]
        # One conditioning covers a single-pass take, so every stretch carries
        # the take's prompt; the segment engines prompt each clip by its note.
        prompts = [take_prompt(plan) if _one_prompt(s) else _segment_prompt(plan, seg) for seg in plan["segments"]]
        fps_seg = layout["frames_per_segment"]
        dense = None
        turns = turn_pins(plan, layout) if single else []
        # Halfway pins are slid or scaled copies of whole keyframes: a track's
        # character stands still while its background slides, and a turn's
        # holds are pinned as given, so neither gets them.
        tracked = KEYFRAME_BUILDERS.get(plan.get("move") or "") == "track_from_first"
        positions = None
        if single and timeline.custom(plan):
            keyframes, prompts, positions = timeline.prepare(
                p, prompts, project_dir(project_id) / "keyframes" / "halfway")
        elif single and s.get("even_push", True) and not turns and not tracked:
            from backend.services.video_model_registry import model_capabilities
            lt = model_capabilities(s.get("segment_model") or SEGMENT_MODEL).get("long_take") or {}
            halfway = project_dir(project_id) / "keyframes" / "halfway"
            max_gap = int(lt.get("max_pin_gap") or 0)
            shifted = (KEYFRAME_BUILDERS.get(plan.get("move") or "") == "shift_from_first"
                       and all(k["source"] == "nest" for k in plan["keyframes"][1:]))
            if shifted:
                dense = densify_shifted(keyframes, prompts, fps_seg, max_gap, SHIFT_DIRECTIONS[plan["move"]],
                                        shift_step(s, plan["move"]), halfway)
            else:
                builder = KEYFRAME_BUILDERS.get(plan.get("move") or "") or ""
                anchor_slot = len(plan["keyframes"]) - 1 if builder == "nest_from_last" else 0
                known = None
                if builder.startswith("nest") and all(
                        k["source"] == "nest" for i, k in enumerate(plan["keyframes"]) if i != anchor_slot):
                    known = built_nest_transforms(keyframes, builder, float(s.get("nest_zoom") or DEFAULT_NEST_ZOOM),
                                                  s.get("nest_anchor") or (0.5, 0.5))
                dense = densify_nested(keyframes, prompts, fps_seg, max_gap, halfway, known)
            if dense:
                keyframes, prompts, fps_seg = dense["keyframes"], dense["prompts"], dense["frames_per_segment"]
                logger.info("long shot %s: keyframes built from their neighbours, %d halfway pins added (gap %d frames)",
                            project_id, dense["added"], fps_seg - 1)
        take = render_take(
            keyframes=keyframes, prompts=prompts,
            settings={**s, "fps": layout["fps"]}, out_dir=project_dir(project_id) / "segments",
            owner=project_id, frames_per_segment=fps_seg, on_segment=None if dense else on_segment,
            only=None if dense else only, existing=None if dense else [seg.get("path") for seg in plan["segments"]],
            on_phase=lambda phase: _set_phase(project_id, phase), should_stop=lambda: not _owns(p),
            extra_pins=turns or None, pin_frames=positions,
        )
        if take["segments"] is None:
            for seg in plan["segments"]:
                seg.update(status="done", path=None)
        raw = take["path"]
        sigma = float(s.get("tone_sigma") or 0)
        if sigma > 0:
            _set_phase(project_id, "tone")
            take["path"] = stabilise_tone(raw, str(Path(raw).with_name(Path(raw).stem + "_tone.mp4")), sigma)
        retime = None
        if dense and dense["transforms"] and take["seams"]:
            _set_phase(project_id, "retime")
            gap = take["seams"][0]  # frames between pins, after any interpolation
            pins = [i * gap for i in range(len(keyframes))]
            if len(pins) == len(dense["transforms"]) + 1:
                retime = retime_even_zoom(take["path"], str(Path(take["path"]).with_name(Path(raw).stem + "_even.mp4")),
                                          pins, _to_video_scale(dense["transforms"], keyframes[0], int(s["width"])))
                take["path"] = retime["path"]
        joins = {"pins": take["pins"]} if take.get("pins") else {}
        _set_phase(project_id, "measure")
        take["path"], report = _finish_joins(project_id, s, raw, take["path"], take["seams"], joins)
        if not _owns(p):
            raise LongShotStopped("stopped")
        p["raw_path"] = raw
        p["final_path"] = take["path"]
        p["final_stale"] = False
        p["render"] = {"engine": take["engine"], "seconds": round(time.time() - started, 1),
                       "interpolated": take["interpolated"], "seam_frames": take["seams"],
                       "halfway_pins": len(keyframes) - len(plan["keyframes"]), "retime": retime,
                       "prompt": take["prompt"], "speed_profile": s.get("speed_profile")}
        if joins:
            p["render"]["joins"] = joins
        p["seams"] = {"blend_frames": int(s.get("blend_frames") or 0), **report}
        _end(p, status="done")
    except LongShotStopped:
        logger.info("long shot %s: render stopped", project_id)
    except Exception as e:  # noqa: BLE001
        logger.exception("long shot %s: render failed", project_id)
        _end(p, error=str(e))
    return p


# ── join and measurement ─────────────────────────────────────────────────

def _probe(path: str) -> Dict[str, Any]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
         "-show_entries", "stream=nb_read_frames,r_frame_rate,width,height", "-of", "json", path],
        capture_output=True, text=True, timeout=120, check=True,
    )
    st = json.loads(out.stdout)["streams"][0]
    num, den = (st["r_frame_rate"].split("/") + ["1"])[:2]
    return {"frames": int(st["nb_read_frames"]), "fps": float(num) / float(den or 1),
            "width": int(st["width"]), "height": int(st["height"])}



# A stitch of more joins than this is measured at its joins only, without the
# whole-take pass of long_take_seams.measure: that pass read every frame twice,
# 31 s for a 40 s take at 832x480 (2026-12-21), which is a quarter of an hour
# on every Finish of a 20-minute take.
EXTENDED_REPORT_MAX_JOINS = 24


def _finish_joins(project_id: str, s: Dict[str, Any], raw: str, path: str, seams: List[int],
                  joins: Dict[str, Any], still_floor: bool = False,
                  joins_only: bool = False, cuts: Sequence[int] = ()) -> Tuple[str, Dict[str, Any]]:
    """Run the after-render join pass a take asks for (detail_sigma) on
    ``path`` and measure the result. A pass that fails
    is logged and recorded under joins["failed"], and the take keeps the
    video from before it: an optional pass never costs a finished render.
    Returns the finished path and the seam report."""
    def attempt(name: str, phase: str, run):
        try:
            _set_phase(project_id, phase)
            return run()
        except LongShotStopped:
            raise
        except Exception as e:  # noqa: BLE001
            logger.exception("long shot %s: the %s pass failed; the take keeps the video from before it",
                             project_id, name)
            joins.setdefault("failed", {})[name] = str(e)[:300]
            return None

    stem = Path(raw).with_name(Path(raw).stem)
    detail = float(s.get("detail_sigma") or 0)
    if detail > 0:
        from backend.services import long_take_seams
        done = attempt("detail", "detail", lambda: long_take_seams.stabilize_detail(
            path, f"{stem}_detail.mp4", detail))
        if done:
            path = done.pop("path")
            joins["detail"] = done
    report = None
    if not (joins_only and len(seams) > EXTENDED_REPORT_MAX_JOINS):
        report = attempt("extended_report", "measure", lambda: continuity_report(
            path, seams, extended=True, still_floor=still_floor, joins_only=joins_only, cuts=cuts))
    if report is None:
        _set_phase(project_id, "measure")
        report = continuity_report(path, seams, still_floor=still_floor, joins_only=joins_only, cuts=cuts)
    return path, report


# The most clips one encode joins. A longer row is joined in groups of this
# many and the groups are put end to end without encoding again, so a take of
# hundreds of clips never has them all open at once.
JOIN_CHUNK = 16


def _join_in_groups(clips: List[str], output: str, drop_leading: Union[int, List[int]],
                    cache_dir: Optional[Path] = None, size: Optional[Tuple[int, int]] = None) -> Dict[str, Any]:
    """Join a long row in groups of JOIN_CHUNK. With ``cache_dir`` each encoded
    group is kept there under a name made from its clips, and a later join
    whose group is the same reuses it; groups no longer used are cleared.
    ``drop_leading`` and ``size`` are as join_clips takes them."""
    import hashlib
    parts_dir = Path(cache_dir) if cache_dir else Path(output).with_name(Path(output).stem + "_parts")
    parts_dir.mkdir(parents=True, exist_ok=True)
    try:
        parts, seams, pos, fps = [], [], 0, None
        for g, start in enumerate(range(0, len(clips), JOIN_CHUNK)):
            group = clips[start:start + JOIN_CHUNK]
            drop = drop_leading[start:start + JOIN_CHUNK] if isinstance(drop_leading, list) else drop_leading
            named = [group, drop, g > 0] + ([list(size)] if size else [])
            key = hashlib.sha1(json.dumps(named).encode()).hexdigest()[:16]
            part, facts = parts_dir / f"part_{key}.mp4", parts_dir / f"part_{key}.json"
            joined = None
            if cache_dir and part.is_file() and facts.is_file():
                try:
                    joined = json.loads(facts.read_text())
                except ValueError:
                    joined = None
            if joined is None:
                joined = join_clips(group, str(part), drop_leading=drop, drop_first=g > 0, size=size)
                facts.write_text(json.dumps(joined))
            if g > 0:
                seams.append(pos)
            seams += [pos + x for x in joined["seams"]]
            pos += joined["frames"]
            fps = fps or joined["fps"]
            parts.append(part)
        listing = parts_dir / "parts.txt"
        listing.write_text("".join(f"file '{x.name}'\n" for x in parts))
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
                        "-c", "copy", "-movflags", "+faststart", output],
                       check=True, capture_output=True, text=True, timeout=1800, cwd=str(parts_dir))
        if cache_dir:
            used = {x.stem for x in parts}
            for old in parts_dir.glob("part_*"):
                if old.stem not in used:
                    old.unlink(missing_ok=True)
        return {"seams": seams, "frames": pos, "fps": fps}
    finally:
        if not cache_dir:
            shutil.rmtree(parts_dir, ignore_errors=True)


def join_clips(clips: List[str], output: str, *, blend_frames: int = 0, drop_leading: Union[int, List[int]] = 1,
               drop_first: bool = False, cache_dir: Optional[Path] = None,
               size: Optional[Tuple[int, int]] = None) -> Dict[str, Any]:
    """Join clips whose openings repeat the end of the clip before them.

    Each clip after the first loses its first ``drop_leading`` frames (1 when
    neighbours share one keyframe; the handoff length when a clip starts on
    the previous clip's tail). A list gives each clip its own count, one per
    clip, the first used only with ``drop_first`` (a blend takes one count).
    With ``blend_frames`` > 0 the end of one clip dissolves into the next
    instead. Returns the output frame of every seam (the first frame that came
    from the later clip). More than JOIN_CHUNK clips are joined in groups (not
    with a blend). ``drop_first`` trims the first clip too, for a group that
    follows another. Every clip is scaled to ``size`` (width, height), or to
    the first clip's size without one."""
    if not clips:
        raise LongShotError("no clips to join")
    if isinstance(drop_leading, (list, tuple)):
        drops = [int(x) for x in drop_leading]
        if len(drops) != len(clips):
            raise LongShotError(f"{len(drops)} drop counts for {len(clips)} clips")
        if blend_frames > 0:
            raise LongShotError("a blend takes one drop count for every join")
        drop_leading = drops
    if len(clips) > JOIN_CHUNK:
        if blend_frames > 0:
            raise LongShotError(f"a blend joins at most {JOIN_CHUNK} clips")
        return _join_in_groups(clips, str(Path(output).resolve()), drop_leading, cache_dir, size)
    info = [_probe(c) for c in clips]
    fps = info[0]["fps"]
    w, h = (int(size[0]), int(size[1])) if size else (info[0]["width"], info[0]["height"])
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for c in clips:
        cmd += ["-i", c]
    chains, seams = [], []
    if blend_frames <= 0:
        pos = 0
        for i, meta in enumerate(info):
            trimmed = i > 0 or drop_first
            cut = drop_leading[i] if isinstance(drop_leading, list) else drop_leading
            trim = f"trim=start_frame={cut}," if trimmed else ""
            chains.append(f"[{i}:v]{trim}setpts=PTS-STARTPTS,scale={w}:{h},fps={fps}[v{i}]")
            if i > 0:
                seams.append(pos)
            pos += meta["frames"] - (cut if trimmed else 0)
        graph = ";".join(chains) + ";" + "".join(f"[v{i}]" for i in range(len(clips))) \
            + f"concat=n={len(clips)}:v=1:a=0[out]"
        total = pos
    else:
        k = int(blend_frames)
        for i in range(len(clips)):
            trim = "" if i == 0 or drop_leading <= 1 else f"trim=start_frame={drop_leading - 1},"
            chains.append(f"[{i}:v]{trim}setpts=PTS-STARTPTS,scale={w}:{h},fps={fps},settb=AVTB[v{i}]")
        graph = ";".join(chains)
        last, length = "v0", info[0]["frames"]
        for i in range(1, len(clips)):
            frames_i = info[i]["frames"] - (drop_leading - 1 if drop_leading > 1 else 0)
            offset = (length - k) / fps
            graph += f";[{last}][v{i}]xfade=transition=fade:duration={k / fps:.4f}:offset={offset:.4f}[x{i}]"
            seams.append(length - k // 2)
            last, length = f"x{i}", length + frames_i - k
        graph = graph + f";[{last}]null[out]"
        total = length
    cmd += ["-filter_complex", graph, "-map", "[out]", "-c:v", "libx264", "-preset", "slow",
            "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart", output]
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=1800)
    return {"seams": seams, "frames": total, "fps": fps}


def _transitions(video: str, width: int = 320, flow_at: Optional[set] = None) -> Dict[str, Any]:
    """Per transition between neighbouring frames: mean pixel change, mean
    optical-flow vector (the apparent motion) and mean brightness. With
    ``flow_at`` (transition numbers) the optical flow, which is nearly all of
    the cost, is worked out only there and reads (0, 0) elsewhere."""
    import cv2
    import numpy as np
    cap = cv2.VideoCapture(video)
    prev_gray, prev = None, None
    change, flow, bright = [], [], []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        small = cv2.resize(frame, (width, max(1, int(width * frame.shape[0] / frame.shape[1]))))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        bright.append(float(gray.mean()))
        if prev is not None:
            change.append(float(np.abs(small.astype(np.float32) - prev.astype(np.float32)).mean()))
            if flow_at is None or len(flow) in flow_at:
                f = cv2.calcOpticalFlowFarneback(prev_gray, gray, None, 0.5, 3, 15, 3, 5, 1.2, 0)
                flow.append((float(f[..., 0].mean()), float(f[..., 1].mean())))
            else:
                flow.append((0.0, 0.0))
        prev, prev_gray = small, gray
    cap.release()
    return {"change": change, "flow": flow, "brightness": bright}


def _still_floor(t: Dict[str, Any]) -> float:
    """The take's typical frame-to-frame change (its median). A join measured
    against the frames around it reads as a jump when those frames stand
    nearly still, though it changes no more than the take's own motion does.
    Measured 2026-12-21 on a 25 s clip-by-clip take whose last clip holds on a
    still camp: that join read 6.06x its surroundings (change 3.90 against
    0.64) and looked continuous; the take's median change was 8.67, and its
    joins in moving footage changed 4.07 to 9.43."""
    import numpy as np
    return float(np.median(t["change"])) if t["change"] else 0.0


def _seam_row(t: Dict[str, Any], s: int, window: int, floor: Optional[float] = None) -> Dict[str, Any]:
    import numpy as np
    change, flow, bright = t["change"], t["flow"], t["brightness"]
    j = s - 1  # transition from frame s-1 to s
    around = [k for k in range(max(0, j - window), min(len(change), j + window + 1)) if k != j]
    if not 0 <= j < len(change) or not around:
        return {"frame": s, "ratio": None, "reason": "outside the video"}
    base = float(np.median([change[k] for k in around]))
    v = np.array(flow[j])
    v_med = np.median(np.array([flow[k] for k in around]), axis=0)
    speed = float(np.median([np.hypot(*flow[k]) for k in around]))
    b_steps = [abs(bright[k + 1] - bright[k]) for k in around]
    ratio = round(change[j] / base, 2) if base > 1e-6 else None
    motion_jump = float(np.hypot(*(v - v_med)))
    return {
        "frame": s,
        "ratio": ratio,
        "change": round(change[j], 3),
        "median_change_around": round(base, 3),
        # How far the apparent motion across the seam departs from the motion
        # around it, in pixels per frame at 320 px wide, and relative to that speed.
        "motion_jump_px": round(motion_jump, 3),
        "motion_jump_rel": round(motion_jump / speed, 2) if speed > 0.05 else None,
        "brightness_step": round(abs(bright[s] - bright[j]), 3),
        "median_brightness_step_around": round(float(np.median(b_steps)), 3),
        # With a floor (_still_floor), a join is flagged only when it also changes more than the take usually does.
        "flagged": bool(ratio is not None and ratio > SEAM_FLAG_RATIO and (floor is None or change[j] > floor)),
    }


def measure_seams(video: str, seams: List[int], *, window: int = SEAM_WINDOW,
                  extended: bool = False) -> List[Dict[str, Any]]:
    """One row per seam: the frame-to-frame change across it against the
    change around it. With ``extended`` each row also carries what
    backend/services/long_take_seams.measure reads there (the step in detail,
    in speed and direction, the change motion does not explain and the ghost
    score); the keys a row has without it are unchanged."""
    t = _transitions(video)
    rows = [{"seam": n, **_seam_row(t, s, window)} for n, s in enumerate(seams)]
    if extended and seams:
        from backend.services import long_take_seams
        more = long_take_seams.measure(video, seams, window=window)["rows"]
        rows = [{**{k: v for k, v in extra.items() if k not in ("seam", "frame", "reason")}, **row}
                for row, extra in zip(rows, more)]
    return rows


def continuity_report(video: str, seams: List[int], *, window: int = SEAM_WINDOW, top: int = 5,
                      extended: bool = False, still_floor: bool = False, joins_only: bool = False,
                      cuts: Sequence[int] = ()) -> Dict[str, Any]:
    """The known seams measured, plus the hardest jumps anywhere in the take:
    a single pass has no clip seams but may still show its window joins.
    With ``extended`` the report gains "extended": the whole of
    backend/services/long_take_seams.measure for the take. ``cuts`` are the
    seams where the video is meant to cut: they are listed under "cuts" and
    are neither measured as joins nor counted as jumps."""
    import numpy as np
    cuts = sorted(set(cuts))
    joins = [(n, s) for n, s in enumerate(seams) if s not in cuts]
    seams = [s for _, s in joins]
    # joins_only: the motion is measured only around the joins, so the cost follows their number, not the length.
    near = {j for s in seams for j in range(s - window - 2, s + window + 2)} if joins_only else None
    t = _transitions(video, flow_at=near)
    # still_floor: do not flag a join or jump that changes no more than the take's own motion (_still_floor).
    floor = _still_floor(t) if still_floor else None
    rows = [{"seam": n, **_seam_row(t, s, window, floor)} for n, s in joins]
    change = t["change"]
    spikes = []
    for j in range(len(change)):
        if j + 1 in cuts:
            continue
        around = [change[k] for k in range(max(0, j - window), min(len(change), j + window + 1)) if k != j]
        base = float(np.median(around)) if around else 0.0
        if base > 1e-6:
            spikes.append((change[j] / base, j + 1))
    spikes.sort(reverse=True)
    report = {
        "flag_ratio": SEAM_FLAG_RATIO,
        "frames": len(t["brightness"]),
        "rows": rows,
        "hardest_jumps": [{"frame": f, "ratio": round(r, 2),
                           "flagged": bool(r > SEAM_FLAG_RATIO and (floor is None or change[f - 1] > floor))}
                          for r, f in spikes[:top]],
        **({"cuts": cuts} if cuts else {}),
    }
    if extended:
        from backend.services import long_take_seams
        report["extended"] = long_take_seams.measure(video, seams, window=window, top=top)
    return report


def run_join(project_id: str, blend_frames: Optional[int] = None) -> Dict[str, Any]:
    """Join the rendered segments again (segment engines only), e.g. with a
    different blend."""
    p = load(project_id)
    if p.get("status") != "running" or p.get("stage") != "join":
        _begin(p, "join")
    with _beating(p):
        return _run_join(p, blend_frames)


def _run_join(p: Dict[str, Any], blend_frames: Optional[int]) -> Dict[str, Any]:
    project_id = p["id"]
    try:
        s = p["settings"]
        if is_clips(p):
            raise LongShotError("This take is made clip by clip; Finish stitches its clips.")
        if s.get("engine", "single_pass") == "single_pass":
            raise LongShotError("a single-pass take has no segments to join")
        segs = p["plan"]["segments"]
        not_ready = [g["index"] for g in segs if g["status"] != "done" or not g.get("path")]
        if not_ready:
            raise LongShotError(f"segments not ready: {', '.join(str(i) for i in not_ready)}")
        k = int(s.get("blend_frames") or 0) if blend_frames is None else int(blend_frames)
        hand = int(s.get("handoff_frames") or 9) if s.get("engine") == "handoff" else 1
        out = str(project_dir(project_id) / f"long_shot_{time.time_ns()}.mp4")
        joined = join_clips([g["path"] for g in segs], out, blend_frames=k, drop_leading=hand)
        p["raw_path"] = out
        sigma = float(s.get("tone_sigma") or 0)
        if sigma > 0:
            out = stabilise_tone(out, str(Path(out).with_name(Path(out).stem + "_tone.mp4")), sigma)
        joins: Dict[str, Any] = {}
        out, report = _finish_joins(project_id, s, p["raw_path"], out, joined["seams"], joins)
        p["final_path"] = out
        p["final_stale"] = False
        if joins:
            p.setdefault("render", {})["joins"] = joins
        p["seams"] = {"blend_frames": k, **report}
        _end(p, status="done")
    except Exception as e:  # noqa: BLE001
        logger.exception("long shot %s: join failed", project_id)
        _end(p, error=str(e))
    return p
