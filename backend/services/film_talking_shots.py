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

import logging
import math
import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Optional

from backend.services.music_video_performance import (
    FAST_PROFILE, FAST_SINGER_DIRECTION, PERFORMANCE_MODEL, PERFORMANCE_NEGATIVE,
)

logger = logging.getLogger(__name__)

LIP_SYNC_KEY = "lip_sync"
# "Check lip sync": correct or re-render a talking shot by its lip-sync score
# (lip_sync_score). Off unless set; the score is recorded either way.
LIP_SYNC_CHECK_KEY = "lip_sync_check"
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


def clip_canvas(settings: Optional[dict], model: str = TALKING_MODEL) -> Optional[tuple]:
    """The canvas a production's talking or singing shots render at, or None when
    the model does not declare the production's frame shape."""
    from backend.services.production_service import FILM_DEFAULT_ASPECT, film_frame_shape
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
    entry = VIDEO_MODEL_REGISTRY.get(model) or VIDEO_MODEL_REGISTRY.get(TALKING_MODEL) or {}
    aspect = str((settings or {}).get("aspect_ratio") or FILM_DEFAULT_ASPECT)
    shape = film_frame_shape(settings)
    if not shape or aspect not in (entry.get("aspect_ratios") or []):
        return None
    width, height = shape["clip"]
    if width * height > int(entry.get("max_pixel_area") or width * height):
        return None
    return int(width), int(height)


