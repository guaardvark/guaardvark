"""Long shots: one continuous camera move built from first/last-frame clips.

POST  /api/long-shot                      {brief, duration_s, style?, start_image?, end_image?, settings?} -> plans it
GET   /api/long-shot                      recent long shots, the length limits, whether the Lightning LoRAs are installed,
                                          the image models and Cast Library members keyframes can render with
GET   /api/long-shot/<id>                 the project, with file URLs
PATCH /api/long-shot/<id>/plan            edit camera, look, keyframes[], segments[], settings.{speed_profile, keyframe_model, subject_ids}
POST  /api/long-shot/<id>/keyframes/reorder   {order: [i]} current indices in their new order
POST  /api/long-shot/<id>/keyframes/insert    {at, frame?, image?} a new keyframe in slot at
DELETE /api/long-shot/<id>/keyframes/<i>  remove a keyframe and its picture file
POST  /api/long-shot/<id>/replan          ask the choreographer again
POST  /api/long-shot/<id>/keyframes       {only?: [i]} make keyframes (GPU)
POST  /api/long-shot/<id>/segments        {only?: [i], join?: true} render segments (GPU), then join
POST  /api/long-shot/<id>/join            {blend_frames?} join the rendered segments (CPU)
GET   /api/long-shot/<id>/file/<path>     a keyframe, segment or the joined video

Every stage is started on its own, so the plan and the keyframes can be read
and changed before any clip is rendered. See backend/services/long_shot.py.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from flask import Blueprint, jsonify, request, send_file

from backend.services import long_shot

logger = logging.getLogger(__name__)

bp = Blueprint("long_shot_api", __name__, url_prefix="/api/long-shot")

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}


def _resolve_image(ref: Any) -> Tuple[Optional[str], Optional[str]]:
    from backend.utils.media_inputs import accepted_forms, document_file, resolve_media_ref
    text = str(ref or "").strip()
    if not text:
        return None, None
    found = resolve_media_ref(
        text, mcp=False, label="image", document_path=document_file, within_install=True,
        accepted=accepted_forms(mcp=False, documents=True, within_install=True),
    )
    if not found.path:
        return None, found.error or "image not found"
    if Path(found.path).suffix.lower() not in IMAGE_EXT:
        return None, f"not an image: {Path(found.path).name}"
    return found.path, None


def _url(pid: str, path: Optional[str]) -> Optional[str]:
    if not path:
        return None
    try:
        rel = Path(path).resolve().relative_to(long_shot.project_dir(pid).resolve())
    except ValueError:
        return None
    return f"/api/long-shot/{pid}/file/{rel.as_posix()}"


def _view(p: Dict[str, Any]) -> Dict[str, Any]:
    pid = p["id"]
    view = dict(p)
    view["final_url"] = _url(pid, p.get("final_path"))
    view["start_image_url"] = _url(pid, p.get("start_image"))
    view["end_image_url"] = _url(pid, p.get("end_image"))
    view["raw_url"] = _url(pid, p.get("raw_path"))
    plan = p.get("plan")
    if plan:
        plan = dict(plan)
        plan["keyframes"] = [
            {**k, "url": _url(pid, k.get("path")), "can_nest": long_shot._nest_neighbour(p["plan"], i) is not None}
            for i, k in enumerate(plan["keyframes"])
        ]
        plan["segments"] = [{**s, "url": _url(pid, s.get("path"))} for s in plan["segments"]]
        view["plan"] = plan
    settings = p.get("settings") or {}
    view["lightning_installed"] = _lightning_installed(settings.get("segment_model"))
    # Set when nested keyframes are painted by another model than the one chosen.
    nests = any(k.get("source") == "nest" for k in (p.get("plan") or {}).get("keyframes") or [])
    view["nest_model"] = long_shot.NEST_MODEL if nests and settings.get("keyframe_model") != long_shot.NEST_MODEL else None
    return view


def _lightning_installed(model: Optional[str] = None) -> bool:
    """Whether the Lightning profile's LoRAs are on disk; without them a take
    asked for at Lightning speed renders at standard steps."""
    from backend.services.video_model_registry import speed_profile_for
    prof = speed_profile_for(model or long_shot.SEGMENT_MODEL, long_shot.default_settings()["speed_profile"])
    return bool(prof and prof.get("lora_installed", True))


def _edit_keyframes(pid: str, **change):
    try:
        return jsonify(_view(long_shot.edit_keyframes(pid, **change)))
    except long_shot.LongShotError as e:
        text = str(e)
        return _error(e, 409 if "running" in text else 404 if text == "unknown long shot" else 400)


def _error(e: Exception, status: int = 400):
    return jsonify({"error": str(e)}), status


def _dispatch(pid: str, stage: str, task: str, *args):
    from backend.celery_app import celery
    try:
        long_shot.mark_running(pid, stage)
    except long_shot.LongShotError as e:
        return _error(e, 409)
    try:
        t = celery.send_task(task, args=list(args))
    except Exception as e:  # noqa: BLE001 — the claim must not outlive a failed dispatch
        long_shot.release(pid, f"could not start the {stage} stage: {e}")
        raise
    return jsonify({"task_id": t.id, **_view(long_shot.load(pid))}), 202


def _only(body: Dict[str, Any]):
    only = body.get("only")
    if only is None:
        return None
    if not isinstance(only, list):
        raise long_shot.LongShotError("only must be a list of indices")
    return [int(i) for i in only]


@bp.post("")
def create():
    body = request.get_json(silent=True) or {}
    start, err = _resolve_image(body.get("start_image"))
    if err:
        return jsonify({"error": err}), 400
    end, err = _resolve_image(body.get("end_image"))
    if err:
        return jsonify({"error": f"end image: {err}"}), 400
    try:
        duration = float(body.get("duration_s") or 30)
        p = long_shot.create(
            body.get("brief") or "", duration, style=body.get("style"),
            start_image=start, end_image=end, settings=body.get("settings") if isinstance(body.get("settings"), dict) else None,
        )
    except (long_shot.LongShotError, ValueError) as e:
        return _error(e)
    return _dispatch(p["id"], "plan", "long_shot.plan", p["id"])


@bp.get("")
def list_all():
    limits = {"min_s": long_shot.MIN_DURATION_S, "max_s": long_shot.MAX_DURATION_S,
              "segment_s": long_shot.segment_layout(long_shot.MIN_DURATION_S)["segment_s"]}
    try:
        choices = long_shot.keyframe_choices()
    except Exception as e:  # noqa: BLE001 — the takes still list; the page keeps the default model
        logger.warning("long shot: keyframe choices unavailable: %s", e)
        choices = {"models": [], "cast": []}
    return jsonify({"long_shots": long_shot.list_projects(), "limits": limits,
                    "lightning_installed": _lightning_installed(),
                    "default_keyframe_model": long_shot.KEYFRAME_MODEL,
                    "keyframe_models": choices["models"], "cast": choices["cast"]})


@bp.get("/<pid>")
def get_one(pid):
    try:
        return jsonify(_view(long_shot.load(pid)))
    except long_shot.LongShotError as e:
        return _error(e, 404)


@bp.patch("/<pid>/plan")
def patch_plan(pid):
    body = request.get_json(silent=True) or {}
    rows = []
    for row in body.get("keyframes") or []:
        row = dict(row)
        if row.get("image"):
            path, err = _resolve_image(row.pop("image"))
            if err:
                return jsonify({"error": f"keyframe {row.get('index')}: {err}"}), 400
            row["path"] = path
        else:
            row.pop("path", None)  # file paths only arrive resolved
        rows.append(row)
    body["keyframes"] = rows
    try:
        return jsonify(_view(long_shot.update_plan(pid, body)))
    except long_shot.LongShotError as e:
        return _error(e, 409 if "running" in str(e) else 400)


@bp.post("/<pid>/keyframes/reorder")
def reorder_keyframes(pid):
    body = request.get_json(silent=True) or {}
    if not isinstance(body.get("order"), list):
        return jsonify({"error": "order must be a list of keyframe indices"}), 400
    return _edit_keyframes(pid, order=body["order"])


@bp.post("/<pid>/keyframes/insert")
def insert_keyframe(pid):
    body = request.get_json(silent=True) or {}
    row = {"frame": body.get("frame")}
    if body.get("at") is not None:
        row["at"] = body["at"]
    if body.get("image"):
        path, err = _resolve_image(body["image"])
        if err:
            return jsonify({"error": err}), 400
        row["path"] = path
    return _edit_keyframes(pid, insert=row)


@bp.delete("/<pid>/keyframes/<int:index>")
def delete_keyframe(pid, index):
    return _edit_keyframes(pid, delete=index)


@bp.post("/<pid>/replan")
def replan(pid):
    try:
        long_shot.load(pid)
    except long_shot.LongShotError as e:
        return _error(e, 404)
    return _dispatch(pid, "plan", "long_shot.plan", pid)


@bp.post("/<pid>/keyframes")
def keyframes(pid):
    body = request.get_json(silent=True) or {}
    try:
        only = _only(body)
    except (long_shot.LongShotError, ValueError) as e:
        return _error(e)
    return _dispatch(pid, "keyframes", "long_shot.keyframes", pid, only)


@bp.post("/<pid>/segments")
def segments(pid):
    body = request.get_json(silent=True) or {}
    try:
        only = _only(body)
    except (long_shot.LongShotError, ValueError) as e:
        return _error(e)
    return _dispatch(pid, "segments", "long_shot.segments", pid, only, bool(body.get("join", True)))


@bp.post("/<pid>/join")
def join(pid):
    body = request.get_json(silent=True) or {}
    blend = body.get("blend_frames")
    try:
        blend = int(blend) if blend not in (None, "") else None
    except ValueError as e:
        return _error(e)
    return _dispatch(pid, "join", "long_shot.join", pid, blend)


@bp.get("/<pid>/file/<path:rel>")
def file(pid, rel):
    try:
        base = long_shot.project_dir(pid).resolve()
    except long_shot.LongShotError as e:
        return _error(e, 404)
    target = (base / rel).resolve()
    if base not in target.parents or not target.is_file() or target.name == "project.json":
        return jsonify({"error": "not found"}), 404
    return send_file(str(target))
