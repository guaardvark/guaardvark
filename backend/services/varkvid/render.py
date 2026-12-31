"""Turn an approved plan into a finished video and a Shotcut project."""

from __future__ import annotations

import io
import json
import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageOps

from backend.services.varkvid import captions, design, machine, mlt, music, plan as plan_module, style, voice
from backend.services.varkvid.scene import (
    CROSSFADE_S, Frame, Layer, Scene, SceneContext,
)
from backend.services.varkvid.templates import BUILDERS, machine_shot

logger = logging.getLogger(__name__)

SHAPES = {"wide": Frame(1920, 1080), "tall": Frame(1080, 1920)}

# Silence around a shot's narration. The first shot starts a little later so the
# title lands before the voice; the last holds so the video does not stop dead.
LEAD_S = 0.4
FIRST_LEAD_S = 0.7
TAIL_S = 0.55
LAST_TAIL_S = 1.9
SENTENCE_GAP_S = 0.14
# The beat between two speakers of a conversation, where one voice hands over to the other.
SPEAKER_GAP_S = 0.3
# A clip is shown for at least this long, or its whole length when it is shorter.
CLIP_SHOWN_S = 6.0

# Tracks: two backgrounds that overlap to crossfade, one of drifting light, then
# one per element of the busiest shot, then captions.
_BACKGROUND_DRIFT = (1.03, 1.09)
ENDING_FADE_S = 0.8


# The stages a render reports, by the code the page translates.
STAGES = {
    "voice": "Reading the script aloud",
    "draw": "Drawing the shots",
    "render": "Rendering the video",
    "done": "Done",
}


class RenderFailed(RuntimeError):
    pass


class RenderStopped(RuntimeError):
    """The person stopped the render. The progress footer knows this name."""


def resolve_melt() -> Optional[str]:
    """Same search as the Video Editor plugin: explicit setting, PATH, the usual installs."""
    for key in ("VIDEO_EDITOR_MELT_PATH", "MELT_PATH"):
        value = os.environ.get(key)
        if value and os.access(value, os.X_OK):
            return value
    found = shutil.which("melt") or shutil.which("mlt-melt")  # mlt-melt: Fedora's name for it
    if found:
        return found
    for candidate in ("/snap/shotcut/current/melt", "/usr/local/bin/melt", "/opt/homebrew/bin/melt",
                      "/Applications/Shotcut.app/Contents/MacOS/melt"):
        if os.access(candidate, os.X_OK):
            return candidate
    return None


@dataclass
class Result:
    video: str
    project: str
    captions: str
    duration: float
    timings: Dict[str, float] = field(default_factory=dict)
    spoken: List[List[voice.Spoken]] = field(default_factory=list)


def _background(ctx: SceneContext, look: design.Look, cache: Dict) -> None:
    frame = ctx.frame
    number = ctx.scene.index % style.GROUND_VARIANTS
    variant = "flood" if ctx.flood else number
    key = (look.id, frame.width, frame.height, variant)
    path = cache.get(key)
    if path is None:
        path = ctx.assets / f"background_{variant}.jpg"
        style.ground(look, frame.width, frame.height, number).save(path, quality=94, subsampling=0)
        cache[key] = path
    # Odd shots sit on the upper background track, so they fade in over the shot before
    # and out over the shot after. Even shots run underneath and need no fade of their own.
    upper = ctx.scene.index % 2 == 1
    layer = Layer(str(path), -CROSSFADE_S / 2, ctx.duration + CROSSFADE_S / 2,
                  "fade" if upper else "none", CROSSFADE_S, "fade" if upper else "none", exit_s=CROSSFADE_S,
                  drift=_BACKGROUND_DRIFT, role="background", z=0,
                  anchor=(0.5 + 0.12 * ((ctx.scene.index % 3) - 1), 0.5))
    ctx.scene.layers.append(layer)
    light_key = ("light", look.id, frame.width, frame.height, ctx.scene.index % 3)
    light = cache.get(light_key)
    if light is None:
        spots = [(0.2, 0.3), (0.78, 0.68), (0.72, 0.22)]
        cx, cy = spots[ctx.scene.index % 3]
        colour = look.accent if look.dark else look.glows[0]
        picture = design.orb(frame.width, frame.height, colour, 0.55, cx, cy, 0.16 if look.dark else 0.34)
        light = ctx.assets / f"light_{ctx.scene.index % 3}.png"
        picture.save(light, compress_level=1)
        cache[light_key] = light
    ctx.scene.layers.append(Layer(str(light), 0.0, ctx.duration, "fade", 0.7, "fade", exit_s=0.4,
                                  drift=(1.0, 1.22), role="light", z=1,
                                  anchor=(0.5, 0.5)))