def lip_sync_problem(settings: Optional[dict], video_model: Optional[str] = None,
                     model: str = TALKING_MODEL) -> Optional[str]:
    """Why lip sync cannot be switched on for this production, in a sentence
    for the person, or None. ``video_model`` is the model its clips render with,
    and ``model`` is the S2V build to check (defaults to TALKING_MODEL)."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, is_plan_installed, model_capabilities
    target = model or TALKING_MODEL
    entry = VIDEO_MODEL_REGISTRY.get(target) or {}
    name = entry.get("name") or target
    if video_model:
        from backend.services.film_render_plan import renders_scene_windows
        if renders_scene_windows(model_capabilities(video_model)):
            spoken = (VIDEO_MODEL_REGISTRY.get(video_model) or {}).get("name") or video_model
            return f"{spoken} speaks the lines itself, so lip sync has nothing to add to this production."
    if clip_canvas(settings, model=target) is None:
        shapes = ", ".join(entry.get("aspect_ratios") or [])
        return f"Lip sync renders {shapes} only; this production has another frame shape."
    if not is_plan_installed(target):
        return f"Lip sync needs {name}. Install it from Manage Video Models, then switch it on again."
    return None


def lip_sync_negative(mode: str = "speak") -> str:
    """Negative prompt for lip-sync renders: singing excludes duplicate faces."""
    return PERFORMANCE_NEGATIVE if mode == "sing" else TALKING_NEGATIVE


def lip_sync_prompt(scene_prompt: str, *, mode: str = "speak", line: str = "",
                    name: Optional[str] = None, fast: bool = False) -> str:
    """Shared prompt builder for speaking and singing lip-sync clips.

    Under Lightning (``fast=True``, CFG 1.0 where negatives do nothing), adds
    explicit mouth-opening direction so held notes and words do not stay half-closed."""
    if mode != "sing":
        prompt = talking_prompt(scene_prompt, line, name)
        if fast:
            prompt = (f"{prompt} The mouth opens clearly on every syllable, jaw moving naturally, "
                      f"lips parting cleanly with the voice.")
        return prompt
    scene = " ".join((scene_prompt or "").split()).rstrip(".")
    who = (name or "").strip() or "The person on camera"
    sung = " ".join((line or "").split()).strip('"“”')
    quoted = f', singing "{sung}"' if sung else ""
    prompt = (f"Live-action, cinematic. {scene}. {who} sings the song{quoted}; lips, jaw and throat form "
              f"every sung word exactly in time with the voice, with the breathing and small head movements "
              f"of natural singing.")
    if fast:
        direction = FAST_SINGER_DIRECTION.format(pronoun="The singer", possessive="their")
        prompt = f"{prompt} {direction}"
    return prompt


def s2v_pass_audio_s(asked_frames: int, *, fps: int, model: str = TALKING_MODEL) -> float:
    """Audio duration (seconds) S2V needs for ``asked_frames``, reading the
    single-pass cap from the registry and the chained pass length from the graph."""
    from backend.services.comfyui_video_workflows import S2V_PASS_AUDIO_FRAMES
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
    single_max = int((VIDEO_MODEL_REGISTRY.get(model) or {}).get("max_frames") or 81)
    if asked_frames <= single_max:
        return asked_frames / float(fps) + 0.1
    passes = -(-asked_frames // S2V_PASS_AUDIO_FRAMES)
    return (passes * S2V_PASS_AUDIO_FRAMES) / float(fps) + 0.1


def prepare_sing_voice(vocals_path: str, *, seek_s: float, voice_s: float, preroll_s: float,
                       out_wav: str) -> float:
    """Cut a mono PCM vocal guide for S2V, returning the actual pre-roll seconds
    prepended before ``seek_s``. Uses real preceding vocal audio when ``seek_s``
    allows, or silent ``adelay`` at the start of a song."""
    pre = max(0.0, float(preroll_s or 0.0))
    start = max(0.0, float(seek_s or 0.0))
    if pre > 0.0 and start >= pre:
        _ffmpeg(["-ss", f"{start - pre:.3f}", "-i", vocals_path, "-t", f"{voice_s:.3f}",
                 "-af", "apad", "-ac", "1", "-c:a", "pcm_s16le", out_wav])
        return pre
    if pre > 0.0:
        delay_ms = int(round((pre - start) * 1000))
        _ffmpeg(["-ss", "0.000", "-i", vocals_path, "-af", f"adelay={delay_ms}:all=1,apad",
                 "-t", f"{voice_s:.3f}", "-ac", "1", "-c:a", "pcm_s16le", out_wav])
        return pre
    _ffmpeg(["-ss", f"{start:.3f}", "-i", vocals_path, "-t", f"{voice_s:.3f}",
             "-af", "apad", "-ac", "1", "-c:a", "pcm_s16le", out_wav])
    return 0.0


def render_scored_s2v_clip(*, vocals_path: str, seek_s: float, target_frames: int, fps: int,
                           model: str, speed_profile: Optional[str], seed: int, work_dir: Path,
                           label: str, preroll_s: float, check: bool, max_tries: Optional[int] = None,
                           render_attempt: Callable[[int, str, int, int], str],
                           should_stop: Optional[Callable[[], bool]] = None) -> tuple:
    """Run one S2V render (or up to MAX_TRIES when ``check`` is True), score lip
    sync on each attempt, and return ``(best_rendered_path, trim_start_s, record)``.

    ``render_attempt(asked_frames, guide_wav_path, try_seed, attempt_index)``
    executes the underlying render and returns the produced video path."""
    from backend.services import lip_sync_score
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY

    entry = VIDEO_MODEL_REGISTRY.get(model) or {}
    single_max = int(entry.get("max_frames") or 81)
    lt = entry.get("long_take") or {}
    hard_max = max(single_max, int(lt.get("max_frames") or single_max)) if lt.get("extend") else single_max
    pre = max(0.0, float(preroll_s or 0.0))
    pre_frames = int(round(pre * fps))
    # Never exceed S2V's hard frame cap; trim pre-roll if a max-length clip leaves no headroom.
    if target_frames + pre_frames + 2 > hard_max:
        pre_frames = max(0, hard_max - target_frames - 2)
        pre = pre_frames / float(fps)
    tries = (max_tries or lip_sync_score.MAX_TRIES) if check else 1
    best = None
    best_pre = pre
    attempt = 0
    for attempt in range(tries):
        if attempt and should_stop and should_stop():
            break
        try_seed = (int(seed) + attempt) if attempt else int(seed)
        spare_frames = int(round(lip_sync_score.CHECK_POSTROLL_S * fps)) if attempt else 0
        base_frames = target_frames + pre_frames
        if base_frames <= single_max:
            # Never let retry post-roll push a single-pass clip into a second S2V pass
            # (e.g. 64 target + 18 post-roll = 82 > 81 doubles GPU time for one extra frame).
            need_frames = min(single_max, base_frames + spare_frames)
            asked = min(single_max, need_frames + 2)
        else:
            need_frames = min(hard_max, base_frames + spare_frames)
            asked = min(hard_max, need_frames + 2)
        voice_s = s2v_pass_audio_s(asked, fps=fps, model=model)
        guide = str(work_dir / f"voice_{label}_try{attempt}.wav")
        actual_pre = prepare_sing_voice(vocals_path, seek_s=seek_s, voice_s=voice_s,
                                        preroll_s=pre, out_wav=guide)
        try:
            rendered = render_attempt(asked, guide, try_seed, attempt)
        except Exception as e:
            if best is not None:
                logger.warning("lip sync %s: try %d of %d failed, keeping best so far: %s",
                               label, attempt + 1, tries, e)
                attempt -= 1
                break
            raise
        record = None
        try:
            record = lip_sync_score.singing_verdict(
                str(rendered), vocals_path, seek_s, preroll_s=actual_pre,
                duration_s=target_frames / fps, correct=check)
        except Exception as e:  # noqa: BLE001 - a score check never fails a rendered clip
            logger.warning("lip sync %s: score unavailable: %s", label, e)
        if record is not None:
            record["checked"] = check
            record["seed"] = try_seed
            logger.info("lip sync %s, try %d of %d: %s", label, attempt + 1, tries,
                        lip_sync_score.describe(record))
        if best is None or lip_sync_score.better(record, best[1]):
            best = (rendered, record)
            best_pre = actual_pre
        if not check or lip_sync_score.passes(record):
            break
    rendered, record = best
    trim_start_s = best_pre
    if record is not None:
        record["tries"] = attempt + 1
        trim_start_s = record.get("trim_start_s", best_pre)
    return rendered, trim_start_s, record


def talking_prompt(shot_prompt: str, line: str = "", name: Optional[str] = None) -> str:
    """The prompt for a talking shot, around the shot's own description."""
    shot = " ".join((shot_prompt or "").split()).rstrip(".")
    who = (name or "").strip() or "The person on camera"
    said = " ".join((line or "").split()).strip('"“”')
    quoted = f', saying "{said}"' if said else ""
    return (f"Live-action, cinematic. {shot}. {who} speaks to the scene{quoted}; lips, jaw and throat form every "
            f"spoken word exactly in time with the voice, with the small head and eye movements of natural speech.")


