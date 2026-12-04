"""Long shots: one unbroken camera move longer than a single clip.

A video model renders a few seconds at a time (Wan 2.2 14B: 81 frames at
16 fps, about 5 s). A long shot is built as a chain of first/last-frame clips:
keyframe K0 opens segment 0, K1 ends it and opens segment 1, and so on, so
neighbouring segments meet on the same picture and the join needs no cut.

Stages, each started on its own so a person can look before the GPU is spent:

1. plan       the choreographer (a local chat model) turns a brief into one
              camera move, a keyframe description every segment length, an
              edit instruction from each keyframe to the next, and the motion
              of each segment.
2. keyframes  K0 is rendered on a stills model (or supplied); each later
              keyframe is an instruction edit of the one before, so the world
              carries over, or a fresh render when its plan row says so.
3. segments   one first/last-frame clip per neighbouring pair of keyframes.
4. join       the clips are joined without repeating the shared frame
              (optionally blended across a few frames), and every seam is
              measured against the motion around it.

A project lives in one folder under OUTPUT_DIR/long_shots/<id>/ with its
state in project.json; there is no database table.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

SEGMENT_MODEL = "wan22-14b-i2v"
KEYFRAME_MODEL = "moss-image"
# "moss" (MOSS-Image Edit) or "qwen" (Qwen-Image-Edit 2509).
EDIT_ENGINE = "moss"
# HD canvas a 16 GB card rendered cleanly for flf2v on this model
# (1280x736, 81 frames, Lightning, 2026-10-17).
DEFAULT_CANVAS = (1280, 736)
# Keyframe canvas: the MOSS-Image settings the Tree of Faces stills were made at.
DEFAULT_KEYFRAME_CANVAS = (1344, 768)
MAX_DURATION_S = 120.0
MIN_DURATION_S = 4.0

# A seam whose frame-to-frame change is this many times the median change
# around it is flagged. Provisional: chosen before any long shot was rendered,
# to be set from the first measured joins.
SEAM_FLAG_RATIO = 3.0
SEAM_WINDOW = 8

STAGES = ("plan", "keyframes", "segments", "join")
# How long a stage marked running is trusted before it is treated as dead.
STAGE_TTL_S = {"plan": 900, "keyframes": 3 * 3600, "segments": 12 * 3600, "join": 1800}


class LongShotError(RuntimeError):
    pass


# ── storage ──────────────────────────────────────────────────────────────

def root_dir() -> Path:
    from backend.config import OUTPUT_DIR
    d = Path(OUTPUT_DIR) / "long_shots"
    d.mkdir(parents=True, exist_ok=True)
    return d


def project_dir(project_id: str) -> Path:
    if not re.fullmatch(r"ls_[0-9a-f]{12}", project_id or ""):
        raise LongShotError("unknown long shot")
    return root_dir() / project_id


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load(project_id: str) -> Dict[str, Any]:
    path = project_dir(project_id) / "project.json"
    if not path.exists():
        raise LongShotError("unknown long shot")
    return json.loads(path.read_text())


def save(project: Dict[str, Any]) -> Dict[str, Any]:
    project["updated_at"] = _now()
    d = project_dir(project["id"])
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "project.json.tmp"
    tmp.write_text(json.dumps(project, indent=2))
    os.replace(tmp, d / "project.json")
    return project


def list_projects(limit: int = 50) -> List[Dict[str, Any]]:
    out = []
    for p in sorted(root_dir().glob("ls_*/project.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]:
        try:
            data = json.loads(p.read_text())
        except Exception:  # noqa: BLE001 — a damaged file is skipped, not fatal
            continue
        out.append({k: data.get(k) for k in ("id", "title", "brief", "duration_s", "status", "stage",
                                            "created_at", "updated_at", "final_path")})
    return out


# ── segment arithmetic ───────────────────────────────────────────────────

def segment_layout(duration_s: float, model: str = SEGMENT_MODEL) -> Dict[str, Any]:
    """How many segments a shot of ``duration_s`` takes on ``model``.

    Each segment is the model's longest clip. Neighbours share a frame, so
    ``n`` segments of ``f`` frames make ``n * (f - 1) + 1`` frames."""
    from backend.services.video_model_registry import model_capabilities
    caps = model_capabilities(model)
    frames = int(caps.get("max_frames") or 81)
    fps = int(caps.get("native_fps") or 16)
    step_s = (frames - 1) / fps
    duration_s = max(MIN_DURATION_S, min(MAX_DURATION_S, float(duration_s)))
    n = max(1, math.ceil(round(duration_s / step_s, 3)))
    return {
        "segments": n,
        "keyframes": n + 1,
        "frames_per_segment": frames,
        "fps": fps,
        "segment_s": round(step_s, 3),
        "total_frames": n * (frames - 1) + 1,
        "total_s": round((n * (frames - 1) + 1) / fps, 2),
    }


# ── choreographer ────────────────────────────────────────────────────────

CHOREOGRAPHER_SYSTEM = """You are the choreographer for ONE continuous, unbroken film shot. There are no cuts.
A video model will animate the shot a few seconds at a time, between keyframes you describe.
Neighbouring keyframes are joined by the model, so each keyframe must be reachable from the one
before it by the camera move and the action alone, in the seconds between them.

Rules:
- One camera move for the whole shot, at one steady speed (for example a slow push forward, a slow
  crane up, a slow orbit left). Name it once in "camera". Never cut, never jump, never change lens.