def _clip_seconds(path: str) -> float:
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                           capture_output=True, text=True, timeout=30)
    try:
        return float(probe.stdout.strip())
    except ValueError:
        return 0.0


def _shown_at_least(shot: Dict) -> float:
    """How long a shot stays up whatever its narration takes."""
    least = plan_module.shortest_seconds(shot)
    if shot["template"] == "clip" and shot.get("video"):
        least = max(least, min(CLIP_SHOWN_S, _clip_seconds(shot["video"])))
    return least


def _voice_layout(rows: List[List[voice.Spoken]], shots: Sequence[Dict]) -> List[Dict]:
    """Where each shot and each sentence falls on the timeline."""
    last = len(shots) - 1
    out = []
    cursor = 0.0
    for i, row in enumerate(rows):
        lead = FIRST_LEAD_S if i == 0 else LEAD_S
        t = lead
        lines = []
        voice_end = t
        for spoken, following in zip(row, [*row[1:], None]):
            lines.append((spoken, t, t + spoken.duration))
            voice_end = t + spoken.duration
            handover = following is not None and following.voice != spoken.voice
            t = voice_end + (SPEAKER_GAP_S if handover else SENTENCE_GAP_S)
        tail = LAST_TAIL_S if i == last else TAIL_S
        duration = max(voice_end + tail, _shown_at_least(shots[i])) + plan_module.held_seconds(shots[i])
        out.append({"start": cursor, "duration": duration, "lines": lines, "voice_start": lead, "voice_end": voice_end})
        cursor += duration
    return out


def _floods(shot: Dict, index: int, count: int) -> bool:
    """Every statement in the middle of a video sits on the accent colour, for rhythm."""
    return shot["template"] == "statement" and 0 < index < count - 1


def _shot_look(look: design.Look, shot: Dict, index: int, count: int) -> Tuple[design.Look, bool]:
    """The look a shot is drawn in, and whether that is the style turned inside out."""
    flood = look.floods and _floods(shot, index, count)
    return (design.flooded(look) if flood else look), flood


def _ending(total: float, frame: Frame, assets: Path) -> mlt.Clip:
    """The last moments fade to black, so a video ends rather than stops."""
    path = assets / "ending.png"
    Image.new("RGB", (frame.width, frame.height), (0, 0, 0)).save(path)
    length = mlt.frames(ENDING_FADE_S)
    return mlt.Clip(Layer(str(path), 0, ENDING_FADE_S, "fade", ENDING_FADE_S, "none", role="swipe"),
                    mlt.frames(total) - length, length, "swipe")


def _banner_clip(picture: Image.Image, total: float, assets: Path) -> mlt.Clip:
    """The banner over the whole video, leaving with the last shot."""
    path = assets / "banner.png"
    picture.save(path, compress_level=1)
    layer = Layer(str(path), 0.0, total, "none", 0.0, "fade", exit_s=ENDING_FADE_S, role="banner")
    return mlt.Clip(layer, 0, mlt.frames(total), "banner")


