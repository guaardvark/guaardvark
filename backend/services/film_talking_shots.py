"""Talking shots for Film Crew ("Lip sync").

A shot whose character speaks on camera renders with Wan 2.2 S2V, the model
Music Video's Singer on camera uses: the shot's storyboard still plus the
line's voiceover become a clip whose lips follow the words. Off unless the
production's settings carry ``lip_sync``. Every other shot renders as before.

The model's first half second is unstable, as on the singer cuts, so the voice
is given a silent pre-roll and the clip is cut by the same amount; the line
then starts on the clip's first frame, where the film's mix lays it.
"""
from __future__ import annotations

import math
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from backend.services.music_video_performance import FAST_PROFILE, PERFORMANCE_MODEL

LIP_SYNC_KEY = "lip_sync"
TALKING_MODEL = PERFORMANCE_MODEL
PREROLL_S = 0.5
TAIL_S = 0.3

# The singer cuts' negative prompt without "second person, duplicate face":
# a film shot may hold two people.
TALKING_NEGATIVE = (
    "static, frozen, still image, closed mouth, mouth not moving, blurry, distorted face, deformed mouth, "
    "deformed teeth, extra fingers, watermark, text, subtitles, low quality, jpeg artifacts"
)


def lip_sync_on(settings: Optional[dict]) -> bool:
    return bool((settings or {}).get(LIP_SYNC_KEY))


def clip_canvas(settings: Optional[dict]) -> Optional[tuple]:
    """The canvas a production's talking shots render at, or None when the
    talking model does not declare the production's frame shape."""
    from backend.services.production_service import FILM_DEFAULT_ASPECT, film_frame_shape
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
    entry = VIDEO_MODEL_REGISTRY.get(TALKING_MODEL) or {}
    aspect = str((settings or {}).get("aspect_ratio") or FILM_DEFAULT_ASPECT)
    shape = film_frame_shape(settings)
    if not shape or aspect not in (entry.get("aspect_ratios") or []):
        return None
    width, height = shape["clip"]
    if width * height > int(entry.get("max_pixel_area") or width * height):
        return None
    return int(width), int(height)


def lip_sync_problem(settings: Optional[dict], video_model: Optional[str] = None) -> Optional[str]:
    """Why lip sync cannot be switched on for this production, in a sentence
    for the person, or None. ``video_model`` is the model its clips render with."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, is_plan_installed, model_capabilities
    entry = VIDEO_MODEL_REGISTRY.get(TALKING_MODEL) or {}
    name = entry.get("name") or TALKING_MODEL
    if video_model:
        from backend.services.film_render_plan import renders_scene_windows
        if renders_scene_windows(model_capabilities(video_model)):
            spoken = (VIDEO_MODEL_REGISTRY.get(video_model) or {}).get("name") or video_model
            return f"{spoken} speaks the lines itself, so lip sync has nothing to add to this production."
    if clip_canvas(settings) is None:
        shapes = ", ".join(entry.get("aspect_ratios") or [])
        return f"Lip sync renders {shapes} only; this production has another frame shape."
    if not is_plan_installed(TALKING_MODEL):
        return f"Lip sync needs {name}. Install it from Manage Video Models, then switch it on again."
    return None


def talking_prompt(shot_prompt: str, line: str = "", name: Optional[str] = None) -> str:
    """The prompt for a talking shot, around the shot's own description."""
    shot = " ".join((shot_prompt or "").split()).rstrip(".")
    who = (name or "").strip() or "The person on camera"
    said = " ".join((line or "").split()).strip('"“”')
    quoted = f', saying "{said}"' if said else ""
    return (f"Live-action, cinematic. {shot}. {who} speaks to the scene{quoted}; lips, jaw and throat form every "
            f"spoken word exactly in time with the voice, with the small head and eye movements of natural speech.")


def talking_frames(voice_s: float, shot_s: float, *, fps: int, max_frames: int) -> int:
    """The 4n+1 frame count that covers the pre-roll, then the longer of the
    line (with a short tail) and the shot, capped at ``max_frames``."""
    seconds = PREROLL_S + max(float(voice_s or 0) + TAIL_S, float(shot_s or 0))
    frames = 1 + 4 * math.ceil((seconds * fps - 1) / 4)
    return max(17, min(frames, max_frames - (max_frames - 1) % 4))


def _ffmpeg(args: list) -> None:
    proc = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args],
                          capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {proc.stderr.strip()[-300:]}")


def _video_size(path: str) -> Optional[tuple]:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
             "-of", "csv=p=0:s=x", path], capture_output=True, text=True, timeout=30).stdout.strip()
        width, height = out.split("x")[:2]
        return int(width), int(height)
    except (ValueError, subprocess.SubprocessError, OSError):
        return None