- The world, light, palette, weather and art style stay the same in every keyframe. Put them in "look".
- Each keyframe "frame" describes the picture at that moment, in one or two plain sentences, as a
  still image prompt: subject, where it sits in the frame, how big, what is around it. Describe the
  picture, not the camera ("A dead forest seen from low among the trunks...", not "The camera is...").
  Write each frame complete on its own; do not say "same as before".
- Anything the camera reaches later must already be in the earlier keyframes: small in the distance,
  or partly hidden behind something nearer. A keyframe never shows a large thing that was not in the
  one before it. New things arrive by getting closer, coming out from behind something, or moving in.
- Between neighbouring keyframes the change must be modest: what the camera move covers in the
  segment's seconds, plus small action. Big reveals are spread across several keyframes.
- Each keyframe after the first also gets "edit": an instruction for an image editor that turns the
  previous keyframe into this one, naming everything that grows, appears or leaves. Start with what changes (for example "Move the viewpoint closer
  so the tree fills the left half of the frame; the faces on the lowest branch are now visible")
  and end with "Keep everything else the same."
- Each segment gets "motion": what moves during that segment, camera first, in the present tense,
  one or two sentences (for example "The camera keeps gliding forward through the fog; the
  branches sway slightly and one face slowly opens its eyes."). Use the same camera wording in
  every segment so the speed carries across the joins.
- Write only what is seen. No sound, no text on screen, no story narration.

Answer with JSON only:
{"title": "...", "camera": "...", "look": "...",
 "keyframes": [{"t": 0, "frame": "...", "edit": null}, {"t": 5.0, "frame": "...", "edit": "..."}],
 "segments": [{"motion": "..."}]}"""


def _choreographer_user(brief: str, layout: Dict[str, Any], style: Optional[str],
                        start_caption: Optional[str]) -> str:
    times = [round(i * layout["segment_s"], 2) for i in range(layout["keyframes"])]
    lines = [
        f"Brief: {brief.strip()}",
        f"Length: {layout['total_s']} seconds, one continuous shot.",
        f"Keyframes: exactly {layout['keyframes']}, at t = {', '.join(str(t) for t in times)} seconds.",
        f"Segments: exactly {layout['segments']}, each {layout['segment_s']} seconds, keyframe i to keyframe i+1.",
    ]
    if style:
        lines.append(f"Look the person asked for: {style.strip()}")
    if start_caption:
        lines.append(f"The shot must open on this existing picture (keyframe 0 describes it): {start_caption.strip()}")
    return "\n".join(lines)


def _chat_json(model: str, system: str, user: str) -> str:
    import ollama
    from backend.utils.ollama_resource_manager import think_payload
    last = None
    for attempt in range(3):
        try:
            resp = ollama.chat(
                model=model, format="json",
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                options={"temperature": 0.6, "num_ctx": 8192, "num_predict": 4096},
                **think_payload(model),
            )
            return resp["message"]["content"]
        except Exception as e:  # noqa: BLE001 — connection refused while Ollama starts
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise LongShotError(f"the chat model did not answer: {last}")


def _validate_plan(data: Any, layout: Dict[str, Any]) -> List[str]:
    problems = []
    if not isinstance(data, dict):
        return ["the answer is not a JSON object"]
    kfs, segs = data.get("keyframes"), data.get("segments")
    if not isinstance(kfs, list) or len(kfs) != layout["keyframes"]:
        problems.append(f"keyframes must be a list of exactly {layout['keyframes']}, got "
                        f"{len(kfs) if isinstance(kfs, list) else 'none'}")
    if not isinstance(segs, list) or len(segs) != layout["segments"]:
        problems.append(f"segments must be a list of exactly {layout['segments']}, got "
                        f"{len(segs) if isinstance(segs, list) else 'none'}")
    for i, k in enumerate(kfs if isinstance(kfs, list) else []):
        if not isinstance(k, dict) or not str(k.get("frame") or "").strip():
            problems.append(f"keyframe {i} has no frame description")
        elif i > 0 and not str(k.get("edit") or "").strip():
            problems.append(f"keyframe {i} has no edit instruction")
    for i, s in enumerate(segs if isinstance(segs, list) else []):
        if not isinstance(s, dict) or not str(s.get("motion") or "").strip():
            problems.append(f"segment {i} has no motion")
    if not str(data.get("camera") or "").strip():
        problems.append("camera is empty")
    return problems


CONTINUITY_SYSTEM = """You check the keyframes of ONE continuous camera shot for continuity, like a script
supervisor. The camera never cuts, so a keyframe can only show what the keyframe before it already
showed, seen closer or from a little further along the move. Fix the plan:

1. Make a list of every important thing in the LAST keyframe and in the middle keyframes.
2. Each of them must already be present in keyframe 0: tiny in the far distance, seen between nearer
   things, or partly hidden. If keyframe 0 does not show it, rewrite keyframe 0 (and the keyframes up to
   where it was first mentioned) so it is there, small and far away, and grows steadily keyframe by keyframe.
3. Things may also enter by moving into frame (a bird flying in) when the motion of the segment says so.
4. Rewrite every "frame" as a picture description for an image generator. Never write "the camera".
5. Rewrite each "edit" so it names what grows, what comes into view from behind something, and what
   leaves the frame, and ends with "Keep everything else the same."
6. Keep the same number of keyframes and segments, the same camera, and the same look.

Answer with the corrected plan as JSON only, in the same shape you were given."""


def _continuity_pass(chat_model: str, data: Dict[str, Any], layout: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """One review of a valid plan for things that appear from nowhere. Returns
    the corrected plan, or None when the review is unusable (the draft stands)."""
    raw = _chat_json(chat_model, CONTINUITY_SYSTEM, json.dumps(data, indent=1))
    try:
        fixed = json.loads(raw)
    except ValueError:
        return None
    if _validate_plan(fixed, layout):
        return None
    return fixed


def choreograph(brief: str, layout: Dict[str, Any], *, style: Optional[str] = None,
                start_caption: Optional[str] = None, model: Optional[str] = None) -> Dict[str, Any]:
    """Ask a local chat model for the shot plan; one corrective retry, then an honest error."""
    from backend.services.music_video_director import _director_candidates
    chat_model = _director_candidates(model)[0]
    user = _choreographer_user(brief, layout, style, start_caption)
    raw = _chat_json(chat_model, CHOREOGRAPHER_SYSTEM, user)
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    problems = _validate_plan(data, layout)
    if problems:
        logger.info("long shot choreographer retry (%s): %s", chat_model, "; ".join(problems))
        fix = (user + "\n\nYour previous answer had these problems: " + "; ".join(problems)
               + ". Answer again with the full JSON, fixing them.")
        raw = _chat_json(chat_model, CHOREOGRAPHER_SYSTEM, fix)
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        problems = _validate_plan(data, layout)
        if problems:
            raise LongShotError(f"the choreographer ({chat_model}) returned an unusable plan: {'; '.join(problems)}")
    reviewed = _continuity_pass(chat_model, data, layout)
    if reviewed is None:
        logger.info("long shot continuity review unusable; keeping the draft plan")
    else:
        data = reviewed
    times = [round(i * layout["segment_s"], 2) for i in range(layout["keyframes"])]
    return {
        "chat_model": chat_model,
        "continuity_reviewed": reviewed is not None,
        "title": str(data.get("title") or "").strip()[:120],
        "camera": str(data["camera"]).strip(),
        "look": str(data.get("look") or style or "").strip(),
        "keyframes": [
            {
                "index": i, "t": times[i],
                "frame": str(k["frame"]).strip(),
                "edit": (str(k.get("edit")).strip() if i > 0 and k.get("edit") else None),
                # edit: from the previous keyframe; render: fresh still; file: supplied picture
                "source": "edit" if i > 0 else "render",
                "path": None, "status": "pending", "error": None,
            }
            for i, k in enumerate(data["keyframes"])
        ],
        "segments": [
            {"index": i, "motion": str(s["motion"]).strip(), "path": None, "status": "pending",
             "error": None, "seed": None, "render_s": None}
            for i, s in enumerate(data["segments"])
        ],
    }


# ── project lifecycle ────────────────────────────────────────────────────

def default_settings() -> Dict[str, Any]:
    return {
        "segment_model": SEGMENT_MODEL,
        # "lightx2v-4" (Lightning) or "standard"; Lightning falls back to
        # standard when its LoRAs are not installed.
        "speed_profile": "lightx2v-4",
        "width": DEFAULT_CANVAS[0],
        "height": DEFAULT_CANVAS[1],
        "interpolation_multiplier": 2,
        "keyframe_model": KEYFRAME_MODEL,
        "keyframe_width": DEFAULT_KEYFRAME_CANVAS[0],
        "keyframe_height": DEFAULT_KEYFRAME_CANVAS[1],
        "edit_engine": EDIT_ENGINE,
        # How the take is made (ENGINES): single_pass samples the whole take at
        # once in overlapping context windows with every keyframe pinned;
        # handoff renders segment by segment, each starting on the last
        # handoff_frames of the one before; chain renders segments between
        # keyframes only. Not yet chosen by measurement.
        "engine": "single_pass",
        "handoff_frames": 9,
        # Context-window overrides for single_pass; the model's declared
        # long_take window otherwise.
        "window": None,
        # One seed for every segment unless a segment row carries its own.
        "seed": None,
        "blend_frames": 0,
    }


def create(brief: str, duration_s: float, *, style: Optional[str] = None,
           start_image: Optional[str] = None, settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    brief = (brief or "").strip()
    if not brief:
        raise LongShotError("a brief is required")
    s = default_settings()
    for k, v in (settings or {}).items():
        if k in s and v is not None:
            s[k] = v
    if s["seed"] is None:
        s["seed"] = int.from_bytes(os.urandom(4), "big") & 0x7FFFFFFF
    layout = segment_layout(duration_s, s["segment_model"])
    pid = "ls_" + uuid.uuid4().hex[:12]
    d = project_dir(pid)
    (d / "keyframes").mkdir(parents=True, exist_ok=True)
    (d / "segments").mkdir(parents=True, exist_ok=True)
    start = None
    if start_image:
        src = Path(start_image)
        if not src.is_file():
            raise LongShotError(f"start image not found: {src.name}")
        start = str(d / "keyframes" / f"start{src.suffix.lower() or '.png'}")
        shutil.copyfile(src, start)
    project = {
        "id": pid, "created_at": _now(), "updated_at": _now(),
        "brief": brief, "style": style, "duration_s": float(duration_s),
        "start_image": start, "layout": layout, "settings": s,
        "status": "new", "stage": None, "stage_started_at": None, "error": None,
        "plan": None, "final_path": None, "seams": None, "title": None,
    }
    return save(project)


def _begin(project: Dict[str, Any], stage: str) -> None:
    running = project.get("status") == "running"
    started = project.get("stage_started_at") or 0
    if running and (time.time() - float(started)) < STAGE_TTL_S.get(project.get("stage") or "", 3600):
        raise LongShotError(f"the {project['stage']} stage is still running")
    project.update(status="running", stage=stage, stage_started_at=time.time(), error=None)
    save(project)


def _end(project: Dict[str, Any], *, error: Optional[str] = None, status: Optional[str] = None) -> None:
    project["status"] = "failed" if error else (status or "ready")
    project["error"] = error
    project["stage_started_at"] = None
    save(project)


def mark_running(project_id: str, stage: str) -> Dict[str, Any]:
    """Claim a stage before its task is dispatched, so a second click is refused."""
    if stage not in STAGES:
        raise LongShotError(f"unknown stage {stage}")
    p = load(project_id)
    if stage != "plan" and not p.get("plan"):
        raise LongShotError("plan the shot first")
    _begin(p, stage)
    return p


def release(project_id: str, error: str) -> None:
    """Undo mark_running when the task could not be dispatched."""
    p = load(project_id)
    _end(p, error=error)


def _caption(path: str) -> Optional[str]:
    try:
        from backend.services.batch_video_generator import _caption_image_for_i2v
        return _caption_image_for_i2v(path) or None
    except Exception as e:  # noqa: BLE001 — the plan still works without it
        logger.info("long shot: start image caption failed: %s", e)
        return None


def run_plan(project_id: str) -> Dict[str, Any]:
    p = load(project_id)
    if p.get("status") != "running" or p.get("stage") != "plan":
        _begin(p, "plan")
    try:
        caption = _caption(p["start_image"]) if p.get("start_image") else None
        plan = choreograph(p["brief"], p["layout"], style=p.get("style"), start_caption=caption)
        if p.get("start_image"):
            plan["keyframes"][0].update(source="file", path=p["start_image"], status="done")
            plan["start_caption"] = caption
        p["plan"] = plan
        p["title"] = plan.get("title") or p["brief"][:60]
        p["final_path"], p["seams"] = None, None
        _end(p, status="planned")
    except Exception as e:  # noqa: BLE001
        logger.exception("long shot %s: plan failed", project_id)
        _end(p, error=str(e))
    return p


def update_plan(project_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    """Change plan text or keyframe sources. A changed keyframe goes back to
    pending with the segments on both sides of it; a changed motion sends only
    its own segment back."""
    p = load(project_id)
    if p.get("status") == "running":
        raise LongShotError(f"the {p.get('stage')} stage is running")
    plan = p.get("plan") or {}
    if not plan:
        raise LongShotError("plan the shot first")
    stale_kf, stale_seg = set(), set()
    for key in ("camera", "look", "title"):
        if key in patch and isinstance(patch[key], str):
            plan[key] = patch[key].strip()
    if "camera" in patch or "look" in patch:
        stale_seg.update(range(len(plan["segments"])))
    for row in patch.get("keyframes") or []:
        i = int(row.get("index", -1))
        if not 0 <= i < len(plan["keyframes"]):
            raise LongShotError(f"no keyframe {i}")
        k = plan["keyframes"][i]
        for key in ("frame", "edit"):
            if key in row and isinstance(row[key], str):
                k[key] = row[key].strip()
        if row.get("source") in ("edit", "render", "file"):
            if row["source"] == "edit" and i == 0:
                raise LongShotError("the first keyframe has nothing to edit from")
            k["source"] = row["source"]
        if row.get("path"):
            src = Path(row["path"])
            if not src.is_file():
                raise LongShotError(f"keyframe {i}: file not found")
            dst = project_dir(p["id"]) / "keyframes" / f"k{i:02d}_file{src.suffix.lower() or '.png'}"
            shutil.copyfile(src, dst)
            k.update(source="file", path=str(dst))
        if k["source"] == "file" and k.get("path"):
            k["status"] = "done"
        else:
            k.update(status="pending", error=None)
        stale_kf.add(i)
    for row in patch.get("segments") or []:
        i = int(row.get("index", -1))
        if not 0 <= i < len(plan["segments"]):
            raise LongShotError(f"no segment {i}")
        if isinstance(row.get("motion"), str):
            plan["segments"][i]["motion"] = row["motion"].strip()
        if "seed" in row:
            plan["segments"][i]["seed"] = int(row["seed"]) if row["seed"] not in (None, "") else None
        stale_seg.add(i)
    # A keyframe made by editing its predecessor changes when that one does.
    for i in sorted(stale_kf):
        j = i + 1
        while j < len(plan["keyframes"]) and plan["keyframes"][j]["source"] == "edit":
            if plan["keyframes"][j]["status"] == "done":
                plan["keyframes"][j]["status"] = "stale"
            stale_kf.add(j)
            j += 1
    for i in stale_kf:
        stale_seg.update({i - 1, i})
    for i in stale_seg:
        if 0 <= i < len(plan["segments"]) and plan["segments"][i]["status"] == "done":
            plan["segments"][i]["status"] = "stale"
    p["final_path"], p["seams"] = None, None
    return save(p)


# ── keyframes ────────────────────────────────────────────────────────────

_KEEP = " Keep the same scene, lighting, colors and art style; keep everything else the same."


def _keyframe_prompt(plan: Dict[str, Any], k: Dict[str, Any]) -> str:
    look = (plan.get("look") or "").strip()
    return f"{k['frame']} {look}".strip()


def _render_still(p: Dict[str, Any], prompt: str, out: str, seed: int) -> str:
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    from backend.services.gpu_resource_policy import gpu_session_when_free
    from backend.services.image_render_limits import resolve_canvas, still_vram_mb
    from backend.services.job_types import JobKind
    from backend.services.stills_defaults import resolve_stills_defaults
    s = p["settings"]
    model = s["keyframe_model"]
    w, h, _ = resolve_canvas(int(s["keyframe_width"]), int(s["keyframe_height"]), model)
    sampling = resolve_stills_defaults(model, width=w, height=h)
    with gpu_session_when_free(
            JobKind.VIDEO_RENDER, f"long_shot_{p['id']}_still", wait_s=600,
            evict_ollama=True, free_comfyui=True,
            vram_estimate_mb=min(still_vram_mb(model, default=10000, width=w, height=h), 14000),
            require_fit=True, cross_process=True):
        return ComfyUIImageGenerator().generate_image(
            prompt=prompt, output_path=out, width=w, height=h, seed=seed,
            steps=sampling["steps"], cfg=sampling["guidance"], model=model,
        )


def _edit_still(p: Dict[str, Any], src: str, instruction: str, out: str, seed: int) -> str:
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    gen = ComfyUIImageGenerator()
    text = instruction.rstrip(". ") + "." + ("" if "keep everything else" in instruction.lower() else _KEEP)
    wait = {"wait_s": 600}
    if p["settings"].get("edit_engine") == "qwen":
        return gen.edit_image_qwen(image_paths=[src], instruction=text, output_path=out, seed=seed, gpu_wait=wait)
    return gen.edit_image_moss(image_path=src, instruction=text, output_path=out, seed=seed, gpu_wait=wait)


def run_keyframes(project_id: str, only: Optional[List[int]] = None) -> Dict[str, Any]:
    """Make every keyframe that is not done (or the ones in ``only``), in order,
    since an edited keyframe needs the one before it."""
    p = load(project_id)
    if p.get("status") != "running" or p.get("stage") != "keyframes":
        _begin(p, "keyframes")
    plan = p["plan"]
    kdir = project_dir(project_id) / "keyframes"
    want = set(only) if only else None
    try:
        for k in plan["keyframes"]:
            i = k["index"]
            if k["source"] == "file":
                if not (k.get("path") and Path(k["path"]).exists()):
                    raise LongShotError(f"keyframe {i}: its supplied picture is missing")
                k["status"] = "done"
                continue
            if want is not None and i not in want:
                continue
            if want is None and k["status"] == "done" and k.get("path") and Path(k["path"]).exists():
                continue
            k.update(status="running", error=None)
            save(p)
            out = str(kdir / f"k{i:02d}_{int(time.time())}.png")
            seed = int(p["settings"]["seed"]) + 1000 + i
            started = time.time()
            try:
                if k["source"] == "edit":
                    prev = plan["keyframes"][i - 1]
                    if prev["status"] != "done" or not prev.get("path"):
                        raise LongShotError(f"keyframe {i - 1} is not made yet")
                    path = _edit_still(p, prev["path"], k.get("edit") or k["frame"], out, seed)
                else:
                    path = _render_still(p, _keyframe_prompt(plan, k), out, seed)
                k.update(path=path, status="done", render_s=round(time.time() - started, 1))
            except Exception as e:  # noqa: BLE001
                k.update(status="failed", error=str(e)[:500])
                save(p)
                raise
            # Segments touching this keyframe were made from the old picture.
            for j in (i - 1, i):
                if 0 <= j < len(plan["segments"]) and plan["segments"][j]["status"] == "done":
                    plan["segments"][j]["status"] = "stale"
            save(p)
        _end(p, status="keyframes_ready")
    except Exception as e:  # noqa: BLE001
        logger.exception("long shot %s: keyframes failed", project_id)
        _end(p, error=str(e))
    return p


# ── rendering a take ─────────────────────────────────────────────────────

ENGINES = ("single_pass", "handoff", "chain")


def _speed_profile(model: str, wanted: Optional[str]) -> Optional[str]:
    if not wanted or wanted == "standard":
        return None
    from backend.services.video_model_registry import speed_profile_for
    prof = speed_profile_for(model, wanted)
    if prof is None or not prof.get("lora_installed", True):
        logger.info("long shot: %s profile %s unavailable; rendering at standard steps", model, wanted)
        return None
    return wanted


def _render_clip(*, model: str, prompt: str, frames: int, pinned: List[Dict[str, Any]], settings: Dict[str, Any],
                 seed: int, out_dir: Path, owner: str, label: str, context_window=None,
                 interpolation: int = 1) -> str:
    """One generate_video call under the GPU arbiter; returns the clip's path."""
    from backend.services.comfyui_prompt_owner import job_owner
    from backend.services.comfyui_video_generator import (
        VideoGenerationRequest, get_video_generator, resolve_generated_video_path,
    )
    from backend.services.gpu_resource_policy import gpu_session_when_free
    from backend.services.job_types import JobKind
    from backend.services.video_model_registry import admission_vram_mb

    out_dir.mkdir(parents=True, exist_ok=True)
    req = VideoGenerationRequest(
        model=model, prompt=prompt, duration_frames=frames,
        fps=int(settings.get("fps") or 16),
        width=int(settings["width"]), height=int(settings["height"]),
        enhance_prompt=False, seed=seed,
        speed_profile=_speed_profile(model, settings.get("speed_profile")),
        pinned_frames=pinned, context_window=context_window,
        interpolation_multiplier=interpolation, output_dir=out_dir,
        metadata={"image_path": pinned[0]["path"], "item_id": f"{owner}_{label}",
                  "comfy_owner": job_owner("long_shot", owner)},
    )
    with gpu_session_when_free(
            JobKind.VIDEO_RENDER, f"long_shot_{owner}_{label}", wait_s=1800,
            evict_ollama=True, free_comfyui=True,
            vram_estimate_mb=admission_vram_mb(model, default=14000),
            require_fit=True, cross_process=True,
            slot_id=f"video_render:long_shot_{owner}_{label}", lease_seconds=3600):
        result = get_video_generator().generate_video(req)
    if not result.success or not result.video_path:
        raise LongShotError(result.error or "the render produced no video")
    produced = resolve_generated_video_path(result, out_dir)
    final = out_dir / f"{label}_{int(time.time())}.mp4"
    shutil.copyfile(produced, final)
    return str(final)


def _last_frames(video: str, count: int, out_dir: Path, label: str) -> List[str]:
    """The last ``count`` frames of a clip as PNGs, oldest first."""
    import cv2
    cap = cv2.VideoCapture(video)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    paths = []
    cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, total - count))
    i = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        path = out_dir / f"{label}_tail{i:02d}.png"
        cv2.imwrite(str(path), frame)
        paths.append(str(path))
        i += 1
    cap.release()
    if len(paths) != count:
        raise LongShotError(f"read {len(paths)} of the last {count} frames of {Path(video).name}")
    return paths


