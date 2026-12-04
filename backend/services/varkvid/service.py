"""VarkVid jobs: plans and renders run as tool jobs, and every run stays on disk."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from backend.services import footer_jobs, tool_jobs
from backend.services.agent_tools import ToolResult
from backend.services.varkvid import design, music, plan as plan_module, render, voice, writer
from backend.services.varkvid.templates import FIELDS

logger = logging.getLogger(__name__)

RATE_HISTORY = 6
SERVED_FILES = ("video.mp4", "captions.srt")

_progress: Dict[str, Dict] = {}
_progress_lock = threading.Lock()
_stop_requests: set = set()
# melt already uses most of the cores, so a second render would only slow both.
_render_lock = threading.Lock()


def data_root() -> Path:
    from backend.config import GUAARDVARK_ROOT
    return Path(GUAARDVARK_ROOT) / "data" / "varkvid"


def outputs_root() -> Path:
    from backend.config import OUTPUT_DIR
    return Path(OUTPUT_DIR) / "varkvid"


def planner_model() -> Optional[str]:
    override = os.environ.get("GUAARDVARK_VARKVID_MODEL")
    if override:
        return override
    from backend.services.plan_mode import active_chat_model
    return active_chat_model()


def _cpu_planner() -> bool:
    """Keep the planner off the GPU, for a machine where a render owns the card."""
    return os.environ.get("GUAARDVARK_VARKVID_PLANNER_CPU", "").strip() in ("1", "true")


def tracks() -> List[music.Track]:
    """Music available here: an installed pack if there is one, then the person's own files."""
    folder = data_root() / "music"
    found: List[music.Track] = []
    manifest = folder / "manifest.json"
    if manifest.exists():
        try:
            found.extend(t for t in music.load_manifest(manifest) if os.path.exists(t.path))
        except (ValueError, KeyError, OSError) as e:
            logger.warning("VarkVid music manifest unreadable: %s", e)
    own = folder / "own"
    if own.is_dir():
        for path in sorted(own.iterdir()):
            if path.suffix.lower() in music.AUDIO_SUFFIXES:
                found.append(music.Track(path=str(path), id=f"own:{path.name}", title=path.stem, mood="own"))
    return found


def _rates_path() -> Path:
    return data_root() / "rates.json"


def _read_rates() -> Dict[str, List[float]]:
    try:
        return json.loads(_rates_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _record_rate(shape: str, seconds_of_video: float, seconds_taken: float) -> None:
    rates = _read_rates()
    rows = rates.get(shape, [])
    rows.append(round(seconds_taken / max(1.0, seconds_of_video), 3))
    rates[shape] = rows[-RATE_HISTORY:]
    path = _rates_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rates), encoding="utf-8")


def estimate(video_seconds: float, shapes: Sequence[str]) -> Optional[Dict]:
    """How long a render should take here, from renders this machine has done, or None."""
    rates = _read_rates()
    total = 0.0
    runs = 0
    for shape in shapes:
        rows = rates.get(shape)
        if not rows:
            return None
        total += sum(rows) / len(rows) * video_seconds
        runs += len(rows)
    return {"seconds": round(total), "from_renders": runs}


def _kokoro_groups() -> List[Dict]:
    """The Kokoro voices a render can use here, grouped by accent in catalog order."""
    from backend.services.audio_foundry_models import kokoro_voice_choices
    try:
        choices = kokoro_voice_choices()
    except Exception:  # noqa: BLE001 - the catalog is optional here
        return []
    groups: Dict[str, List[Dict]] = {}
    for choice in choices:
        groups.setdefault(choice["group"], []).append({"id": choice["id"], "label": choice["label"]})
    return [{"label": label, "voices": voices} for label, voices in groups.items()]


def _saved_voices() -> List[Dict]:
    """The person's saved (cloned) voices as ``{id, label}``, by name."""
    from backend.services.audio_foundry_models import saved_voice_choices
    return [{"id": v["id"], "label": v["label"]} for v in saved_voice_choices()]


