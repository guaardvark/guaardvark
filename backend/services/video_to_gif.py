"""Convert a stretch of a video into an animated GIF with ffmpeg.

One ffmpeg call builds a palette from the selected frames (palettegen) and
then maps those frames onto it with error-diffusion dithering (paletteuse).
A per-clip palette is what keeps skin, skies and gradients from posterizing,
which the fixed 256-color web palette ffmpeg uses by default does badly.

Every limit lives in GIF_LIMITS so the API, the page and the error messages
read the same numbers. Values outside a range are refused rather than
clamped, so a person who typed a number learns why it was not used.

``suggest_gif`` is the one place settings are chosen for a source: the page,
the chat/MCP tool ``make_gif`` and the CLI all start from it, and any value a
person gives is kept as given.
"""
from __future__ import annotations

import json
import logging
import math
import shutil
import subprocess
import uuid
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

VIDEO_EXTENSIONS = (".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v")


@dataclass(frozen=True)
class GifLimits:
    """Ranges for each option, the fallbacks used without a source, and the
    numbers ``suggest_gif`` works from.

    Bytes per output pixel per frame, measured with the exact command
    ``build_ffmpeg_command`` builds (2 s and 10 s slices, 320 to 640 px):
    1080p photographic music-video footage 0.57 to 0.60, flat motion
    graphics (a VarkVid render) 0.33 to 0.37, a Wan image-to-video clip with
    fine texture 0.99 to 1.00. Because the spread is 3x, ``suggest_gif``
    measures each source on a short sample and ``bytes_per_pixel_frame`` is
    only the fallback when that sample cannot run.
    ``max_pixel_frames`` (width x height x frames) caps a request near 30 MB
    of photographic GIF whatever mix of width, fps and duration reaches it.
    """

    default_duration_s: float = 10.0
    max_duration_s: float = 30.0
    default_fps: int = 12
    min_fps: int = 4
    # Browsers stretch frame delays under 20 ms to 100 ms, so above 50 fps a
    # GIF plays slower, not smoother. 30 keeps a margin.
    max_fps: int = 30
    default_width: int = 480
    min_width: int = 120
    max_width: int = 960
    max_pixel_frames: int = 60_000_000
    timeout_s: int = 180

    bytes_per_pixel_frame: float = 0.6
    # What a suggestion aims to stay under. The fixed default this replaced
    # (10 s, 480 px, 12 fps) measured 8.3 to 8.9 MB on 1080p footage, so no
    # suggestion is heavier than what the page offered before; the hard cap
    # still allows about three times this when chosen by hand.
    suggest_target_bytes: int = 10_000_000
    # A source longer than max_duration_s gets a slice of the old default length.
    suggest_slice_s: float = 10.0
    # A clip at most this much over max_duration_s keeps all but its tail.
    suggest_overrun_s: float = 1.0
    # Long edge of a suggestion before the size budget applies: a source
    # this size or smaller keeps its own size (500x500 stays 500x500).
    suggest_max_long_edge: int = 640
    # The budget shrinks size to this long edge (the old default width)
    # before it lowers the frame rate, and never below the minimum.
    suggest_mid_long_edge: int = 480
    suggest_min_long_edge: int = 240
    # Sources at or under this rate keep it: animation, stop motion and Wan
    # renders (16 fps) lose visible motion when frames are dropped.
    suggest_keep_source_fps_up_to: int = 16
    # Faster sources come down to at most this. The budget lowers them only
    # in whole fractions of the source rate (24 -> 12 -> 8), not below the floor.
    suggest_max_fps: int = 15
    suggest_min_fps: int = 8
    suggest_min_duration_s: float = 2.0
    sample_s: float = 2.0


GIF_LIMITS = GifLimits()

# Center-crop choices. None keeps the source frame.
ASPECTS: dict[str, Optional[tuple[int, int]]] = {
    "original": None,
    "1:1": (1, 1),
    "4:5": (4, 5),
    "9:16": (9, 16),
    "16:9": (16, 9),
}