def render_take(*, keyframes: List[str], prompts: List[str], settings: Dict[str, Any], out_dir: Path,
                owner: str, frames_per_segment: int, on_segment=None, only: Optional[List[int]] = None,
                existing: Optional[List[Optional[str]]] = None) -> Dict[str, Any]:
    """Render one continuous take through ``keyframes``, one ``prompts`` entry
    per gap between them. Shared by long-shot projects and the production
    pipelines (Film Crew scenes, music-video sections).

    Returns {"engine", "path", "seams" (output frame of each keyframe join),
    "segments" (clip per gap, None for single_pass), "interpolated"}.
    """
    engine = settings.get("engine") or "single_pass"
    if engine not in ENGINES:
        raise LongShotError(f"unknown engine {engine}")
    if len(prompts) != len(keyframes) - 1 or len(keyframes) < 2:
        raise LongShotError("a take needs at least two keyframes and one prompt per gap")
    model = settings.get("segment_model") or SEGMENT_MODEL
    seed = int(settings.get("seed") or 0)
    step = frames_per_segment - 1
    n = len(prompts)
    seams = [i * step for i in range(1, n)]

    if engine == "single_pass":
        total = n * step + 1
        pinned = [{"path": k, "frame": i * step} for i, k in enumerate(keyframes)]
        prompt = " ".join(dict.fromkeys(p.strip() for p in prompts if p.strip()))
        interp = int(settings.get("interpolation_multiplier") or 1)
        window = settings.get("window") if isinstance(settings.get("window"), dict) else True
        path = _render_clip(model=model, prompt=prompt, frames=total, pinned=pinned, settings=settings,
                            seed=seed, out_dir=out_dir, owner=owner, label="take", context_window=window,
                            interpolation=interp)
        return {"engine": engine, "path": path, "segments": None, "interpolated": interp > 1,
                "seams": [s * interp for s in seams]}

    # Segment engines render at the model's own rate; frame interpolation of
    # the joined take is not built yet, so these clips are not interpolated.
    hand = int(settings.get("handoff_frames") or 9) if engine == "handoff" else 0
    clips: List[Optional[str]] = list(existing or [None] * n)
    tails_dir = out_dir / "handoff"
    for i in range(n):
        if only is not None and i not in only and clips[i]:
            continue
        if only is None and clips[i] and Path(clips[i]).exists():
            continue
        if hand and i > 0:
            if not clips[i - 1]:
                raise LongShotError(f"segment {i - 1} is needed before segment {i}")
            tails_dir.mkdir(parents=True, exist_ok=True)
            tail = _last_frames(clips[i - 1], hand, tails_dir, f"seg{i:02d}")
            pinned = [{"path": p, "frame": j} for j, p in enumerate(tail)]
        else:
            pinned = [{"path": keyframes[i], "frame": 0}]
        pinned.append({"path": keyframes[i + 1], "frame": frames_per_segment - 1})
        if on_segment:
            on_segment(i, "running", None)
        try:
            clips[i] = _render_clip(model=model, prompt=prompts[i], frames=frames_per_segment, pinned=pinned,
                                    settings=settings, seed=seed + (i if settings.get("seed_per_segment") else 0),
                                    out_dir=out_dir, owner=owner, label=f"seg{i:02d}")
        except Exception as e:  # noqa: BLE001
            if on_segment:
                on_segment(i, "failed", str(e))
            raise
        if on_segment:
            on_segment(i, "done", clips[i])
        # A later handoff segment started from this clip's old tail.
        if hand and only is not None:
            for j in range(i + 1, n):
                if j not in only:
                    clips[j] = None
    out = str(out_dir / f"take_{int(time.time())}.mp4")
    joined = join_clips([c for c in clips if c], out, blend_frames=int(settings.get("blend_frames") or 0),
                        drop_leading=max(1, hand))
    return {"engine": engine, "path": out, "segments": clips, "interpolated": False, "seams": joined["seams"]}


