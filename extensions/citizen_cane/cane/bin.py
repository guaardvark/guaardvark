"""A bin of takes laid on a song's bar lines: the first cut of a music video, as a gx.edit/1 edit.

place() is the whole rule set and works in whole output frames, so the cut times it gives are the
frames the timeline and the Shotcut project use:

- cuts sit on the song's bar lines, `bars_per_cut` bars apart;
- a pinned take starts on its own frame, whatever the bars say, and is never slowed or reused
  (a lip-synced take only fits the moment it was sung);
- every free take is used once, in an order shuffled by `seed`, before any is used again; within
  a round, a slot takes the first unused take long enough to fill it;
- a take that cannot reach the end of its slot ends on the last bar line it does reach, and the
  next take starts there: nothing is frozen or looped.

Nothing here reads audio or draws; beat times come from cane/beats.py and are passed in.
"""
from __future__ import annotations

import json
import math
import random
import subprocess
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import config as _config
from .timeline import Export, resolve_export

# A take this much shorter than its slot is slowed to fill it instead of losing a bar. Generated
# takes come out a few frames under a whole number of bars: the 2026-11 Hey Babe bin has 93-95
# frame clips at 24 fps (3.875-3.958 s) for 3.97 s two-bar slots and 47 frame clips (1.958 s) for
# 1.98 s bars, a shortfall of up to 2.4 %. Without this every one of them loses a whole bar or
# cannot be placed at all.
MAX_SLOW = 0.04
VIDEO_SUFFIXES = (".mp4", ".mov", ".mkv", ".webm", ".m4v")


@dataclass(frozen=True)
class Take:
    name: str      # the file name; pins use it
    path: str
    dur: float     # seconds


@dataclass(frozen=True)
class Cut:
    start: int     # first output frame
    frames: int
    take: Take
    speed: float = 1.0
    pinned: bool = False

    @property
    def end(self) -> int:
        return self.start + self.frames


@dataclass
class Placement:
    fps: int
    total_frames: int
    cuts: List[Cut]
    too_short: List[str]     # free takes left out: shorter than one bar even when slowed
    off_bar: List[int]       # indexes of free cuts that end where their take ran out, off any bar line


def _take_frames(take: Take, fps: int) -> int:
    """Whole output frames the take can fill without reading past its end."""
    return int(math.floor(take.dur * fps + 1e-6))