def missing_saved_voices(planned: Dict, voice_id: Optional[str]) -> List[str]:
    """Saved voices the render names, as narrator or speaker, that no longer exist.

    Checked before a render starts, so a deleted voice is reported at once and
    not at the first line it would have read.
    """
    asked = [v for v in [voice_id, *_cast(planned).values()] if voice.is_saved_voice(v)]
    if not asked:
        return []
    known = {v["id"] for v in _saved_voices()}
    return sorted({v for v in asked if v not in known})


def status() -> Dict:
    engines = voice.engines()
    groups = _kokoro_groups() if engines["kokoro"] else []
    # Audio Foundry speaks them (Chatterbox), so they are offered while it runs, as Kokoro's are.
    saved = _saved_voices() if engines["kokoro"] else []
    return {
        "melt": bool(render.resolve_melt()),
        "shotcut": bool(_shotcut()),
        "engines": engines,
        "voices": {"saved": [v["id"] for v in saved],
                   "kokoro": [v["id"] for g in groups for v in g["voices"]],
                   "piper": [p.name.replace(".onnx", "") for p in voice.piper_models()]},
        "saved_voices": saved,
        "voice_groups": groups,
        "model": planner_model(),
        "mood_looks": {mood: pair[0] for mood, pair in plan_module.MOODS.items()},
        "looks": [{"id": l.id, "label": l.label, "dark": l.dark, "base": l.base, "accent": l.accent}
                  for l in design.LOOKS.values()],
        "lengths": list(plan_module.LENGTHS),
        "templates": list(FIELDS),
        "tracks": [{"id": t.id or t.path, "title": t.title or Path(t.path).stem, "mood": t.mood} for t in tracks()],
        "limits": limits(),
    }


WAITING = "Waiting for another video to finish"
PLANNING = "Writing the plan"
_STAGE_CODES = {text: code for code, text in render.STAGES.items()}
_STAGE_CODES[WAITING] = "waiting"
_STAGE_CODES[PLANNING] = "planning"


def _set_progress(job_key: str, stage: str, share: float, **where: Any) -> None:
    """``where`` says which of the render's shapes the stage belongs to."""
    with _progress_lock:
        _progress[job_key] = {"stage": stage, "code": _STAGE_CODES.get(stage), "share": round(share, 3), **where}
    entry = footer_jobs.current()
    if entry is not None:
        entry.update(stage, int(share * 100))


def progress(job_key: str) -> Optional[Dict]:
    with _progress_lock:
        return _progress.get(job_key)


def request_stop(job_key: str) -> None:
    with _progress_lock:
        _stop_requests.add(job_key)


def _stop_asked(job_key: str) -> bool:
    with _progress_lock:
        return job_key in _stop_requests


def check_request(brief: str, *, facts: str = "", notes: str = "", seconds: int = 60,
                  previous: Optional[Dict] = None) -> Optional[Tuple[str, str]]:
    """``(code, message)`` when a plan request is outside VarkVid's limits, else None.

    Every way in (the page's API, the chat and MCP tool, the CLI) asks this before a job starts.
    """
    if len(brief) < writer.MIN_BRIEF_CHARS:
        return "BRIEF_TOO_SHORT", "Say what the video is about, in a sentence or two."
    if len(brief) > writer.MAX_BRIEF_CHARS:
        return "BRIEF_TOO_LONG", f"Keep the brief under {writer.MAX_BRIEF_CHARS} characters."
    if len(facts) > writer.MAX_FACTS_CHARS:
        return "FACTS_TOO_LONG", f"Keep the facts under {writer.MAX_FACTS_CHARS} characters."
    if len(notes) > writer.MAX_NOTES_CHARS:
        return "NOTES_TOO_LONG", f"Keep the change note under {writer.MAX_NOTES_CHARS} characters."
    if writer.window_for(writer.build_messages(brief, seconds, facts, notes, previous)) is None:
        return "TOO_LONG_FOR_PLANNER", "The brief and facts are too long for the planner to read at once. Shorten them."
    return None