# Size choices offered for a source, as fractions of its (cropped) width.
SIZE_FRACTIONS: tuple[tuple[str, Fraction], ...] = (
    ("native", Fraction(1)),
    ("3/4", Fraction(3, 4)),
    ("2/3", Fraction(2, 3)),
    ("1/2", Fraction(1, 2)),
    ("1/3", Fraction(1, 3)),
    ("1/4", Fraction(1, 4)),
    ("1/6", Fraction(1, 6)),
    ("1/8", Fraction(1, 8)),
)
MAX_SIZE_CHOICES = 6

# Common frame shapes, named when a source is within 2% of one.
_NAMED_ASPECTS = ((1, 1), (4, 5), (5, 4), (4, 3), (3, 4), (3, 2), (2, 3), (16, 9), (9, 16), (21, 9))


class VideoToGifError(RuntimeError):
    """ffmpeg could not read the input or write the GIF."""


class GifRequestError(ValueError):
    """An option is out of range; the message says which and what is allowed."""


@dataclass(frozen=True)
class SourceFacts:
    """What ffprobe says about a video, with width and height as displayed
    (a phone clip stored landscape with a 90 degree rotation reads as portrait)."""

    duration_s: float
    width: int
    height: int
    fps: float

    def to_dict(self) -> dict:
        return {
            "duration": round(self.duration_s, 3),
            "width": self.width,
            "height": self.height,
            "fps": round(self.fps, 3),
            "aspect": aspect_label(self.width, self.height),
            "aspect_ratio": round(self.width / self.height, 4) if self.height else None,
        }


@dataclass(frozen=True)
class GifPlan:
    """Resolved options for one conversion, after defaults and checks."""

    start_s: float
    duration_s: float
    fps: int
    width: int
    height: int
    loop: bool
    frames: int
    source_duration_s: float
    aspect: str = "original"
    # Center crop applied before scaling, in source pixels; None for no crop.
    crop_width: Optional[int] = None
    crop_height: Optional[int] = None


def limits_dict() -> dict:
    return {**asdict(GIF_LIMITS), "aspects": list(ASPECTS)}


def _rate(text) -> float:
    try:
        value = float(Fraction(str(text)))
    except (ValueError, ZeroDivisionError):
        return 0.0
    return value if math.isfinite(value) and value > 0 else 0.0


def probe_source(path: Path) -> SourceFacts:
    """Duration, displayed size and frame rate of the first video stream."""
    if shutil.which("ffprobe") is None:
        raise VideoToGifError("ffprobe not found on PATH; cannot read the video")
    try:
        out = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries",
                "stream=width,height,avg_frame_rate,r_frame_rate:stream_side_data=rotation"
                ":stream_tags=rotate:format=duration",
                "-of", "json", str(path),
            ],
            capture_output=True, text=True, timeout=30,
        )
    except subprocess.TimeoutExpired as e:
        raise VideoToGifError("ffprobe timed out reading the video") from e
    try:
        info = json.loads(out.stdout or "{}")
        stream = (info.get("streams") or [{}])[0]
        width, height = int(stream["width"]), int(stream["height"])
        duration = float((info.get("format") or {}).get("duration") or 0.0)
    except (KeyError, ValueError, TypeError, IndexError) as e:
        raise VideoToGifError("The file has no readable video stream") from e
    fps = _rate(stream.get("avg_frame_rate")) or _rate(stream.get("r_frame_rate"))
    rotation = 0
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            rotation = side["rotation"]
    rotation = rotation or (stream.get("tags") or {}).get("rotate") or 0
    try:
        quarter_turn = int(float(rotation)) % 180 == 90
    except (TypeError, ValueError):
        quarter_turn = False
    # ffmpeg rotates frames before the filter graph sees them.
    if quarter_turn:
        width, height = height, width
    return SourceFacts(duration_s=duration, width=width, height=height, fps=fps)


def probe_video(path: Path) -> tuple[float, int, int]:
    """(duration seconds, width, height) of the first video stream."""
    facts = probe_source(path)
    return facts.duration_s, facts.width, facts.height


def aspect_label(width: int, height: int) -> str:
    """'16:9', '1:1', ... for common shapes, else the ratio to one ('1.85:1')."""
    if not width or not height:
        return ""
    ratio = width / height
    for w, h in _NAMED_ASPECTS:
        if abs(ratio / (w / h) - 1) <= 0.02:
            return f"{w}:{h}"
    return f"{ratio:.2f}:1"


