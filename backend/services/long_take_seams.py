"""Long takes: measuring and smoothing the joins at pinned keyframes.

A single-pass take (backend/services/long_shot.py) passes through a pinned
keyframe every few seconds. This module holds what looks at those joins and
what works on them after the render, all on the CPU:

measure           per join: the step in detail (two bands), in apparent motion
                  (speed, direction, camera), how much of the picture changed
                  that motion does not explain, and how much the frames read
                  as a dissolve; each also set against the take's frames away
                  from its joins. Under "pace": how fast each clip between
                  joins moves (zoom rate or background speed, in eighths),
                  the pace of each clip over the one before it, and whether
                  motion alternates between full and part steps (cadence).
                  Runs on any mp4.
contact_sheet     the frames on each side of every join, side by side.
mouth_strips      every frame's mouth, a result over its source, above the
                  voice, the words, the cue and the frame's numbers.
prepare_pin       a keyframe still brought closer to what the video model
                  renders before it is pinned (size, softening, grain).
stabilize_detail  hold each frame's fine detail to a course smoothed over
                  time, the counterpart of long_shot.stabilise_tone.
seam_step         the step a patch pasted back into a frame leaves at its
                  feathered edge, against the untouched frame.
detail_ratio, boil, pump, flow_residual
                  the patch's skin detail, texture boil, brightness pumping
                  and unexplained motion, each read against the source.
mouth_report      a mouth pass against the footage it was made from, frame by
                  frame: seam, color, identity, skin detail, flicker, joins
                  and pace in one JSON, with its strips and with what could
                  not be measured and why. The ``mouth`` command below
                  runs it on a pair of videos without the app; with
                  ``--take <id> --paint`` it runs the whole paint stage of a
                  finish on a take's finished video and leaves the take's
                  own record as it was.

The flag levels below were set on synthetic clips (backend/tests/
test_long_take_seams.py) and first compared with rendered takes by
scripts/long_take_join_lab.py (docs/long-take/DIAGNOSIS.md).

    python -m backend.services.long_take_seams take.mp4 --seams 80,160,240 --sheet joins.png
    python -m backend.services.long_take_seams mouth --result after.mp4 --source take.mp4 --joins 81,161 --out report_folder
    python -m backend.services.long_take_seams mouth --take <id> --paint --seed 42
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence

# A join whose fine detail is this many times its surroundings (or one over
# it), whose speed is this many times, whose direction turns by this many
# degrees, or whose ghost score passes this level, is flagged.
DETAIL_FLAG_RATIO = 1.2
SPEED_FLAG_RATIO = 1.5
DIRECTION_FLAG_DEG = 20.0
GHOST_FLAG = 0.3
RESIDUAL_FLAG_RATIO = 1.5
# A join counts as one a viewer could find when any measure stands this many
# typical deviations above the take's frames away from its joins. The floors
# are the least deviation counted as typical, so a take that is nearly
# perfect away from its joins does not make every join stand out.
FINDABLE_DEVIATIONS = 6.0
DEVIATION_FLOORS = {"detail_fine": 0.01, "detail_mid": 0.01, "speed": 0.02, "camera": 0.03,
                    "residual": 0.1, "ghost": 0.03}
# Gray levels of unexplained change (at FLOW_WIDTH) taken as always there, so
# the fraction of a level a second encode adds to a clean clip is not a rise.
RESIDUAL_FLOOR = 1.0
FLOW_WIDTH = 320
SEAM_WINDOW = 8
# Frames on each side of a join that belong to it.
SEAM_REACH = 2
MEASURES = ("detail_fine", "detail_mid", "speed", "camera", "residual", "ghost")

# Pace and cadence of each clip between joins. Starting lines, not tuned: on a
# three-clip Lightning walk (241 frames, joins at 81 and 161) the clips read
# 0.56, 0.67 and 0.13 percent of zoom per frame and a lag-1 autocorrelation of
# -0.65, -0.65 and -0.40, where every other transition was a part step.
#
# The outer strips taken as background when no subject box is known (100 of
# 416 columns on each side in that measurement).
PACE_SIDE_SHARE = 0.24
# A take is paced by its zoom when any clip zooms at least this many percent
# per frame, else by its background speed. In a take paced by its zoom this is
# also the rate under which a clip is taken as still (see PACE_SPEED_MIN).
PACE_ZOOM_MIN_PCT = 0.05
# A clip's pace over the pace of the clip before it, outside this, is flagged.
PACE_RATIO_RANGE = (0.8, 1.25)
# A clip with an eighth under this share of its own mean pace is uneven.
PACE_EIGHTH_MIN = 0.6
# Background speed, px per frame at FLOW_WIDTH, under which a clip of a take
# paced by its speed is taken as still (the level _seam_row uses for
# speed_change). A still clip is never uneven, and a join between two still
# clips has no ratio: there it would be one flow noise over another.
PACE_SPEED_MIN = 0.05
# Motion that alternates: neighboring transitions' speeds, with the trend
# removed, correlate below the first, and ripple by at least the second share
# of the mean speed. A steady clip's flow has a little noise of its own whose
# autocorrelation means nothing; the walk's alternating series rippled by
# about a quarter of its mean.
CADENCE_AUTOCORR_MIN = -0.3
CADENCE_RIPPLE_MIN = 0.1
# Transitions the trend is averaged over, and the share of the trend under
# which a transition is a part step.
CADENCE_TREND = 9
CADENCE_PART = 0.8


class SeamError(RuntimeError):
    pass


# ── reading and writing ──────────────────────────────────────────────────

def _frames(video: str) -> Iterator[Any]:
    import cv2
    cap = cv2.VideoCapture(video)
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                return
            yield frame
    finally:
        cap.release()


def _fps(video: str) -> float:
    import cv2
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 16
    cap.release()
    return float(fps)


class _Writer:
    """An mp4 written frame by frame, encoded as the take's other passes are,
    or with ``lossless`` pixel for pixel, for a video only a meter reads."""

    def __init__(self, dst: str, width: int, height: int, fps: float, lossless: bool = False):
        codec = (["-c:v", "libx264rgb", "-preset", "ultrafast", "-crf", "0"] if lossless
                 else ["-c:v", "libx264", "-preset", "slow", "-crf", "16", "-pix_fmt", "yuv420p"])
        self.proc = subprocess.Popen(
            ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{width}x{height}",
             "-r", str(fps), "-i", "-", *codec, "-movflags", "+faststart", dst],
            stdin=subprocess.PIPE)

    def write(self, frame) -> None:
        import numpy as np
        self.proc.stdin.write(np.ascontiguousarray(frame).tobytes())

    def close(self, what: str) -> None:
        self.proc.stdin.close()
        if self.proc.wait() != 0:
            raise SeamError(f"ffmpeg could not write {what}")


# ── measurement ──────────────────────────────────────────────────────────

def _bands(gray) -> tuple:
    """(fine, mid) detail of a frame: the spread of what a small blur removes
    (grain and the finest texture), and of what a wider blur removes after it."""
    import cv2
    g = gray.astype("float32")
    k = max(1.0, g.shape[1] / 832.0)
    b1 = cv2.GaussianBlur(g, (0, 0), k)
    b2 = cv2.GaussianBlur(b1, (0, 0), 3 * k)
    return float((g - b1).std()), float((b1 - b2).std())


def _camera(flow, grid) -> tuple:
    """The flow field as one camera motion: (across, down, zoom, roll), each in
    pixels per frame at the field's size (zoom and roll at the mean radius)."""
    x, y, r2, radius = grid
    u, v = flow[..., 0], flow[..., 1]
    tx, ty = float(u.mean()), float(v.mean())
    zoom = float(((u - tx) * x + (v - ty) * y).sum() / r2)
    roll = float(((v - ty) * x - (u - tx) * y).sum() / r2)
    return tx, ty, zoom * radius, roll * radius