def _tracks(scenes: Sequence[Scene], caption_clips: Sequence[mlt.Clip],
            swipes: Sequence[mlt.Clip], banner: Optional[mlt.Clip] = None) -> List[Tuple[str, List[mlt.Clip]]]:
    backgrounds: Tuple[List[mlt.Clip], List[mlt.Clip]] = ([], [])
    light: List[mlt.Clip] = []
    elements: List[List[mlt.Clip]] = []
    total = sum(s.duration for s in scenes)
    for scene in scenes:
        position = 0
        for layer in sorted(scene.layers, key=lambda l: l.z):
            start = max(0.0, scene.start + layer.start)
            end = min(total, scene.start + layer.end)
            clip = mlt.Clip(layer, mlt.frames(start), max(1, mlt.frames(end) - mlt.frames(start)), layer.role)
            if layer.role == "background":
                backgrounds[scene.index % 2].append(clip)
            elif layer.role == "light":
                light.append(clip)
            else:
                while len(elements) <= position:
                    elements.append([])
                elements[position].append(clip)
                position += 1
    tracks: List[Tuple[str, List[mlt.Clip]]] = [("Background A", backgrounds[0]), ("Background B", backgrounds[1]),
                                                ("Light", light)]
    for i, clips in enumerate(elements, 1):
        tracks.append((f"Element {i}", clips))
    if swipes:
        tracks.append(("Swipes", list(swipes)))
    if caption_clips:
        tracks.append(("Captions", list(caption_clips)))
    if banner is not None:
        tracks.append(("Banner", [banner]))
    return tracks


def _melt_render(melt_path: str, project: Path, video: Path, progress: Optional[Callable[[float], None]], total_frames: int,
                 stopped: Optional[Callable[[], bool]] = None) -> None:
    # Compositing is the slow part, not the encoder. Drawing frames on several threads
    # took a 38 s video on 4 cores from 127 s to 86 s with the same picture and 1.8 GB of RAM.
    workers = max(1, min(8, (os.cpu_count() or 2) - 1))
    command = [
        melt_path, "-progress", str(project.resolve()), "-consumer", f"avformat:{video.resolve()}",
        "vcodec=libx264", "crf=19", "preset=medium", "pix_fmt=yuv420p", "movflags=+faststart",
        "acodec=aac", "ab=192k", "ar=48000", "channels=2", f"real_time=-{workers}", "threads=2",
    ]
    env = {**os.environ, "CUDA_VISIBLE_DEVICES": "", "LIBGL_ALWAYS_SOFTWARE": "1", "QT_QPA_PLATFORM": "offscreen"}
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    tail: List[str] = []
    assert proc.stdout is not None
    for line in proc.stdout:
        if stopped and stopped():
            proc.terminate()
            proc.wait(timeout=20)
            video.unlink(missing_ok=True)
            raise RenderStopped("Stopped")
        line = line.strip()
        match = re.search(r"Current Frame:\s+(\d+)", line)
        if match:
            if progress:
                progress(min(1.0, int(match.group(1)) / max(1, total_frames)))
        elif line:
            tail = (tail + [line])[-12:]
    if proc.wait() != 0 or not video.exists():
        raise RenderFailed("melt could not render the video: " + " ".join(tail)[-400:])