def _even(value: float) -> int:
    """Nearest even integer, halves rounding up (as Math.round does on the page)."""
    return max(2, int(math.floor(value / 2 + 0.5)) * 2)


def normalize_aspect(aspect) -> str:
    key = str(aspect or "original").strip().lower()
    if key in ("", "none", "source", "native"):
        key = "original"
    if key not in ASPECTS:
        raise GifRequestError(f"aspect must be one of {', '.join(ASPECTS)}")
    return key


def crop_size(width: int, height: int, aspect) -> tuple[int, int]:
    """The largest centered region of a width x height frame with ``aspect``."""
    target = ASPECTS[normalize_aspect(aspect)]
    if target is None or not width or not height:
        return width, height
    want = target[0] / target[1]
    if abs((width / height) / want - 1) <= 0.01:
        return width, height
    if width / height > want:
        return min(width, _even(height * want)), height
    return width, min(height, _even(width / want))


def output_height(crop_width: int, crop_height: int, width: int) -> int:
    """Height for ``width`` keeping the crop's shape, rounded to even."""
    return _even(crop_height * width / crop_width)


def size_choices(crop_width: int, crop_height: int) -> list[dict]:
    """Output sizes offered for a frame: fractions of it inside the width limits."""
    lim = GIF_LIMITS
    choices, seen = [], set()
    for label, fraction in SIZE_FRACTIONS:
        width = crop_width if fraction == 1 else _even(crop_width * fraction)
        if width in seen or width > lim.max_width or width < min(lim.min_width, crop_width):
            continue
        seen.add(width)
        choices.append({"label": label, "width": width,
                        "height": output_height(crop_width, crop_height, width)})
        if len(choices) == MAX_SIZE_CHOICES:
            break
    return choices


def aspect_choices(width: int, height: int) -> list[dict]:
    """Each crop choice with its region and the sizes it offers."""
    out = []
    for key in ASPECTS:
        crop_w, crop_h = crop_size(width, height, key)
        out.append({"id": key, "crop_width": crop_w, "crop_height": crop_h,
                    "sizes": size_choices(crop_w, crop_h)})
    return out


def suggested_fps(source_fps: float) -> int:
    """A GIF rate for a source rate.

    Up to ``suggest_keep_source_fps_up_to`` the source rate is kept. Faster
    sources take the largest whole fraction of their rate (1/2, 1/3, ...) at
    or under ``suggest_max_fps``, so the same frames drop every time and
    motion stays even: 24 -> 12, 30 -> 15, 60 -> 15, 50 -> 10. A whole
    fraction may reach the keep-source rate (32 and 48 -> 16, the rate a
    16 fps source keeps). A rate with no whole fraction in range takes the
    nearest one under the cap (25 -> 12).
    """
    lim = GIF_LIMITS
    if source_fps <= 0:
        return lim.default_fps
    if source_fps <= lim.suggest_keep_source_fps_up_to + 0.01:
        return max(lim.min_fps, min(lim.max_fps, int(round(source_fps))))
    uneven = None
    for step in range(2, 13):
        exact = source_fps / step
        rate = int(round(exact))
        whole = abs(exact - rate) <= 0.1
        cap = lim.suggest_keep_source_fps_up_to if whole else lim.suggest_max_fps
        if exact > cap + 0.01:
            continue
        if exact < lim.suggest_min_fps:
            break
        if whole:
            return rate
        if uneven is None:
            uneven = rate
    if uneven is not None:
        return uneven
    return min(lim.suggest_max_fps, int(source_fps))


def even_fps_steps(source_fps: float, start: int) -> list[int]:
    """Rates from ``start`` down that drop the same frames every time: whole
    fractions of the source rate (30 -> 15, 10), none under ``suggest_min_fps``.
    Always holds ``start``."""
    lim = GIF_LIMITS
    steps = [start]
    for step in range(1, 25):
        exact = source_fps / step
        rate = int(round(exact))
        if rate < max(lim.min_fps, lim.suggest_min_fps):
            break
        # 60 / 7 = 8.6 is not a whole fraction once rounded; 29.97 / 2 is.
        if abs(exact - rate) <= 0.1 and rate < steps[-1]:
            steps.append(rate)
    return steps