# ── project stage: render ────────────────────────────────────────────────

def _segment_prompt(plan: Dict[str, Any], seg: Dict[str, Any]) -> str:
    parts = [seg["motion"], f"Camera: {plan['camera']}", "One continuous shot, no cuts.", plan.get("look") or ""]
    return " ".join(x.strip() for x in parts if x and x.strip())


def run_segments(project_id: str, only: Optional[List[int]] = None, join_after: bool = True) -> Dict[str, Any]:
    """Render the take with the project's engine, then measure it."""
    p = load(project_id)
    if p.get("status") != "running" or p.get("stage") != "segments":
        _begin(p, "segments")
    plan, s, layout = p["plan"], p["settings"], p["layout"]
    try:
        missing = [k["index"] for k in plan["keyframes"] if k["status"] != "done" or not k.get("path")]
        if missing:
            raise LongShotError(f"keyframes not ready: {', '.join(str(i) for i in missing)}")

        def on_segment(i, status, value):
            seg = plan["segments"][i]
            if status == "done":
                seg.update(status="done", path=value, error=None)
            elif status == "failed":
                seg.update(status="failed", error=str(value)[:500])
            else:
                seg.update(status=status, error=None)
            save(p)

        started = time.time()
        if s.get("engine", "single_pass") == "single_pass":
            for seg in plan["segments"]:
                seg.update(status="running", error=None)
            save(p)
        take = render_take(
            keyframes=[k["path"] for k in plan["keyframes"]],
            prompts=[_segment_prompt(plan, seg) for seg in plan["segments"]],
            settings={**s, "fps": layout["fps"]}, out_dir=project_dir(project_id) / "segments",
            owner=project_id, frames_per_segment=layout["frames_per_segment"], on_segment=on_segment,
            only=only, existing=[seg.get("path") for seg in plan["segments"]],
        )
        if take["segments"] is None:
            for seg in plan["segments"]:
                seg.update(status="done", path=None)
        p["final_path"] = take["path"]
        p["render"] = {"engine": take["engine"], "seconds": round(time.time() - started, 1),
                       "interpolated": take["interpolated"], "seam_frames": take["seams"]}
        p["seams"] = {"blend_frames": int(s.get("blend_frames") or 0), **continuity_report(take["path"], take["seams"])}
        _end(p, status="done")
    except Exception as e:  # noqa: BLE001
        logger.exception("long shot %s: render failed", project_id)
        _end(p, error=str(e))
    return p


