"""VarkVid jobs: plans and renders run as tool jobs, and every run stays on disk."""

from __future__ import annotations

import functools
import io
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import soundfile
from PIL import Image

from backend.services import footer_jobs, tool_jobs
from backend.services.agent_tools import ToolResult
from backend.services.varkvid import design, machine, music, package, plan as plan_module, render, style, voice, writer
from backend.services.varkvid.templates import FIELDS

logger = logging.getLogger(__name__)

RATE_HISTORY = 6
# Names a plan may carry in ``say_as``.
MAX_NAMES = 60
SERVED_FILES = ("video.mp4", "captions.srt")
# A voice sample stops at the end of the sentence that reaches this length.
SAMPLE_ENOUGH_CHARS = 60
# The most narration read for one press of a listen button; a shot is far shorter.
HEAR_MAX_CHARS = 2000

_progress: Dict[str, Dict] = {}
_progress_lock = threading.Lock()
_stop_requests: set = set()
# Each job's progress key, so a job can be stopped by its id (the Jobs page does).
_job_progress: Dict[str, str] = {}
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
    from backend.services.director_service import own_model
    from backend.services.plan_mode import active_chat_model
    return own_model() or active_chat_model()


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
        "looks": [{"id": l.id, "label": l.label, "dark": l.dark, "base": l.base, "accent": l.accent,
                   "blurb": l.blurb} for l in design.LOOKS.values()],
        "lengths": list(plan_module.LENGTHS),
        "templates": list(FIELDS),
        "tracks": [{"id": t.id or t.path, "title": t.title or Path(t.path).stem, "mood": t.mood} for t in tracks()],
        "limits": limits(),
    }


@functools.lru_cache(maxsize=32)
def style_sample(look: str) -> Optional[bytes]:
    """A title shot drawn in ``look`` as a small JPEG, or None when no style has that name."""
    found = design.look_id(look)
    if found is None:
        return None
    label = design.LOOKS[found].label
    shot = {"template": "title", "heading": f"This is {label}", "kicker": "VarkVid style", "highlight": [label]}
    picture = Image.open(io.BytesIO(render.preview(shot, found, "wide", 0, 1)))
    picture.thumbnail((320, 180), Image.LANCZOS)
    buffer = io.BytesIO()
    picture.convert("RGB").save(buffer, "JPEG", quality=86)
    return buffer.getvalue()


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
    shapes = [s for s in shapes if s in render.SHAPES]
    frames = []
    for shape in shapes:
        frame = render.SHAPES[shape]
        try:
            frame, _picture = style.with_banner(frame, _banner(planned, shape), look)
        except style.BannerProblem as e:
            # The banner belongs to every shot, so its problem names none.
            if not any(p["code"] == e.code for p in problems):
                problems.append({"shot": None, "code": e.code})
        frames.append(frame)
    for index, shot in enumerate(planned.get("shots") or []):
        if shot.get("template") not in FIELDS:
            problems.append({"shot": index, "code": "unknown_template"})
            continue
        if not voice.spoken_text(str(shot.get("narration") or ""), _cast(planned)):
            problems.append({"shot": index, "code": "no_narration"})
            continue
        spec = FIELDS[shot["template"]]
        missing = [name for name, rule in spec.items() if rule.get("required")
                   and not str((_media_for(shot, "wide") if name == "media" else shot.get(name)) or "").strip()]
        missing += [name for name, rule in spec.items()
                    if "min" in rule and len(shot.get(name) or []) < rule["min"]]
        if missing:
            problems.append({"shot": index, "code": "missing", "fields": missing})
            continue
        if shot["template"] == "machine" and machine.unknown_names(shot):
            problems.append({"shot": index, "code": "unknown_part"})
            continue
        if "media" in spec and any(media_path(_media_for(shot, shape)) is None for shape in shapes):
            problems.append({"shot": index, "code": "no_media"})
            continue
        for frame in frames:
            ok, _reason = plan_module.fits(shot, frame, look)
            if not ok:
                problems.append({"shot": index, "code": "too_long"})
                break
    return problems


def _cannot_render(problems: Sequence[Dict], run_id: str) -> str:
    """Why a kept plan is not rendered, from ``review``'s findings, for a chat reply or a terminal."""
    shots = sum(p["shot"] is not None for p in problems)
    parts = [f"{shots} shot(s) that cannot render as written"] if shots else []
    parts += ["a banner that cannot be drawn"] if shots < len(problems) else []
    return f"The plan has {' and '.join(parts)}; open /varkvid?run={run_id} to fix this."