class TalkingShotGenerator:
    """Renders one talking shot (the Editor's TalkingGenerator protocol)."""

    def __init__(self, settings: Optional[dict] = None, model: str = TALKING_MODEL):
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
        self.model = model
        self.settings = dict(settings or {})
        self.entry = VIDEO_MODEL_REGISTRY.get(model) or {}
        self.fps = int(self.entry.get("native_fps") or 16)
        self.canvas = clip_canvas(self.settings)

    def _max_frames(self) -> int:
        single = int(self.entry.get("max_frames") or 81)
        spec = self.entry.get("long_take") or {}
        return max(single, int(spec.get("max_frames") or single)) if spec.get("extend") else single

    def _speed_profile(self) -> Optional[str]:
        """Lightning when its LoRA is installed, as a new music video's singer
        cuts render; the model's standard steps otherwise."""
        from backend.services.video_model_registry import speed_profile_for
        prof = speed_profile_for(self.model, FAST_PROFILE)
        return FAST_PROFILE if prof and prof.get("lora_installed") else None

    def talking_clip(self, *, image_path: str, prompt: str, voice_path: str, duration_seconds: float,
                     output_path: str, character_name: Optional[str] = None, line: Optional[str] = None,
                     adapters: Optional[list] = None, like_clip: Optional[str] = None) -> str:
        """Render the shot speaking ``voice_path`` and write it to ``output_path``.

        ``adapters`` is the shot's own LoRA list (None: the production's).
        ``like_clip`` is a clip of the same film; the result is scaled to its
        size when the two differ, so the cut joins without a resize."""
        from backend.services import video_adapter_choices
        from backend.services.comfyui_video_generator import (
            VideoGenerationRequest, get_video_generator, resolve_generated_video_path,
        )
        from backend.services.comfyui_video_workflows import S2V_PASS_AUDIO_FRAMES
        from backend.services.job_types import RenderErrorKind, render_failed
        from backend.services.music_video_service import probe_duration

        if self.canvas is None:
            raise RuntimeError(lip_sync_problem(self.settings) or "lip sync cannot render this frame shape")
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        frames = talking_frames(probe_duration(voice_path), duration_seconds, fps=self.fps,
                                max_frames=self._max_frames())
        # A continuous take reads the voice one whole pass at a time.
        voice_frames = frames
        if frames > int(self.entry.get("max_frames") or 81):
            voice_frames = -(-frames // S2V_PASS_AUDIO_FRAMES) * S2V_PASS_AUDIO_FRAMES
        voice_s = voice_frames / float(self.fps) + 0.1
        guide = str(out.with_name(f"{out.stem}_voice.wav"))
        delay_ms = int(PREROLL_S * 1000)
        _ffmpeg(["-i", voice_path, "-af", f"adelay={delay_ms}:all=1,apad", "-t", f"{voice_s:.3f}",
                 "-ac", "1", "-acodec", "pcm_s16le", guide])

        profile = self._speed_profile()
        req = VideoGenerationRequest(
            model=self.model,
            prompt=talking_prompt(prompt, line or "", character_name),
            negative_prompt=TALKING_NEGATIVE,
            duration_frames=frames,
            fps=self.fps,
            width=self.canvas[0],
            height=self.canvas[1],
            num_inference_steps=int(self.entry.get("default_steps") or 20),
            speed_profile=profile,
            enhance_prompt=False,
            output_dir=out.parent,
            guides=[{"kind": "audio", "path": guide, "frame_idx": 0, "seek_s": 0.0, "duration_s": voice_s}],
            metadata={"image_path": image_path, "source": "film_crew"},
            **video_adapter_choices.effective(self.settings, self.model, adapters),
        )
        result = get_video_generator().generate_video(req)
        if not result.success or not result.video_path:
            raise RuntimeError(render_failed(
                "Talking shot", result.error_kind or (RenderErrorKind.OUTPUT_MISSING if result.success else None),
                result.error))
        rendered = resolve_generated_video_path(result, out.parent)
        size, want = _video_size(str(rendered)), (_video_size(like_clip) if like_clip else None)
        scale = ["-vf", f"scale={want[0]}:{want[1]}"] if want and size and want != size else []
        trimmed = out.with_name(f"{out.stem}_trimmed.mp4")
        _ffmpeg(["-ss", f"{PREROLL_S:.3f}", "-i", str(rendered), *scale, "-an",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17", str(trimmed)])
        shutil.move(str(trimmed), str(out))
        return str(out)