def _residual(before, frame, flow, grid_xy) -> float:
    """Mean change from ``before`` to ``frame`` left once ``before`` is
    carried along the flow between them: what was repainted, not moved."""
    import cv2
    import numpy as np
    gx, gy = grid_xy
    carried = cv2.remap(before, gx - flow[..., 0], gy - flow[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    h, w = frame.shape
    my, mx = max(1, h // 12), max(1, w // 12)
    return float(np.abs(frame.astype(np.float32) - carried.astype(np.float32))[my:h - my, mx:w - mx].mean())


def _background(shape: tuple, box: Optional[Sequence[float]]):
    """The pixels of a flow field of ``shape`` (height, width) taken as
    background. With no box, the two outer strips of PACE_SIDE_SHARE of the
    width. With a face box (x0, y0, x1, y1 at the field's size), everything
    outside the subject: the columns within 1.5 face widths of the box's
    center, from half a face height above the box to the bottom of the frame
    (the face stands for the body under it). A subject that leaves under a
    tenth of the frame falls back to the strips."""
    import numpy as np
    h, w = shape
    mask = np.zeros((h, w), bool)
    if box is not None:
        x0, y0, x1, y1 = (float(v) for v in box)
        middle, reach = (x0 + x1) / 2, 1.5 * abs(x1 - x0)
        left, right = max(0, int(math.floor(middle - reach))), min(w, int(math.ceil(middle + reach)) + 1)
        top = max(0, int(math.floor(min(y0, y1) - abs(y1 - y0) / 2)))
        mask[:] = True
        mask[top:, left:right] = False
        if mask.sum() >= 0.1 * mask.size:
            return mask
        mask[:] = False
    side = max(1, int(round(PACE_SIDE_SHARE * w)))
    mask[:, :side] = True
    mask[:, w - side:] = True
    return mask


def _pace_fit(mask, grid) -> tuple:
    """What _zoom_and_speed needs of a background mask, worked out once."""
    x, y = grid[0][mask], grid[1][mask]
    x, y = x - x.mean(), y - y.mean()
    return mask, x, y, float((x * x + y * y).sum())


def _zoom_and_speed(flow, fit) -> tuple:
    """(zoom, speed) of the background of a flow field. Zoom is ``s`` of the
    least-squares fit ``flow = s * (position - center) + t`` as a fraction per
    frame, negative when the picture shrinks toward its center; speed is the
    median flow length in pixels per frame."""
    import numpy as np
    mask, x, y, spread = fit
    u, v = flow[..., 0][mask], flow[..., 1][mask]
    zoom = float(((u - u.mean()) * x + (v - v.mean()) * y).sum() / spread) if spread > 0 else 0.0
    return zoom, float(np.median(np.hypot(u, v)))


def scan(video: str, width: int = FLOW_WIDTH, boxes: Optional[Sequence[Any]] = None) -> Dict[str, List[Any]]:
    """Per frame: fine and mid detail (full size). Per transition between
    neighboring frames: mean flow speed, the camera motion and the change
    the flow does not explain, at ``width`` pixels across; and over the
    background alone, the zoom rate ("zoom") and the median flow speed
    ("bg_speed"). ``boxes`` holds one face box per frame in the video's own
    pixels (or None for a frame without one); the subject under the box of
    the frame a transition arrives at is left out of the background."""
    import cv2
    import numpy as np
    fine, mid, speed, camera, residual, zoom, bg_speed = [], [], [], [], [], [], []
    before = None
    grid = grid_xy = None
    fit_box: Any = ()
    fit = None
    for index, frame in enumerate(_frames(video)):
        full = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        f, m = _bands(full)
        fine.append(f)
        mid.append(m)
        gray = cv2.resize(full, (width, max(1, int(width * frame.shape[0] / frame.shape[1]))),
                          interpolation=cv2.INTER_AREA)
        if grid is None:
            h, w = gray.shape
            ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
            grid_xy = (xs, ys)
            x, y = xs - (w - 1) / 2, ys - (h - 1) / 2
            r2 = float((x * x + y * y).sum())
            grid = (x, y, r2, math.sqrt(r2 / x.size))
        if before is not None:
            flow = cv2.calcOpticalFlowFarneback(before, gray, None, 0.5, 3, 15, 3, 5, 1.2, 0)
            speed.append(float(np.hypot(flow[..., 0], flow[..., 1]).mean()))
            camera.append(_camera(flow, grid))
            residual.append(_residual(before, gray, flow, grid_xy))
            box = boxes[index] if boxes is not None and index < len(boxes) else None
            if box is not None:
                k = gray.shape[1] / frame.shape[1]
                box = tuple(int(round(float(v) * k)) for v in box)
            if box != fit_box:
                # Only the last box's fit is kept: a tracked box seldom returns
                # to an earlier place, and each fit is three arrays of the field.
                fit_box, fit = box, _pace_fit(_background(gray.shape, box), grid)
            z, b = _zoom_and_speed(flow, fit)
            zoom.append(z)
            bg_speed.append(b)
        before = gray
    return {"detail_fine": fine, "detail_mid": mid, "speed": speed, "camera": camera, "residual": residual,
            "zoom": zoom, "bg_speed": bg_speed}


def _clip_pace(zoom, bg_speed) -> Dict[str, Any]:
    """Zoom, speed and cadence of one clip's transitions."""
    import numpy as np
    out: Dict[str, Any] = {"zoom_pct_per_frame": round(float(zoom.mean()) * 100, 4),
                           "speed_px_per_frame": round(float(bg_speed.mean()), 3)}
    half = CADENCE_TREND // 2
    trend = np.convolve(np.pad(bg_speed, half, mode="edge"), np.ones(CADENCE_TREND) / CADENCE_TREND, mode="valid")
    d = bg_speed - trend
    mean = float(bg_speed.mean())
    ripple = float(d.std() / mean) if mean > 1e-6 else 0.0
    autocorr = None
    if len(d) >= 16 and ripple >= 1e-6:
        r = float(np.corrcoef(d[:-1], d[1:])[0, 1])
        autocorr = round(r, 3) if math.isfinite(r) else None
    rel = bg_speed / np.maximum(trend, 1e-6)
    full, part = rel[rel >= 1.0], rel[rel < CADENCE_PART]
    out.update(cadence_autocorr=autocorr, ripple=round(ripple, 4), part_steps=int(part.size),
               full_to_part=round(float(full.mean() / part.mean()), 3) if full.size and part.size and part.mean() > 1e-6
               else None)
    return out


def pace(s: Dict[str, List[Any]], seams: Sequence[int]) -> Dict[str, Any]:
    """How fast each clip of a take moves, from a scan of it.

    A clip is the run of transitions between two joins (a join's frame is the
    later clip's first frame; with no joins the take is one clip). Its pace
    is the mean absolute zoom rate, or the mean background speed for a take
    in which no clip zooms; "eighths_of" names which, chosen once for the
    take so a join compares like with like. A clip is "uneven" when an eighth
    of it runs under PACE_EIGHTH_MIN of its own pace, and has a "cadence"
    when its motion alternates between full and part steps; a join is flagged
    "pace" when the later clip's pace over the earlier one's is outside
    PACE_RATIO_RANGE. A clip under the still level (PACE_ZOOM_MIN_PCT or
    PACE_SPEED_MIN, by "eighths_of") is never uneven. A join between two
    still clips, or outside the video, has no ratio and no flag; a join out
    of a clip with no motion at all into a moving one has no ratio and is
    flagged."""
    import numpy as np
    zoom, bg_speed = np.asarray(s["zoom"], np.float64), np.asarray(s["bg_speed"], np.float64)
    total = len(bg_speed)
    inside = sorted({int(f) for f in seams if 0 < int(f) - 1 < total})
    bounds = [0] + [f - 1 for f in inside] + [total]
    spans = [(a, b) for a, b in zip(bounds, bounds[1:]) if b > a]
    clips = [{"clip": i + 1, "transitions": [a, b - 1], **_clip_pace(zoom[a:b], bg_speed[a:b])}
             for i, (a, b) in enumerate(spans)]
    by_zoom = any(abs(c["zoom_pct_per_frame"]) >= PACE_ZOOM_MIN_PCT for c in clips)
    of = "zoom" if by_zoom else "speed"
    floor = PACE_ZOOM_MIN_PCT if by_zoom else PACE_SPEED_MIN
    paces = []
    for clip, (a, b) in zip(clips, spans):
        series = np.abs(zoom[a:b]) * 100 if by_zoom else bg_speed[a:b]
        mean = float(series.mean())
        paces.append(mean)
        eighths = [float(part.mean()) for part in np.array_split(series, 8)] if len(series) >= 8 else []
        clip["eighths_of"] = of
        clip["eighths"] = [round(e, 4) for e in eighths]
        clip["flags"] = [name for name, hit in (
            ("uneven", mean >= floor and any(e < PACE_EIGHTH_MIN * mean for e in eighths)),
            ("cadence", clip["cadence_autocorr"] is not None and clip["cadence_autocorr"] < CADENCE_AUTOCORR_MIN
             and clip["ripple"] >= CADENCE_RIPPLE_MIN),
        ) if hit]
    joins = []
    for f in seams:
        ratio, flagged = None, False
        if int(f) in inside:
            k = inside.index(int(f))
            earlier, later = paces[k], paces[k + 1]
            if max(earlier, later) >= floor:
                value = later / earlier if earlier > 0 else math.inf
                flagged = not PACE_RATIO_RANGE[0] <= value <= PACE_RATIO_RANGE[1]
                ratio = round(value, 3) if math.isfinite(value) else None
        joins.append({"join": int(f), "pace_ratio": ratio, "flags": ["pace"] if flagged else []})
    return {"clips": clips, "eighths_of": of, "joins": joins,
            "levels": {"zoom_min_pct": PACE_ZOOM_MIN_PCT, "speed_min": PACE_SPEED_MIN, "ratio_range": list(PACE_RATIO_RANGE),
                       "eighth_min": PACE_EIGHTH_MIN, "cadence_autocorr": CADENCE_AUTOCORR_MIN,
                       "cadence_ripple": CADENCE_RIPPLE_MIN, "provisional": True}}


def _against_surroundings(series: Sequence[float], window: int, floor: float = 0.0):
    """Each value over the median of the values around it; ``floor`` is added
    to both, and is never less than a fiftieth of the series' median."""
    import numpy as np
    from scipy.ndimage import median_filter
    x = np.asarray(series, dtype=np.float64)
    if x.size == 0:
        return x
    base = median_filter(x, size=2 * window + 1, mode="nearest")
    floor = max(1e-6, floor, 0.02 * float(np.median(np.abs(x))))
    return (x + floor) / (base + floor)


def _scores(s: Dict[str, List[Any]], window: int) -> Dict[str, Any]:
    """Per frame, how far each measure departs from its surroundings (0 is
    not at all). A transition's score sits on the frame it arrives at.

    The ghost score reads a double exposure from what it does to a frame: two
    pictures laid over each other lose detail in both bands (two unrelated
    ones keep about 0.71 of it) while the picture changes in a way motion
    does not explain. 0 is neither; 1 is that full loss beside a clear rise
    in unexplained change. A crisp frame or a blur-free hitch scores 0."""
    import numpy as np
    from scipy.ndimage import median_filter
    n = len(s["detail_fine"])
    out = {
        "detail_fine": np.abs(np.log(_against_surroundings(s["detail_fine"], window))),
        "detail_mid": np.abs(np.log(_against_surroundings(s["detail_mid"], window))),
    }
    speed, camera, residual = np.zeros(n), np.zeros(n), np.zeros(n)
    if n > 1:
        speed[1:] = np.abs(np.log(_against_surroundings(s["speed"], window)))
        # Only a rise counts: a frame that changes less than its neighbors hides nothing.
        residual[1:] = np.maximum(np.log(_against_surroundings(s["residual"], window, RESIDUAL_FLOOR)), 0.0)
        cam = np.asarray(s["camera"], dtype=np.float64)
        base = median_filter(cam, size=(2 * window + 1, 1), mode="nearest")
        size = np.linalg.norm(base, axis=1)
        camera[1:] = np.linalg.norm(cam - base, axis=1) / np.maximum(size, 0.25)
    out["speed"], out["camera"], out["residual"] = speed, camera, residual
    dip = np.clip(-np.log(_against_surroundings(s["detail_mid"], window)) / math.log(math.sqrt(2.0)), 0.0, 1.0)
    # The change into a frame and the change out of it both belong to it.
    beside = np.maximum(residual, np.append(residual[1:], 0.0))
    out["ghost"] = dip * np.clip(beside / math.log(RESIDUAL_FLAG_RATIO), 0.0, 1.0)
    return out


def _typical(zoned: Dict[str, Any], seams: Sequence[int], reach: int) -> Dict[str, tuple]:
    """(median, deviation) of each measure over the frames away from every join."""
    import numpy as np
    n = len(zoned[MEASURES[0]])
    away = np.ones(n, dtype=bool)
    for f in seams:
        away[max(0, int(f) - 2 * reach):int(f) + 2 * reach + 1] = False
    if away.sum() < 8:
        away[:] = True
    out = {}
    for m in MEASURES:
        ref = zoned[m][away]
        med = float(np.median(ref))
        out[m] = (med, max(1.4826 * float(np.median(np.abs(ref - med))), DEVIATION_FLOORS[m]))
    return out


def _seam_row(s: Dict[str, List[Any]], scores: Dict[str, Any], zoned: Dict[str, Any], typical: Dict[str, tuple],
              frame: int, window: int, reach: int) -> Dict[str, Any]:
    import numpy as np
    n = len(s["detail_fine"])
    if not reach < frame < n - reach - 1:
        return {"frame": frame, "reason": "outside the video"}
    zone = list(range(frame - reach, frame + reach + 1))
    row: Dict[str, Any] = {"frame": frame}

    def furthest(name: str) -> float:
        ratio = _against_surroundings(s[name], window)
        idx = zone if name.startswith("detail") else [z - 1 for z in zone]
        return float(max((ratio[i] for i in idx if 0 <= i < len(ratio)), key=lambda r: abs(math.log(r))))

    row["detail_fine_ratio"] = round(furthest("detail_fine"), 3)
    row["detail_mid_ratio"] = round(furthest("detail_mid"), 3)
    row["speed_ratio"] = round(furthest("speed"), 3)
    speed = np.asarray(s["speed"])
    cam = np.asarray(s["camera"], dtype=np.float64)
    # Transitions wholly before the join's zone, and wholly after it.
    before = slice(max(0, frame - reach - 1 - window), max(0, frame - reach - 1))
    after = slice(frame + reach, frame + reach + window)
    row["speed_change"] = row["direction_change_deg"] = None
    if speed[before].size and speed[after].size:
        sb, sa = float(np.median(speed[before])), float(np.median(speed[after]))
        if sb > 0.05 and sa > 0.05:
            row["speed_change"] = round(sa / sb, 3)
        vb, va = cam[before].mean(axis=0), cam[after].mean(axis=0)
        nb, na = float(np.linalg.norm(vb)), float(np.linalg.norm(va))
        if nb > 0.1 and na > 0.1:
            row["direction_change_deg"] = round(math.degrees(math.acos(max(-1.0, min(1.0, float(vb @ va) / (nb * na))))), 1)
    row["camera_jump_rel"] = round(float(scores["camera"][zone].max()), 3)
    row["residual_ratio"] = round(float(max(_against_surroundings(s["residual"], window, RESIDUAL_FLOOR)[z - 1]
                                            for z in zone)), 3)
    row["ghost"] = round(float(scores["ghost"][zone].max()), 3)
    row["stands_out"] = {m: round((float(zoned[m][frame]) - typical[m][0]) / typical[m][1], 1) for m in MEASURES}
    speed_off = max(abs(math.log(row["speed_ratio"])), abs(math.log(row["speed_change"])) if row["speed_change"] else 0.0)
    row["flags"] = [name for name, hit in (
        ("detail", abs(math.log(row["detail_fine_ratio"])) > math.log(DETAIL_FLAG_RATIO)
         or abs(math.log(row["detail_mid_ratio"])) > math.log(DETAIL_FLAG_RATIO)),
        ("speed", speed_off > math.log(SPEED_FLAG_RATIO)),
        ("direction", (row["direction_change_deg"] or 0.0) > DIRECTION_FLAG_DEG),
        ("residual", row["residual_ratio"] > RESIDUAL_FLAG_RATIO),
        ("ghost", row["ghost"] > GHOST_FLAG),
    ) if hit]
    # A turn or a lasting change of speed has no one frame that stands out.
    lasting = "direction" in row["flags"] or abs(math.log(row["speed_change"] or 1.0)) > math.log(SPEED_FLAG_RATIO)
    row["findable"] = bool(lasting or max(row["stands_out"].values()) >= FINDABLE_DEVIATIONS)
    return row


def measure(video: str, seams: Optional[Sequence[int]] = None, *, window: int = SEAM_WINDOW,
            reach: int = SEAM_REACH, top: int = 5, boxes: Optional[Sequence[Any]] = None) -> Dict[str, Any]:
    """What a viewer could see at each join of ``video`` (``seams``: the
    frame each pinned keyframe lands on), and the frames that stand out most
    anywhere in it, which is all there is for a video with no known joins.

    A row holds, for the frames within ``reach`` of the join, against the
    ``window`` frames around them: the fine and mid detail furthest from
    their surroundings (1.0 is no step), the same for flow speed, the speed
    after the join over the speed before it, the turn of the camera motion
    across it, the largest departure of the camera motion, the change motion
    does not explain, the highest ghost score, and under "stands_out" how
    many typical deviations each measure sits above the take's frames away
    from its joins.

    "pace" holds the pace and cadence of each clip between the joins (see
    pace); ``boxes``, one face box per frame, keeps the subject out of the
    background it is read from. A pace flag is a reading of a whole clip, not
    a join a viewer finds in one frame, so the rows and the summary do not
    count it."""
    import numpy as np
    from scipy.ndimage import maximum_filter1d
    s = scan(video, boxes=boxes)
    n = len(s["detail_fine"])
    if n < 3:
        raise SeamError(f"{Path(video).name} is too short to measure")
    scores = _scores(s, window)
    zoned = {m: maximum_filter1d(scores[m], size=2 * reach + 1, mode="nearest") for m in MEASURES}
    typical = _typical(zoned, seams or [], reach)
    rows = [{"seam": i, **_seam_row(s, scores, zoned, typical, int(f), window, reach)}
            for i, f in enumerate(seams or [])]
    measured = [r for r in rows if "stands_out" in r]
    summary: Dict[str, Any] = {"joins": len(rows), "measured": len(measured)}
    if measured:
        summary["mean_stands_out"] = {m: round(float(np.mean([r["stands_out"][m] for r in measured])), 1)
                                      for m in MEASURES}
        summary["flagged"] = sum(1 for r in measured if r["flags"])
        summary["findable"] = sum(1 for r in measured if r["findable"])
        summary["findability"] = round(summary["findable"] / len(measured), 2)
    outliers = {}
    for m in MEASURES:
        order = np.argsort(scores[m])[::-1][:top]
        outliers[m] = [{"frame": int(i), "score": round(float(scores[m][i]), 3)} for i in order]
    return {"frames": n, "window": window, "reach": reach, "rows": rows, "summary": summary, "outliers": outliers,
            "pace": pace(s, seams or []),
            "levels": {"detail_ratio": DETAIL_FLAG_RATIO, "speed_ratio": SPEED_FLAG_RATIO,
                       "direction_deg": DIRECTION_FLAG_DEG, "residual_ratio": RESIDUAL_FLAG_RATIO,
                       "ghost": GHOST_FLAG, "findable_deviations": FINDABLE_DEVIATIONS}}


# ── where the pins fall ──────────────────────────────────────────────────

def pin_layout(total_frames: int, pins: Sequence[int], *, length: int = 81, overlap: int = 44) -> Dict[str, Any]:
    """Where each pinned frame falls in the video model's own layout, for a
    take sampled in context windows of ``length`` frames overlapping by
    ``overlap`` on the static schedule.

    The Wan VAE packs frame 0 into the first latent step and each following
    run of four frames into one step. A row gives the pin's step, its place
    among the step's frames ("slot", 3 is the last, where a single end frame
    sits in the model's training), and for every window that samples the
    step: the window's index, the pin's place in it and the share of the
    fused result that window contributes there under the pyramid fuse.
    "edge_of" lists the windows the pin opens or closes."""
    steps = (int(total_frames) - 1) // 4 + 1
    span = max((int(length) - 1) // 4 + 1, 1)
    stride = max(span - max(int(overlap) // 4, 0), 1)
    windows: List[List[int]] = []
    if steps <= span:
        windows.append([0, steps - 1])
    else:
        start = 0
        while True:
            if start + span >= steps:
                windows.append([steps - span, steps - 1])
                break
            windows.append([start, start + span - 1])
            start += stride

    def weight(first: int, last: int, step: int) -> int:
        # Rises by one per step from either end of the window.
        return min(step - first, last - step) + 1

    rows = []
    for frame in pins:
        frame = int(frame)
        step = 0 if frame == 0 else (frame + 3) // 4
        inside = [(n, w) for n, w in enumerate(windows) if w[0] <= step <= w[1]]
        total = sum(weight(w[0], w[1], step) for _, w in inside) or 1
        rows.append({
            "frame": frame, "step": step, "slot": 3 if frame == 0 else (frame - 1) % 4,
            "windows": [{"window": n, "place": step - w[0], "of": w[1] - w[0] + 1,
                         "share": round(weight(w[0], w[1], step) / total, 3)} for n, w in inside],
            "edge_of": [n for n, w in inside if step in (w[0], w[1]) and w[1] > w[0]],
        })
    return {"steps": steps, "window_steps": span, "stride_steps": stride, "windows": windows, "pins": rows}


# ── contact sheets ───────────────────────────────────────────────────────

def _cell(frame, width: int, label: str, mark: bool):
    """A frame scaled to ``width`` above its middle at full size."""
    import cv2
    import numpy as np
    h, w = frame.shape[:2]
    ch = max(1, int(round(width * h / w)))
    small = cv2.resize(frame, (width, ch), interpolation=cv2.INTER_AREA)
    cw, crop_h = min(width, w), min(ch, h)
    x0, y0 = (w - cw) // 2, (h - crop_h) // 2
    crop = np.zeros((ch, width, 3), np.uint8)
    crop[:crop_h, :cw] = frame[y0:y0 + crop_h, x0:x0 + cw]
    cell = np.vstack([small, crop])
    cv2.putText(cell, label, (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(cell, label, (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
    if mark:
        cv2.rectangle(cell, (0, 0), (width - 1, cell.shape[0] - 1), (0, 200, 255), 2)
    return cell


def _pick(video: str, wanted: Sequence[int]) -> Dict[int, Any]:
    want = set(int(i) for i in wanted)
    last = max(want) if want else -1
    found = {}
    for i, frame in enumerate(_frames(video)):
        if i in want:
            found[i] = frame
        if i >= last:
            break
    return found


def contact_sheet(video: str, seams: Sequence[int], dst: str, *, span: int = 2, cell_width: int = 320,
                  title: Optional[str] = None) -> str:
    """One row per join: the ``span`` frames before it, the join's frame
    (outlined) and the ``span`` after, each scaled down above its middle at
    full size, where a step in detail shows."""
    import cv2
    import numpy as np
    seams = [int(s) for s in seams]
    if not seams:
        raise SeamError("no joins to lay out")
    frames = _pick(video, [s + d for s in seams for d in range(-span, span + 1)])
    rows = []
    for s in seams:
        cells = [_cell(frames[s + d], cell_width, f"{s + d}" + (" join" if d == 0 else ""), d == 0)
                 for d in range(-span, span + 1) if s + d in frames]
        if len(cells) == 2 * span + 1:
            rows.append(np.hstack(cells))
    if not rows:
        raise SeamError("the joins lie outside the video")
    sheet = np.vstack(rows)
    if title:
        bar = np.zeros((28, sheet.shape[1], 3), np.uint8)
        cv2.putText(bar, title, (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
        sheet = np.vstack([bar, sheet])
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(dst, sheet):
        raise SeamError(f"could not write {Path(dst).name}")
    return dst


def comparison_sheet(videos: Dict[str, str], seam: int, dst: str, *, span: int = 2, cell_width: int = 320) -> str:
    """One row per video (label: path), all at the same join, for comparing
    renders of one take made with the same keyframes and seed."""
    import cv2
    import numpy as np
    rows = []
    for label, video in videos.items():
        frames = _pick(video, range(seam - span, seam + span + 1))
        if len(frames) != 2 * span + 1:
            continue
        row = np.hstack([_cell(frames[seam + d], cell_width, f"{seam + d}", d == 0) for d in range(-span, span + 1)])
        bar = np.zeros((24, row.shape[1], 3), np.uint8)
        cv2.putText(bar, label, (6, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
        rows += [bar, row]
    if not rows:
        raise SeamError("no video holds that join")
    width = min(r.shape[1] for r in rows)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(dst, np.vstack([r[:, :width] for r in rows])):
        raise SeamError(f"could not write {Path(dst).name}")
    return dst


# ── mouth strips ─────────────────────────────────────────────────────────

# Every frame's mouth, the result over the source, above the voice, the words,
# the cue and the frame's numbers, so timing can be read frame by frame.
# Layout B (16 cells of 96 x 72 a row, 1580 px wide) is the size at which an
# image reader made out teeth, lip color against the source row, the numbers,
# the word bars and the flags; A is the close-up for a flagged second.
# Three of the flags come from the cue track: shut (the lips stayed apart
# through an m, b or p), fv (no teeth on the lip on an f or v) and flat (the
# mouth did not open on an open vowel).
# The id flag is set only on frames whose mouth should be closed: an open
# mouth lowers the identity reading by itself.
STRIP_LAYOUTS = {"B": {"cell": (96, 72), "per_row": 16, "rows": 5}, "A": {"cell": (128, 96), "per_row": 12, "rows": 4}}
STRIP_LEFT = 44
STRIP_WAVE_H = 44
STRIP_WORDS_H = 20
STRIP_CUE_H = 14
STRIP_NUM_H = 16
STRIP_GAP = 6
# The mouth's box: this many mouth widths wide, 4:3, a little low because the
# jaw drops and the nose does not matter, on a center smoothed over frames.
MOUTH_BOX_RATIO = 1.7
MOUTH_BOX_DROP = 0.08
MOUTH_BOX_SIGMA_FRAMES = 3.0
_MOUTH_MARKS = slice(52, 72)
# The reading behind a flag, as the number line prints it.
_FLAG_VALUES = {"seam": ("seam_step", "seam{:.1f}"), "id": ("id_cos", "id{:.2f}"), "col": ("skin_dE", "dE{:.1f}")}
_STRIP_RED = (0, 0, 255)


def mouth_box(marks_by_frame: Sequence[Any], fallback: Optional[Sequence[float]] = None) -> Optional[Dict[str, Any]]:
    """One box size for the take and its center on every frame, from each
    frame's 106 marks (None where no face was read; those frames take a center
    between their neighbors). With no marks at all, ``fallback`` (cx, cy,
    width) as given on every frame, or None."""
    import numpy as np
    from scipy.ndimage import gaussian_filter1d
    seen = [i for i, m in enumerate(marks_by_frame) if m is not None]
    if not seen:
        if fallback is None:
            return None
        cx, cy, width = (float(v) for v in fallback)
        return {"width": width, "height": width * 3 / 4, "centers": [[cx, cy] for _ in marks_by_frame]}
    mouths = [np.asarray(marks_by_frame[i], np.float64)[_MOUTH_MARKS] for i in seen]
    width = MOUTH_BOX_RATIO * float(np.median([np.ptp(m[:, 0]) for m in mouths]))
    found = np.array([m.mean(axis=0) for m in mouths])
    every = np.arange(len(marks_by_frame))
    centers = np.stack([np.interp(every, seen, found[:, axis]) for axis in (0, 1)], axis=1)
    centers = gaussian_filter1d(centers, MOUTH_BOX_SIGMA_FRAMES, axis=0, mode="nearest")
    centers[:, 1] += MOUTH_BOX_DROP * width
    return {"width": width, "height": width * 3 / 4, "centers": centers.tolist()}


def mouth_cell(crop, center: Sequence[float], box_width: float, cell: Sequence[int]):
    """The box ``box_width`` wide around ``center``, in the cell's proportions, at the cell's size."""
    import cv2
    import numpy as np
    cw, ch = int(cell[0]), int(cell[1])
    scale = cw / float(box_width)
    m = np.float32([[scale, 0, cw / 2 - center[0] * scale], [0, scale, ch / 2 - center[1] * scale]])
    return cv2.warpAffine(crop, m, (cw, ch), flags=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_REPLICATE)


def _flag_notes(row: Dict[str, Any]) -> List[tuple]:
    """(flag, its reading as text or None) for each of a row's flags."""
    notes = []
    for flag in row.get("flags") or []:
        key, form = _FLAG_VALUES.get(flag, (None, None))
        value = row.get(key) if key else None
        notes.append((flag, form.format(value) if value is not None else None))
    return notes


def frame_label(i: int, fps: float, row: Dict[str, Any]) -> str:
    """A frame's number line: frame, time, opening x 100, the reading behind each flag."""
    parts = [f"{i} {i / fps:.2f}s"]
    if row.get("opening") is not None:
        parts.append(f"o{row['opening'] * 100:.0f}")
    return " ".join(parts + [text for _, text in _flag_notes(row) if text])


def _strip_text(img, text: str, x: int, baseline: int, scale: float, color: tuple, right: int,
                backed: bool = False) -> None:
    """Text that stops at column ``right`` instead of running into the next
    cell; ``backed`` puts a dark edge under it, for text over a picture."""
    import cv2
    import numpy as np
    top, bottom = max(0, baseline - 12), min(img.shape[0], baseline + 5)
    if right <= x or bottom <= top:
        return
    patch = np.ascontiguousarray(img[top:bottom, x:right])
    if backed:
        cv2.putText(patch, text, (0, baseline - top), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(patch, text, (0, baseline - top), cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA)
    img[top:bottom, x:right] = patch


def _sheet_counts(frames: int, per_row: int, rows: int) -> List[int]:
    """Frames on each sheet. A remainder shorter than one row rides on the
    last full sheet as an extra row instead of getting a sheet to itself."""
    per_sheet = per_row * rows
    counts = [per_sheet] * (frames // per_sheet)
    rest = frames % per_sheet
    if rest and counts and rest < per_row:
        counts[-1] += rest
    elif rest:
        counts.append(rest)
    return counts


def _strip_words(cues: Optional[Dict[str, Any]]) -> List[tuple]:
    """(start, end, word, [where each of its sounds starts]) on the take's
    clock, from the cue list: consecutive cues of one word make one bar."""
    words: List[list] = []
    t0 = float((cues or {}).get("t0") or 0.0)
    last = None
    for cue in (cues or {}).get("cues") or []:
        if len(cue) < 5:
            continue
        start, end, word = float(cue[0]) - t0, float(cue[1]) - t0, (cue[4] or "").strip()
        if word and word == last and abs(words[-1][1] - start) < 1e-6:
            words[-1][1] = end
            words[-1][3].append(start)
        elif word:
            words.append([start, end, word, [start]])
        last = word or None
    return [tuple(w) for w in words]


def _draw_voice(img, top: int, x0: int, columns: int, start_s: float, per_column_s: float, wave, rate: int, peak: float) -> None:
    """The loudness envelope (RMS a pixel column, filled about the middle) over the raw wave's reach, faint."""
    import numpy as np
    mid, reach = top + STRIP_WAVE_H // 2, STRIP_WAVE_H / 2 - 2
    edges = ((start_s + np.arange(columns + 1) * per_column_s) * rate).astype(np.int64)
    for px in range(columns):
        a, b = int(edges[px]), int(max(edges[px + 1], edges[px] + 1))
        if a < 0 or a >= len(wave):
            continue
        part = wave[a:b]
        low, high = float(part.min()) / peak, float(part.max()) / peak
        loud = min(1.0, float(np.sqrt(np.mean(part * part))) / peak)
        x = x0 + px
        img[int(round(mid - min(high, 1.0) * reach)):int(round(mid - max(low, -1.0) * reach)) + 1, x] = (45, 95, 60)
        img[int(round(mid - loud * reach)):int(round(mid + loud * reach)) + 1, x] = (90, 220, 120)


def mouth_strips(cells, rows: Sequence[Dict[str, Any]], dst_prefix: str, *, fps: float, layout: str = "B",
                 first_frame: int = 0, voice=None, voice_rate: int = 16000, voice_seek_s: float = 0.0,
                 cues: Optional[Dict[str, Any]] = None) -> List[str]:
    """Sheets of every frame's mouth, written as ``<dst_prefix>_01.png``, ``_02.png``, ...

    ``cells`` yields (result cell, source cell) in frame order and ``rows``
    holds the report row of each, the first of both being the take's frame
    ``first_frame``. Each row of a sheet is a band of six tracks: the result's
    mouth, the source's under it, the voice, the words, the cue's shape code
    and the frame's numbers. A flagged frame is framed in red with its flags
    written on it. ``voice`` is mono samples at ``voice_rate`` in which the
    take's first frame sounds at ``voice_seek_s``; ``cues`` is a cue track,
    its times on the song's clock, the take starting at its ``t0``. A track
    with nothing to show stays empty. One sheet is held in memory at a time.
    """
    import cv2
    import numpy as np
    if layout not in STRIP_LAYOUTS:
        raise SeamError(f"There is no strip layout {layout}; the layouts are {', '.join(sorted(STRIP_LAYOUTS))}.")
    if not fps or fps <= 0:
        raise SeamError("The strips need the take's frame rate.")
    (cw, ch), per_row = STRIP_LAYOUTS[layout]["cell"], STRIP_LAYOUTS[layout]["per_row"]
    wave_top = 2 * ch
    words_top = wave_top + STRIP_WAVE_H
    cue_top = words_top + STRIP_WORDS_H
    num_top = cue_top + STRIP_CUE_H
    band = num_top + STRIP_NUM_H + STRIP_GAP
    font = cv2.FONT_HERSHEY_SIMPLEX

    wave, peak = None, 1.0
    if voice is not None and len(voice):
        wave = np.asarray(voice)
        wave = wave.astype(np.float32) / (32768.0 if np.issubdtype(wave.dtype, np.integer) else 1.0)
        peak = max(1e-4, float(np.percentile(np.abs(wave), 99.9)))
    words = _strip_words(cues)
    codes = (cues or {}).get("frames") or []

    Path(dst_prefix).parent.mkdir(parents=True, exist_ok=True)
    cells, paths, done = iter(cells), [], 0
    for count in _sheet_counts(len(rows), per_row, STRIP_LAYOUTS[layout]["rows"]):
        bands = -(-count // per_row)
        sheet = np.full((bands * band, STRIP_LEFT + per_row * cw, 3), 24, np.uint8)
        for b in range(bands):
            y, k0 = b * band, done + b * per_row
            here = min(per_row, done + count - k0)
            for name, middle in (("result", ch // 2), ("source", ch + ch // 2), ("voice", wave_top + STRIP_WAVE_H // 2),
                                 ("words", words_top + STRIP_WORDS_H // 2), ("cue", cue_top + STRIP_CUE_H // 2)):
                cv2.putText(sheet, name, (2, y + middle + 4), font, 0.33, (170, 170, 170), 1, cv2.LINE_AA)
            start_s = (first_frame + k0) / fps
            if wave is not None:
                _draw_voice(sheet, y + wave_top, STRIP_LEFT, here * cw, start_s + voice_seek_s, 1.0 / (fps * cw),
                            wave, voice_rate, peak)
            right = STRIP_LEFT + here * cw
            for start, end, word, sounds in words:
                xa = STRIP_LEFT + int(round((start - start_s) * fps * cw))
                xb = STRIP_LEFT + int(round((end - start_s) * fps * cw))
                if xb <= STRIP_LEFT or xa >= right:
                    continue
                early, xa, xb = xa < STRIP_LEFT, max(xa, STRIP_LEFT), min(xb, right)
                sheet[y + words_top + 2:y + words_top + STRIP_WORDS_H - 2, xa:max(xb - 1, xa + 1)] = (120, 80, 30)
                for sound in sounds[1:]:
                    xs = STRIP_LEFT + int(round((sound - start_s) * fps * cw))
                    if xa < xs < xb - 1:
                        sheet[y + words_top + 2:y + words_top + STRIP_WORDS_H - 2, xs] = (190, 140, 80)
                _strip_text(sheet, ("" if not early else "..") + word, xa + 3, y + words_top + 14, 0.4,
                            (255, 255, 255), xb - 1)
            for c in range(here):
                k, x = k0 + c, STRIP_LEFT + c * cw
                i, row = first_frame + k, rows[k] or {}
                pair = next(cells, None)
                for slot, cell in enumerate(pair or ()):
                    if cell is None or slot > 1:
                        continue
                    if cell.shape[:2] != (ch, cw):
                        cell = cv2.resize(cell, (cw, ch), interpolation=cv2.INTER_AREA)
                    sheet[y + slot * ch:y + (slot + 1) * ch, x:x + cw] = cell
                sheet[y:y + band - STRIP_GAP, x] = (70, 70, 70)
                notes = _flag_notes(row)
                ink = _STRIP_RED if notes else (200, 200, 200)
                if notes:
                    sheet[y:y + ch, x:x + cw][[0, 1, -2, -1], :] = _STRIP_RED
                    sheet[y:y + ch, x:x + cw][:, [0, 1, -2, -1]] = _STRIP_RED
                    for line, (flag, text) in enumerate(notes[:(ch - 6) // 11]):
                        _strip_text(sheet, text or flag, x + 5, y + 13 + 11 * line, 0.33, _STRIP_RED, x + cw - 2, backed=True)
                if i < len(codes) and codes[i]:
                    _strip_text(sheet, str(codes[i]), x + 3, y + cue_top + 10, 0.3, ink, x + cw)
                # The readings behind several flags do not fit under one cell; they are on the cell itself.
                label = frame_label(i, fps, row)
                if cv2.getTextSize(label, font, 0.3, 1)[0][0] > cw - 4:
                    label = frame_label(i, fps, {"opening": row.get("opening")})
                _strip_text(sheet, label, x + 3, y + num_top + 11, 0.3, ink, x + cw)
        done += count
        path = f"{dst_prefix}_{len(paths) + 1:02d}.png"
        if not cv2.imwrite(path, sheet):
            raise SeamError(f"could not write {Path(path).name}")
        paths.append(path)
    return paths


# ── a pasted patch against its source ────────────────────────────────────

# A patch pasted back through a feathered mask leaves a step at its edge when
# its color or brightness differs from the footage under it. The step is read
# as the signed change across the edge, averaged along the edge in sectors:
# texture differences have random sign and cancel, a step has one sign along
# an arc. Two other readings were tried and dropped: a 95th percentile over
# the whole feather band did not separate feathered from hard edges (2.08
# against 3.21), and reading 9 px deep caught the lips themselves. On an
# 81-frame trial the wide-feather cases read 1.36 to 1.87 mean, and every hard
# or narrow edge and every heavy pass 2.34 to 8.25.
SEAM_EDGE_PX = 3
SEAM_SECTORS = 8
# Sectors run about the middle of the patch from its left side clockwise as
# seen on screen (image y runs down).
SECTOR_NAMES = ("left, upper half", "upper, left half", "upper, right half", "right, upper half",
                "right, lower half", "lower, right half", "lower, left half", "left, lower half")


def edge_geometry(mask) -> Dict[str, Any]:
    """Where the edge of a paste mask runs, for seam_step.

    ``mask`` is the paste weight (0 to 1) at the size the patch is measured
    at. Every pixel within SEAM_EDGE_PX of the half-weight line gets a cell:
    its sector about the middle of the patch and its whole-pixel distance from
    the line. ``nx``, ``ny`` is the unit normal pointing into the patch.
    """
    import cv2
    import numpy as np
    mask = np.asarray(mask, np.float32)
    inside = (mask > 0.5).astype(np.uint8)
    if mask.ndim != 2 or not inside.any() or inside.all():
        raise SeamError("the paste mask has no edge to measure")
    dist = cv2.distanceTransform(inside, cv2.DIST_L2, 5) - cv2.distanceTransform(1 - inside, cv2.DIST_L2, 5)
    gy, gx = np.gradient(cv2.GaussianBlur(dist, (0, 0), 1.0))
    norm = np.hypot(gx, gy) + 1e-9
    ys, xs = np.nonzero(inside)
    yy, xx = np.mgrid[0:mask.shape[0], 0:mask.shape[1]]
    angle = np.arctan2(yy - ys.mean(), xx - xs.mean())
    sector = np.floor((angle + np.pi) / (2 * np.pi) * SEAM_SECTORS).astype(int) % SEAM_SECTORS
    depth = np.floor(dist + SEAM_EDGE_PX).astype(int)
    valid = (depth >= 0) & (depth < 2 * SEAM_EDGE_PX)
    cell = sector * 2 * SEAM_EDGE_PX + depth
    counts = np.bincount(cell[valid], minlength=SEAM_SECTORS * 2 * SEAM_EDGE_PX).astype(float)
    return {"cell": cell, "valid": valid, "counts": counts, "nx": gx / norm, "ny": gy / norm,
            "size": (int(mask.shape[1]), int(mask.shape[0]))}


def seam_step(lab_c, lab_s, geometry: Dict[str, Any]) -> Dict[str, Any]:
    """The largest step the paste leaves across its edge, and where.

    ``lab_c`` is the composited frame and ``lab_s`` the untouched one, both
    L*a*b* at the size of the mask given to edge_geometry. ``value`` is in
    CIE76 units per pixel; ``px_from_edge`` is negative outside the patch.
    """
    import numpy as np
    change = np.asarray(lab_c, np.float32) - np.asarray(lab_s, np.float32)
    cell, valid, counts = geometry["cell"], geometry["valid"], geometry["counts"]
    if change.shape[:2] != cell.shape:
        raise SeamError("the frames are not the size of the paste mask")
    squared = np.zeros(len(counts))
    for channel in range(3):
        dy, dx = np.gradient(change[..., channel])
        across = dx * geometry["nx"] + dy * geometry["ny"]
        squared += (np.bincount(cell[valid], weights=across[valid], minlength=len(counts)) / np.maximum(counts, 1)) ** 2
    worst = int(np.argmax(squared))
    return {"value": float(np.sqrt(squared[worst])), "sector": worst // (2 * SEAM_EDGE_PX),
            "px_from_edge": worst % (2 * SEAM_EDGE_PX) - SEAM_EDGE_PX}


def edge_mismatch(lab_p, lab_s, mask) -> Optional[float]:
    """Mean CIEDE2000 between the patch before blending and the footage, over
    the feather band of the mask; None when the mask has no feather band."""
    import numpy as np
    from backend.services.video_consistency_metrics import ciede2000
    mask = np.asarray(mask, np.float32)
    band = (mask > 0.1) & (mask < 0.9)
    if not band.any():
        return None
    return float(ciede2000(np.asarray(lab_p)[band], np.asarray(lab_s)[band]).mean())


# Sharpness and flicker of the patch, each read on the result and on the
# footage so the two can be divided: 1.0 is "as the footage". All take L*
# planes (float32) and a boolean zone of the same size.
#
# Detail is read on the ring of skin around the mouth, at the size the patch
# was made at, and nowhere else: over the mouth itself an opened mouth reads
# 4.13 times "sharper", and at 480 px the x264 copy of an untouched crop reads
# 2.64. A single frame runs 0.40 to 2.06, so it is judged as a clip mean or a
# 9-frame median. On an 81-frame trial the passes read 0.83 to 1.01, a planted
# blur 0.34 and planted grain 3.18. Boil read 0.96 to 1.01 against 1.98
# planted; pump 1.17 to 1.24 against 3.09 planted and 1.71 for a painted patch.
ZONE_MIN_PX = 9
ROLLING_WIDTH = 9
HIGH_PASS_SIGMA = 1.5


def detail(L, zone) -> Optional[float]:
    """Fine detail in the zone: the variance of the Laplacian of L*. None
    when the zone is under ZONE_MIN_PX pixels."""
    import cv2
    import numpy as np
    zone = np.asarray(zone, bool)
    if int(zone.sum()) < ZONE_MIN_PX:
        return None
    return float(cv2.Laplacian(np.asarray(L, np.float32), cv2.CV_32F, ksize=1)[zone].var())


def detail_ratio(L_c, L_s, zone) -> Optional[float]:
    """Detail of the result over detail of the footage; under 1 is softer.
    None when the zone is too small or the footage has no detail there."""
    result, source = detail(L_c, zone), detail(L_s, zone)
    if result is None or not source:
        return None
    return result / source


def high_pass(L):
    """The fine texture of an L* plane, with shading and slow color removed."""
    import cv2
    import numpy as np
    L = np.asarray(L, np.float32)
    return L - cv2.GaussianBlur(L, (0, 0), HIGH_PASS_SIGMA)


def boil(h_before, h, h_after, zone) -> Optional[float]:
    """Texture that changes from frame to frame: how far the middle frame's
    high_pass sits from the mean of its neighbors, averaged over the zone.
    Steady texture, moving or not, reads low; texture redrawn each frame reads
    high. None when the zone is under ZONE_MIN_PX pixels."""
    import numpy as np
    zone = np.asarray(zone, bool)
    if int(zone.sum()) < ZONE_MIN_PX:
        return None
    return float((np.abs(np.asarray(h_before) - 2 * np.asarray(h) + np.asarray(h_after)) / 2)[zone].mean())


def pump(means: Sequence[Optional[float]]) -> List[Optional[float]]:
    """Brightness that jumps from frame to frame: per frame, how far the
    zone's mean L* sits from the mean of its neighbors. None at both ends and
    wherever the frame or a neighbor has no reading."""
    out: List[Optional[float]] = [None] * len(means)
    for t in range(1, len(means) - 1):
        before, here, after = means[t - 1], means[t], means[t + 1]
        if before is None or here is None or after is None:
            continue
        out[t] = abs(before - 2 * here + after) / 2
    return out


def flow_residual(L_before, L, zone) -> Optional[float]:
    """What motion does not explain between two frames: the frame before is
    carried along the optical flow onto this one and the mean absolute
    difference left in the zone is returned, in L* units. None when the zone
    is under ZONE_MIN_PX pixels."""
    import cv2
    import numpy as np
    zone = np.asarray(zone, bool)
    if int(zone.sum()) < ZONE_MIN_PX:
        return None
    L_before, L = np.asarray(L_before, np.float32), np.asarray(L, np.float32)

    def gray(plane):
        return np.clip(plane * 2.55, 0, 255).astype(np.uint8)

    # The same Farneback settings scan() uses, so the two readings compare.
    flow = cv2.calcOpticalFlowFarneback(gray(L), gray(L_before), None, 0.5, 3, 15, 3, 5, 1.2, 0)
    xs, ys = np.meshgrid(np.arange(L.shape[1], dtype=np.float32), np.arange(L.shape[0], dtype=np.float32))
    carried = cv2.remap(L_before, xs + flow[..., 0], ys + flow[..., 1], cv2.INTER_LINEAR)
    return float(np.abs(L - carried)[zone].mean())


def ratio_of_means(result: Sequence[Optional[float]], source: Sequence[Optional[float]]) -> Optional[float]:
    """Mean of the result's readings over the mean of the footage's, each
    over the frames that have one. None when either has none or the footage
    reads nothing."""
    got = [v for v in result if v is not None]
    ref = [v for v in source if v is not None]
    if not got or not ref:
        return None
    base = sum(ref) / len(ref)
    if base < 1e-9:
        return None
    return float(sum(got) / len(got) / base)


def rolling(values: Sequence[Optional[float]], width: int = ROLLING_WIDTH, how: str = "median") -> List[Optional[float]]:
    """Each reading replaced by the median (or ``how="mean"``) of the centered
    window of ``width`` frames around it, over the frames that have a reading.
    A frame with no reading stays None."""
    import numpy as np
    if how not in ("median", "mean"):
        raise ValueError("how must be 'median' or 'mean'")
    reduce = np.median if how == "median" else np.mean
    half = max(int(width), 1) // 2
    out: List[Optional[float]] = []
    for t, value in enumerate(values):
        if value is None:
            out.append(None)
            continue
        near = [v for v in values[max(0, t - half):t + half + 1] if v is not None]
        out.append(float(reduce(near)))
    return out


# ── a keyframe prepared for pinning ──────────────────────────────────────

def _cover(img, width: int, height: int):
    """Scaled to cover the canvas and cropped about its middle, as the pinning
    node fits a picture, but averaging pixels when it shrinks."""
    import cv2
    h, w = img.shape[:2]
    if (w, h) == (width, height):
        return img
    k = max(width / w, height / h)
    nw, nh = max(width, int(round(w * k))), max(height, int(round(h * k)))
    scaled = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LANCZOS4)
    x0, y0 = (nw - width) // 2, (nh - height) // 2
    return scaled[y0:y0 + height, x0:x0 + width]


def prepare_pin(src: str, dst: str, size: Sequence[int], *, soften: float = 0.0,
                grain: float = 0.0, seed: int = 0) -> str:
    """Write ``src`` at the video ``size`` the way it will be pinned: fitted
    to the canvas with its pixels averaged, blurred by ``soften`` pixels
    (Gaussian sigma) and given ``grain`` gray levels of noise (0 skips
    each). A still is sharper and cleaner
    than the frames a video model renders around it; this brings it closer
    before the model is asked to pass through it."""
    import cv2
    import numpy as np
    img = cv2.imread(src)
    if img is None:
        raise SeamError(f"could not read {Path(src).name}")
    out = _cover(img, int(size[0]), int(size[1]))
    if soften > 0:
        out = cv2.GaussianBlur(out, (0, 0), float(soften))
    if grain > 0:
        rng = np.random.default_rng(int(seed))
        noise = rng.normal(0.0, float(grain), out.shape[:2]).astype(np.float32)[..., None]
        out = np.clip(out.astype(np.float32) + noise, 0, 255).astype(np.uint8)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(dst, out):
        raise SeamError(f"could not write {Path(dst).name}")
    return dst


def suggest_soften(keyframe: str, size: Sequence[int], fine_ratio: float) -> float:
    """The blur (sigma, pixels) that takes the keyframe's fine detail down by
    ``fine_ratio``, the fine detail a render showed at its joins over the
    detail around them. 0 when the joins were no sharper."""
    import cv2
    if fine_ratio <= 1.0:
        return 0.0
    img = cv2.imread(keyframe)
    if img is None:
        raise SeamError(f"could not read {Path(keyframe).name}")
    fitted = _cover(img, int(size[0]), int(size[1]))
    whole = _bands(cv2.cvtColor(fitted, cv2.COLOR_BGR2GRAY))[0]
    if whole <= 1e-6:
        return 0.0
    best, best_gap = 0.0, abs(math.log(fine_ratio))
    for step in range(1, 31):
        sigma = step * 0.1
        left = _bands(cv2.cvtColor(cv2.GaussianBlur(fitted, (0, 0), sigma), cv2.COLOR_BGR2GRAY))[0]
        gap = abs(math.log(max(whole / max(left, 1e-6), 1e-6) / fine_ratio))
        if gap < best_gap:
            best, best_gap = sigma, gap
    return round(best, 1)


# ── detail held steady over time ─────────────────────────────────────────

# The most a frame's detail is turned up or down.
DETAIL_GAIN_RANGE = (0.5, 2.0)
DETAIL_ROUNDS = 3


def _detail_layers(frame) -> tuple:
    """(fine, mid) detail of the frame's brightness, as pictures."""
    import cv2
    g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype("float32")
    k = max(1.0, g.shape[1] / 832.0)
    b1 = cv2.GaussianBlur(g, (0, 0), k)
    b2 = cv2.GaussianBlur(b1, (0, 0), 3 * k)
    return g - b1, b1 - b2


def stabilize_detail(src: str, dst: str, sigma: float) -> Dict[str, Any]:
    """Hold each frame's detail to a smoothed course: the strength of its fine
    and mid detail is scaled onto those strengths smoothed over time (Gaussian,
    ``sigma`` frames). A slow change in the shot stays; one frame crisper or
    softer than its neighbors, such as a pinned keyframe among rendered
    frames, is brought to them. Brightness and color are not touched
    (long_shot.stabilise_tone holds those)."""
    import numpy as np
    from scipy.ndimage import gaussian_filter1d, median_filter
    energy = []
    shape = None
    for frame in _frames(src):
        shape = frame.shape
        fine, mid = _detail_layers(frame)
        energy.append((float(fine.std()), float(mid.std())))
    if not energy:
        raise SeamError(f"no frames in {Path(src).name}")
    e = np.maximum(np.asarray(energy), 1e-3)
    # Smoothed in the log, so a frame twice as crisp weighs as one half as
    # crisp; the median first, so one odd frame does not pull the course.
    steady = median_filter(np.log(e), size=(5, 1), mode="nearest")
    course = np.exp(gaussian_filter1d(steady, float(sigma), axis=0, mode="nearest"))
    lo, hi = DETAIL_GAIN_RANGE
    out = _Writer(dst, shape[1], shape[0], _fps(src))
    gains = []
    for frame, have, want in zip(_frames(src), e, course):
        img = frame.astype(np.float32)
        fine, mid = _detail_layers(frame)
        gain = np.clip(want / have, lo, hi)
        fixed = img
        # Scaling one band moves the other's reading a little; a few rounds settle both.
        for _ in range(DETAIL_ROUNDS):
            fixed = np.clip(img + ((gain[0] - 1.0) * fine + (gain[1] - 1.0) * mid)[..., None], 0, 255)
            got = [max(float(layer.std()), 1e-3) for layer in _detail_layers(fixed.astype(np.uint8))]
            gain = np.clip(gain * want / got, lo, hi)
        gains.append(gain)
        out.write(fixed.astype(np.uint8))
    out.close("the detail-corrected take")
    gains = np.asarray(gains)
    return {"path": dst, "frames": len(energy),
            "gain_min": round(float(gains.min()), 3), "gain_max": round(float(gains.max()), 3)}


# ── the mouth report ─────────────────────────────────────────────────────

# The lines a mouth pass is judged by. Set on one 81-frame clip of one face at
# 25 fps, where the pass and fail groups did not overlap for every line but
# skin_dE_max, which has no pass group. What an untouched take reads against
# its own second x264 generation (crf 16), measured 2026-12-24 on 241 native
# frames at 16 fps with a 160 px face box: seam step 0.55 mean and 0.82 p95,
# skin dE 0.11, detail 1.02, boil 1.01, pump 1.01, identity 0.990 over closed
# frames and 0.976 at worst. Re-measure on a second face before any line gates
# a default.
#
# id_frame_min is the worst single frame among those whose mouth should be
# closed (_id_closed_frame), not among all: the raw embedding cosine falls as
# a mouth opens, whoever it belongs to. On one painted take the eye accepted
# it read 0.98 on closed frames and 0.58 to 0.63 on open ones, so over every
# frame the line failed any take that sings. The worst open frame is reported
# beside it (clip.id_open_min) and judged by nothing.
MOUTH_THRESHOLDS = {"seam_step_mean": 2.0, "seam_step_p95": 4.5, "id_closed_min": 0.90, "id_frame_min": 0.70,
                    "detail_ratio": [0.8, 1.25], "boil_ratio": [0.75, 1.5], "pump_ratio_max": 1.4,
                    "lip_chroma_gain_max": 3.0, "skin_dE_max": 2.0, "provisional": True}
# Identity is compared where the result's mouth is closed (an opening under
# this), since an open mouth changes the embedding by itself; on every
# IDENTITY_EVERY-th frame, and on the frames another meter flagged.
ID_CLOSED_OPENING = 0.02
IDENTITY_EVERY = 5
# The cues under which a mouth is closed, in the footage or by the pass.
ID_CLOSED_CUES = ("REST", "MBP")
# Frames on each side of a clip join whose seam, boil and pump are set against the take's.
JOIN_REACH = 8
# Teeth: brighter than the skin by this much L*, a share that moves this far
# between neighbors while the opening moves under TEETH_STEADY_OPENING, or an
# inside flatter than FLAT_INNER_STD on a mouth open past FLAT_INNER_OPENING.
# Flags only; no judged pair of clips supports a line.
TEETH_GLOW_L = 10.0
TEETH_JUMP = 0.1
TEETH_STEADY_OPENING = 0.01
FLAT_INNER_STD = 5.0
FLAT_INNER_OPENING = 0.08
# The change outside the crop box is read on every this-many-th frame.
OUTSIDE_EVERY = 5
# Masks kept ready while a report follows the mouth: one per whole-pixel
# center, about a megabyte each at 480. A head at rest needs a handful.
_MOUTH_KITS = 64
VOICE_RATE = 16000
_LANDMARK_METERS = ("opening", "lip_color", "inner_mouth", "identity")
# What needs the crop box, which in whole frames comes from the face track.
_BOX_METERS = ("seam_step", "edge_dE", "skin_color", "detail_ratio", "boil_ratio", "pump", "outside_change_mean", "sheets")
_FRAME_KEYS = ("cue", "phoneme", "word", "opening", "width", "voice_rms", "helper_state", "sync_conf", "seam_step",
               "edge_dE", "skin_dE", "skin_dL", "lip_dE", "lip_chroma_gain", "id_cos", "detail_ratio", "boil_ratio",
               "pump", "teeth_frac", "dark_frac")


def _frame_size(video: str) -> tuple:
    frames = _frames(video)
    try:
        first = next(frames, None)
    finally:
        frames.close()
    if first is None:
        raise SeamError(f"{Path(video).name} has no frames.")
    return int(first.shape[1]), int(first.shape[0])


def _voice_samples(path: str, rate: int = VOICE_RATE):
    """A sound file as mono 16-bit samples at ``rate``, or None when ffmpeg cannot read it."""
    import numpy as np
    try:
        done = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-f", "s16le", "-ac", "1", "-ar", str(rate), "-"],
                              capture_output=True, check=False, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0 or len(done.stdout) < 2:
        return None
    return np.frombuffer(done.stdout[:len(done.stdout) // 2 * 2], np.int16)


def _rounded(value: Any, places: int = 4) -> Any:
    """A report's numbers as plain JSON: floats rounded, no NumPy types, nothing that is not a number."""
    import numbers
    if isinstance(value, dict):
        return {key: _rounded(v, places) for key, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(v, places) for v in value]
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, numbers.Real):
        return round(float(value), places) if math.isfinite(value) else None
    return value


def _over(result: Optional[float], source: Optional[float]) -> Optional[float]:
    if result is None or source is None or source < 1e-9:
        return None
    return result / source


def _mean(values: Sequence[Optional[float]]) -> Optional[float]:
    got = [v for v in values if v is not None]
    return sum(got) / len(got) if got else None


def _shrunk(image, side: int):
    """A square picture brought down to ``side`` pixels."""
    import cv2
    return image if image.shape[0] == side else cv2.resize(image, (side, side), interpolation=cv2.INTER_AREA)


def _to_film(zone, film_px: int):
    import cv2
    import numpy as np
    if zone.shape[0] == film_px:
        return np.asarray(zone, bool)
    return cv2.resize(np.asarray(zone, np.float32), (film_px, film_px), interpolation=cv2.INTER_AREA) > 0.5


def _report_kit(mask, film_px: int, pass_px: int) -> Dict[str, Any]:
    """What every frame of a report is measured with: the paste mask at both sizes, its edge, and the chin zone."""
    import numpy as np
    from backend.services import mouth_pass
    from backend.services.video_consistency_metrics import INNER_MIN_PX
    mask_film = _shrunk(mask, film_px)
    chin = mouth_pass.zones(mask)
    return {"mask": mask, "mask3": mask[..., None], "mask_film": mask_film, "geometry": edge_geometry(mask_film),
            "chin": chin, "chin_film": _to_film(chin["ring"], film_px), "film_px": film_px, "pass_px": pass_px,
            "inner_min_px": max(1, int(round(INNER_MIN_PX * (pass_px / mouth_pass.PASS_PX) ** 2))),
            "identity": np.float32([0, 0, pass_px, pass_px])}


def _report_crops(result_frame, source_frame, box, kit: Dict[str, Any], crops: bool, film: bool = True) -> tuple:
    """(C, S) at the pass's size and, with ``film``, (C, S) at the film's:
    the composite the film shows and the untouched footage, both in the crop."""
    import numpy as np
    from backend.services import mouth_pass
    side = kit["film_px"]
    if crops:
        m = kit["mask3"]
        composite = np.clip(result_frame.astype(np.float32) * m + source_frame.astype(np.float32) * (1 - m) + 0.5,
                            0, 255).astype(np.uint8)
        return (composite, source_frame) + ((_shrunk(composite, side), _shrunk(source_frame, side)) if film else ())
    x, y = int(box[0]), int(box[1])
    pair = tuple(mouth_pass.cut_crop(f, box, kit["pass_px"]) for f in (result_frame, source_frame))
    return pair + (tuple(f[y:y + side, x:x + side] for f in (result_frame, source_frame)) if film else ())


def _write_composite(result: str, source: str, kit: Dict[str, Any], dst: str, fps: float) -> str:
    """The crops form's composite, the patch pasted over the source through the
    mask, as a lossless video: what the face reader is given, so it reads the
    same picture as every other meter."""
    writer = _Writer(dst, kit["pass_px"], kit["pass_px"], fps, lossless=True)
    try:
        for result_frame, source_frame in zip(_frames(result), _frames(source)):
            writer.write(_report_crops(result_frame, source_frame, kit["identity"], kit, True, film=False)[0])
    finally:
        writer.close("the pasted crops")
    return dst


def _report_frame(cut: tuple, patch_film, marks_source, marks_result, kit: Dict[str, Any]) -> Dict[str, Any]:
    """One frame's readings that need no neighbor. ``cut`` is _report_crops'
    four pictures; the marks are in the crop's pixels, None for a frame with
    no face (the chin zone stands in for the skin ring) or, the result's, for
    a result nobody re-read (then nothing is read from the lips)."""
    from backend.services import mouth_pass
    from backend.services import video_consistency_metrics as vcm
    c_pass, s_pass, c_film, s_film = cut
    lab_c, lab_s = vcm.lab_image(c_pass), vcm.lab_image(s_pass)
    lab_cf, lab_sf = vcm.lab_image(c_film), vcm.lab_image(s_film)
    if marks_source is None:
        zone, ring_film = kit["chin"], kit["chin_film"]
    else:
        zone = mouth_pass.zones(kit["mask"], marks_source, marks_result)
        ring_film = _to_film(zone["ring"], kit["film_px"])
    step = seam_step(lab_cf, lab_sf, kit["geometry"])
    skin = vcm.skin_shift(lab_c, lab_s, zone["ring"]) or {}
    readable = int(ring_film.sum()) >= ZONE_MIN_PX
    out: Dict[str, Any] = {
        "seam_step": step["value"], "sector": step["sector"],
        "edge_dE": None if patch_film is None else edge_mismatch(vcm.lab_image(patch_film), lab_sf, kit["mask_film"]),
        "skin_dE": skin.get("dE"), "skin_dL": skin.get("dL"),
        "detail": detail_ratio(lab_cf[..., 0], lab_sf[..., 0], ring_film),
        "ring_L": float(lab_cf[..., 0][ring_film].mean()) if readable else None,
        "ring_L_source": float(lab_sf[..., 0][ring_film].mean()) if readable else None,
        "planes": (high_pass(lab_cf[..., 0]), high_pass(lab_sf[..., 0]), ring_film),
        "opening_source": None if marks_source is None else mouth_pass.opening(marks_source),
    }
    if marks_source is not None and marks_result is not None:
        lips = vcm.lip_shift(lab_c, lab_s, zone["lips_result"], zone["lips_source"], zone["ring"]) or {}
        inner = vcm.inner_mouth(lab_c, zone["inner"], vcm.zone_mean(lab_c, zone["ring"]), kit["inner_min_px"]) or {}
        out.update(opening=mouth_pass.opening(marks_result), width=mouth_pass.mouth_width(marks_result),
                   lip_dE=lips.get("dE"), lip_chroma_gain=lips.get("chroma_gain"), lip_chroma_source=lips.get("chroma_source"),
                   teeth_frac=inner.get("teeth_frac"), dark_frac=inner.get("dark_frac"),
                   inner_L_std=inner.get("inner_L_std"), teeth_glow=inner.get("teeth_L_minus_skin"))
    return out


def _id_closed_frame(row: Dict[str, Any], cued: bool, closed_level: Optional[float]) -> bool:
    """Whether a frame's identity is held to id_frame_min: one whose mouth
    should be closed. With a cue track (``cued``) that is a frame at rest or
    on a lip closure; without one, a frame whose result opening is at or under
    the source's closed level, or ID_CLOSED_OPENING where that is higher."""
    if cued:
        return row.get("cue") in ID_CLOSED_CUES
    opening = row.get("opening")
    return opening is not None and opening <= max(closed_level or 0.0, ID_CLOSED_OPENING)


def _report_flags(rows: Sequence[Dict[str, Any]], side: Sequence[Dict[str, Any]], i: int) -> List[str]:
    """The flags of frame ``i``, from its finished row, its neighbors' and the
    readings kept beside the rows. ``id`` is flagged on closed-mouth frames
    only (``id_closed`` beside the row, from _id_closed_frame)."""
    lines = MOUTH_THRESHOLDS
    row, kept = rows[i], side[i]

    def above(value, line):
        return value is not None and value > line

    def below(value, line):
        return value is not None and value < line

    def teeth_jump(j):
        if not 0 <= j < len(rows):
            return False
        pair = (row["teeth_frac"], rows[j]["teeth_frac"], row["opening"], rows[j]["opening"])
        return (None not in pair and abs(pair[0] - pair[1]) > TEETH_JUMP
                and abs(pair[2] - pair[3]) < TEETH_STEADY_OPENING)

    boil_low, boil_high = lines["boil_ratio"]
    hits = (
        ("col", above(row["skin_dE"], lines["skin_dE_max"]) or above(row["lip_chroma_gain"], lines["lip_chroma_gain_max"])),
        ("id", bool(kept.get("id_closed")) and below(row["id_cos"], lines["id_frame_min"])),
        ("seam", above(row["seam_step"], lines["seam_step_p95"])),
        ("soft", below(row["detail_ratio"], lines["detail_ratio"][0])),
        ("boil", below(row["boil_ratio"], boil_low) or above(row["boil_ratio"], boil_high)),
        ("pump", above(kept.get("pump_ratio"), lines["pump_ratio_max"])),
        ("teeth", above(kept.get("teeth_glow"), TEETH_GLOW_L) or teeth_jump(i - 1) or teeth_jump(i + 1)
         or (below(kept.get("inner_L_std"), FLAT_INNER_STD) and above(row["opening"], FLAT_INNER_OPENING))),
        ("noface", bool(kept.get("noface"))),
    )
    return [name for name, hit in hits if hit]


def _report_clip(rows: Sequence[Dict[str, Any]], side: Sequence[Dict[str, Any]], joins: Sequence[int]) -> Dict[str, Any]:
    """The take's block of a report: each meter over all frames, the joins, the
    lines that fail, and whether any hard line could be read (``judged``)."""
    import numpy as np
    lines = MOUTH_THRESHOLDS

    def column(key, source=rows):
        return [r.get(key) for r in source]

    def p95(values):
        got = [v for v in values if v is not None]
        return float(np.percentile(got, 95)) if got else None

    def median(values):
        got = [v for v in values if v is not None]
        return float(np.median(got)) if got else None

    steps = column("seam_step")
    measured = [i for i, v in enumerate(steps) if v is not None]
    worst = max(measured, key=lambda i: steps[i]) if measured else None
    sampled = [r for r in rows if r["id_cos"] is not None]
    closed = [r["id_cos"] for r in sampled if r["opening"] is not None and r["opening"] < ID_CLOSED_OPENING]
    held = [r["id_cos"] for r, kept in zip(rows, side) if r["id_cos"] is not None and kept.get("id_closed")]
    free = [r["id_cos"] for r, kept in zip(rows, side) if r["id_cos"] is not None and not kept.get("id_closed")]
    boil_c, boil_s = column("boil", side), column("boil_source", side)
    pump_c, pump_s = column("pump", side), column("pump_source", side)
    clip: Dict[str, Any] = {
        "seam_step": {"mean": _mean(steps), "p95": p95(steps), "worst_frame": worst,
                      "worst_sector": None if worst is None else SECTOR_NAMES[side[worst]["sector"]]},
        "skin_dE": {"mean": _mean(column("skin_dE")), "p95": p95(column("skin_dE"))},
        "lip_chroma_gain": _mean(column("lip_chroma_gain")),
        "id_closed": _mean(closed), "id_closed_frames": len(closed),
        # The worst frame among those whose mouth should be closed, which id_frame_min judges, and
        # among the others, which nothing judges.
        "id_min": min(held, default=None), "id_min_frames": len(held),
        "id_open_min": min(free, default=None), "id_open_frames": len(free),
        "detail_ratio": _mean(column("detail", side)),
        "boil_ratio": ratio_of_means(boil_c, boil_s), "pump_ratio": ratio_of_means(pump_c, pump_s),
        "teeth_open_frames": sum(1 for r in rows if r["teeth_frac"]),
    }

    typical = {"seam_step": median(steps), "boil_ratio": median(column("boil_ratio")),
               "pump_ratio": median(column("pump_ratio", side))}
    clip["per_join"] = []
    for join in joins:
        a, b = max(0, int(join) - JOIN_REACH), max(0, min(len(rows), int(join) + JOIN_REACH))
        near = {"seam_step": _mean(steps[a:b]), "boil_ratio": ratio_of_means(boil_c[a:b], boil_s[a:b]),
                "pump_ratio": ratio_of_means(pump_c[a:b], pump_s[a:b])}
        clip["per_join"].append({"join": int(join), **near, "worse_than_median": [
            name for name, value in near.items() if value is not None and typical[name] is not None and value > typical[name]]})

    def fails(value, line, under=False):
        return value is not None and (value < line if under else value > line)

    clip["verdict"] = [name for name, hit in (
        ("seam", fails(clip["seam_step"]["mean"], lines["seam_step_mean"]) or fails(clip["seam_step"]["p95"], lines["seam_step_p95"])),
        ("lip_color", fails(clip["lip_chroma_gain"], lines["lip_chroma_gain_max"])),
        ("id_closed", fails(clip["id_closed"], lines["id_closed_min"], under=True)),
        ("id_frame", fails(clip["id_min"], lines["id_frame_min"], under=True)),
        ("detail_low", fails(clip["detail_ratio"], lines["detail_ratio"][0], under=True)),
        ("detail_high", fails(clip["detail_ratio"], lines["detail_ratio"][1])),
        ("boil", fails(clip["boil_ratio"], lines["boil_ratio"][0], under=True) or fails(clip["boil_ratio"], lines["boil_ratio"][1])),
        ("pump", fails(clip["pump_ratio"], lines["pump_ratio_max"])),
        # Skin color has a floor and no pass group, so it is named and does not count as a hard line.
        ("skin_color", fails(clip["skin_dE"]["mean"], lines["skin_dE_max"])),
    ) if hit]
    # An empty verdict is a pass only where a hard line was read; skin color is not one.
    clip["judged"] = any(value is not None for value in (
        clip["seam_step"]["mean"], clip["seam_step"]["p95"], clip["lip_chroma_gain"], clip["id_closed"], clip["id_min"],
        clip["detail_ratio"], clip["boil_ratio"], clip["pump_ratio"]))
    return clip


def _cue_reader(cues: Optional[Dict[str, Any]], fps: float):
    """frame -> (shape, phoneme, word) from a cue track, whose times are on the song's clock."""
    import bisect
    cues = cues or {}
    codes = cues.get("frames") or []
    spans = sorted((c for c in cues.get("cues") or [] if len(c) >= 5), key=lambda c: c[0])
    starts = [float(c[0]) for c in spans]
    t0 = float(cues.get("t0") or 0.0)

    def read(i: int) -> tuple:
        code = codes[i] if i < len(codes) else None
        t = t0 + (i + 0.5) / fps
        k = bisect.bisect_right(starts, t) - 1
        if k >= 0 and t < float(spans[k][1]):
            return code or spans[k][2], spans[k][3] or None, spans[k][4] or None
        return code or None, None, None

    return read


def mouth_report(result: str, source: str, out_dir: str, *, crops: bool = False, film_px: Optional[int] = None,
                 joins: Sequence[int] = (), mask=None, patch: Optional[str] = None, voice: Optional[str] = None,
                 voice_seek_s: float = 0.0, cues: Optional[Dict[str, Any]] = None, take_id: Optional[str] = None,
                 label: str = "measure", mode: str = "sing", outside_change_max: Optional[int] = None,
                 track: Optional[Dict[str, Any]] = None, refaced: Optional[Dict[str, Any]] = None,
                 read_faces: bool = True, no_cues: Optional[str] = None, plan: Optional[Dict[str, Any]] = None,
                 alpha: Optional[str] = None, engine: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Measure a mouth pass against the footage it was made from, frame by
    frame, and write ``<out_dir>/mouth_report.json`` (``mouth_pass_report/1``)
    with its strip sheets ``strip_NN.png``. Returns the report.

    Whole frames (the default): ``result`` and ``source`` are the take after
    and before the pass. The face is followed in the source (``track``, a
    ``face_track/1``, or read here into ``<out_dir>/track.json`` when
    ``read_faces``), both videos are cut with one crop plan, and the result's
    crop is what the film shows. The plan is ``plan``, the pass's own, when
    given, else mouth_pass.crop_plan anchored on the mouth. Each frame is read
    through the first of these it has: ``mask``; that frame of ``alpha``, a
    gray video at the pass's size holding the weight the pass pasted each
    pixel with (a frame with no half-weight edge at the film's size was left
    as shot, and is read through the last mask that had one, or the ellipse on
    its mouth before any); the ellipse centered on the plan's ``mask_centers``
    for that frame; the ellipse at its own spot. Frames whose mouth is too far
    off the crop for the ellipse to sit on it are read at its own spot and
    counted under ``not_measured`` as ``mask_on_mouth``. ``patch`` names a video of the patch before
    blending, for ``edge_dE``.

    Crops (``crops=True``): both videos are the pass's own square crops,
    ``film_px`` is the side the crop has in the film, and what the film shows
    is the result pasted over the source through ``mask`` (the pass-size paste
    weight; mouth_pass.paste_mask when not given). The result's face is read
    on that pasted picture too, written to ``<out_dir>/composite.mp4``, not
    on the patch as given: outside the mask a patch is not what the film
    shows, and its identity read lower there (0.839 on the patch against
    0.936 on the paste, one lightly finished clip).

    ``voice`` is a sound file in which the take's first frame sounds at
    ``voice_seek_s``; ``cues`` a cue track, or ``no_cues`` the reason the take
    has none; ``joins`` the frames clips join at; ``outside_change_max`` what
    the pass counted outside its box before its encode. ``refaced`` (a ``face_reface/1``) or ``read_faces=False``
    keeps this from starting the face reader. ``engine`` is what made the
    pass, written to the report as given.

    Whatever a machine or a take cannot give is listed under ``not_measured``
    with the reason, and the rest is still measured. ``clip.judged`` is false
    when no hard line could be read, so an empty ``clip.verdict`` is not taken
    for a pass. ``clip.id_min`` is the lowest identity among the frames whose
    mouth should be closed (at rest or on a lip closure by the cue track;
    without one, by the result's opening) and is what ``id_frame_min`` judges;
    ``clip.id_open_min`` is the lowest among the other frames and is not
    judged. Every line in
    ``thresholds`` is provisional. Per frame only numbers are kept; the
    videos are read a second time to draw the sheets.
    """
    import copy
    import functools
    import itertools
    import numpy as np
    from backend.services import lip_sync_score, mouth_pass

    if crops and not film_px:
        raise SeamError("Crops need film_px, the size the crop has in the film.")
    if crops and alpha:
        raise SeamError("The pasted weights belong to whole frames; with crops, give the mask.")
    width, height = _frame_size(result)
    if (width, height) != _frame_size(source):
        raise SeamError("The result and the source differ in size.")
    if crops and width != height:
        raise SeamError(f"A crop is square; these are {width}x{height}.")
    fps = _fps(source)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    joins = [int(j) for j in joins]
    not_measured: List[Dict[str, str]] = []

    def skip(names: Sequence[str], reason: str) -> None:
        listed = {m["what"] for m in not_measured}
        not_measured.extend({"what": name, "reason": reason} for name in names if name not in listed)

    # The face in the source, and the box every frame is cut at.
    pass_px = width if crops else mouth_pass.PASS_PX
    track_path = str(out / "track.json")
    handed = refaced is not None
    no_track = "The face reader did not run."
    if track is None and read_faces:
        track = lip_sync_score.track_faces(source, track_path, pad=pass_px // 2 if crops else 0)
        no_track = lip_sync_score.unavailable_reason() or no_track
    elif track is not None and read_faces and not handed:
        Path(track_path).write_text(json.dumps(track))
    if crops:
        plan = None
    elif plan is None and track is not None:
        plan = mouth_pass.crop_plan(track, pass_px=pass_px, anchor="mouth")
        if plan is None:
            track, no_track = None, "The face reader found no face in any frame."
    faces = (track or {}).get("frames") or []
    film = int(film_px) if crops else (plan or {}).get("side")
    landmarks = track is not None
    if track is None:
        skip(_LANDMARK_METERS + (() if crops or plan is not None else _BOX_METERS), no_track)
    else:
        seen = sum(1 for row in faces if row and row.get("marks"))
        if seen < lip_sync_score.MIN_FACE_SHARE * max(1, len(faces)):
            landmarks = False
            skip(_LANDMARK_METERS, f"The face reader found no face in most frames ({seen} of {len(faces)}).")
    wave = None
    if voice:
        wave = _voice_samples(voice)
        if wave is None:
            skip(("voice_rms",), "The voice could not be read.")
    cue_at = _cue_reader(cues, fps)
    if cues is None and no_cues:
        skip(("cues",), no_cues)

    # The mask each frame is read through. ``fixed`` is the kit of a report
    # that has one mask for every frame; the others build a kit per mask.
    centers = (plan or {}).get("mask_centers") if mask is None else None
    fixed = None
    if film:
        if mask is not None:
            paste = np.asarray(mask, np.float32)
            if paste.shape != (pass_px, pass_px):
                raise SeamError("The mask is not the size of the crop.")
            fixed = _report_kit(paste, film, pass_px)
            alpha = None
        elif alpha:
            if _frame_size(alpha) != (pass_px, pass_px):
                raise SeamError(f"The pasted weights are not the size of the crop ({pass_px} px square).")
        elif not centers:
            fixed = _report_kit(mouth_pass.paste_mask(pass_px), film, pass_px)
        if not crops and not patch:
            skip(("edge_dE",), "The patch before blending was not given.")
    else:
        alpha = None
    plain = fixed or {"film_px": film, "pass_px": pass_px}

    @functools.lru_cache(maxsize=_MOUTH_KITS)
    def ellipse_kit(center: Optional[tuple]) -> Dict[str, Any]:
        try:
            return _report_kit(mouth_pass.paste_mask(pass_px, center=center), film, pass_px)
        except SeamError:
            # A mouth so far off its crop that the ellipse has no edge on it is read at the ellipse's own spot.
            if center is None:
                raise
            off_crop.add(center)
            return ellipse_kit(None)

    off_crop: set = set()
    strayed: List[int] = []

    def mouth_kit(i: int) -> Dict[str, Any]:
        if not centers:
            return ellipse_kit(None)
        center = tuple(int(round(float(v))) for v in centers[min(i, len(centers) - 1)])
        kit = ellipse_kit(center)
        if center in off_crop:
            strayed.append(i)
        return kit

    # The result's face is read on what the film shows: the result itself, or the crops pasted.
    shown = result
    if landmarks and refaced is None:
        if read_faces:
            if crops:
                shown = _write_composite(result, source, fixed, str(out / "composite.mp4"), fps)
            refaced = lip_sync_score.reface(source, shown, track_path, str(out / "reface.json"),
                                            pad=int(track.get("pad") or 0), marks=True, identity_every=IDENTITY_EVERY)
        if refaced is None:
            skip(_LANDMARK_METERS, "The result's face could not be re-read." if read_faces
                 else "The result's face was not re-read.")
    reread = ((refaced or {}).get("frames") or []) if landmarks else []

    def box_of(i: int):
        return fixed["identity"] if crops else plan["boxes"][min(i, len(plan["boxes"]) - 1)]

    # One pass over both videos: every reading that needs no neighbor, and boil, which needs both.
    rows: List[Dict[str, Any]] = []
    side: List[Dict[str, Any]] = []
    marks_by_frame: List[Any] = []
    planes: List[tuple] = []
    outside: List[float] = []
    patches = _frames(patch) if film and patch and not crops else None
    weights = _frames(alpha) if alpha else None
    pasted = None
    pairs = itertools.zip_longest(_frames(result), _frames(source))
    for i, (result_frame, source_frame) in enumerate(pairs):
        if result_frame is None or source_frame is None:
            rest = 1 + sum(1 for _ in pairs)
            n, m = (i, i + rest) if result_frame is None else (i + rest, i)
            raise SeamError(f"The result and the source differ in length: {n} and {m} frames.")
        kit = fixed
        if weights is not None:
            weight = next(weights, None)
            if weight is None:
                raise SeamError(f"The pasted weights end at frame {i}, before the take does.")
            weight = weight[..., 0].astype(np.float32) / 255.0
            # Judged at the film's size, where the edge is taken: a few pixels past half weight are gone there.
            inside = _shrunk(weight, film) > 0.5
            if inside.any() and not inside.all():
                pasted = _report_kit(weight, film, pass_px)
            kit = pasted or mouth_kit(i)
        elif film and fixed is None:
            kit = mouth_kit(i)
        cue, phoneme, word = cue_at(i)
        row: Dict[str, Any] = {"frame": i, "t": i / fps, **dict.fromkeys(_FRAME_KEYS), "flags": []}
        row.update(cue=cue, phoneme=phoneme, word=word)
        if wave is not None:
            a, b = (int(round((voice_seek_s + (i + k) / fps) * VOICE_RATE)) for k in (0, 1))
            if 0 <= a < b <= len(wave):
                row["voice_rms"] = float(np.sqrt(np.mean(wave[a:b].astype(np.float64) ** 2))) / 32768.0
        kept: Dict[str, Any] = {}
        rows.append(row)
        side.append(kept)
        marks_by_frame.append(None)
        if kit is None:
            continue
        box = box_of(i)
        marks_source = marks_result = None
        face = faces[i] if i < len(faces) else None
        if face and face.get("marks"):
            marks_source = mouth_pass.to_crop(face["marks"], box, pass_px)
            marks_by_frame[i] = marks_source
            again = reread[i] if i < len(reread) else None
            if again:
                row["id_cos"] = again.get("id_cos")
                if again.get("marks"):
                    marks_result = mouth_pass.to_crop(again["marks"], box, pass_px)
        elif track is not None:
            kept["noface"] = True
        patch_frame = result_frame if crops else next(patches, None) if patches is not None else None
        patch_film = None if patch_frame is None else _shrunk(patch_frame, film)
        got = _report_frame(_report_crops(result_frame, source_frame, box, kit, crops), patch_film,
                            marks_source, marks_result, kit)
        planes.append(got.pop("planes"))
        if len(planes) == 3:
            (c0, s0, _), (c1, s1, ring), (c2, s2, _) = planes
            side[i - 1].update(boil=boil(c0, c1, c2, ring), boil_source=boil(s0, s1, s2, ring))
            planes.pop(0)
        for key in _FRAME_KEYS:
            if got.get(key) is not None:
                row[key] = got.pop(key)
        kept.update(got)
        if not crops and i % OUTSIDE_EVERY == 0:
            x, y = int(box[0]), int(box[1])
            keep = np.ones(result_frame.shape[:2], bool)
            keep[y:y + film, x:x + film] = False
            if keep.any():
                outside.append(float(np.abs(result_frame[keep].astype(np.int16) - source_frame[keep]).mean()))
    total = len(rows)
    if weights is not None and next(weights, None) is not None:
        raise SeamError(f"The pasted weights run past the take's {total} frames.")
    if strayed:
        skip(("mask_on_mouth",), f"{len(strayed)} frames have the mouth too far off the crop for the mask to sit on it "
                                 f"(the first is frame {strayed[0]}); they were read through the mask at its own spot.")

    # The frames whose identity is held to the line: known before the flags are made.
    cued = any(row["cue"] for row in rows)
    openings = [k["opening_source"] for k in side if k.get("opening_source") is not None] if landmarks else []
    closed_level = float(np.percentile(openings, 10)) if openings else None
    for row, kept in zip(rows, side):
        kept["id_closed"] = _id_closed_frame(row, cued, closed_level)

    # What is read over time: detail as a running median, boil and pump as running means over the source's.
    pumps = {"pump": pump([k.get("ring_L") for k in side]), "pump_source": pump([k.get("ring_L_source") for k in side])}
    details = rolling([k.get("detail") for k in side])
    run = {name: rolling(values, how="mean") for name, values in (
        ("boil", [k.get("boil") for k in side]), ("boil_source", [k.get("boil_source") for k in side]), *pumps.items())}
    for i, (row, kept) in enumerate(zip(rows, side)):
        kept.update(pump=pumps["pump"][i], pump_source=pumps["pump_source"][i],
                    pump_ratio=_over(run["pump"][i], run["pump_source"][i]))
        row.update(detail_ratio=details[i], boil_ratio=_over(run["boil"][i], run["boil_source"][i]), pump=pumps["pump"][i])
    for i, row in enumerate(rows):
        row["flags"] = _report_flags(rows, side, i)

    # Identity on the frames another meter flagged, when this run reads faces itself.
    compared = any(row["id_cos"] is not None for row in rows)
    if compared and read_faces and not handed:
        more = [i for i, row in enumerate(rows)
                if row["id_cos"] is None and marks_by_frame[i] is not None and set(row["flags"]) - {"noface"}]
        extra = lip_sync_score.reface(source, shown, track_path, str(out / "reface_flagged.json"),
                                      pad=int(track.get("pad") or 0), marks=False, identity_every=max(1, total),
                                      identity_frames=more) if more else None
        if more and extra is None:
            skip(("identity_flagged",), f"The identity of the {len(more)} frames another meter flagged could not be read "
                                        "(the face reader failed or ran out of time), so those frames have none.")
        found = (extra or {}).get("frames") or []
        for i in more:
            if i < len(found) and found[i] and found[i].get("id_cos") is not None:
                rows[i]["id_cos"] = found[i]["id_cos"]
                rows[i]["flags"] = _report_flags(rows, side, i)
    if landmarks and refaced is not None and not compared:
        skip(("identity",), lip_sync_score.identity_unavailable_reason() or "No frame's identity was compared.")

    clip = _report_clip(rows, side, joins)
    clip["outside_change_max"] = outside_change_max
    if outside_change_max is None:
        skip(("outside_change_max",), "Taken by the pass before its encode.")
    clip["outside_change_mean"] = _mean(outside)
    if crops:
        skip(("pace",), "Pace is read from the full frames.")
        skip(("outside_change_mean",), "The change outside the crop is read from the full frames.")
        clip["pace"] = None
    else:
        boxes = [row.get("box") if row else None for row in faces] if track is not None else None
        clip["pace"] = pace(scan(result, boxes=boxes), joins)["clips"]
    # Filled by the steps that add the sync reading, the retries and the choice between rounds.
    clip.update(shape_checks=None, syncnet=None, lip_sync_r=None, rounds=None, kept=None)

    # The mouth against its cue track. Its flags go on the rows after the clip
    # block is made and no rate enters the verdict: no line is measured for them yet.
    open_level = float(np.percentile(openings, 90)) if openings else None
    if open_level is not None and not (open_level >= ID_CLOSED_OPENING and open_level >= 3 * closed_level):
        open_level = None
    checks = None
    if cued:
        checks = lip_sync_score.shape_checks(rows, fps, closed_level=closed_level)
        if checks is None:
            skip(("shape_checks",), "The result's mouth was not read.")
    else:
        skip(("shape_checks",), no_cues or "No cue track was given.")
    if checks is not None:
        for flag, frames in checks.pop("flags").items():
            for i in frames:
                rows[i]["flags"].append(flag)
        clip["shape_checks"] = checks

    sheets: List[str] = []
    if film:
        # With no marks on any frame the strips show the mask's own spot: the given mask's, or the ellipse's.
        ys, xs = np.nonzero((fixed["mask"] if fixed else mouth_pass.paste_mask(pass_px)) > 0.5)
        spot = mouth_box(marks_by_frame, (float(xs.mean()), float(ys.mean()), float(np.ptp(xs)) + 1.0))
        cell = STRIP_LAYOUTS["B"]["cell"]

        def cells():
            for i, (result_frame, source_frame) in enumerate(zip(_frames(result), _frames(source))):
                pair = _report_crops(result_frame, source_frame, box_of(i), plain, crops, film=False)
                yield tuple(mouth_cell(crop, spot["centers"][i], spot["width"], cell) for crop in pair)

        sheets = [Path(p).name for p in mouth_strips(cells(), _rounded(rows), str(out / "strip"), fps=fps, voice=wave,
                                                     voice_rate=VOICE_RATE, voice_seek_s=voice_seek_s, cues=cues)]

    if mask is not None:
        shape = {"kind": "given"}
    elif alpha:
        shape = {"kind": "alpha"}
    else:
        place = {"follows": "mouth"} if centers else {"center": [v * pass_px for v in mouth_pass.ELLIPSE_MASK["center"]]}
        shape = {"kind": "ellipse", **place, "axes": [v * pass_px for v in mouth_pass.ELLIPSE_MASK["axes"]],
                 "feather_sigma": mouth_pass.ELLIPSE_MASK["feather_sigma"] * pass_px}
    report = _rounded({
        "schema": "mouth_pass_report/1", "take_id": take_id, "pass": label, "mode": mode, "fps": fps,
        "frames_total": total, "film_box_px": film, "pass_px": pass_px, "joins": joins, "mask": shape, "engine": engine,
        "words": (cues or {}).get("words") or {"source": None, "timing": None, "phonemes": None, "low_score_words": []},
        "source": {"lip_skin_chroma": _mean([k.get("lip_chroma_source") for k in side]),
                   "boil_ring": _mean([k.get("boil_source") for k in side]),
                   "pump_ring": _mean(pumps["pump_source"]), "closed_level": closed_level, "open_level": open_level},
        "thresholds": copy.deepcopy(MOUTH_THRESHOLDS), "frames": rows, "clip": clip, "helper": None,
        "sheets": sheets, "not_measured": not_measured,
    })
    (out / "mouth_report.json").write_text(json.dumps(report, indent=1))
    return report


# ── command line ─────────────────────────────────────────────────────────

def _paint_main(take: str, seed: Optional[int], setting: str) -> int:
    """``mouth --take <id> --paint``: the paint stage of a finish
    (long_shot._mouth_stage) on the take's finished video, with the take's
    joins and song timeline, asked as a person asks.

    ``seed`` is the first seed the shapes are tried on. A shape kept by an
    earlier run is reused whatever the seed (shapes are kept by crop and
    prompt), so a new seed is a new try of the shapes that failed. ``setting``
    stands in for the take's mouth setting for this run only.

    Printed as JSON: ``mouth`` (the stage's record), ``clip`` (the report's
    clip block) and the absolute paths ``video`` (the painted video, kept by
    its verdict or not), ``report``, ``sheets`` and ``shapes_sheet``; each is
    None or empty when the stage stopped before making it, and ``mouth.reason``
    says why. Returns 2 with one sentence when the take cannot be painted from
    here.

    It writes inside the take's mouth folder, replacing the report and sheets
    an earlier pass left there, and the painted video beside the finished one.
    The take's record is not written, so the app shows the take as it was; the
    one exception is a vocal that was not split yet, which is split and kept
    as a finish keeps it."""
    if not take:
        print("--paint runs on a take: give --take <id>.", file=sys.stderr)
        return 2
    from backend.services import long_shot
    had_phase = take in long_shot._phases
    try:
        # Loaded for this run and never saved: the setting given changes this copy only.
        p = long_shot.load(take)
        finish = p.get("finish") or {}
        video = p.get("final_path")
        if not (long_shot.is_clips(p) and p.get("plan") and finish.get("paths") and video and Path(video).is_file()):
            raise SeamError("This take has no finished video made clip by clip; finish it first.")
        if not long_shot.is_song(p):
            raise SeamError("This take has no song, so there are no words to paint a mouth for.")
        if finish.get("post_rife") and not finish.get("unsmoothed"):
            raise SeamError("This take's finished video was smoothed after the join, so its frames no longer fall "
                            "on the take's joins; the mouth pass cannot be run on it from here.")
        if (finish.get("mouth") or {}).get("kept"):
            # The finished video is already painted. A finish names the painted video <joined>_mouth and
            # the one with the song under it <painted>_song; the joined video is what a pass starts from.
            name = Path(video).name
            joined = Path(video).with_name(name[:-len("_mouth_song.mp4")] + ".mp4")
            if not (name.endswith("_mouth_song.mp4") and joined.is_file()):
                raise SeamError("This take's finished video already carries a mouth pass and the video from "
                                "before it is gone, so there is nothing unpainted to run the pass on.")
            video = str(joined)
        if setting:
            p["settings"]["mouth_pass"] = setting
        seams = [int(j) for j in (p.get("render") or {}).get("seam_frames") or []]
        line = long_shot.song_timeline(p)[:len(finish["paths"])]
        _, record = long_shot._mouth_stage(take, p, video, seams, line, run="interactive", seed=seed)
    except (SeamError, long_shot.LongShotError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        # The stage names its step for a running finish to show; none is running here.
        if not had_phase:
            long_shot._phases.pop(take, None)
    home = long_shot.project_dir(take).resolve()
    painted = Path(video).with_name(Path(video).stem + "_mouth.mp4").resolve()
    report = home / record["report"] if record.get("report") else None
    sheet = (record.get("shapes") or {}).get("sheet")
    print(json.dumps({"mouth": record, "clip": json.loads(report.read_text())["clip"] if report else None,
                      "video": str(painted) if record.get("ran") and painted.is_file() else None,
                      "report": str(report) if report else None,
                      "sheets": [str(home / name) for name in record.get("sheets") or []],
                      "shapes_sheet": str(home / sheet) if sheet else None}, indent=2))
    return 0


def _mouth_main(argv: Sequence[str]) -> int:
    """The ``mouth`` command: mouth_report on a pair of videos or on a take,
    with the clip block, what was not measured and the files written printed
    as JSON; with ``--paint``, the paint stage on a take (_paint_main)."""
    import argparse
    ap = argparse.ArgumentParser(prog="long_take_seams mouth",
                                 description="Measure a mouth pass against the footage it was made from.")
    ap.add_argument("--result", default="", help="the video after the pass")
    ap.add_argument("--source", default="", help="the same frames before the pass")
    ap.add_argument("--out", default="", help="folder for mouth_report.json and the strip sheets")
    ap.add_argument("--take", default="", help="a take's id: its finished video is both videos unless they are given, "
                                               "and its joins, vocal and cue track are used; --out defaults to its mouth folder")
    ap.add_argument("--split", action="store_true",
                    help="with --take, split the song's vocal first when it is not split yet (takes the GPU)")
    ap.add_argument("--crops", action="store_true", help="both videos are the pass's own square crops, not whole frames")
    ap.add_argument("--film-px", type=int, default=None, help="with --crops, the side the crop has in the film")
    ap.add_argument("--joins", default="", help="frames clips join at, comma separated")
    ap.add_argument("--patch", default="", help="a video of the patch before blending")
    ap.add_argument("--voice", default="", help="a sound file with the take's voice")
    ap.add_argument("--voice-seek", type=float, default=0.0, help="seconds into --voice at which the first frame sounds")
    ap.add_argument("--cues", default="", help="a cue track (json)")
    ap.add_argument("--label", default="measure", help="the name this pass carries in the report")
    ap.add_argument("--paint", action="store_true",
                    help="with --take, run the mouth pass on the take's finished video and measure it (paints "
                         "shapes on the GPU; the take's own record is not changed)")
    ap.add_argument("--seed", type=int, default=None,
                    help="with --paint, the first seed the shapes are tried on; the take's seed when not given")
    ap.add_argument("--setting", choices=("auto", "on", "off"), default="",
                    help="with --paint, the mouth setting for this run in place of the take's")
    args = ap.parse_args(argv)
    if args.paint:
        return _paint_main(args.take, args.seed, args.setting)
    joins = [int(x) for x in args.joins.split(",") if x.strip()]
    cues = no_cues = None
    try:
        if args.take:
            # Imported here: this module loads nothing else from the repository until a command needs it.
            from backend.services import long_shot
            try:
                p = long_shot.load(args.take)
                final = p.get("final_path")
                if not (final and Path(final).is_file()) and not (args.result and args.source):
                    raise SeamError("This take has no finished video yet; finish it, or give --result and --source.")
                args.result, args.source = args.result or final, args.source or final
                args.out = args.out or str(long_shot.project_dir(args.take) / long_shot.MOUTH_DIR)
                if not args.joins:
                    joins = [int(j) for j in (p.get("render") or {}).get("seam_frames") or []]
                if not args.cues:
                    try:
                        got = long_shot.song_cues(args.take, split=args.split)
                        cues, no_cues = (None, got.get("reason")) if got.get("cues") is None else (got, None)
                    except long_shot.LongShotError as exc:
                        no_cues = str(exc)
                song = long_shot.load(args.take).get("song") or {}
                if not args.voice and song.get("vocals") and Path(song["vocals"]).is_file():
                    args.voice, args.voice_seek = song["vocals"], float(song.get("offset_s") or 0.0)
            except long_shot.LongShotError as exc:
                raise SeamError(str(exc))
        elif not (args.result and args.source and args.out):
            raise SeamError("Give --result, --source and --out, or --take.")
        if args.cues:
            try:
                cues = json.loads(Path(args.cues).read_text())
            except (OSError, ValueError) as exc:
                raise SeamError(f"could not read the cue track {Path(args.cues).name}: {exc}")
        report = mouth_report(args.result, args.source, args.out, crops=args.crops, film_px=args.film_px,
                              joins=joins, patch=args.patch or None, voice=args.voice or None,
                              voice_seek_s=args.voice_seek, cues=cues, no_cues=no_cues, label=args.label,
                              take_id=args.take or None)
    except SeamError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    out = Path(args.out).resolve()
    print(json.dumps({"clip": report["clip"], "not_measured": report["not_measured"],
                      "report": str(out / "mouth_report.json"),
                      "sheets": [str(out / name) for name in report["sheets"]]}, indent=2))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["mouth"]:
        return _mouth_main(argv[1:])
    ap = argparse.ArgumentParser(description="Measure the joins of a long take, or the frames that stand out in any mp4.")
    ap.add_argument("video")
    ap.add_argument("--seams", default="", help="frames the pinned keyframes land on, comma separated")
    ap.add_argument("--every", type=int, default=0, help="a join every this many frames, in place of --seams")
    ap.add_argument("--window", type=int, default=SEAM_WINDOW)
    ap.add_argument("--reach", type=int, default=SEAM_REACH)
    ap.add_argument("--track", default="", help="a face track (json) whose boxes keep the subject out of the pace reading")
    ap.add_argument("--json", default="", help="write the report here; otherwise it is printed")
    ap.add_argument("--sheet", default="", help="write a contact sheet of the joins here (png)")
    args = ap.parse_args(argv)
    seams = [int(x) for x in args.seams.split(",") if x.strip()]
    if args.every > 0:
        import cv2
        cap = cv2.VideoCapture(args.video)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        cap.release()
        seams = list(range(args.every, total - 1, args.every))
    boxes = None
    if args.track:
        boxes = [row.get("box") if row else None for row in json.loads(Path(args.track).read_text())["frames"]]
    report = measure(args.video, seams, window=args.window, reach=args.reach, boxes=boxes)
    text = json.dumps(report, indent=2)
    if args.json:
        Path(args.json).write_text(text)
    else:
        print(text)
    if args.sheet and seams:
        contact_sheet(args.video, seams, args.sheet, title=Path(args.video).name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