def _say_as(planned: Dict) -> Dict[str, str]:
    """How the plan's names sound, by how they are written; anything else a plan carries there is dropped."""
    names = planned.get("say_as")
    if not isinstance(names, dict):
        return {}
    pairs = ((" ".join(str(name).split()), " ".join(said.split()))
             for name, said in list(names.items())[:MAX_NAMES] if isinstance(said, str))
    return {name[:80]: said[:160] for name, said in pairs if name and said}


def _media_for(holder: Dict, shape: str) -> Optional[str]:
    """The stored file a shot or banner shows in ``shape``: its own for tall when it has one, else the one for both."""
    first, other = ("media_tall", "media") if shape == "tall" else ("media", "media_tall")
    return holder.get(first) or holder.get(other)


def _banner(planned: Dict, shape: str) -> Dict:
    """The plan's banner for ``shape`` as ``style.with_banner`` takes it; a path sent with a plan is never used."""
    banner = planned.get("banner")
    if not isinstance(banner, dict):
        return {}
    named = _media_for(banner, shape)
    if named:
        # A file no longer here stays named, so the banner is reported missing and not left out.
        return {"image": str(media_path(named) or data_root() / "media" / Path(str(named)).name)}
    return {side: banner.get(side) for side in ("left", "right")}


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
    """A new, empty run folder named for the time and ``title``, made on disk so it is the caller's."""
    slug = _SLUG.sub("-", title.lower()).strip("-")[:40] or "video"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    outputs_root().mkdir(parents=True, exist_ok=True)
    for n in range(1, 100):
        folder = outputs_root() / (f"{stamp}-{slug}" if n == 1 else f"{stamp}-{slug}-{n}")
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            continue
    raise RuntimeError("No free VarkVid run folder name")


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
        planned = json.loads((folder.parent / "plan.json").read_text(encoding="utf-8"))
        shots = planned["shots"]
        path.write_bytes(preview(shots[0], planned.get("look"), shape, 0, len(shots), planned.get("banner")))
    except Exception as e:  # noqa: BLE001 - a video with no poster still plays
        logger.info("VarkVid poster not drawn for %s: %s", run_id, e)
        return None
    return path


SHEET_KINDS = ("plan", "video")


def _plan_digest(planned: Dict) -> str:
    """Changes whenever anything a plan sheet draws changes."""
    import hashlib
    from backend.services.varkvid.sheet import VERSION
    drawn = {k: planned.get(k) for k in ("title", "look", "shots", "estimated_seconds", "banner")}
    drawn["sheet_version"] = VERSION
    return hashlib.sha1(json.dumps(drawn, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:12]


def _write_atomic(path: Path, data: bytes) -> None:
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}")
    temp.write_bytes(data)
    os.replace(temp, path)


def sheet(run_id: str, shape: Optional[str] = None, kind: Optional[str] = None) -> Optional[Tuple[Path, str, str]]:
    """A run's contact sheet as ``(JPEG path, kind, shape)``, drawn once and kept in the run folder.

    ``kind`` "plan" draws every planned shot; "video" samples the finished video of
    ``shape``. Left out, it is the video when that shape is rendered, else the plan.
    ``shape`` left out is the first rendered shape, else the first one asked for.
    A plan sheet is named for its plan's digest, so an edited plan draws a new one;
    a frame sheet older than its video is drawn again. None when there is no such
    run, or a video sheet is asked of a shape with no video.
    """
    from backend.services.varkvid import sheet as sheets

    try:
        folder, planned = _load_run(run_id)
    except LookupError:
        return None
    rendered = [s for s in render.SHAPES if (folder / s / "video.mp4").is_file()]
    if shape not in render.SHAPES:
        asked = [s for s in (planned.get("asked") or {}).get("shapes") or [] if s in render.SHAPES]
        shape = (rendered or asked or ["wide"])[0]
    if kind not in SHEET_KINDS:
        kind = "video" if shape in rendered else "plan"
    if kind == "video":
        video = folder / shape / "video.mp4"
        if not video.is_file():
            return None
        path = folder / shape / f"frames-v{sheets.VERSION}.jpg"
        if path.is_file() and path.stat().st_mtime >= video.stat().st_mtime:
            return path, kind, shape
        picture = sheets.video_sheet(video, shape, str(planned.get("title") or ""), len(planned.get("shots") or []))
        for old in (folder / shape).glob("frames-v*.jpg"):
            old.unlink(missing_ok=True)
        _write_atomic(path, sheets.encode(picture))
        return path, kind, shape
    path = folder / f"sheet-{shape}-{_plan_digest(planned)}.jpg"
    if path.is_file():
        return path, kind, shape
    try:
        drawn = _with_media(planned, shape)
    except (KeyError, TypeError):
        # A hand-edited shot without a template; its tile says it cannot be drawn.
        drawn = planned
    picture = sheets.plan_sheet(drawn, shape)
    for old in folder.glob(f"sheet-{shape}-*.jpg"):
        old.unlink(missing_ok=True)
    _write_atomic(path, sheets.encode(picture))
    return path, kind, shape