def limits() -> Dict[str, int]:
    return {"brief_min": writer.MIN_BRIEF_CHARS, "brief": writer.MAX_BRIEF_CHARS,
            "facts": writer.MAX_FACTS_CHARS, "notes": writer.MAX_NOTES_CHARS}


def _write_plan(model: Optional[str], brief: str, *, seconds: int, shapes: Sequence[str], look: Optional[str],
                facts: str, notes: str = "", previous: Optional[Dict] = None) -> ToolResult:
    """One plan, on the planner model as it should run now. The ToolResult's output is the plan."""
    if not model:
        return ToolResult(False, error="No chat model is set. Pick one in Settings.")
    # While a render or training job holds the GPU, plan the way chat
    # answers then: with the render-time model, on the CPU unless it is
    # already on the card.
    from backend.services import render_time_chat
    turn = render_time_chat.for_turn(model)
    try:
        planned = writer.write_plan(brief, model=turn.model if turn else model, seconds=seconds, shapes=shapes,
                                    look=look, facts=facts, notes=notes, previous=previous,
                                    cpu_only=_cpu_planner() or bool(turn and turn.on_cpu),
                                    keep_alive=turn.keep_alive if turn else None)
    except writer.BriefTooLong as e:
        return ToolResult(False, error=str(e))
    if planned.get("cast"):
        planned["cast"] = _cast_voices(list(planned["cast"]), _cast(previous or {}))
    planned["estimate"] = estimate(planned["estimated_seconds"], shapes)
    return ToolResult(True, output=planned)


def start_plan(brief: str, *, seconds: int, shapes: Sequence[str], look: Optional[str], facts: str,
               notes: str = "", previous: Optional[Dict] = None) -> Dict:
    """``previous`` is the plan a person is changing; the planner sees it with their ``notes``."""
    model = planner_model()

    def run() -> ToolResult:
        return _write_plan(model, brief, seconds=seconds, shapes=shapes, look=look, facts=facts,
                           notes=notes, previous=previous)

    return tool_jobs.submit("varkvid_plan", run, for_mcp=False, title="VarkVid: planning", footer_type="production")


def review(planned: Dict, shapes: Sequence[str]) -> List[Dict]:
    """What would stop this plan rendering, shot by shot, after a person has edited it."""
    problems: List[Dict] = []
    look = design.get_look(planned.get("look"))
    frames = [render.SHAPES[s] for s in shapes if s in render.SHAPES]
    for index, shot in enumerate(planned.get("shots") or []):
        if shot.get("template") not in FIELDS:
            problems.append({"shot": index, "code": "unknown_template"})
            continue
        if not voice.spoken_text(str(shot.get("narration") or ""), _cast(planned)):
            problems.append({"shot": index, "code": "no_narration"})
            continue
        spec = FIELDS[shot["template"]]
        missing = [name for name, rule in spec.items() if rule.get("required") and not str(shot.get(name) or "").strip()]
        missing += [name for name, rule in spec.items()
                    if "min" in rule and len(shot.get(name) or []) < rule["min"]]
        if missing:
            problems.append({"shot": index, "code": "missing", "fields": missing})
            continue
        if "media" in spec and media_path(shot.get("media")) is None:
            problems.append({"shot": index, "code": "no_media"})
            continue
        for frame in frames:
            ok, _reason = plan_module.fits(shot, frame, look)
            if not ok:
                problems.append({"shot": index, "code": "too_long"})
                break
    return problems


def _cast(planned: Dict) -> Dict[str, str]:
    """The plan's speaker names and their voices; anything else a plan carries there is dropped.

    A name with no voice stays, so its label is still taken out of the narration; its
    lines are read in the voice chosen for the render.
    """
    cast = planned.get("cast")
    if not isinstance(cast, dict):
        return {}
    return {str(name): (who.strip() if isinstance(who, str) else "") for name, who in list(cast.items())[:6]
            if re.fullmatch(r"[A-Za-z][\w ]{0,23}", str(name))}