def render(plan: Dict, folder: Path, *, shape: str = "wide", voice_id: Optional[str] = None, engine: str = "auto",
           music_track: Optional[music.Track] = None, spoken: Optional[List[List[voice.Spoken]]] = None,
           progress: Optional[Callable[[str, float], None]] = None,
           stopped: Optional[Callable[[], bool]] = None) -> Result:
    """Render ``plan`` into ``folder``. ``spoken`` reuses a narration already read for another shape."""
    report = progress or (lambda stage, share: None)
    melt_path = resolve_melt()
    if melt_path is None:
        raise RenderFailed("VarkVid renders with melt, which is not installed. Install the Shotcut or melt package.")
    look = design.get_look(plan.get("look"))
    try:
        frame, banner = style.with_banner(SHAPES[shape], plan.get("banner"), look)
    except style.BannerProblem as e:
        raise RenderFailed(str(e)) from e
    folder.mkdir(parents=True, exist_ok=True)
    assets = folder / "assets"
    assets.mkdir(exist_ok=True)
    shots = plan["shots"]
    timings: Dict[str, float] = {}

    started = time.monotonic()
    if spoken is None:
        report(STAGES["voice"], 0.02)
        try:
            spoken = voice.speak([s["narration"] for s in shots], folder / "voice", voice=voice_id, engine=engine,
                                 cast=plan.get("cast"), say_as=plan.get("say_as"), stopped=stopped,
                                 progress=lambda done, total: report(STAGES["voice"], 0.02 + 0.28 * done / total))
        except voice.SpeakingStopped:
            raise RenderStopped("Stopped") from None
    timings["voice_s"] = time.monotonic() - started

    started = time.monotonic()
    report(STAGES["draw"], 0.32)
    layout = _voice_layout(spoken, shots)
    scenes: List[Scene] = []
    cues: List[captions.Cue] = []
    voice_clips: List[mlt.AudioClip] = []
    voice_spans: List[Tuple[float, float]] = []
    cache: Dict = {}
    max_chars = captions.MAX_CHARS_TALL if frame.portrait else captions.MAX_CHARS_WIDE
    for index, (shot, place) in enumerate(zip(shots, layout)):
        if stopped and stopped():
            raise RenderStopped("Stopped")
        scene = Scene(index, shot["template"], place["start"], place["duration"])
        scene_words: List[Tuple[str, float, float]] = []
        for said, start, end in place["lines"]:
            timed = ([(w, start + a, start + b) for w, a, b in said.words] if said.words
                     else captions.word_times(said.text, start, end))
            scene_words.extend(timed)
            absolute = [(w, a + place["start"], b + place["start"]) for w, a, b in timed]
            cues.extend(captions.phrases(absolute, max_chars))
            voice_clips.append(mlt.AudioClip(said.path, mlt.frames(place["start"] + start),
                                             max(1, mlt.frames(end - start))))
            voice_spans.append((place["start"] + start, place["start"] + end))
        shot_look, flood = _shot_look(look, shot, index, len(shots))
        ctx = SceneContext(scene, frame, shot_look, assets, scene_words,
                           place["voice_start"], place["voice_end"], flood=flood)
        _background(ctx, ctx.look, cache)
        BUILDERS[shot["template"]](ctx, shot)
        scenes.append(scene)
        report(STAGES["draw"], 0.32 + 0.12 * (index + 1) / len(shots))
    total = layout[-1]["start"] + layout[-1]["duration"]
    cues = _no_overlap(cues)
    lit = captions.lit_colour(look)
    caption_clips: List[mlt.Clip] = []
    for i, cue in enumerate(cues):
        for step, (word, start, end) in enumerate(captions.lit_steps(cue)):
            path = assets / f"caption_{i:03d}_{step:02d}.png"
            captions.draw_cue(cue, frame, word, lit, look).save(path, compress_level=1)
            first = mlt.frames(start)
            length = mlt.frames(end) - first
            if length > 0:
                caption_clips.append(mlt.Clip(Layer(str(path), 0, end - start, "none", 0, "none", role="caption"),
                                              first, length, "caption"))
    timings["draw_s"] = time.monotonic() - started

    audio_tracks: List[Tuple[str, List[mlt.AudioClip]]] = [("Voice", voice_clips)]
    if music_track is not None:
        bed = music.write_bed(music_track, total, folder / "music_bed.wav")
        audio_tracks.append(("Music", [mlt.AudioClip(str(bed), 0, mlt.frames(total), music.duck_level(voice_spans, total))]))

    swipes, sound_s = style.cuts(scenes, look, frame, assets)
    if swipes and sound_s:
        swoosh = music.write_swoosh(folder / "swoosh.wav", sound_s)
        audio_tracks.append(("Sound effects", [mlt.AudioClip(str(swoosh), clip.start, clip.length) for clip in swipes]))
    moves = [*swipes, _ending(total, frame, assets)]
    banner_clip = _banner_clip(banner, total, assets) if banner is not None else None
    project = mlt.Project(frame, mlt.frames(total), _tracks(scenes, caption_clips, moves, banner_clip), audio_tracks)
    project_path = mlt.write_project(project, folder / "project.mlt")
    captions.write_srt(cues, folder / "captions.srt")
    (folder / "plan.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")

    started = time.monotonic()
    video = folder / "video.mp4"
    report(STAGES["render"], 0.46)
    _melt_render(melt_path, project_path, video, lambda share: report(STAGES["render"], 0.46 + 0.52 * share),
                 project.length, stopped=stopped)
    timings["render_s"] = time.monotonic() - started
    report(STAGES["done"], 1.0)
    return Result(str(video), str(project_path), str(folder / "captions.srt"), total, timings, spoken)