def run_info(run_id: str) -> Optional[Dict]:
    """A run as the page lists it, a plan not yet rendered included (its ``shapes`` is empty)."""
    folder = outputs_root() / Path(str(run_id)).name
    return _describe(folder) if run_id and folder.is_dir() else None


def _load_run(run_id: str) -> Tuple[Path, Dict]:
    """A run's folder and plan. Raises LookupError when there is no such run."""
    folder = outputs_root() / Path(str(run_id or "")).name
    try:
        planned = json.loads((folder / "plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise LookupError(f"No VarkVid run {run_id}. guaardvark varkvid list, or the VarkVid page, shows them.")
    if not isinstance(planned, dict) or not isinstance(planned.get("shots"), list):
        raise LookupError(f"VarkVid run {run_id} has no plan.")
    return folder, planned


def _rendered(folder: Path) -> bool:
    return any((folder / shape / "video.mp4").exists() for shape in render.SHAPES)


def save_plan(run_id: str, changed: Dict) -> Dict:
    """Keep a person's edit of a plan that has not been rendered: its title, summary, shots, banner and names.

    Raises LookupError for no such run and ValueError for an edit that is not a plan.
    Returns the run as run_info gives it.
    """
    folder, planned = _load_run(run_id)
    if _rendered(folder):
        raise ValueError("That run is already rendered; revise it to make a new plan.")
    shots = changed.get("shots") if isinstance(changed, dict) else None
    if not isinstance(shots, list) or not shots or not all(isinstance(s, dict) for s in shots):
        raise ValueError("The plan needs a list of shots.")
    planned = {**planned, "shots": shots[:plan_module.MAX_SHOTS],
               "title": str(changed.get("title") or planned.get("title") or "")[:120],
               "summary": str(changed.get("summary") or planned.get("summary") or "")}
    planned.update({key: changed[key] for key in KEPT_WITH_PLAN if key in changed})
    planned["estimated_seconds"] = round(plan_module.estimated_seconds(planned["shots"]))
    _keep_plan(folder, planned)
    return _describe(folder) or {}


# What a person sets for the whole video; the planner neither writes nor changes it.
KEPT_WITH_PLAN = ("banner", "say_as")


def _keep_plan(folder: Path, planned: Dict) -> None:
    (folder / "plan.json").write_text(json.dumps(planned, indent=2, ensure_ascii=False), encoding="utf-8")


def _discard(folder: Optional[Path]) -> None:
    """Remove a run folder a failed plan left empty."""
    if folder is not None and not (folder / "plan.json").exists():
        shutil.rmtree(folder, ignore_errors=True)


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
    with _progress_lock:
        _job_progress[snapshot["job_id"]] = job_key
    return {**snapshot, "progress_key": job_key}


def _render_when_free(planned: Dict, shapes: Sequence[str], voice_id: Optional[str], engine: str,
                      track: Optional[str], job_key: str, title: str, folder: Optional[Path] = None) -> ToolResult:
    if _render_lock.locked():
        _set_progress(job_key, WAITING, 0.0)
    with _render_lock:
        # A stop pressed while this render waited for another one to finish.
        if _stop_asked(job_key):
            raise render.RenderStopped("Stopped")
        return _render_all(planned, shapes, voice_id, engine, track, job_key, title, folder)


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


def with_document(brief: str, facts: str, document: Optional[str]) -> Tuple[str, str, Optional[str], Optional[str]]:
    """The brief and facts with a library document's text in place: ``(brief, facts, name, error)``.

    With no brief the document is the brief (a script or notes to turn into a video);
    with one, the document joins the facts the video may draw on.
    """
    if not str(document or "").strip():
        return brief, facts, None, None
    from backend.tools.knowledge_tools import document_text
    text, name, error = document_text(document, max(writer.MAX_BRIEF_CHARS, writer.MAX_FACTS_CHARS))
    if error:
        return brief, facts, None, error
    if not brief.strip():
        return text, facts, name, None
    return brief, (f"{facts.strip()}\n\n{text}" if facts.strip() else text), name, None


def prepare(brief: str, *, facts: str = "", document: Optional[str] = None,
            seconds: Any = None) -> Tuple[Optional[Dict], Optional[Tuple[str, str]]]:
    """A make request read and checked the same way for every caller.

    Returns ``({brief, facts, seconds, document, seconds_auto}, None)``, or
    ``(None, (code, message))`` when it is refused. ``seconds`` of None or "auto"
    is chosen from the brief by plan.auto_seconds.
    """
    brief, facts, name, error = with_document(str(brief or "").strip(), str(facts or ""), document)
    if error:
        return None, ("NO_DOCUMENT", error)
    if name and len(brief) > writer.MAX_BRIEF_CHARS:
        return None, ("BRIEF_TOO_LONG", f"{name} is {len(brief):,} characters, over the brief's "
                                        f"{writer.MAX_BRIEF_CHARS:,}. Give a short brief and the document "
                                        "becomes the facts, or use a shorter document.")
    if name and len(facts) > writer.MAX_FACTS_CHARS:
        return None, ("FACTS_TOO_LONG", f"{name} with the facts comes to {len(facts):,} characters, over "
                                        f"{writer.MAX_FACTS_CHARS:,}. Use a shorter document.")
    auto = seconds in (None, "", "auto")
    if auto:
        seconds = plan_module.auto_seconds(brief)
    else:
        try:
            seconds = int(seconds)
        except (TypeError, ValueError):
            seconds = -1
        if seconds not in plan_module.LENGTHS:
            return None, ("BAD_LENGTH", f"seconds is auto or one of {', '.join(map(str, plan_module.LENGTHS))}.")
    refused = check_request(brief, facts=facts, seconds=seconds)
    if refused:
        return None, refused
    return {"brief": brief, "facts": facts, "seconds": seconds, "document": name, "seconds_auto": auto}, None


def render_blocker(voice_id: Optional[str] = None, track: Optional[str] = None) -> Optional[str]:
    """Why a render could not start here now, or None. Asked before a job that will render."""
    if not render.resolve_melt():
        return ("VarkVid renders with melt, which is not installed here. Install Shotcut or the melt "
                "package, or ask for the plan only.")
    if not any(voice.engines().values()):
        return ("No voice is available to read the script. Start Audio Foundry on the Plugins page, "
                "or install a Piper voice in Settings.")
    if track and track not in ("auto", "none") and track not in {t.id or t.path for t in tracks()}:
        return f"No music track {track}. Use auto, none, or a track id from GET /api/varkvid/status."
    gone = missing_saved_voices({}, voice_id)
    if gone:
        return "A saved voice is no longer available: " + ", ".join(gone)
    return None


def stop_job(job_id: str) -> bool:
    """Ask the render a job runs to stop. False when this process does not know the job."""
    with _progress_lock:
        key = _job_progress.get(job_id)
    if key is None:
        return False
    request_stop(key)
    return True


def _submit(tool: str, title: str, run, job_key: str, folder: Path) -> Dict:
    try:
        snapshot = tool_jobs.submit(tool, run, for_mcp=False, title=title, footer_type="production")
    except Exception:
        _discard(folder)
        raise
    with _progress_lock:
        _job_progress[snapshot["job_id"]] = job_key
    return {**snapshot, "progress_key": job_key, "run_id": folder.name}


def _review_text(run_id: str, planned: Dict) -> str:
    return "\n".join([
        f"Plan written for VarkVid run {run_id} ({len(planned['shots'])} shots, about "
        f"{planned['estimated_seconds']} s). Nothing is rendered yet.",
        _script(planned),
        f"Render it with render_varkvid(run_id=\"{run_id}\"), change it with revise_varkvid, "
        f"or edit it on the VarkVid page: /varkvid?run={run_id}",
    ])


def _plan_then(job_key: str, model: Optional[str], asked: Dict, folder: Path, *, review: bool,
               notes: str = "", previous: Optional[Dict] = None) -> ToolResult:
    """Write a plan into ``folder`` (kept on disk as the run), then render it unless it is for review."""
    _set_progress(job_key, PLANNING, 0.0)
    written = _write_plan(model, asked["brief"], seconds=asked["seconds"], shapes=asked["shapes"],
                          look=asked.get("look"), facts=asked["facts"], notes=notes, previous=previous)
    if not written.success:
        _discard(folder)
        return written
    planned = {**written.output, "asked": asked,
               **{key: previous[key] for key in KEPT_WITH_PLAN if previous and previous.get(key)}}
    meta: Dict[str, Any] = {"plan": planned, "progress_key": job_key, "run_id": folder.name,
                            "studio_url": f"/varkvid?run={folder.name}"}
    checks = [n for n in planned.get("notes") or [] if n.get("level") == "check"]
    meta["checks"] = checks
    if any(n.get("code") == "planner_fallback" for n in checks):
        # A plan built from the brief's own sentences is a stand-in for the page to edit, not a video.
        _discard(folder)
        reason = planned.get("planner", {}).get("error") or "the reply was not a usable plan"
        return ToolResult(False, error=f"The planner ({model}) did not write a plan: {reason}",
                          metadata={k: v for k, v in meta.items() if k not in ("run_id", "studio_url")})
    _keep_plan(folder, planned)
    if review:
        text = _review_text(folder.name, planned)
        if checks:
            text += f"\nFlagged for a check: {', '.join(sorted({str(n.get('code')) for n in checks}))}."
        return ToolResult(True, output=text, metadata={**meta, "review": True})
    return _render_kept(folder, planned, job_key, meta)


def _render_kept(folder: Path, planned: Dict, job_key: str, meta: Dict, fresh: bool = False) -> ToolResult:
    """Render a run's kept plan with the voice, music and shapes it was asked for.

    ``fresh`` marks a folder made for this render alone (a rendered run rendered again):
    a stopped render takes it away rather than leave a copy of the plan behind.
    """
    asked = planned.get("asked") or {}
    shapes = [s for s in asked.get("shapes") or ["wide"] if s in render.SHAPES] or ["wide"]
    voice_id = asked.get("voice") or None
    problems = review(planned, shapes)
    if problems:
        return ToolResult(False, error=_cannot_render(problems, folder.name),
                          metadata={**meta, "problems": problems})
    gone = missing_saved_voices(planned, voice_id)
    if gone:
        return ToolResult(False, error="A saved voice is no longer available: " + ", ".join(gone), metadata=meta)
    title = str(planned.get("title") or "Video")[:60]
    try:
        rendered = _render_when_free(planned, shapes, voice_id, engine_for(voice_id), asked.get("track"), job_key,
                                     title, folder)
    except render.RenderStopped:
        if fresh:
            shutil.rmtree(folder, ignore_errors=True)
        raise
    if not rendered.success:
        return ToolResult(False, error=rendered.error, metadata=meta)
    info = rendered.output or {}
    videos = {shape: entry["video"] for shape, entry in (info.get("shapes") or {}).items()}
    lines = [f"VarkVid '{info.get('title') or title}' rendered (run {folder.name})."]
    lines += [f"{shape}: {url}" for shape, url in videos.items()]
    lines.append(_script(planned))
    lines.append(f"It is on the VarkVid page (/varkvid?run={folder.name}), where its plan opens for changes.")
    return ToolResult(True, output="\n".join(lines),
                      metadata={**meta, **rendered.metadata, "plan": planned, "videos": videos,
                                "video_url": next(iter(videos.values()), None)})


def start_video(brief: str, *, seconds: int = 60, shapes: Sequence[str] = ("wide",), look: Optional[str] = None,
                facts: str = "", voice_id: Optional[str] = None, track: Optional[str] = None,
                review: bool = False, document: Optional[str] = None, seconds_auto: bool = False,
                tool: str = "generate_varkvid") -> Dict:
    """A brief to a video in one job: the planner writes the plan, kept as a run, which then renders as written.

    For callers with no plan card of their own (chat, MCP, the CLI, the night shift). With
    ``review`` the job stops once the plan is kept; render_run renders it and start_revision
    changes it. Every run is listed on the VarkVid page, where /varkvid?run=<id> opens its plan.
    The snapshot carries ``progress_key`` and ``run_id``. Raises ValueError when it is to
    render and cannot here (render_blocker).
    """
    blocked = None if review else render_blocker(voice_id, track)
    if blocked:
        raise ValueError(blocked)
    model = planner_model()
    job_key = uuid.uuid4().hex[:12]
    asked = {"brief": brief, "facts": facts, "seconds": seconds, "shapes": list(shapes), "look": look,
             "voice": voice_id, "track": track, "document": document, "seconds_auto": seconds_auto}
    folder = _run_folder(" ".join(brief.split()[:8]))
    return _submit(tool, "VarkVid: planning" if review else "VarkVid: writing and rendering",
                   lambda: _plan_then(job_key, model, asked, folder, review=review), job_key, folder)


def start_revision(run_id: str, instruction: str, *, review: bool = False, tool: str = "revise_varkvid") -> Dict:
    """A run's plan changed by an instruction, as the page's change note does, kept as a new run.

    Raises LookupError for no such run and ValueError when the change cannot be asked for.
    """
    instruction = str(instruction or "").strip()
    if not instruction:
        raise ValueError("Say what to change, e.g. \"make shot 2 shorter, warmer look\".")
    source, planned = _load_run(run_id)
    asked = dict(planned.get("asked") or {})
    if not str(asked.get("brief") or "").strip():
        raise ValueError(f"Run {run_id} does not keep the brief it was planned from. "
                         f"Open it on the VarkVid page (/varkvid?run={run_id}) to change it there.")
    asked.setdefault("facts", "")
    asked.setdefault("shapes", [s for s in render.SHAPES if (source / s / "video.mp4").exists()] or ["wide"])
    if asked.get("seconds") not in plan_module.LENGTHS:
        asked["seconds"] = next((n for n in plan_module.LENGTHS if n >= (planned.get("seconds") or 0)),
                                plan_module.DEFAULT_LENGTH)
    named = plan_module.length_in(instruction)
    if named:
        asked["seconds"] = named
        asked["seconds_auto"] = False
    refused = check_request(asked["brief"], facts=asked["facts"], notes=instruction, seconds=asked["seconds"],
                            previous=planned)
    if refused:
        raise ValueError(refused[1])
    blocked = None if review else render_blocker(asked.get("voice"), asked.get("track"))
    if blocked:
        raise ValueError(blocked)
    model = planner_model()
    job_key = uuid.uuid4().hex[:12]
    folder = _run_folder(str(planned.get("title") or "video"))
    return _submit(tool, "VarkVid: changing the plan" if review else "VarkVid: changing and rendering",
                   lambda: _plan_then(job_key, model, asked, folder, review=review, notes=instruction,
                                      previous=planned), job_key, folder)


def start_run_render(run_id: str, *, voice_id: Optional[str] = None, track: Optional[str] = None,
                     shapes: Optional[Sequence[str]] = None, tool: str = "render_varkvid") -> Dict:
    """Render a run's kept plan; what is passed here replaces what the plan was asked with.

    A run already rendered is rendered again as a new run, so the first video stays.
    Raises LookupError for no such run and ValueError when it cannot render.
    """
    folder, planned = _load_run(run_id)
    asked = dict(planned.get("asked") or {})
    if voice_id is not None:
        asked["voice"] = voice_id or None
    if track is not None:
        asked["track"] = track or None
    if shapes:
        asked["shapes"] = [s for s in dict.fromkeys(shapes) if s in render.SHAPES] or ["wide"]
    asked.setdefault("shapes", ["wide"])
    planned = {**planned, "asked": asked}
    shown = [s for s in asked["shapes"] if s in render.SHAPES] or ["wide"]
    problems = review(planned, shown)
    if problems:
        raise ValueError(_cannot_render(problems, folder.name))
    blocked = render_blocker(asked.get("voice"), asked.get("track"))
    if blocked:
        raise ValueError(blocked)
    fresh = _rendered(folder)
    if fresh:
        folder = _run_folder(str(planned.get("title") or "video"))
    job_key = uuid.uuid4().hex[:12]
    meta = {"progress_key": job_key, "run_id": folder.name, "studio_url": f"/varkvid?run={folder.name}"}
    title = str(planned.get("title") or "Video")[:60]
    return _submit(tool, f"VarkVid: {title}", lambda: _render_kept(folder, planned, job_key, meta, fresh),
                   job_key, folder)


def _render_all(planned: Dict, shapes: Sequence[str], voice_id: Optional[str], engine: str, track: Optional[str],
                job_key: str, title: str, folder: Optional[Path] = None) -> ToolResult:
    """Render every shape. ``folder`` is a run whose plan was kept for review; without one a new run is made."""
    kept = folder is not None
    folder = folder if kept else _run_folder(title)
    _keep_plan(folder, planned)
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
            result = render.render(_with_media(planned, shape), target, shape=shape, voice_id=voice_id, engine=engine,
                                   music_track=chosen, spoken=spoken, progress=report,
                                   stopped=lambda: _stop_asked(job_key))
        except (voice.VoiceUnavailable, render.RenderFailed) as e:
            for done_shape, video in finished:
                _register(video, folder.name, title, done_shape)
            return ToolResult(False, error=str(e))
        except render.RenderStopped:
            if kept:
                # The reviewed plan stays, so it can still be rendered.
                for done_shape in shapes:
                    shutil.rmtree(folder / done_shape, ignore_errors=True)
            else:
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


def _shot_with_media(shot: Dict, shape: str) -> Dict:
    """A picture or clip shot naming its stored file; a file path sent with the shot is never used."""
    shot = {k: v for k, v in shot.items() if k not in ("image", "video")}
    if shot["template"] in ("still", "clip", "machine"):
        found = media_path(_media_for(shot, shape))
        if found:
            shot["video" if shot["template"] == "clip" else "image"] = str(found)
    return shot


def _with_media(planned: Dict, shape: str) -> Dict:
    """The plan with each picture or clip id turned into the stored file ``shape`` shows, for the renderer."""
    return {**planned, "shots": [_shot_with_media(shot, shape) for shot in planned["shots"]], "cast": _cast(planned),
            "say_as": _say_as(planned), "banner": _banner(planned, shape)}


def preview(shot: Dict, look: Optional[str], shape: str, index: int, count: int,
            banner: Optional[Dict] = None) -> bytes:
    """A still of one shot, with its own picture or its clip's first frame behind the words and the banner over them."""
    return render.preview(_shot_with_media(shot, shape), look, shape, index, count,
                          _banner({"banner": banner}, shape))


def sample_line(narrations: Sequence[str], names: Sequence[str], speaker: Optional[str]) -> str:
    """The first thing ``speaker`` says in the plan (None is the narrator), about a sentence or two, or ""."""
    for narration in narrations:
        for said, who in voice.parts(narration, {name: name for name in names}):
            if who == speaker:
                line = ""
                for sentence in voice.sentences(said):
                    line = f"{line} {sentence}".strip()
                    if len(line) >= SAMPLE_ENOUGH_CHARS:
                        break
                return line
    return ""


def hear(narration: str, *, voice_id: Optional[str], cast: Optional[Dict[str, str]] = None,
         say_as: Optional[Dict[str, str]] = None) -> bytes:
    """A narration read the way a render reads it, as a WAV; nothing is kept.

    Raises ``voice.VoiceUnavailable`` with the reason when it cannot be read.
    """
    with tempfile.TemporaryDirectory(prefix="varkvid-voice-") as folder:
        row = voice.speak([narration], Path(folder), voice=voice_id, engine=engine_for(voice_id), cast=cast,
                          say_as=_say_as({"say_as": say_as}))[0]
        if not row:
            raise ValueError("There is nothing to read.")
        pieces: List[np.ndarray] = []
        for spoken, following in zip(row, [*row[1:], None]):
            pieces.append(soundfile.read(spoken.path, dtype="int16", always_2d=True)[0])
            if following is not None:
                gap = render.SPEAKER_GAP_S if following.voice != spoken.voice else render.SENTENCE_GAP_S
                pieces.append(np.zeros((int(gap * voice.SAMPLE_RATE), pieces[0].shape[1]), dtype=np.int16))
        out = io.BytesIO()
        soundfile.write(out, np.concatenate(pieces), voice.SAMPLE_RATE, format="WAV", subtype="PCM_16")
    return out.getvalue()


def _voice_like(wanted: Optional[Dict]) -> Tuple[Optional[str], bool]:
    """``(voice id, exact)`` for the voice a package asks for: a named one that is here, else the nearest, else None."""
    wanted = wanted if isinstance(wanted, dict) else {}
    groups = _kokoro_groups() if voice.engines()["kokoro"] else []
    here = {v["id"] for g in groups for v in g["voices"]} | {p.name.replace(".onnx", "") for p in voice.piper_models()}
    for name in wanted.get("prefer") or []:
        name = name.split(":", 1)[1] if name.startswith(("kokoro:", "piper:")) else name
        if name in here:
            return name, True
    words = set(re.findall(r"[a-z]+", str(wanted.get("like") or "").lower()))
    man, woman = words & {"male", "man", "mans"}, words & {"female", "woman", "womans", "lady"}
    if man or woman:
        accent = "british" if words & {"british", "english", "uk"} else "american"
        fitting = [g for g in groups if g["voices"] and re.search(r"\bfemale\b" if woman else r"\bmale\b", g["label"].lower())]
        nearest = next((g for g in fitting if accent in g["label"].lower()), fitting[0] if fitting else None)
        if nearest:
            return nearest["voices"][0]["id"], False
    return None, not wanted


def open_package(source) -> Dict:
    """A video package as the page and the terminal use it: ``plan``, or ``brief`` for one that only holds a prompt.

    Every file is checked before any is kept. Raises package.PackageRefused with the reason.
    """
    with package.scratch(data_root() / "tmp") as made:
        folder = Path(made)
        doc = package.unpack(source, folder)
        shapes = list(doc.get("shapes") or ["wide"])
        look = design.look_id(doc.get("style"))
        seconds = min(plan_module.LENGTHS, key=lambda n: abs(n - (doc.get("seconds") or plan_module.DEFAULT_LENGTH)))
        asked = {"brief": doc.get("prompt") or "", "facts": doc.get("facts") or "", "seconds": seconds,
                 "shapes": shapes, "look": look, "voice": None, "track": None}
        notes: List[Dict] = []

        def note(code: str, value: Optional[str] = None) -> None:
            notes.append({"level": "check", "code": code, "shot": None, **({"value": value} if value else {})})

        if doc.get("style") and look is None:
            note("package_style", doc["style"])
        asked["voice"], exact = _voice_like(doc.get("voice"))
        if not exact:
            note("package_voice", str((doc.get("voice") or {}).get("like") or ", ".join((doc.get("voice") or {}).get("prefer") or [])))
        credits = [f"{a['file'].split('/')[-1]}: " + ", ".join(filter(None, (a.get("credit"), a.get("license"))))
                   for a in doc.get("assets") or [] if a.get("credit") or a.get("license")]
        if credits:
            note("package_credits", "; ".join(credits)[:600])
        if not doc.get("shots"):
            if doc.get("assets"):
                note("package_pictures", str(len(doc["assets"])))
            return {"title": doc["title"], "brief": asked, "notes": notes}

        planned = package.to_plan(doc, folder, lambda path: add_media(path.name, lambda to: shutil.copyfile(path, to)))
        if doc.get("music") == "none":
            asked["track"] = "none"
        elif doc.get("music") not in (None, "auto"):
            asked["track"] = _keep_track(folder / doc["music"], doc["title"])
    mood = next((m for m, (style_id, _music) in plan_module.MOODS.items() if style_id == look), next(iter(plan_module.MOODS)))
    if doc.get("cast"):
        chosen = {name: _voice_like(who)[0] for name, who in doc["cast"].items()}
        planned["cast"] = _cast_voices(list(chosen), {k: v for k, v in chosen.items() if v})
    planned.update(look=look or plan_module.MOODS[mood][0], mood=mood, music=plan_module.MOODS[mood][1], seconds=seconds,
                   asked=asked, notes=notes, estimated_seconds=round(plan_module.estimated_seconds(planned["shots"])))
    planned["estimate"] = estimate(planned["estimated_seconds"], shapes)
    return {"title": planned["title"], "plan": planned, "shapes": shapes, "voice": asked["voice"], "track": asked["track"],
            "problems": review(planned, shapes)}


def _keep_track(path: Path, title: str) -> str:
    """Keep a package's music among the person's own tracks, named for the video and never over one of theirs."""
    folder = data_root() / "music" / "own"
    stem = re.sub(r"[^\w\- ]", "", title).strip()[:60] or path.stem
    name, n = f"{stem}{path.suffix.lower()}", 1
    while (folder / name).exists() and (folder / name).read_bytes() != path.read_bytes():
        n += 1
        name = f"{stem} {n}{path.suffix.lower()}"
    return add_track(name, lambda to: shutil.copyfile(path, to))["id"]


def keep_package(source) -> Dict:
    """A package kept as a run ready to render, for callers without the plan card."""
    opened = open_package(source)
    if "plan" not in opened:
        raise package.PackageRefused("This package only holds a prompt. Use it as the brief: guaardvark varkvid make.")
    folder = _run_folder(opened["title"])
    _keep_plan(folder, opened["plan"])
    return {**(_describe(folder) or {}), "problems": opened["problems"]}


def write_package(planned: Dict, target: Path, *, shapes: Optional[Sequence[str]] = None,
                  voice_id: Optional[str] = None, track: Optional[str] = None) -> str:
    """Write a plan with its pictures, clips and own music as a package; returns the name to save it under."""
    from backend.config import GUAARDVARK_ROOT
    if not isinstance(planned.get("shots"), list) or not planned["shots"]:
        raise ValueError("There is no plan to save.")
    asked = planned.get("asked") or {}
    chosen = track or asked.get("track") or "auto"
    own = next((t.path for t in tracks() if t.mood == "own" and (t.id or t.path) == chosen), None)
    wanted = [s for s in (shapes or asked.get("shapes") or ["wide"]) if s in render.SHAPES] or ["wide"]
    version = Path(GUAARDVARK_ROOT) / "VERSION"
    made_with = f"Guaardvark {version.read_text(encoding='utf-8').strip()}" if version.is_file() else "Guaardvark"
    package.write(planned, target, shapes=wanted, voice_id=voice_id or asked.get("voice"), cast=_cast(planned),
                  say_as=_say_as(planned), music=own or ("none" if chosen == "none" else "auto"), find=media_path,
                  made_with=made_with)
    return package.file_name(str(planned.get("title") or ""))


def write_run_package(run_id: str, target: Path) -> str:
    folder, planned = _load_run(run_id)
    return write_package(planned, target, shapes=[s for s in render.SHAPES if (folder / s / "video.mp4").is_file()] or None)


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