# Tried first for a planned conversation, so the first two speakers differ.
_KOKORO_PAIR = ("af_heart", "am_michael", "bf_emma", "bm_lewis")


def _cast_voices(names: Sequence[str], kept: Dict[str, str]) -> Dict[str, str]:
    """A different installed voice for each speaker the planner named.

    A name the person already gave a voice keeps it. Names left over when this
    machine has too few voices get none, and are read in the render's voice.
    """
    engines = voice.engines()
    pool: List[str] = []
    if engines["kokoro"]:
        from backend.services.audio_foundry_models import kokoro_voice_ids
        try:
            ids = list(kokoro_voice_ids())
        except Exception:  # noqa: BLE001 - the catalog is optional here
            ids = []
        pool = [v for v in _KOKORO_PAIR if v in ids] + [v for v in ids if v not in _KOKORO_PAIR]
    elif engines["piper"]:
        pool = [p.name.replace(".onnx", "") for p in voice.piper_models()]
    pool = [v for v in pool if v not in kept.values()]
    out: Dict[str, str] = {}
    for name in names:
        out[name] = kept.get(name) or (pool.pop(0) if pool else "")
    return out


_SLUG = re.compile(r"[^a-z0-9]+")


def _run_folder(title: str) -> Path:
    slug = _SLUG.sub("-", title.lower()).strip("-")[:40] or "video"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return outputs_root() / f"{stamp}-{slug}"


def _pick_track(choice: Optional[str], mood: str) -> Optional[music.Track]:
    available = tracks()
    if choice == "none":
        return None
    if choice and choice != "auto":
        return next((t for t in available if (t.id or t.path) == choice), None)
    return music.choose([t for t in available if t.mood != "own"], mood)


def _served(run_id: str, shape: str, name: str) -> str:
    return f"/api/varkvid/files/{run_id}/{shape}/{name}"


def served_file(run_id: str, shape: str, name: str) -> Optional[Path]:
    """A finished run's video or captions; nothing else in a run folder is served."""
    if name not in SERVED_FILES or shape not in render.SHAPES:
        return None
    path = outputs_root() / Path(run_id).name / shape / name
    return path if path.is_file() else None


def _register(video: Path, run_id: str, title: str, shape: str) -> None:
    """List the finished video in Files and Media with everything else this install made.

    Files reads from the uploads folder, so the video is linked in there rather
    than copied: a person deleting it from Files leaves the run folder whole.
    """
    try:
        from backend.config import UPLOAD_DIR
        from backend.services.output_registration import register_file
        folder = Path(UPLOAD_DIR) / "Videos" / "VarkVid"
        folder.mkdir(parents=True, exist_ok=True)
        listed = folder / f"{run_id}-{shape}.mp4"
        try:
            os.link(video, listed)
        except OSError:
            shutil.copy2(video, listed)
        register_file(str(listed), "Videos", filename=f"{title} ({shape}).mp4", subfolder_name="VarkVid",
                      file_metadata={"source": "varkvid", "shape": shape, "run": run_id})
    except Exception as e:  # noqa: BLE001 - the video exists either way
        logger.warning("VarkVid video not registered: %s", e)