# 16 fps x3 is 48 fps: a whole multiple of a 24 fps timeline and the rate of a
# Wan 5B shot, so a film's join keeps or halves a talking shot's frames evenly.
# At x2 (32 fps) it had to drop or double them.
TALKING_INTERPOLATION = 3


def talking_frames(voice_s: float, shot_s: float, *, fps: int, max_frames: int, spare_s: float = 0.0) -> int:
    """The 4n+1 frame count that covers the pre-roll, then the longer of the
    line (with a short tail) and the shot, then ``spare_s`` of footage the
    lip-sync check may trim into, capped at ``max_frames``."""
    seconds = PREROLL_S + max(float(voice_s or 0) + TAIL_S, float(shot_s or 0)) + float(spare_s or 0)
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


class RedrawCancelled(RuntimeError):
    """The person stopped the clip while its take was being drawn again."""


def redraw_runs(frames: int, longest: int, overlap: int) -> list:
    """(first frame, frames) of each run a take of ``frames`` is drawn again
    in: one when it fits in ``longest``, else the fewest runs that do, all of
    the same 4n+1 length, each sharing at least ``overlap`` frames with the one
    before and the last ending with the take."""
    if frames <= longest:
        return [(0, frames)]
    count = math.ceil((frames - overlap) / (longest - overlap))
    length = 1 + 4 * math.ceil((math.ceil((frames + (count - 1) * overlap) / count) - 1) / 4)
    return [(round(i * (frames - length) / (count - 1)), length) for i in range(count)]


def _framed_still(image_path: str, out: Path, take: tuple, canvas: tuple) -> str:
    """The still as the take framed it (centre-cropped to the take's shape), cut
    again to ``canvas``'s shape as the take's frames are, at ``canvas`` size.
    Cropped in one step it would sit at another scale than the take."""
    from PIL import Image, ImageOps
    with Image.open(image_path) as opened:
        img = ImageOps.exif_transpose(opened).convert("RGB")
    w, h = float(img.width), float(img.height)
    for shape_w, shape_h in (take, canvas):
        w, h = min(w, h * shape_w / shape_h), min(h, w * shape_h / shape_w)
    left, top = (img.width - w) / 2, (img.height - h) / 2
    img.resize(tuple(canvas), Image.LANCZOS, box=(left, top, left + w, top + h)).save(out)
    return str(out)