# ── join and measurement ─────────────────────────────────────────────────

def _probe(path: str) -> Dict[str, Any]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
         "-show_entries", "stream=nb_read_frames,r_frame_rate,width,height", "-of", "json", path],
        capture_output=True, text=True, timeout=120, check=True,
    )
    st = json.loads(out.stdout)["streams"][0]
    num, den = (st["r_frame_rate"].split("/") + ["1"])[:2]
    return {"frames": int(st["nb_read_frames"]), "fps": float(num) / float(den or 1),
            "width": int(st["width"]), "height": int(st["height"])}


def join_clips(clips: List[str], output: str, *, blend_frames: int = 0, drop_leading: int = 1) -> Dict[str, Any]:
    """Join clips whose openings repeat the end of the clip before them.

    Each clip after the first loses its first ``drop_leading`` frames (1 when
    neighbours share one keyframe; the handoff length when a clip starts on
    the previous clip's tail). With ``blend_frames`` > 0 the end of one clip
    dissolves into the next instead. Returns the output frame of every seam
    (the first frame that came from the later clip)."""
    if not clips:
        raise LongShotError("no clips to join")
    info = [_probe(c) for c in clips]
    fps = info[0]["fps"]
    w, h = info[0]["width"], info[0]["height"]
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for c in clips:
        cmd += ["-i", c]
    chains, seams = [], []
    if blend_frames <= 0:
        pos = 0
        for i, meta in enumerate(info):
            trim = "" if i == 0 else f"trim=start_frame={drop_leading},"
            chains.append(f"[{i}:v]{trim}setpts=PTS-STARTPTS,scale={w}:{h},fps={fps}[v{i}]")
            if i > 0:
                seams.append(pos)
            pos += meta["frames"] - (0 if i == 0 else drop_leading)
        graph = ";".join(chains) + ";" + "".join(f"[v{i}]" for i in range(len(clips))) \
            + f"concat=n={len(clips)}:v=1:a=0[out]"
        total = pos
    else:
        k = int(blend_frames)
        for i in range(len(clips)):
            trim = "" if i == 0 or drop_leading <= 1 else f"trim=start_frame={drop_leading - 1},"
            chains.append(f"[{i}:v]{trim}setpts=PTS-STARTPTS,scale={w}:{h},fps={fps},settb=AVTB[v{i}]")
        graph = ";".join(chains)
        last, length = "v0", info[0]["frames"]
        for i in range(1, len(clips)):
            frames_i = info[i]["frames"] - (drop_leading - 1 if drop_leading > 1 else 0)
            offset = (length - k) / fps
            graph += f";[{last}][v{i}]xfade=transition=fade:duration={k / fps:.4f}:offset={offset:.4f}[x{i}]"
            seams.append(length - k // 2)
            last, length = f"x{i}", length + frames_i - k
        graph = graph + f";[{last}]null[out]"
        total = length
    cmd += ["-filter_complex", graph, "-map", "[out]", "-c:v", "libx264", "-preset", "slow",
            "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart", output]
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=1800)
    return {"seams": seams, "frames": total, "fps": fps}