def _describe(folder: Path) -> Optional[Dict]:
    try:
        planned = json.loads((folder / "plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    shapes = {}
    for shape in render.SHAPES:
        video = folder / shape / "video.mp4"
        if video.exists():
            shapes[shape] = {
                "video": _served(folder.name, shape, "video.mp4"),
                "captions": _served(folder.name, shape, "captions.srt"),
                "poster": f"/api/varkvid/runs/{folder.name}/poster/{shape}",
                "project": str(folder / shape / "project.mlt"),
                "bytes": video.stat().st_size,
            }
    return {"id": folder.name, "title": planned.get("title"), "summary": planned.get("summary"),
            "created": folder.stat().st_mtime, "shapes": shapes, "plan": planned}


def poster(run_id: str, shape: str) -> Optional[Path]:
    """A still of a finished video's opening shot, drawn once and kept beside the video."""
    folder = outputs_root() / Path(run_id).name / shape
    if shape not in render.SHAPES or not (folder / "video.mp4").is_file():
        return None
    path = folder / "poster.jpg"
    if path.is_file():
        return path
    try:
        planned = _with_media(json.loads((folder.parent / "plan.json").read_text(encoding="utf-8")))
        shots = planned["shots"]
        path.write_bytes(render.preview(shots[0], planned.get("look"), shape, 0, len(shots)))
    except Exception as e:  # noqa: BLE001 - a video with no poster still plays
        logger.info("VarkVid poster not drawn for %s: %s", run_id, e)
        return None
    return path


def run_info(run_id: str) -> Optional[Dict]:
    folder = outputs_root() / Path(run_id).name
    return _describe(folder) if folder.is_dir() else None


def list_runs(limit: int = 30) -> List[Dict]:
    root = outputs_root()
    if not root.is_dir():
        return []
    rows = (_describe(p) for p in sorted(root.iterdir(), reverse=True) if p.is_dir())
    return [row for row in rows if row and row["shapes"]][:limit]


def start_render(planned: Dict, *, shapes: Sequence[str], voice_id: Optional[str], engine: str,
                 track: Optional[str]) -> Dict:
    job_key = uuid.uuid4().hex[:12]
    title = str(planned.get("title") or "Video")[:60]

    def run() -> ToolResult:
        return _render_when_free(planned, shapes, voice_id, engine, track, job_key, title)

    snapshot = tool_jobs.submit("varkvid_render", run, for_mcp=False, title=f"VarkVid: {title}", footer_type="production")
    return {**snapshot, "progress_key": job_key}


def _render_when_free(planned: Dict, shapes: Sequence[str], voice_id: Optional[str], engine: str,
                      track: Optional[str], job_key: str, title: str) -> ToolResult:
    if _render_lock.locked():
        _set_progress(job_key, WAITING, 0.0)
    with _render_lock:
        # A stop pressed while this render waited for another one to finish.
        if _stop_asked(job_key):
            raise render.RenderStopped("Stopped")
        return _render_all(planned, shapes, voice_id, engine, track, job_key, title)


def engine_for(voice_id: Optional[str]) -> str:
    """The voice engine that speaks ``voice_id``, as the page picks it: Audio Foundry
    for a Kokoro or saved voice, Piper for a Piper model, else automatic."""
    if not voice_id:
        return "auto"
    if voice.is_saved_voice(voice_id):
        return "kokoro"
    if voice_id in {p.name.replace(".onnx", "") for p in voice.piper_models()}:
        return "piper"
    return "kokoro"


def _script(planned: Dict) -> str:
    """The plan as lines a person can read in a chat reply or a terminal."""
    lines = [f"Title: {planned.get('title') or ''}"]
    for number, shot in enumerate(planned.get("shots") or [], 1):
        heading = str(shot.get("heading") or shot.get("label")
                      or " or ".join(filter(None, (shot.get("left_title"), shot.get("right_title"))))).strip()
        said = str(shot.get("narration") or "").strip()
        lines.append(f"{number}. [{shot.get('template')}] {heading}".rstrip() + (f" - {said}" if said else ""))
    return "\n".join(lines)


def start_video(brief: str, *, seconds: int = 60, shapes: Sequence[str] = ("wide",), look: Optional[str] = None,
                facts: str = "", voice_id: Optional[str] = None, track: Optional[str] = None,
                render_video: bool = True, tool: str = "generate_varkvid") -> Dict:
    """A brief to a finished video in one job: the planner writes the plan, which renders as written.

    For callers with no plan card to approve on (chat, MCP, the CLI). The finished run is
    listed on the VarkVid page like any other, where its plan opens for changes.
    ``render_video=False`` stops after the plan. The snapshot carries ``progress_key``.
    """
    model = planner_model()
    job_key = uuid.uuid4().hex[:12]
    engine = engine_for(voice_id)

    def run() -> ToolResult:
        _set_progress(job_key, PLANNING, 0.0)
        written = _write_plan(model, brief, seconds=seconds, shapes=shapes, look=look, facts=facts)
        if not written.success:
            return written
        planned = {**written.output, "asked": {"brief": brief, "facts": facts}}
        meta: Dict[str, Any] = {"plan": planned, "progress_key": job_key, "studio_url": "/varkvid"}
        checks = [n for n in planned.get("notes") or [] if n.get("level") == "check"]
        meta["checks"] = checks
        if any(n.get("code") == "planner_fallback" for n in checks):
            # A plan built from the brief's own sentences is a stand-in for the page to edit, not a video.
            reason = planned.get("planner", {}).get("error") or "the reply was not a usable plan"
            return ToolResult(False, error=f"The planner ({model}) did not write a plan: {reason}", metadata=meta)
        script = _script(planned)
        if checks:
            script += f"\nFlagged for a check: {', '.join(sorted({str(n.get('code')) for n in checks}))}."
        if not render_video:
            return ToolResult(True, output=f"Plan written ({len(planned['shots'])} shots, about "
                                           f"{planned['estimated_seconds']} s). Nothing rendered.\n{script}",
                              metadata=meta)
        problems = review(planned, shapes)
        if problems:
            return ToolResult(False, error=f"The plan has {len(problems)} shot(s) that cannot render as written; "
                                           "open VarkVid to fix them.", metadata={**meta, "problems": problems})
        gone = missing_saved_voices(planned, voice_id)
        if gone:
            return ToolResult(False, error="A saved voice is no longer available: " + ", ".join(gone),
                              metadata=meta)
        title = str(planned.get("title") or "Video")[:60]
        rendered = _render_when_free(planned, shapes, voice_id, engine, track, job_key, title)
        if not rendered.success:
            return ToolResult(False, error=rendered.error, metadata=meta)
        info = rendered.output or {}
        videos = {shape: entry["video"] for shape, entry in (info.get("shapes") or {}).items()}
        first = next(iter(videos.values()), None)
        lines = [f"VarkVid '{info.get('title') or title}' rendered (run {info.get('id')})."]
        lines += [f"{shape}: {url}" for shape, url in videos.items()]
        lines.append(script)
        lines.append("The video is on the VarkVid page (/varkvid), where its plan opens for changes and a new render.")
        return ToolResult(True, output="\n".join(lines),
                          metadata={**meta, **rendered.metadata, "run_id": info.get("id"), "videos": videos,
                                    "video_url": first})

    snapshot = tool_jobs.submit(tool, run, for_mcp=False, title="VarkVid: writing and rendering" if render_video
                                else "VarkVid: planning", footer_type="production")
    return {**snapshot, "progress_key": job_key}


def _render_all(planned: Dict, shapes: Sequence[str], voice_id: Optional[str], engine: str, track: Optional[str],
                job_key: str, title: str) -> ToolResult:
    folder = _run_folder(title)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plan.json").write_text(json.dumps(planned, indent=2, ensure_ascii=False), encoding="utf-8")
    chosen = _pick_track(track, planned.get("music") or "")
    spoken = None
    timings: Dict[str, Dict] = {}
    finished: List[Tuple[str, Path]] = []
    count = len(shapes)
    for position, shape in enumerate(shapes):
        target = folder / shape
        started = time.monotonic()

        def report(stage: str, share: float, place: int = position, shape: str = shape) -> None:
            _set_progress(job_key, stage, (place + share) / count, shape=shape, position=place + 1, count=count)

        if spoken is not None:
            spoken = _copy_voice(spoken, target / "voice")
        try:
            result = render.render(_with_media(planned), target, shape=shape, voice_id=voice_id, engine=engine,
                                   music_track=chosen, spoken=spoken, progress=report,
                                   stopped=lambda: _stop_asked(job_key))
        except (voice.VoiceUnavailable, render.RenderFailed) as e:
            for done_shape, video in finished:
                _register(video, folder.name, title, done_shape)
            return ToolResult(False, error=str(e))
        except render.RenderStopped:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        if spoken is None:
            spoken = result.spoken
        _record_rate(shape, result.duration, time.monotonic() - started)
        timings[shape] = result.timings
        finished.append((shape, Path(result.video)))
    # Listed only once every shape is done, so a stopped run leaves nothing in Files.
    for done_shape, video in finished:
        _register(video, folder.name, title, done_shape)
    info = _describe(folder) or {}
    return ToolResult(True, output=info, metadata={"timings": timings})


def _copy_voice(rows: List[List[voice.Spoken]], folder: Path) -> List[List[voice.Spoken]]:
    """Each shape's folder keeps its own narration, so it can be moved or zipped alone."""
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for row in rows:
        copied = []
        for spoken in row:
            destination = folder / Path(spoken.path).name
            shutil.copy2(spoken.path, destination)
            copied.append(voice.Spoken(spoken.text, str(destination), spoken.duration, spoken.words, spoken.voice))
        out.append(copied)
    return out


MEDIA_KINDS = {".jpg": "image", ".jpeg": "image", ".png": "image", ".webp": "image",
               ".mp4": "video", ".webm": "video", ".mov": "video", ".mkv": "video"}


def media_path(media_id: str) -> Optional[Path]:
    """A stored picture or clip by its id; a plan can only ever name files kept here."""
    path = data_root() / "media" / Path(str(media_id)).name
    return path if media_id and path.is_file() else None


def add_media(name: str, saver) -> Dict:
    """Keep a person's picture or clip for a shot."""
    suffix = Path(name).suffix.lower()
    if suffix not in MEDIA_KINDS:
        raise ValueError("Use a JPG, PNG or WebP picture, or an MP4, WebM, MOV or MKV clip.")
    folder = data_root() / "media"
    folder.mkdir(parents=True, exist_ok=True)
    media_id = f"{uuid.uuid4().hex[:12]}{suffix}"
    saver(str(folder / media_id))
    return {"id": media_id, "kind": MEDIA_KINDS[suffix], "url": f"/api/varkvid/media/{media_id}"}


def _with_media(planned: Dict) -> Dict:
    """The plan with each picture or clip id turned into its stored file, for the renderer."""
    shots = []
    for shot in planned["shots"]:
        if shot["template"] in ("still", "clip"):
            shot = {**shot, ("image" if shot["template"] == "still" else "video"): str(media_path(shot["media"]))}
        shots.append(shot)
    return {**planned, "shots": shots, "cast": _cast(planned)}


def add_track(name: str, saver) -> Dict:
    """Keep a person's own music file for use as a bed."""
    safe = re.sub(r"[^\w.\- ]", "", Path(name).name) or "track"
    if Path(safe).suffix.lower() not in music.AUDIO_SUFFIXES:
        raise ValueError("Use an MP3, WAV, FLAC, OGG or M4A file.")
    folder = data_root() / "music" / "own"
    folder.mkdir(parents=True, exist_ok=True)
    saver(str(folder / safe))
    return {"id": f"own:{safe}", "title": Path(safe).stem, "mood": "own"}


def _shotcut() -> Optional[str]:
    return shutil.which("shotcut") or ("/snap/bin/shotcut" if os.path.exists("/snap/bin/shotcut") else None)


def open_in_shotcut(run_id: str, shape: str) -> bool:
    project = outputs_root() / Path(run_id).name / shape / "project.mlt"
    if not project.exists():
        return False
    binary = _shotcut()
    if binary is None:
        raise FileNotFoundError("Shotcut is not installed.")
    import subprocess
    subprocess.Popen([binary, str(project)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return True