# Output frames (48 a second) a run takes to hand over to the next. Two draws of
# one take differ in fine detail, and their mix is softer than either: blended
# over all 25 shared frames, sharpness fell by a third for half a second.
JOIN_BLEND_FRAMES = 3


def _join_runs(take_path: str, runs: list, clips: list, every: int, out: Path) -> None:
    """The redrawn runs as one clip in the take's broad colors. A run takes over
    from the one before within ``JOIN_BLEND_FRAMES``, where the frames they
    share differ least. The color difference to the take is blurred wide
    before it is added, so what the redraw drew in finely stays."""
    import cv2
    import numpy as np

    def frames_of(path):
        reader = cv2.VideoCapture(str(path))
        try:
            while True:
                ok, frame = reader.read()
                if not ok:
                    return
                yield frame
        finally:
            reader.release()

    def lab(frame):
        return cv2.cvtColor(frame.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)

    first = next(frames_of(clips[0]))
    height, width = first.shape[:2]
    probe = cv2.VideoCapture(str(clips[0]))
    fps = probe.get(cv2.CAP_PROP_FPS)
    probe.release()
    take = frames_of(take_path)
    writer = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{width}x{height}",
         "-r", str(fps), "-i", "-", "-an", "-c:v", "ffv1", str(out)], stdin=subprocess.PIPE)

    def emit(frame):
        original = next(take, None)
        if original is not None:
            h, w = original.shape[:2]
            cut_w, cut_h = min(w, round(h * width / height)), min(h, round(w * height / width))
            y, x = (h - cut_h) // 2, (w - cut_w) // 2
            small = (width // 4, height // 4)
            drawn = lab(frame)
            want = lab(cv2.resize(original[y:y + cut_h, x:x + cut_w], small, interpolation=cv2.INTER_AREA))
            gap = cv2.GaussianBlur(want - cv2.resize(drawn, small, interpolation=cv2.INTER_AREA), (0, 0), 12)
            drawn += cv2.resize(gap, (width, height), interpolation=cv2.INTER_CUBIC)
            frame = np.clip(cv2.cvtColor(drawn, cv2.COLOR_LAB2BGR), 0, 1) * 255.0 + 0.5
        writer.stdin.write(frame.astype(np.uint8).tobytes())

    held = []
    try:
        for i, ((start, _), clip) in enumerate(zip(runs, clips)):
            until = (runs[i + 1][0] - start) * every if i + 1 < len(runs) else None
            drawn = frames_of(clip)
            shared = [next(drawn) for _ in held]
            if shared:
                apart = [float(cv2.absdiff(a, b).mean()) for a, b in zip(held, shared)]
                span = min(JOIN_BLEND_FRAMES, len(shared))
                at = min(range(len(shared) - span + 1), key=lambda k: sum(apart[k:k + span]))
                for k, (old, new) in enumerate(zip(held, shared)):
                    share = min(1.0, max(0.0, (k - at + 1) / (span + 1)))
                    emit(cv2.addWeighted(old, 1 - share, new, share, 0))
            held = []
            for k, frame in enumerate(drawn, start=len(shared)):
                if until is not None and k >= until:
                    held.append(frame)
                else:
                    emit(frame)
    finally:
        writer.stdin.close()
        failed = writer.wait()
    if failed:
        raise RuntimeError("the redrawn frames could not be written")


class TalkingShotGenerator:
    """Renders one talking shot (the Editor's TalkingGenerator protocol)."""

    def __init__(self, settings: Optional[dict] = None, model: str = TALKING_MODEL,
                 metadata: Optional[dict] = None, speed_profile: Optional[str] = None, steps: Optional[int] = None):
        """``metadata`` goes on every render request (a batch's ids, so its
        progress and cancel reach the render). ``speed_profile`` and ``steps``
        are what a person picked; without them the clip renders on Lightning
        when its LoRA is installed. Steps alone mean the standard profile."""
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
        self.model = model
        self.settings = dict(settings or {})
        self.entry = VIDEO_MODEL_REGISTRY.get(model) or {}
        self.fps = int(self.entry.get("native_fps") or 16)
        self.canvas = clip_canvas(self.settings)
        self.metadata = dict(metadata or {})
        self.steps = int(steps) if steps else None
        self.speed_profile = speed_profile or ("standard" if self.steps else None)
        if self.steps:
            self.metadata["steps_explicit"] = True
        # By output path: why a clip asked for at the redraw size kept the take's.
        self.redraw_problems = {}
        # By output path: the model frames the kept render was made of.
        self.rendered_frames = {}
        # Output path -> the lip-sync record of the clip written there.
        self.lip_sync_records: dict = {}

    def _max_frames(self) -> int:
        single = int(self.entry.get("max_frames") or 81)
        spec = self.entry.get("long_take") or {}
        return max(single, int(spec.get("max_frames") or single)) if spec.get("extend") else single

    def max_voice_s(self) -> float:
        """The longest voice a clip can cover, after the pre-roll and the tail."""
        frames = self._max_frames()
        return (frames - (frames - 1) % 4) / float(self.fps) - PREROLL_S - TAIL_S

    def _speed_profile(self) -> Optional[str]:
        """What the person picked; else Lightning when its LoRA is installed, as
        a new music video's singer cuts render, and the model's standard steps
        otherwise."""
        if self.speed_profile:
            return self.speed_profile
        from backend.services.video_model_registry import speed_profile_for
        prof = speed_profile_for(self.model, FAST_PROFILE)
        return FAST_PROFILE if prof and prof.get("lora_installed") else None

    def render_steps(self) -> int:
        """The steps a clip renders with, from what was picked or its speed profile."""
        from backend.services.video_model_registry import speed_profile_for
        profile = self._speed_profile()
        spec = (speed_profile_for(self.model, profile) if profile else None) or {}
        return int(self.steps or spec.get("steps") or self.entry.get("default_steps") or 20)

    def talking_clip(self, *, image_path: str, prompt: str, voice_path: str, duration_seconds: float,
                     output_path: str, character_name: Optional[str] = None, line: Optional[str] = None,
                     adapters: Optional[list] = None, like_clip: Optional[str] = None,
                     seed: Optional[int] = None, with_voice: bool = False, work_dir: Optional[str] = None,
                     cancelled: Optional[Callable[[], bool]] = None, redraw: bool = False,
                     one_take: bool = False, take_frames: Optional[int] = None) -> str:
        """Render the shot speaking ``voice_path`` and write it to ``output_path``.

        ``adapters`` is the shot's own LoRA list (None: the production's).
        ``like_clip`` is a clip of the same film; the result is scaled to its
        size when the two differ, so the cut joins without a resize.
        ``seed`` is the first render's seed (None: random). ``with_voice`` lays
        the voice on the clip; without it the clip is silent, for a mix that
        lays the line itself. ``work_dir`` takes the renders and the padded
        voice (default: beside the clip). ``cancelled`` is asked before each
        further render of a checked shot. ``redraw`` draws the finished take
        again at the model's ``redraw`` size; when that fails the clip keeps the
        take and ``redraw_problems`` says why. ``one_take`` keeps to ``seed``:
        a checked shot is still moved into step, but no other seed is tried.
        ``take_frames`` is the length that seed was rendered at before, since
        another length is another take."""
        from backend.services import video_adapter_choices
        from backend.services.comfyui_video_generator import (
            VideoGenerationRequest, get_video_generator, resolve_generated_video_path,
        )
        from backend.services.comfyui_video_workflows import S2V_PASS_AUDIO_FRAMES
        from backend.services.job_types import RenderErrorKind, render_failed
        from backend.services.music_video_service import probe_duration

        if self.canvas is None:
            raise RuntimeError(lip_sync_problem(self.settings) or "lip sync cannot render this frame shape")
        from backend.services import lip_sync_score

        check = bool(self.settings.get(LIP_SYNC_CHECK_KEY))
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        line_s = probe_duration(voice_path)
        work = Path(work_dir) if work_dir else out.parent
        work.mkdir(parents=True, exist_ok=True)
        guide = str(work / f"{out.stem}_voice.wav")
        profile = self._speed_profile()
        choice = video_adapter_choices.effective(self.settings, self.model, adapters)
        best = None
        tries = lip_sync_score.MAX_TRIES if check and not one_take else 1
        for attempt in range(tries):
            # The first try is the usual render. A later one names its seed and
            # renders spare footage, so a late mouth can be trimmed into place.
            if attempt and cancelled is not None and cancelled():
                raise RuntimeError(render_failed("Talking shot", RenderErrorKind.CANCELLED, None))
            try_seed = (int.from_bytes(os.urandom(4), "big") & 0x7FFFFFFF) if attempt else seed
            frames = talking_frames(line_s, duration_seconds, fps=self.fps, max_frames=self._max_frames(),
                                    spare_s=lip_sync_score.CHECK_POSTROLL_S if attempt else 0.0)
            if take_frames and not attempt:
                frames = max(frames, min(int(take_frames), self._max_frames()))
            # A continuous take reads the voice one whole pass at a time.
            voice_frames = frames
            if frames > int(self.entry.get("max_frames") or 81):
                voice_frames = -(-frames // S2V_PASS_AUDIO_FRAMES) * S2V_PASS_AUDIO_FRAMES
            voice_s = voice_frames / float(self.fps) + 0.1
            self._voice_guide(voice_path, voice_s, guide)
            # A late mouth may be trimmed into place only while the clip still covers the line.
            late_margin_s = max(0.0, frames / float(self.fps) - PREROLL_S - (line_s + TAIL_S) - 1.0 / self.fps)
            req = VideoGenerationRequest(
                model=self.model,
                prompt=talking_prompt(prompt, line or "", character_name),
                negative_prompt=TALKING_NEGATIVE,
                duration_frames=frames,
                fps=self.fps,
                width=self.canvas[0],
                height=self.canvas[1],
                num_inference_steps=self.steps or int(self.entry.get("default_steps") or 20),
                speed_profile=profile,
                seed=try_seed,
                enhance_prompt=False,
                output_dir=work,
                guides=[{"kind": "audio", "path": guide, "frame_idx": 0, "seek_s": 0.0, "duration_s": voice_s}],
                metadata={"source": "film_crew", **self.metadata, "image_path": image_path},
                **{"interpolation_multiplier": TALKING_INTERPOLATION, **choice},
            )
            result = get_video_generator().generate_video(req)
            if not result.success or not result.video_path:
                stopped = result.error_kind in (RenderErrorKind.CANCELLED, RenderErrorKind.INTERRUPTED)
                if best is not None and not stopped:
                    # A later try that fails keeps the best so far rather than losing the shot.
                    logger.warning("talking shot %s: try %d of %d did not render, keeping the best so far: %s",
                                   out.name, attempt + 1, tries, result.error)
                    attempt -= 1
                    break
                raise RuntimeError(render_failed(
                    "Talking shot", result.error_kind or (RenderErrorKind.OUTPUT_MISSING if result.success else None),
                    result.error))
            rendered = resolve_generated_video_path(result, work)
            record = None
            try:
                record = lip_sync_score.judge(
                    lip_sync_score.measure(str(rendered), guide, 0.0),
                    early_margin_s=PREROLL_S, late_margin_s=late_margin_s)
            except Exception as e:  # noqa: BLE001 - a check never fails a rendered shot
                logger.warning("talking shot: lip-sync score unavailable for %s: %s", rendered, e)
            if record is not None:
                record["checked"] = check
                if try_seed is not None:
                    record["seed"] = try_seed
                logger.info("talking shot %s, try %d of %d: %s", out.name, attempt + 1, tries,
                            lip_sync_score.describe(record))
            if best is None or lip_sync_score.better(record, best[1]):
                best = (rendered, record)
                self.rendered_frames[str(out)] = frames
            if not check or lip_sync_score.passes(record):
                break
        rendered, record = best
        if redraw:
            try:
                drawn = self._redraw(str(rendered), image_path=image_path, voice_path=voice_path,
                                     prompt=talking_prompt(prompt, line or "", character_name),
                                     seed=(record or {}).get("seed", seed), choice=choice, work=work,
                                     cancelled=cancelled)
            except RedrawCancelled:
                raise
            except Exception as e:  # noqa: BLE001 - the finished take is kept
                logger.warning("talking shot %s: kept at the take's size: %s", out.name, e)
                self.redraw_problems[str(out)] = str(e)
            else:
                rendered = drawn
                record = self._scored(drawn, guide, late_margin_s=late_margin_s, like=record) or record
        correction_s = 0.0
        if record is not None:
            record["tries"] = attempt + 1
            if check:
                correction_s = float(record.get("correction_s") or 0.0)
            else:
                record.pop("correction_s", None)
            self.lip_sync_records[str(out)] = record
        size, want = _video_size(str(rendered)), (_video_size(like_clip) if like_clip else None)
        scale = ["-vf", f"scale={want[0]}:{want[1]}"] if want and size and want != size else []
        return self._finish(str(rendered), out, voice_path if with_voice else None,
                            start_s=max(0.0, PREROLL_S + correction_s), extra=scale)

    @staticmethod
    def _voice_guide(voice_path: str, seconds: float, out: str) -> None:
        """The voice as the model hears it: after the pre-roll, padded to ``seconds``."""
        _ffmpeg(["-i", voice_path, "-af", f"adelay={int(PREROLL_S * 1000)}:all=1,apad", "-t", f"{seconds:.3f}",
                 "-ac", "1", "-acodec", "pcm_s16le", out])

    @staticmethod
    def _finish(rendered: str, out: Path, voice_path: Optional[str], *, start_s: float, extra: list = ()) -> str:
        """``rendered`` from ``start_s`` on, written to ``out``. The voice starts
        on the first frame kept and ends with the picture; None leaves it silent."""
        trimmed = out.with_name(f"{out.stem}_trimmed.mp4")
        sound = (["-i", voice_path, "-map", "0:v:0", "-map", "1:a:0", "-af", "apad", "-shortest",
                  "-c:a", "aac", "-b:a", "192k"] if voice_path else ["-an"])
        _ffmpeg(["-ss", f"{start_s:.3f}", "-i", rendered, *sound[:2], *extra,
                 *sound[2:], "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17", str(trimmed)])
        shutil.move(str(trimmed), str(out))
        return str(out)

    @staticmethod
    def _scored(clip: str, guide: str, *, late_margin_s: float = 0.0, like: Optional[dict] = None) -> Optional[dict]:
        """The lip-sync record of a redrawn clip, with ``like``'s seed and check
        flag; None when it cannot be scored, which never fails the clip."""
        from backend.services import lip_sync_score
        try:
            record = lip_sync_score.judge(lip_sync_score.measure(clip, guide, 0.0),
                                          early_margin_s=PREROLL_S, late_margin_s=late_margin_s)
        except Exception as e:  # noqa: BLE001
            logger.warning("talking shot: lip-sync score unavailable for %s: %s", clip, e)
            return None
        return {**record, **{k: like[k] for k in ("checked", "seed") if k in (like or {})}} if record else None

    def _redraw(self, take: str, *, image_path: str, voice_path: str, prompt: str, seed: Optional[int],
                choice: dict, work: Path, cancelled: Optional[Callable[[], bool]] = None) -> str:
        """A finished take (pre-roll still on) drawn again at the model's
        ``redraw`` size, from its own frames, the still and the voice."""
        import cv2

        from backend.services.comfyui_video_generator import (
            VideoGenerationRequest, get_video_generator, resolve_generated_video_path,
        )
        from backend.services.job_types import RenderErrorKind, render_failed

        spec = self.entry.get("redraw")
        if not spec:
            raise RuntimeError(f"{self.entry.get('name') or self.model} has no larger size to draw a take at.")
        reader = cv2.VideoCapture(take)
        shown, rate = int(reader.get(cv2.CAP_PROP_FRAME_COUNT)), float(reader.get(cv2.CAP_PROP_FPS) or 0)
        shape = (int(reader.get(cv2.CAP_PROP_FRAME_WIDTH)), int(reader.get(cv2.CAP_PROP_FRAME_HEIGHT)))
        reader.release()
        every = max(1, round(rate / self.fps))
        if not shown or abs(rate - every * self.fps) > 0.1:
            raise RuntimeError(f"The take runs at {rate:g} frames a second, not a multiple of {self.fps}.")
        frames = (shown - 1) // every + 1
        frames -= (frames - 1) % 4
        canvas = (int(spec["width"]), int(spec["height"]))
        still = _framed_still(image_path, work / "redraw_still.png", shape, canvas)
        runs = redraw_runs(frames, int(spec["max_frames"]), int(spec["overlap"]))
        guide = str(work / "redraw_voice.wav")
        self._voice_guide(voice_path, frames / float(self.fps) + 0.1, guide)
        clips = []
        for start, length in runs:
            if cancelled is not None and cancelled():
                raise RedrawCancelled(render_failed("Talking shot", RenderErrorKind.CANCELLED, None))
            result = get_video_generator().generate_video(VideoGenerationRequest(
                model=self.model, prompt=prompt, negative_prompt=TALKING_NEGATIVE, duration_frames=length,
                fps=self.fps, width=canvas[0], height=canvas[1], num_inference_steps=int(spec["steps"]),
                speed_profile="standard", seed=seed, enhance_prompt=False, output_dir=work,
                guides=[{"kind": "audio", "path": guide, "frame_idx": 0, "seek_s": start / float(self.fps),
                         "duration_s": length / float(self.fps) + 0.1},
                        {"kind": "take", "path": take, "every": every, "skip": start * every,
                         "denoise": float(spec["denoise"])}],
                metadata={"source": "film_crew", **self.metadata, "image_path": still, "steps_explicit": True},
                **{**choice, "interpolation_multiplier": every},
            ))
            if not result.success or not result.video_path:
                why = render_failed("Drawing the take larger", result.error_kind or RenderErrorKind.OUTPUT_MISSING,
                                    result.error)
                if result.error_kind == RenderErrorKind.CANCELLED:
                    raise RedrawCancelled(why)
                raise RuntimeError(why)
            clips.append(str(resolve_generated_video_path(result, work)))
        joined = work / "redrawn.mkv"
        _join_runs(take, runs, clips, every, joined)
        return str(joined)

    def redraw_clip(self, clip_path: str, *, image_path: str, prompt: str, voice_path: str, output_path: str,
                    adapters: Optional[list] = None, seed: Optional[int] = None, work_dir: Optional[str] = None,
                    cancelled: Optional[Callable[[], bool]] = None) -> str:
        """A finished clip of ``talking_clip`` drawn again at the model's
        ``redraw`` size and written to ``output_path`` with its voice. The
        pre-roll that was trimmed off is stood in for by its first frame held,
        so the voice sits where the model heard it."""
        import cv2

        from backend.services import video_adapter_choices

        reader = cv2.VideoCapture(str(clip_path))
        shown, rate = int(reader.get(cv2.CAP_PROP_FRAME_COUNT)), float(reader.get(cv2.CAP_PROP_FPS) or 0)
        reader.release()
        if not shown or not rate:
            raise RuntimeError(f"The clip to draw larger could not be read: {Path(clip_path).name}")
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        work = Path(work_dir) if work_dir else out.parent
        work.mkdir(parents=True, exist_ok=True)
        every = max(1, round(rate / self.fps))
        lead = round(PREROLL_S * rate)
        # Whole 4n+1 runs of the model's own frames; what is added at the end is cut off again.
        frames = 1 + 4 * math.ceil((lead + shown - 1) / every / 4)
        tail = (frames - 1) * every + 1 - lead - shown
        take = str(work / "redraw_take.mkv")
        _ffmpeg(["-i", str(clip_path), "-an", "-vf",
                 f"tpad=start={lead}:start_mode=clone:stop={tail}:stop_mode=clone", "-c:v", "ffv1", take])
        drawn = self._redraw(take, image_path=image_path, voice_path=voice_path, prompt=talking_prompt(prompt),
                             seed=seed, choice=video_adapter_choices.effective(self.settings, self.model, adapters),
                             work=work, cancelled=cancelled)
        record = self._scored(drawn, str(work / "redraw_voice.wav"), like={"checked": False, "seed": seed})
        if record is not None:
            record.pop("correction_s", None)
            self.lip_sync_records[str(out)] = {**record, "tries": 1}
        return self._finish(drawn, out, voice_path, start_s=lead / rate, extra=["-frames:v", str(shown)])