def _transitions(video: str, width: int = 320) -> Dict[str, Any]:
    """Per transition between neighbouring frames: mean pixel change, mean
    optical-flow vector (the apparent motion) and mean brightness."""
    import cv2
    import numpy as np
    cap = cv2.VideoCapture(video)
    prev_gray, prev = None, None
    change, flow, bright = [], [], []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        small = cv2.resize(frame, (width, max(1, int(width * frame.shape[0] / frame.shape[1]))))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        bright.append(float(gray.mean()))
        if prev is not None:
            change.append(float(np.abs(small.astype(np.float32) - prev.astype(np.float32)).mean()))
            f = cv2.calcOpticalFlowFarneback(prev_gray, gray, None, 0.5, 3, 15, 3, 5, 1.2, 0)
            flow.append((float(f[..., 0].mean()), float(f[..., 1].mean())))
        prev, prev_gray = small, gray
    cap.release()
    return {"change": change, "flow": flow, "brightness": bright}


def _seam_row(t: Dict[str, Any], s: int, window: int) -> Dict[str, Any]:
    import numpy as np
    change, flow, bright = t["change"], t["flow"], t["brightness"]
    j = s - 1  # transition from frame s-1 to s
    around = [k for k in range(max(0, j - window), min(len(change), j + window + 1)) if k != j]
    if not 0 <= j < len(change) or not around:
        return {"frame": s, "ratio": None, "reason": "outside the video"}
    base = float(np.median([change[k] for k in around]))
    v = np.array(flow[j])
    v_med = np.median(np.array([flow[k] for k in around]), axis=0)
    speed = float(np.median([np.hypot(*flow[k]) for k in around]))
    b_steps = [abs(bright[k + 1] - bright[k]) for k in around]
    ratio = round(change[j] / base, 2) if base > 1e-6 else None
    motion_jump = float(np.hypot(*(v - v_med)))
    return {
        "frame": s,
        "ratio": ratio,
        "change": round(change[j], 3),
        "median_change_around": round(base, 3),
        # How far the apparent motion across the seam departs from the motion
        # around it, in pixels per frame at 320 px wide, and relative to that speed.
        "motion_jump_px": round(motion_jump, 3),
        "motion_jump_rel": round(motion_jump / speed, 2) if speed > 0.05 else None,
        "brightness_step": round(abs(bright[s] - bright[j]), 3),
        "median_brightness_step_around": round(float(np.median(b_steps)), 3),
        "flagged": bool(ratio is not None and ratio > SEAM_FLAG_RATIO),
    }


