"""Convert a stretch of a video into an animated GIF with ffmpeg.

One ffmpeg call builds a palette from the selected frames (palettegen) and
then maps those frames onto it with error-diffusion dithering (paletteuse).
A per-clip palette is what keeps skin, skies and gradients from posterizing,
which the fixed 256-color web palette ffmpeg uses by default does badly.

Every limit lives in GIF_LIMITS so the API, the page and the error messages
read the same numbers. Values outside a range are refused rather than
clamped, so a person who typed a number learns why it was not used.
"""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GifLimits:
    """Ranges for each option and the defaults used when one is left out.

    Measured on 1920x1080 24 fps photographic footage (a music-video render),
    the case that compresses worst: about 0.52 bytes per output pixel per
    frame, so 10 s at 480 px wide and 12 fps came to 8.3 MB in 1.5 s, and
    30 s came to 25 MB in 4.2 s. Screen recordings and flat artwork come out
    10 to 100 times smaller. ``max_pixel_frames`` (width x height x frames)
    caps a request near 30 MB of photographic GIF whatever mix of width,
    fps and duration reaches it.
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


GIF_LIMITS = GifLimits()


class VideoToGifError(RuntimeError):
    """ffmpeg could not read the input or write the GIF."""


class GifRequestError(ValueError):
    """An option is out of range; the message says which and what is allowed."""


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


def limits_dict() -> dict:
    return asdict(GIF_LIMITS)


def probe_video(path: Path) -> tuple[float, int, int]:
    """(duration seconds, width, height) of the first video stream."""
    if shutil.which("ffprobe") is None:
        raise VideoToGifError("ffprobe not found on PATH; cannot read the video")
    try:
        out = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height:format=duration",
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
    return duration, width, height


def _number(value, kind, field):
    if value is None or value == "":
        return None
    try:
        return kind(value)
    except (TypeError, ValueError):
        raise GifRequestError(f"{field} must be a number") from None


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
) -> GifPlan:
    """Apply defaults and limits. ``end_s`` is used when ``duration_s`` is absent."""
    lim = GIF_LIMITS
    start = _number(start_s, float, "start") or 0.0
    duration = _number(duration_s, float, "duration")
    end = _number(end_s, float, "end")
    fps_v = _number(fps, int, "fps")
    width_v = _number(width, int, "width")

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
    if not lim.min_width <= width_v <= lim.max_width:
        raise GifRequestError(f"width must be between {lim.min_width} and {lim.max_width} px")
    # Never enlarge: upscaling adds bytes and no detail.
    width_v = min(width_v, source_width)
    # Even height, matching the scale=...:-2 filter below.
    height_v = max(2, int(round(source_height * width_v / source_width / 2)) * 2)

    frames = max(1, int(round(duration * fps_v)))
    if width_v * height_v * frames > lim.max_pixel_frames:
        raise GifRequestError(
            f"{frames} frames at {width_v}x{height_v} would make a very large GIF; "
            "shorten it, lower the fps or make it narrower"
        )

    return GifPlan(
        start_s=round(start, 3),
        duration_s=round(duration, 3),
        fps=fps_v,
        width=width_v,
        height=height_v,
        loop=bool(loop),
        frames=frames,
        source_duration_s=source_duration_s,
    )


def build_ffmpeg_command(input_path: Path, output_path: Path, plan: GifPlan) -> list[str]:
    """The exact ffmpeg argv for ``plan``.

    stats_mode=diff weights the palette toward what moves, which keeps a
    still background from shimmering; diff_mode=rectangle re-dithers only
    the changed region of each frame, for the same reason.
    """
    graph = (
        f"fps={plan.fps},"
        f"scale={plan.width}:-2:flags=lanczos,"
        "split[a][b];"
        "[a]palettegen=max_colors=256:stats_mode=diff[p];"
        "[b][p]paletteuse=dither=sierra2_4a:diff_mode=rectangle"
    )
    return [
        "ffmpeg", "-hide_banner", "-nostdin", "-y",
        "-ss", f"{plan.start_s:.3f}",
        "-t", f"{plan.duration_s:.3f}",
        "-i", str(input_path),
        "-filter_complex", graph,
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
        "video to GIF: %s -> %s (%gs from %gs, %d fps, %dx%d)",
        input_path.name, output_path.name, plan.duration_s, plan.start_s,
        plan.fps, plan.width, plan.height,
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

