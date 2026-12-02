# backend/utils/social_export.py
# Re-frames a finished video for the vertical and square feeds (Shorts,
# TikTok, Reels) with ffmpeg, and optionally appends a short "Made locally
# with Guaardvark" end card. Nothing is uploaded: the result is a file.
#
# PRESETS declares each output; REFRAMES how a clip of another shape is fitted:
#   blur   the whole frame scaled to fit, over a blurred, zoomed copy of
#          itself. Never cuts anyone off, so it is the default.
#   crop   the centre of the frame, filling the output.
#
# The filter graph avoids two ffmpeg behaviours measured in this project:
# zoompan rounds its crop to whole pixels and shakes, so no filter here moves
# the frame; and a chain of overlays stalls when one input ends before the
# others, so the end card's still is looped for exactly the card's length and
# the command ends on an explicit -t.
#
# Standard library plus the ffmpeg/ffprobe binaries, so it loads without the app.

from __future__ import annotations

import json
import logging
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Encoding the three platforms all take: H.264 high profile, yuv420p, AAC
# 48 kHz, moov atom first. CRF 20 capped at 12 Mbit/s keeps a three-minute
# 1080x1920 export under 300 MB, well inside each platform's upload limit.
PRESETS: Dict[str, Dict[str, Any]] = {
    "vertical": {"width": 1080, "height": 1920, "fps": 30},
    "square": {"width": 1080, "height": 1080, "fps": 30},
}
DEFAULT_PRESET = "vertical"
REFRAMES = ("blur", "crop")
DEFAULT_REFRAME = "blur"

VIDEO_ARGS = ["-c:v", "libx264", "-preset", "medium", "-crf", "20",
              "-maxrate", "12M", "-bufsize", "24M",
              "-profile:v", "high", "-pix_fmt", "yuv420p"]
AUDIO_ARGS = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]

# Shorts and Reels take up to three minutes; a longer export still renders,
# and the dialog says which feeds will not take it.
SHORT_FORM_MAX_SECONDS = 180

END_CARD_SECONDS = 1.5
END_CARD_TEXT = "Made locally with Guaardvark"
END_CARD_BACKGROUND = "0x121212"   # the app's dark surface (manifest background_color)
_AUDIO_FADE_SECONDS = 0.4
_CARD_FADE_SECONDS = 0.3

CAPTION_SUFFIX = "made locally with Guaardvark"
_CAPTION_BODY_LIMIT = 120


class SocialExportError(RuntimeError):
    """The export could not be made; the message is for the person."""