def measure_seams(video: str, seams: List[int], *, window: int = SEAM_WINDOW) -> List[Dict[str, Any]]:
    t = _transitions(video)
    return [{"seam": n, **_seam_row(t, s, window)} for n, s in enumerate(seams)]


def continuity_report(video: str, seams: List[int], *, window: int = SEAM_WINDOW, top: int = 5) -> Dict[str, Any]:
    """The known seams measured, plus the hardest jumps anywhere in the take:
    a single pass has no clip seams but may still show its window joins."""
    import numpy as np
    t = _transitions(video)
    rows = [{"seam": n, **_seam_row(t, s, window)} for n, s in enumerate(seams)]
    change = t["change"]
    spikes = []
    for j in range(len(change)):
        around = [change[k] for k in range(max(0, j - window), min(len(change), j + window + 1)) if k != j]
        base = float(np.median(around)) if around else 0.0
        if base > 1e-6:
            spikes.append((change[j] / base, j + 1))
    spikes.sort(reverse=True)
    return {
        "flag_ratio": SEAM_FLAG_RATIO,
        "flag_ratio_note": "provisional, not yet set from measured takes",
        "frames": len(t["brightness"]),
        "rows": rows,
        "hardest_jumps": [{"frame": f, "ratio": round(r, 2)} for r, f in spikes[:top]],
    }