def estimate_bytes(width: int, height: int, frames: int, bytes_per_pixel_frame: float) -> int:
    return int(bytes_per_pixel_frame * width * height * max(1, frames))


def _filter_graph(fps: int, width: int, height: int, crop: Optional[tuple[int, int]]) -> str:
    """stats_mode=diff weights the palette toward what moves, which keeps a
    still background from shimmering; diff_mode=rectangle re-dithers only
    the changed region of each frame, for the same reason."""
    crop_step = f"crop={crop[0]}:{crop[1]}," if crop else ""
    return (
        f"fps={fps},"
        f"{crop_step}"
        f"scale={width}:{height}:flags=lanczos,"
        "split[a][b];"
        "[a]palettegen=max_colors=256:stats_mode=diff[p];"
        "[b][p]paletteuse=dither=sierra2_4a:diff_mode=rectangle"
    )


def measure_bytes_per_pixel_frame(path: Path, *, start_s: float, duration_s: float, fps: int, width: int,
                                  height: int, crop: Optional[tuple[int, int]]) -> Optional[float]:
    """Encode a short sample from the middle of the range the way the real
    conversion would and return its bytes per pixel per frame, or None."""
    if shutil.which("ffmpeg") is None:
        return None
    sample = min(GIF_LIMITS.sample_s, duration_s)
    if sample <= 0:
        return None
    at = start_s + (duration_s - sample) / 2
    cmd = [
        "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error",
        "-ss", f"{at:.3f}", "-t", f"{sample:.3f}", "-i", str(path),
        "-filter_complex", _filter_graph(fps, width, height, crop),
        "-an", "-f", "gif", "pipe:1",
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        logger.info("GIF size sample timed out for %s", path.name)
        return None
    if result.returncode != 0 or not result.stdout:
        logger.info("GIF size sample failed for %s (exit %s)", path.name, result.returncode)
        return None
    frames = max(1, int(round(sample * fps)))
    return len(result.stdout) / (width * height * frames)


def _number(value, kind, field):
    if value is None or value == "":
        return None
    try:
        return kind(value)
    except (TypeError, ValueError):
        raise GifRequestError(f"{field} must be a number") from None


def _fmt_s(seconds: float) -> str:
    return f"{seconds:.1f} s"


def suggest_gif(
    facts: SourceFacts,
    path: Optional[Path] = None,
    *,
    start=None,
    duration=None,
    end=None,
    fps=None,
    width=None,
    aspect=None,
    measure: bool = True,
) -> dict:
    """Settings that suit this source; any value passed in is kept as given.

    Rules, in order (numbers in GifLimits):

    * Length: the whole clip (from ``start``) when it is within
      ``max_duration_s``; up to ``suggest_overrun_s`` longer, its first
      ``max_duration_s``; longer still, a ``suggest_slice_s`` slice.
    * Frame rate: see ``suggested_fps``; never above the source.
    * Size: the source's own size when its long edge is at most
      ``suggest_max_long_edge``, else scaled down to that, keeping the
      (cropped) shape. Never larger than the source.
    * Budget: the estimate (bytes per pixel per frame x pixels x frames)
      should stay under ``suggest_target_bytes``. Frame rates only ever step
      to whole fractions of the source rate, so motion stays even. Values
      left free give way in this order:
      - faster sources: size down to ``suggest_mid_long_edge``, frame rate
        down the fractions to ``suggest_min_fps``, size down to
        ``suggest_min_long_edge``, then length down to
        ``suggest_min_duration_s``. A GIF is seldom shown wider than the
        middle size, so pixels above it go before smoothness.
      - sources at ``suggest_keep_source_fps_up_to`` or slower: size down to
        ``suggest_min_long_edge``, then length, and only then half the rate,
        since dropping frames from an already low rate is what shows most.
      The bytes-per-pixel figure is measured on a ``sample_s`` sample of this
      source when ``path`` is given.

    Returns start, duration, fps, width, height, aspect, crop size, frames,
    estimated_bytes, bytes_per_pixel_frame, ratio_measured and notes (short
    sentences saying why, for chat and the CLI).
    """
    lim = GIF_LIMITS
    aspect_key = normalize_aspect(aspect)
    crop_w, crop_h = crop_size(facts.width, facts.height, aspect_key)
    long_edge = max(crop_w, crop_h)
    total = facts.duration_s
    notes: list[str] = []

    start_v = max(0.0, _number(start, float, "start") or 0.0)
    if total > 0:
        start_v = min(start_v, max(0.0, total - 0.1))
    remaining = total - start_v if total > 0 else lim.max_duration_s

    duration_v = _number(duration, float, "duration")
    end_v = _number(end, float, "end")
    if duration_v is None and end_v is not None:
        duration_v = end_v - start_v
    duration_free = duration_v is None
    if duration_free:
        if remaining <= lim.max_duration_s:
            duration_v = remaining
            notes.append(f"the whole clip ({_fmt_s(remaining)})" if start_v == 0
                         else f"the rest of the clip from {_fmt_s(start_v)} ({_fmt_s(remaining)})")
        elif remaining <= lim.max_duration_s + lim.suggest_overrun_s:
            # A 30.06 s render is a 30 s clip: cut the tail, not 20 s of it.
            duration_v = lim.max_duration_s
            notes.append(f"the first {lim.max_duration_s:g} s of the {_fmt_s(remaining)} clip")
        else:
            duration_v = lim.suggest_slice_s
            notes.append(f"a {lim.suggest_slice_s:g} s slice: the clip is {_fmt_s(total)} and a GIF "
                         f"holds at most {lim.max_duration_s:g} s")
    else:
        duration_v = max(0.1, min(duration_v, remaining))

    fps_v = _number(fps, int, "fps")
    fps_free = fps_v is None
    if fps_free:
        fps_v = suggested_fps(facts.fps)
        if facts.fps <= 0:
            notes.append(f"{fps_v} fps (the source rate is unknown)")
        elif abs(fps_v - facts.fps) < 0.05:
            notes.append(f"{fps_v} fps, the source's own rate")
        else:
            notes.append(f"{fps_v} fps from the {facts.fps:g} fps source")

    width_v = _number(width, int, "width")
    width_free = width_v is None
    if width_free:
        if long_edge <= lim.suggest_max_long_edge:
            width_v = crop_w
        else:
            width_v = _even(crop_w * lim.suggest_max_long_edge / long_edge)
        width_v = min(width_v, lim.max_width)
    width_v = min(width_v, crop_w)
    mid_width = min(width_v, _even(crop_w * lim.suggest_mid_long_edge / long_edge))
    floor_width = min(width_v, _even(crop_w * lim.suggest_min_long_edge / long_edge))
    low_rate_source = 0 < facts.fps <= lim.suggest_keep_source_fps_up_to + 0.01

    def fit(ratio: float) -> tuple[float, int, int]:
        d, f, w = duration_v, fps_v, width_v
        budget = lim.suggest_target_bytes

        def size(d_, f_, w_):
            return estimate_bytes(w_, output_height(crop_w, crop_h, w_), int(round(d_ * f_)), ratio)

        def narrow(floor: int) -> int:
            """The widest width from ``floor`` up to the current one that fits."""
            area = budget / (ratio * max(1, int(round(d * f))))
            out = max(floor, min(w, _even(math.sqrt(area * crop_w / crop_h))))
            while out > floor and size(d, f, out) > budget:
                out -= 2
            return out

        def shorten(longest: float) -> float:
            """The longest length up to ``longest`` that fits, counted in whole frames
            so a length rounded to 0.1 s never lands a frame over the budget."""
            frames = math.floor(budget / (ratio * w * output_height(crop_w, crop_h, w)))
            fitted = math.floor(frames / f * 10) / 10
            return max(min(longest, lim.suggest_min_duration_s), min(longest, fitted))

        if low_rate_source:
            # Every frame of a low-rate source carries motion: size and length go first.
            if width_free and size(d, f, w) > budget:
                w = narrow(floor_width)
            if duration_free and size(d, f, w) > budget:
                d = shorten(d)
            if fps_free and size(d, f, w) > budget and f // 2 >= lim.min_fps and f % 2 == 0:
                f //= 2
                if duration_free:
                    d = shorten(duration_v)
            return d, f, w

        if width_free and size(d, f, w) > budget:
            w = narrow(mid_width)
        if fps_free and size(d, f, w) > budget:
            steps = even_fps_steps(facts.fps or f, f)
            f = next((step for step in steps if size(d, step, w) <= budget), steps[-1])
        if width_free and size(d, f, w) > budget:
            w = narrow(floor_width)
        if duration_free and size(d, f, w) > budget:
            d = shorten(d)
        return d, f, w

    ratio, measured = lim.bytes_per_pixel_frame, False
    d, f, w = fit(ratio)
    if measure and path is not None:
        crop = (crop_w, crop_h) if (crop_w, crop_h) != (facts.width, facts.height) else None
        sampled = measure_bytes_per_pixel_frame(
            path, start_s=start_v, duration_s=d, fps=f, width=w,
            height=output_height(crop_w, crop_h, w), crop=crop,
        )
        if sampled:
            ratio, measured = sampled, True
            d, f, w = fit(ratio)

    if width_free:
        notes.append(f"{crop_w}x{crop_h}, the source's own size" if w == crop_w
                     else f"{w}x{output_height(crop_w, crop_h, w)}, scaled from {crop_w}x{crop_h}")
    fitted = []
    if fps_free and f < fps_v:
        fitted.append(f"lowered to {f} fps")
    if duration_free and d < duration_v:
        fitted.append(f"shortened to {_fmt_s(d)}")
    if fitted or (width_free and w < min(width_v, crop_w)):
        notes.append(f"{' and '.join(fitted) or 'made smaller'} to stay near "
                     f"{lim.suggest_target_bytes / 1e6:g} MB")

    height = output_height(crop_w, crop_h, w)
    frames = max(1, int(round(d * f)))
    return {
        "start": round(start_v, 3),
        "duration": round(d, 3),
        "fps": f,
        "width": w,
        "height": height,
        "aspect": aspect_key,
        "crop_width": crop_w,
        "crop_height": crop_h,
        "frames": frames,
        "estimated_bytes": estimate_bytes(w, height, frames, ratio),
        "bytes_per_pixel_frame": round(ratio, 4),
        "ratio_measured": measured,
        "notes": notes,
    }


def plan_gif(
    source_duration_s: float,
    source_width: int,
    source_height: int,
    *,
    start_s=None,
    duration_s=None,
    end_s=None,
    fps=None,
    width=None,
    loop=True,
    aspect=None,
) -> GifPlan:
    """Apply defaults and limits. ``end_s`` is used when ``duration_s`` is absent."""
    lim = GIF_LIMITS
    start = _number(start_s, float, "start") or 0.0
    duration = _number(duration_s, float, "duration")
    end = _number(end_s, float, "end")
    fps_v = _number(fps, int, "fps")
    width_v = _number(width, int, "width")
    aspect_key = normalize_aspect(aspect)
    crop_w, crop_h = crop_size(source_width, source_height, aspect_key)

    if start < 0:
        raise GifRequestError("start cannot be negative")
    if source_duration_s > 0 and start >= source_duration_s:
        raise GifRequestError(
            f"start ({start:g} s) is past the end of the video ({source_duration_s:.1f} s)"
        )
    remaining = source_duration_s - start if source_duration_s > 0 else lim.max_duration_s

    if duration is None and end is not None:
        if end <= start:
            raise GifRequestError("end must be after start")
        duration = end - start
    if duration is None:
        duration = min(lim.default_duration_s, remaining)
    else:
        if duration <= 0:
            raise GifRequestError("duration must be more than 0")
        if duration > lim.max_duration_s:
            raise GifRequestError(f"duration is limited to {lim.max_duration_s:g} s")
        duration = min(duration, remaining)

    if fps_v is None:
        fps_v = lim.default_fps
    if not lim.min_fps <= fps_v <= lim.max_fps:
        raise GifRequestError(f"fps must be between {lim.min_fps} and {lim.max_fps}")

    if width_v is None:
        width_v = lim.default_width
    # A source narrower than min_width may still be converted at its own width.
    if not min(lim.min_width, crop_w) <= width_v <= lim.max_width:
        raise GifRequestError(f"width must be between {lim.min_width} and {lim.max_width} px")
    # Never enlarge: upscaling adds bytes and no detail.
    width_v = min(width_v, crop_w)
    height_v = output_height(crop_w, crop_h, width_v)

    frames = max(1, int(round(duration * fps_v)))
    if width_v * height_v * frames > lim.max_pixel_frames:
        raise GifRequestError(
            f"{frames} frames at {width_v}x{height_v} would make a very large GIF; "
            "shorten it, lower the fps or make it narrower"
        )

    cropped = (crop_w, crop_h) != (source_width, source_height)
    return GifPlan(
        start_s=round(start, 3),
        duration_s=round(duration, 3),
        fps=fps_v,
        width=width_v,
        height=height_v,
        loop=bool(loop),
        frames=frames,
        source_duration_s=source_duration_s,
        aspect=aspect_key,
        crop_width=crop_w if cropped else None,
        crop_height=crop_h if cropped else None,
    )


def build_ffmpeg_command(input_path: Path, output_path: Path, plan: GifPlan) -> list[str]:
    """The exact ffmpeg argv for ``plan``. A crop runs before the scale, and
    the scale names both sides so the GIF is exactly the planned size."""
    crop = (plan.crop_width, plan.crop_height) if plan.crop_width and plan.crop_height else None
    return [
        "ffmpeg", "-hide_banner", "-nostdin", "-y",
        "-ss", f"{plan.start_s:.3f}",
        "-t", f"{plan.duration_s:.3f}",
        "-i", str(input_path),
        "-filter_complex", _filter_graph(plan.fps, plan.width, plan.height, crop),
        "-an",
        # GIF loop field: 0 repeats forever, -1 plays once.
        "-loop", "0" if plan.loop else "-1",
        str(output_path),
    ]


def convert_video_to_gif(input_path: Path, output_path: Path, plan: GifPlan) -> None:
    """Write ``output_path`` from ``input_path``; raise VideoToGifError on failure."""
    if shutil.which("ffmpeg") is None:
        raise VideoToGifError("ffmpeg not found on PATH; cannot make a GIF")
    if not input_path.is_file():
        raise VideoToGifError(f"Input video not found: {input_path.name}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = build_ffmpeg_command(input_path, output_path, plan)
    logger.info(
        "video to GIF: %s -> %s (%gs from %gs, %d fps, %dx%d, %s)",
        input_path.name, output_path.name, plan.duration_s, plan.start_s,
        plan.fps, plan.width, plan.height, plan.aspect,
    )
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=GIF_LIMITS.timeout_s
        )
    except subprocess.TimeoutExpired as e:
        output_path.unlink(missing_ok=True)
        raise VideoToGifError(f"ffmpeg timed out after {GIF_LIMITS.timeout_s}s") from e
    if result.returncode != 0:
        tail = "\n".join(result.stderr.strip().splitlines()[-15:])
        logger.error("ffmpeg GIF exit %d:\n%s", result.returncode, tail)
        output_path.unlink(missing_ok=True)
        raise VideoToGifError(f"ffmpeg returned {result.returncode}. Last lines:\n{tail}")
    if not output_path.is_file() or output_path.stat().st_size == 0:
        raise VideoToGifError("ffmpeg finished but wrote no GIF")


# ---------------------------------------------------------------------------
# Library side: finding a source and registering the GIF. These need the
# Flask app context; everything above runs without one.
# ---------------------------------------------------------------------------

def gif_dir() -> Path:
    """videos/gif under the configured output folder, beside the text overlays."""
    from backend import config

    return Path(config.OUTPUT_DIR) / "videos" / "gif"


def next_output_path(source_stem: str) -> Path:
    """<source>_001.gif, _002.gif, ... in the GIF folder, first free slot."""
    out_dir = gif_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    for n in range(1, 1000):
        candidate = out_dir / f"{source_stem}_{n:03d}.gif"
        if not candidate.exists():
            return candidate.resolve()
    return (out_dir / f"{source_stem}_{uuid.uuid4().hex[:8]}.gif").resolve()


def is_video_name(name: str) -> bool:
    return (name or "").lower().endswith(VIDEO_EXTENSIONS)


def find_video_documents(name: str, limit: int = 10) -> list:
    """Library videos a file name points at, best match first.

    An exact filename (any case) wins, then the name without its extension,
    then filenames containing it. A name with folders in it prefers the rows
    whose path ends the same way.
    """
    from sqlalchemy import func, or_

    from backend.models import Document

    text = (name or "").strip().replace("\\", "/")
    if not text:
        return []
    base = text.rsplit("/", 1)[-1]
    videos = or_(*[func.lower(Document.filename).like(f"%{ext}") for ext in VIDEO_EXTENSIONS])
    escaped = base.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    rows = (Document.query.filter(func.lower(Document.filename) == base.lower(), videos)
            .order_by(Document.id.desc()).limit(limit).all())
    if not rows and not is_video_name(base):
        rows = (Document.query.filter(func.lower(Document.filename).like(f"{escaped}.%", escape="\\"), videos)
                .order_by(Document.id.desc()).limit(limit).all())
    if not rows and len(base) >= 3:
        rows = (Document.query.filter(func.lower(Document.filename).like(f"%{escaped}%", escape="\\"), videos)
                .order_by(Document.id.desc()).limit(limit).all())
    if "/" in text and len(rows) > 1:
        tail = text.lower().lstrip("./")
        rows.sort(key=lambda d: not (d.path or "").lower().endswith(tail))
    return rows


def pick_video_document(name: str):
    """(Document, None) for the one library video ``name`` means, else
    (None, reason). Several matches are listed so the caller can pass an id."""
    found = find_video_documents(name)
    if not found:
        return None, f"No video in the library is called {name}."
    base = name.strip().replace("\\", "/").rsplit("/", 1)[-1].lower()
    exact = [d for d in found if (d.filename or "").lower() == base]
    candidates = exact or found
    if "/" in name:
        tail = name.strip().replace("\\", "/").lower().lstrip("./")
        by_path = [d for d in candidates if (d.path or "").lower().endswith(tail)]
        candidates = by_path or candidates
    if len(candidates) == 1:
        return candidates[0], None
    listed = "; ".join(f"document_id {d.id}: {d.filename} ({d.path})" for d in candidates[:8])
    return None, f"Several videos match {name}; say which by document_id. {listed}"


def make_gif(
    input_path: Path,
    *,
    source_name: str,
    source_document_id: Optional[int] = None,
    start=None,
    duration=None,
    end=None,
    fps=None,
    width=None,
    aspect=None,
    loop=True,
) -> dict:
    """Probe, fill what was left out from ``suggest_gif``, convert, and file
    the GIF under Videos / GIF.

    Returns {"document": Document, "gif": {...}, "source": {...},
    "suggestion": {...} or None}. Raises GifRequestError for a bad option
    and VideoToGifError when ffmpeg or the registration fails.
    """
    from backend.services.output_registration import register_file

    facts = probe_source(input_path)
    suggestion = None
    if duration in (None, "") and end in (None, "") or fps in (None, "") or width in (None, ""):
        suggestion = suggest_gif(facts, input_path, start=start, duration=duration, end=end,
                                 fps=fps, width=width, aspect=aspect)
        if duration in (None, "") and end in (None, ""):
            duration = suggestion["duration"]
        fps = suggestion["fps"] if fps in (None, "") else fps
        width = suggestion["width"] if width in (None, "") else width
    plan = plan_gif(
        facts.duration_s, facts.width, facts.height,
        start_s=start, duration_s=duration, end_s=end, fps=fps, width=width,
        loop=loop, aspect=aspect,
    )

    output_path = next_output_path(Path(source_name).stem)
    convert_video_to_gif(input_path, output_path, plan)

    gif_info = {
        "size_bytes": output_path.stat().st_size,
        "frames": plan.frames,
        "width": plan.width,
        "height": plan.height,
        "fps": plan.fps,
        "start": plan.start_s,
        "duration": plan.duration_s,
        "loop": plan.loop,
        "aspect": plan.aspect,
    }
    doc = register_file(
        physical_path=str(output_path),
        folder_name="Videos",
        subfolder_name="GIF",
        filename=output_path.name,
        file_type=".gif",
        file_metadata={
            "source_document_id": source_document_id,
            "source_filename": source_name,
            "tool": "video_to_gif",
            **gif_info,
        },
    )
    if doc is None:
        raise VideoToGifError("GIF written but Document registration failed; check logs")
    return {"document": doc, "gif": gif_info, "source": facts.to_dict(), "suggestion": suggestion,
            "path": output_path}