def probe(path) -> Dict[str, Any]:
    """{width, height, duration, fps, has_audio} of a video file."""
    cmd = ["ffprobe", "-v", "error", "-show_entries",
           "stream=codec_type,width,height,r_frame_rate:stream_side_data=rotation:format=duration",
           "-of", "json", str(path)]
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        raise SocialExportError(f"ffprobe could not read the video: {e}") from e
    if done.returncode != 0:
        raise SocialExportError("This file could not be read as a video.")
    data = json.loads(done.stdout or b"{}")
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None or not video.get("width"):
        raise SocialExportError("This file has no video track.")
    try:
        duration = float((data.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0:
        raise SocialExportError("The video's length could not be read.")
    width, height = int(video["width"]), int(video["height"])
    rotation = next((sd.get("rotation") for sd in video.get("side_data_list") or []
                     if "rotation" in sd), 0)
    try:
        if abs(int(rotation)) % 180 == 90:   # ffmpeg applies the rotation on decode
            width, height = height, width
    except (TypeError, ValueError):
        pass
    num, _, den = str(video.get("r_frame_rate") or "0/1").partition("/")
    try:
        fps = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        fps = 0.0
    return {
        "width": width, "height": height, "duration": duration, "fps": round(fps, 3),
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
    }


def _drawtext_value(text: str) -> str:
    """``text`` escaped for a drawtext option inside a filter graph."""
    text = text.replace("\\", "\\\\").replace("'", "’")
    return re.sub(r"([:%,;\[\]])", r"\\\1", text)


def _filter_path(path: str) -> str:
    return str(path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def build_command(
    source, output, *, info: Dict[str, Any],
    preset: str = DEFAULT_PRESET, reframe: str = DEFAULT_REFRAME,
    end_card: bool = False, logo_path: Optional[str] = None, font_path: Optional[str] = None,
    tags: Optional[Dict[str, str]] = None,
) -> List[str]:
    """The ffmpeg command for one export. ``info`` is probe(source)."""
    if preset not in PRESETS:
        raise SocialExportError(f"Unknown export preset: {preset}")
    if reframe not in REFRAMES:
        raise SocialExportError(f"Unknown reframe: {reframe}")
    if end_card and not (logo_path and Path(logo_path).is_file()):
        raise SocialExportError("The end card's logo file is missing.")
    spec = PRESETS[preset]
    w, h, fps = spec["width"], spec["height"], spec["fps"]
    duration = float(info["duration"])
    has_audio = bool(info.get("has_audio"))
    same_shape = abs(info["width"] / info["height"] - w / h) < 0.01

    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-i", str(source)]
    graph: List[str] = []

    if same_shape or reframe == "crop":
        graph.append(
            f"[0:v]fps={fps},scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h},setsar=1[main]")
    else:
        # The backdrop is blurred at quarter size: the blur hides the resample
        # and it costs a sixteenth of the pixels.
        bw, bh = w // 4, h // 4
        graph.append(f"[0:v]fps={fps},split=2[bgsrc][fgsrc]")
        graph.append(
            f"[bgsrc]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
            f"gblur=sigma=10,scale={w}:{h}:flags=bicubic,eq=brightness=-0.12:saturation=1.1[bg]")
        graph.append(
            f"[fgsrc]scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:"
            f"flags=lanczos[fg]")
        graph.append("[bg][fg]overlay=(W-w)/2:(H-h)/2:shortest=1,setsar=1[main]")

    total = duration
    if end_card:
        card = END_CARD_SECONDS
        total = duration + card
        # Inputs 1 and 2: the logo held for the card's length, and silence.
        cmd += ["-framerate", str(fps), "-loop", "1", "-t", f"{card}", "-i", str(logo_path)]
        if has_audio:
            cmd += ["-f", "lavfi", "-t", f"{card}", "-i", "anullsrc=r=48000:cl=stereo"]
        logo_w = int(w * 0.44) // 2 * 2
        graph.append(f"color=c={END_CARD_BACKGROUND}:s={w}x{h}:r={fps}:d={card}[cardbg]")
        graph.append(f"[1:v]scale={logo_w}:-2:flags=lanczos,format=rgba[logo]")
        graph.append(f"[cardbg][logo]overlay=(W-w)/2:(H-h)/2-{int(h * 0.05)}:shortest=1[carded]")
        card_tail = "[carded]"
        if font_path:
            graph.append(
                f"{card_tail}drawtext=fontfile='{_filter_path(font_path)}':"
                f"text={_drawtext_value(END_CARD_TEXT)}:fontcolor=white@0.92:"
                f"fontsize={int(w * 0.046)}:x=(w-text_w)/2:y=(h/2)+{int(logo_w * 0.5)}[texted]")
            card_tail = "[texted]"
        graph.append(f"{card_tail}fade=t=in:st=0:d={_CARD_FADE_SECONDS},setsar=1,format=yuv420p[card]")
        graph.append("[main]format=yuv420p[mainf]")
        if has_audio:
            fade_at = max(0.0, duration - _AUDIO_FADE_SECONDS)
            graph.append(
                f"[0:a]aresample=48000,aformat=channel_layouts=stereo,"
                f"afade=t=out:st={fade_at:.3f}:d={_AUDIO_FADE_SECONDS}[maina]")
            graph.append("[2:a]aformat=channel_layouts=stereo[carda]")
            graph.append("[mainf][maina][card][carda]concat=n=2:v=1:a=1[v][a]")
        else:
            graph.append("[mainf][card]concat=n=2:v=1:a=0[v]")
        maps = ["-map", "[v]"] + (["-map", "[a]"] if has_audio else [])
    else:
        maps = ["-map", "[main]"] + (["-map", "0:a:0"] if has_audio else [])

    cmd += ["-filter_complex", ";".join(graph), *maps, *VIDEO_ARGS]
    if has_audio:
        cmd += AUDIO_ARGS
    # The source's own tags are not carried: a clip from ComfyUI holds its
    # whole node graph there. Only what the caller names is written.
    cmd += ["-map_metadata", "-1"]
    for key, value in (tags or {}).items():
        cmd += ["-metadata", f"{key}={value}"]
    cmd += ["-movflags", "+faststart", "-t", f"{total:.3f}", str(output)]
    return cmd


def export(
    source, output, *, preset: str = DEFAULT_PRESET, reframe: str = DEFAULT_REFRAME,
    end_card: bool = False, logo_path: Optional[str] = None, font_path: Optional[str] = None,
    tags: Optional[Dict[str, str]] = None, timeout: Optional[float] = None,
) -> Dict[str, Any]:
    """Render ``source`` to ``output`` and return the result's probe() plus
    {preset, reframe, end_card}. Raises SocialExportError with a plain reason."""
    info = probe(source)
    cmd = build_command(source, output, info=info, preset=preset, reframe=reframe,
                        end_card=end_card, logo_path=logo_path, font_path=font_path, tags=tags)
    # A stalled ffmpeg must fail loudly rather than hold the request.
    limit = timeout or max(180.0, info["duration"] * 30)
    output = Path(output)
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=limit)
    except subprocess.TimeoutExpired as e:
        output.unlink(missing_ok=True)
        raise SocialExportError("The export took too long and was stopped.") from e
    except OSError as e:
        raise SocialExportError(f"ffmpeg could not be started: {e}") from e
    if done.returncode != 0 or not output.is_file() or output.stat().st_size == 0:
        output.unlink(missing_ok=True)
        tail = done.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        logger.error("Social export failed: %s", " | ".join(tail))
        raise SocialExportError("ffmpeg could not make this export: " + (tail[-1] if tail else "no output"))
    result = probe(output)
    result.update({"preset": preset, "reframe": reframe, "end_card": bool(end_card),
                   "size_bytes": output.stat().st_size})
    return result


def caption(text: str) -> str:
    """A short caption to copy: the start of ``text`` (a prompt or a title)
    and the line every caption ends with. Built here, posted nowhere."""
    body = " ".join(str(text or "").split())
    # A prompt's first sentence is its subject; the rest is usually style.
    first = re.split(r"(?<=[.!?])\s", body, maxsplit=1)[0] if body else ""
    if len(first) > _CAPTION_BODY_LIMIT:
        cut = first[:_CAPTION_BODY_LIMIT].rsplit(" ", 1)[0]
        first = (cut or first[:_CAPTION_BODY_LIMIT]).rstrip(" ,;:-") + "…"
    first = first.rstrip()
    if not first:
        return CAPTION_SUFFIX[0].upper() + CAPTION_SUFFIX[1:]
    if first[-1] in ".!?…":
        return f"{first} {CAPTION_SUFFIX[0].upper()}{CAPTION_SUFFIX[1:]}"
    return f"{first}, {CAPTION_SUFFIX}"
