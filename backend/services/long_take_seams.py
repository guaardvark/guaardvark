"""Long takes: measuring and smoothing the joins at pinned keyframes.

A single-pass take (backend/services/long_shot.py) passes through a pinned
keyframe every few seconds. This module holds what looks at those joins and
what works on them after the render, all on the CPU:

measure           per join: the step in detail (two bands), in apparent motion
                  (speed, direction, camera), how much of the picture changed
                  that motion does not explain, and how much the frames read
                  as a dissolve; each also set against the take's frames away
                  from its joins. Runs on any mp4.
contact_sheet     the frames on each side of every join, side by side.
prepare_pin       a keyframe still brought closer to what the video model
                  renders before it is pinned (size, softening, grain, a pass
                  through the video codec).
stabilize_detail  hold each frame's fine detail to a course smoothed over
                  time, the counterpart of long_shot.stabilise_tone.
repair_joins      re-make the few frames around each join from the frames on
                  either side of them, along the optical flow.

The flag levels below were set on synthetic clips (backend/tests/
test_long_take_seams.py). None has been compared with a rendered take.

    python -m backend.services.long_take_seams take.mp4 --seams 80,160,240 --sheet joins.png
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile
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


def _load(video: str) -> List[Any]:
    frames = list(_frames(video))
    if not frames:
        raise SeamError(f"no frames in {Path(video).name}")
    return frames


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


def scan(video: str, width: int = FLOW_WIDTH) -> Dict[str, List[Any]]:
    """Per frame: fine and mid detail (full size). Per transition between
    neighboring frames: mean flow speed, the camera motion and the change
    the flow does not explain, at ``width`` pixels across."""
    import cv2
    import numpy as np
    fine, mid, speed, camera, residual = [], [], [], [], []
    before = None
    grid = grid_xy = None
    for frame in _frames(video):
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
        before = gray
    return {"detail_fine": fine, "detail_mid": mid, "speed": speed, "camera": camera, "residual": residual}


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
            reach: int = SEAM_REACH, top: int = 5) -> Dict[str, Any]:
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
    from its joins."""
    import numpy as np
    from scipy.ndimage import maximum_filter1d
    s = scan(video)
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


def _through_codec(img, crf: int, work_dir: Optional[str] = None):
    """The picture as one frame of H.264 at ``crf``, decoded again. Its
    working files go in ``work_dir`` (the take's own folder) when given."""
    import cv2
    with tempfile.TemporaryDirectory(dir=work_dir) as tmp:
        src, mp4, out = os.path.join(tmp, "in.png"), os.path.join(tmp, "one.mp4"), os.path.join(tmp, "out.png")
        cv2.imwrite(src, img)
        h, w = img.shape[:2]
        # yuv420p needs even sides; the pad is cropped off again below.
        pad = f"pad={w + w % 2}:{h + h % 2}"
        made = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-vf", pad, "-frames:v", "1", "-c:v", "libx264",
                               "-crf", str(int(crf)), "-pix_fmt", "yuv420p", mp4], capture_output=True, text=True)
        read = made.returncode == 0 and subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", mp4, "-frames:v", "1", out], capture_output=True, text=True)
        back = cv2.imread(out) if read and read.returncode == 0 else None
        if back is None:
            raise SeamError("ffmpeg could not pass the keyframe through the video codec")
        return back[:h, :w]


