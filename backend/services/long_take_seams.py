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

The flag levels below were set on synthetic clips (backend/tests/
test_long_take_seams.py) and first compared with rendered takes by
scripts/long_take_join_lab.py (docs/long-take/DIAGNOSIS.md).

    python -m backend.services.long_take_seams take.mp4 --seams 80,160,240 --sheet joins.png
"""

from __future__ import annotations

import json
import math
import subprocess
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
    """An mp4 written frame by frame, encoded as the take's other passes are."""

    def __init__(self, dst: str, width: int, height: int, fps: float):
        self.proc = subprocess.Popen(
            ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{width}x{height}",
             "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", dst],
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


# ── command line ─────────────────────────────────────────────────────────

def main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse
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