class _Preview(SceneContext):
    """A context that keeps the pictures in memory, in order, for a still of the finished shot."""

    dry = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.pictures: List[Tuple[Image.Image, Optional[Tuple[float, float, float, float]]]] = []

    def add(self, picture, name, start=0.0, **kwargs):  # noqa: D102
        self.pictures.append((picture, kwargs.get("box")))
        return Layer("", start, 1.0)

    def add_sequence(self, pictures, name, start):  # noqa: D102
        return Layer("", start, 1.0)

    def place(self, path, **kwargs):  # noqa: D102
        return Layer("", 0.0, 1.0)


def _media_picture(shot: Dict, width: int, height: int) -> Optional[Image.Image]:
    """The picture behind a photo or clip shot (a clip's first frame), filling the frame; None when there is none."""
    if shot["template"] == "still" and shot.get("image"):
        source = Image.open(shot["image"])
    elif shot["template"] == "clip" and shot.get("video"):
        grabbed = subprocess.run(["ffmpeg", "-v", "error", "-i", shot["video"], "-frames:v", "1", "-f", "image2pipe",
                                  "-c:v", "png", "-"], capture_output=True, timeout=30,
                                 env={**os.environ, "CUDA_VISIBLE_DEVICES": ""})
        if grabbed.returncode != 0 or not grabbed.stdout:
            return None
        source = Image.open(io.BytesIO(grabbed.stdout))
    else:
        return None
    return ImageOps.fit(source.convert("RGB"), (width, height), Image.LANCZOS)


def preview(shot: Dict, look_id: Optional[str], shape: str, index: int, count: int,
            banner: Optional[Dict] = None) -> bytes:
    """A small still of a shot as it will look once everything has arrived, as JPEG."""
    full = SHAPES[shape]
    frame, over = style.with_banner(Frame(full.width // 2, full.height // 2), banner, design.get_look(look_id))
    look, flood = _shot_look(design.get_look(look_id), shot, index, count)
    scene = Scene(index, shot["template"], 0.0, 8.0)
    words = captions.word_times(shot.get("narration", ""), 0.4, 7.4)
    ctx = _Preview(scene, frame, look, Path("."), words, 0.4, 7.4, flood=flood)
    BUILDERS[shot["template"]](ctx, dict(shot))
    canvas = style.ground(look, frame.width, frame.height, index).convert("RGBA")
    if shot["template"] == "machine":
        behind = machine.Painter(machine_shot(ctx, shot)).frame(ctx.duration - 0.6)
    else:
        behind = _media_picture(shot, frame.width, frame.height)
    if behind is not None:
        canvas.paste(behind, (0, 0))
    for picture, box in ctx.pictures:
        if box:
            layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
            if picture.size != (int(box[2]), int(box[3])):
                picture = picture.resize((int(box[2]), int(box[3])), Image.BILINEAR)
            layer.paste(picture, (int(box[0]), int(box[1])), picture)
            picture = layer
        canvas.alpha_composite(picture)
    if over is not None:
        canvas.alpha_composite(over)
    buffer = io.BytesIO()
    canvas.convert("RGB").save(buffer, "JPEG", quality=84)
    return buffer.getvalue()


def _no_overlap(cues: List[captions.Cue]) -> List[captions.Cue]:
    for current, following in zip(cues, cues[1:]):
        current.end = min(current.end, following.start)
    return cues