def prepare_pin(src: str, dst: str, size: Sequence[int], *, soften: float = 0.0, crf: int = 0,
                grain: float = 0.0, seed: int = 0) -> str:
    """Write ``src`` at the video ``size`` the way it will be pinned: fitted
    to the canvas with its pixels averaged, blurred by ``soften`` pixels
    (Gaussian sigma), given ``grain`` gray levels of noise, then passed
    through H.264 at ``crf`` (0 skips each). A still is sharper and cleaner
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
    if crf > 0:
        out = _through_codec(out, int(crf), os.path.dirname(os.path.abspath(dst)))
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


# ── joins re-made from their neighbors ──────────────────────────────────

REPAIR_FLOW_WIDTH = 480


def _flow_between(a, b, width: int):
    """Dense flow from ``a`` to ``b`` in full-size pixels, found at ``width``."""
    import cv2
    h, w = a.shape[:2]
    small = (width, max(2, int(round(width * h / w))))
    ga = cv2.cvtColor(cv2.resize(a, small, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    gb = cv2.cvtColor(cv2.resize(b, small, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    flow = cv2.calcOpticalFlowFarneback(ga, gb, None, 0.5, 5, 25, 5, 7, 1.5, 0)
    full = cv2.resize(flow, (w, h), interpolation=cv2.INTER_LINEAR)
    full[..., 0] *= w / small[0]
    full[..., 1] *= h / small[1]
    return full


def _between(a, b, flow_ab, flow_ba, t: float, grid_xy):
    """The picture a fraction ``t`` of the way from ``a`` to ``b``: each is
    carried along the flow to that moment and the two are mixed by nearness."""
    import cv2
    gx, gy = grid_xy
    # The flow is read at the pixel it lands on, which holds where it is smooth.
    from_a = cv2.remap(a, gx + t * flow_ba[..., 0], gy + t * flow_ba[..., 1], cv2.INTER_LINEAR,
                       borderMode=cv2.BORDER_REPLICATE)
    from_b = cv2.remap(b, gx + (1 - t) * flow_ab[..., 0], gy + (1 - t) * flow_ab[..., 1], cv2.INTER_LINEAR,
                       borderMode=cv2.BORDER_REPLICATE)
    return cv2.addWeighted(from_a, 1 - t, from_b, t, 0)


def repair_joins(src: str, dst: str, seams: Sequence[int], radius: int) -> Dict[str, Any]:
    """Re-make the ``radius`` frames on each side of every join, and the
    join's own frame, from the two frames that enclose them: each new frame is
    both of those carried along the optical flow between them to its moment.
    The motion across a join becomes even and the pinned frame's own look is
    gone; what the model rendered inside the span is discarded. Joins too
    close to an end of the video, or whose spans would touch, are left."""
    import numpy as np
    radius = int(radius)
    if radius < 1:
        raise SeamError("the repair needs at least one frame on each side of a join")
    frames = _load(src)
    n = len(frames)
    h, w = frames[0].shape[:2]
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    done, skipped, last_end = [], [], -1
    for s in sorted(int(x) for x in seams):
        first, end = s - radius - 1, s + radius + 1
        if first < 0 or end >= n or first <= last_end:
            skipped.append(s)
            continue
        a, b = frames[first], frames[end]
        ab = _flow_between(a, b, REPAIR_FLOW_WIDTH)
        ba = _flow_between(b, a, REPAIR_FLOW_WIDTH)
        span = end - first
        for i in range(first + 1, end):
            frames[i] = _between(a, b, ab, ba, (i - first) / span, (xs, ys))
        done.append(s)
        last_end = end
    out = _Writer(dst, w, h, _fps(src))
    for frame in frames:
        out.write(frame)
    out.close("the take with its joins re-made")
    return {"path": dst, "repaired": done, "skipped": skipped, "radius": radius}


# ── command line ─────────────────────────────────────────────────────────

def main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Measure the joins of a long take, or the frames that stand out in any mp4.")
    ap.add_argument("video")
    ap.add_argument("--seams", default="", help="frames the pinned keyframes land on, comma separated")
    ap.add_argument("--every", type=int, default=0, help="a join every this many frames, in place of --seams")
    ap.add_argument("--window", type=int, default=SEAM_WINDOW)
    ap.add_argument("--reach", type=int, default=SEAM_REACH)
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
    report = measure(args.video, seams, window=args.window, reach=args.reach)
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