def run_join(project_id: str, blend_frames: Optional[int] = None) -> Dict[str, Any]:
    """Join the rendered segments again (segment engines only), e.g. with a
    different blend."""
    p = load(project_id)
    if p.get("status") != "running" or p.get("stage") != "join":
        _begin(p, "join")
    try:
        s = p["settings"]
        if s.get("engine", "single_pass") == "single_pass":
            raise LongShotError("a single-pass take has no segments to join")
        segs = p["plan"]["segments"]
        not_ready = [g["index"] for g in segs if g["status"] != "done" or not g.get("path")]
        if not_ready:
            raise LongShotError(f"segments not ready: {', '.join(str(i) for i in not_ready)}")
        k = int(s.get("blend_frames") or 0) if blend_frames is None else int(blend_frames)
        hand = int(s.get("handoff_frames") or 9) if s.get("engine") == "handoff" else 1
        out = str(project_dir(project_id) / f"long_shot_{int(time.time())}.mp4")
        joined = join_clips([g["path"] for g in segs], out, blend_frames=k, drop_leading=hand)
        p["final_path"] = out
        p["seams"] = {"blend_frames": k, **continuity_report(out, joined["seams"])}
        _end(p, status="done")
    except Exception as e:  # noqa: BLE001
        logger.exception("long shot %s: join failed", project_id)
        _end(p, error=str(e))
    return p