def _extend(bars: List[float], total_s: float) -> Tuple[List[float], int]:
    """The bar lines carried on at their median spacing through an intro or outro the beat tracker
    left empty. Returns the lines and the index of the first one that was heard."""
    if len(bars) < 2:
        return list(bars), 0
    steps = sorted(b - a for a, b in zip(bars, bars[1:]))
    step = steps[len(steps) // 2]
    if step <= 0:
        return list(bars), 0
    before, t = [], bars[0] - step
    while t > 0:
        before.append(t)
        t -= step
    after, t = [], bars[-1] + step
    while t < total_s:
        after.append(t)
        t += step
    return before[::-1] + list(bars) + after, len(before)


def place(bars: Sequence[float], total_s: float, takes: Sequence[Take], *, fps: int, bars_per_cut: int = 2,
          pins: Optional[Dict[str, float]] = None, seed: int = 0, max_slow: float = MAX_SLOW,
          ordered: bool = False) -> Placement:
    """`ordered`: the takes were put in order by a person, so each round uses them in that order;
    otherwise a round's order is set by `seed` and long takes go to long slots."""
    if bars_per_cut < 1:
        raise ValueError("bars_per_cut must be at least 1")
    total = max(1, int(round(total_s * fps)))
    by_name = {t.name: t for t in takes}
    if len(by_name) != len(takes):
        raise ValueError("two takes share a file name")
    pins = dict(pins or {})
    unknown = sorted(set(pins) - set(by_name))
    if unknown:
        raise ValueError(f"pinned takes not in the bin: {', '.join(unknown)}")

    lines, first = _extend(sorted(bars), total_s)
    bar_f = sorted({f for f in (int(round(b * fps)) for b in lines) if 0 < f < total})
    grid = sorted({f for f in (int(round(b * fps)) for i, b in enumerate(lines) if (i - first) % bars_per_cut == 0)
                   if 0 < f < total})
    steps = sorted(b - a for a, b in zip(bar_f, bar_f[1:]))
    bar_len = steps[len(steps) // 2] if steps else total
    min_len = max(1, bar_len // 2)   # no cut shorter than half a bar where the bars leave a choice

    def reach(take: Take, pinned: bool = False) -> int:
        n = _take_frames(take, fps)
        return n if pinned else int(math.floor(n * (1 + max_slow)))

    def last_bar(lo: int, hi: int) -> Optional[int]:
        """The last bar line in [lo, hi]."""
        i = bisect_right(bar_f, hi)
        return bar_f[i - 1] if i and bar_f[i - 1] >= lo else None

    # Pinned takes first: each holds its frame and runs to the last bar line it reaches, or to the
    # next pin or the end of the song if that comes sooner.
    pinned = sorted(((int(round(t * fps)), by_name[name]) for name, t in pins.items()), key=lambda x: (x[0], x[1].name))
    for (a, ta), (b, tb) in zip(pinned, pinned[1:]):
        if a == b:
            raise ValueError(f"{ta.name} and {tb.name} are pinned to the same frame")
    cuts: List[Cut] = []
    for i, (start, take) in enumerate(pinned):
        if not 0 <= start < total:
            raise ValueError(f"{take.name} is pinned at {pins[take.name]} s, outside the song")
        n = _take_frames(take, fps)
        if n < 1:
            raise ValueError(f"{take.name} is shorter than one frame")
        limit = pinned[i + 1][0] if i + 1 < len(pinned) else total
        end = min(start + n, limit)
        if end < limit:
            end = last_bar(start + min_len, end) or end
        cuts.append(Cut(start, end - start, take, pinned=True))

    free = [t for t in takes if t.name not in pins]
    if not ordered:
        free.sort(key=lambda t: t.name)
    too_short = [t.name for t in free if reach(t) < min(bar_len, total)]
    free = [t for t in free if t.name not in too_short]
    rng = random.Random(seed)
    queue: List[Take] = []
    last_used: List[Optional[Take]] = [None]

    def next_take(need: int) -> Take:
        """The first take not yet used this round that can fill `need` frames, else simply the first:
        long takes go to long slots while the round still decides who is used before a repeat."""
        if not queue:
            if not free:
                raise ValueError("no free take is long enough to fill the gaps between pinned takes"
                                 if pins else "no take in the bin is as long as one bar")
            queue.extend(free)
            if not ordered:
                rng.shuffle(queue)
                if len(queue) > 1 and queue[0] is last_used[0]:   # not the same take on both sides of a cut
                    queue.append(queue.pop(0))
        i = 0 if ordered else next((i for i, t in enumerate(queue) if reach(t) >= need), 0)
        last_used[0] = queue.pop(i)
        return last_used[0]

    off_bar: List[int] = []
    regions, cursor = [], 0
    for c in cuts:
        if c.start > cursor:
            regions.append((cursor, c.start))
        cursor = c.end
    if cursor < total:
        regions.append((cursor, total))
    for a, b in regions:
        bounds = [g for g in grid[bisect_left(grid, a + min_len):] if g <= b - min_len] + [b]
        s, k = a, 0
        while s < b:
            target = bounds[k]
            take = next_take(target - s)
            n, r = _take_frames(take, fps), reach(take)
            if s + r >= target:
                end = target
            else:
                # Not within half a bar of the target either: that would leave a sliver before it.
                end = last_bar(s + min_len, min(s + r, target - min_len)) or last_bar(s + 1, s + r)
                if end is None:
                    end = s + n
                    off_bar.append(len(cuts))
            frames = end - s
            # Rounded down so the slowed take never asks for a moment past its last frame.
            speed = 1.0 if frames <= n else math.floor(n / frames * 1e4) / 1e4
            cuts.append(Cut(s, frames, take, speed=speed))
            s, k = end, min(k + 1, len(bounds) - 1)

    order = sorted(range(len(cuts)), key=lambda i: cuts[i].start)
    renumber = {old: new for new, old in enumerate(order)}
    return Placement(fps=fps, total_frames=total, cuts=[cuts[i] for i in order], too_short=too_short,
                     off_bar=sorted(renumber[i] for i in off_bar))


def probe_duration(path, ffprobe: Optional[str] = None) -> float:
    """Length of the video stream in seconds (a take's audio may run longer than its picture)."""
    exe = ffprobe or _config.load().ffprobe
    r = subprocess.run([exe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=duration:format=duration",
                        "-of", "json", str(path)], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"ffprobe failed on {path}: {r.stderr[-400:]}")
    try:
        js = json.loads(r.stdout)
        stream = (js.get("streams") or [{}])[0].get("duration")
        return float(stream if stream not in (None, "N/A") else js["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        # ffprobe opens a still image saved under a video's name, and gives it no length.
        raise RuntimeError(f"ffprobe failed on {path}: it reports no length")


def scan_takes(source, ffprobe: Optional[str] = None) -> List[Take]:
    """The takes of a bin. A folder gives the video files directly in it, by name; subfolders are
    not read. A list of files gives those files in the order listed, since takes often sit in
    several folders (one per batch, one per Long Take)."""
    if isinstance(source, (list, tuple)):
        files = [Path(p) for p in source]
        for p in files:
            if not p.is_file():
                raise ValueError(f"{p} does not exist")
            if p.suffix.lower() not in VIDEO_SUFFIXES:
                raise ValueError(f"{p.name} is not a video file ({', '.join(VIDEO_SUFFIXES)})")
    else:
        folder = Path(source)
        if not folder.is_dir():
            raise ValueError(f"{folder} is not a folder")
        files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_SUFFIXES)
    return [Take(p.name, str(p.resolve()), probe_duration(p, ffprobe)) for p in files]


def build_edit(placement: Placement, song, style: Dict[str, Any], *, name: str = "project",
               export: Export = None, provenance: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The placement as a gx.edit/1 edit with the song as its bed. `export` (a preset name, or a
    frame of its own as {"like", "w", "h", "fps"}) must be the one the placement's frame rate came
    from."""
    gx = style["gx_style"]
    label, enc = resolve_export(gx, export)
    if enc["fps"] != placement.fps:
        raise ValueError(f"the placement is at {placement.fps} fps and export '{label}' at {enc['fps']}")
    fps = placement.fps
    shots = []
    for c in placement.cuts:
        shot: Dict[str, Any] = {"src": c.take.path, "dur": round(c.frames / fps, 6)}
        if c.speed != 1.0:
            shot["speed"] = c.speed
        shots.append(shot)
    cuts = [{"at": round(c.start / fps, 4), "frame": c.start, "take": c.take.name, "pinned": c.pinned}
            for c in placement.cuts]
    return {"schema": "gx.edit/1", "name": name, "style": gx["id"], "layout": [enc["w"], enc["h"]],
            "export": dict(export) if isinstance(export, dict) else label,
            "shots": shots, "audio": {"bed": {"path": str(Path(song).resolve())}},
            "provenance": {**(provenance or {}), "cuts": cuts, "takes_left_out": placement.too_short}}


def export_fps(style: Dict[str, Any], export: Export = None) -> Tuple[str, int]:
    """(preset name, frames a second) of an export; for a frame of its own, the preset it is like."""
    label, enc = resolve_export(style["gx_style"], export)
    return label, enc["fps"]
