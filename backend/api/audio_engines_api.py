"""Audio engines by role: list them, pick one per role, render through one.

GET  /api/audio-engines                   roles, their engines and the one in effect
POST /api/audio-engines/roles/<role>      {"engine": "<id>" | ""} saves the role's engine
POST /api/audio-engines/generate          {"role", "prompt", "seconds", "engine"?, "seed"?, "steps"?, "lyrics"?}
GET  /api/audio-engines/jobs/<job_id>     the render's status and, when done, its file

The table and the runners are in backend/services/audio_engines.py.
"""
from __future__ import annotations

import logging

from flask import Blueprint, current_app, jsonify, request

logger = logging.getLogger(__name__)

audio_engines_bp = Blueprint("audio_engines", __name__, url_prefix="/api/audio-engines")


def _refusal(e):
    return jsonify({"success": False, "error": str(e), **getattr(e, "extra", {})}), getattr(e, "status", 400)


@audio_engines_bp.route("", methods=["GET"])
def list_engines():
    from backend.services import audio_engines
    return jsonify({"success": True, **audio_engines.overview()}), 200


@audio_engines_bp.route("/roles/<role>", methods=["POST"])
def choose_engine(role):
    from backend.services import audio_engines
    body = request.get_json(silent=True) or {}
    try:
        engine = audio_engines.set_chosen_engine(role, str(body.get("engine") or "").strip())
    except audio_engines.EngineError as e:
        return _refusal(e)
    return jsonify({"success": True, "role": role, "engine": engine}), 200


@audio_engines_bp.route("/generate", methods=["POST"])
def generate():
    from backend.services import audio_engines
    body = request.get_json(silent=True) or {}
    prompt = str(body.get("prompt") or "").strip()
    if not prompt:
        return jsonify({"success": False, "error": "prompt is required"}), 400
    try:
        seconds = float(body.get("seconds") or 0)
        seed = int(body["seed"]) if body.get("seed") is not None else None
        steps = int(body["steps"]) if body.get("steps") is not None else None
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "seconds, seed and steps must be numbers"}), 400
    try:
        job_id = audio_engines.start_job(
            str(body.get("role") or "").strip(), app=current_app._get_current_object(),
            prompt=prompt, seconds=seconds, engine=str(body.get("engine") or "").strip() or None,
            seed=seed, steps=steps, lyrics=str(body.get("lyrics") or ""),
        )
    except audio_engines.EngineError as e:
        return _refusal(e)
    job = audio_engines.job_status(job_id) or {}
    return jsonify({"success": True, "job_id": job_id, "status": "queued", "engine": job.get("engine"),
                    "poll_url": f"/api/audio-engines/jobs/{job_id}"}), 202


@audio_engines_bp.route("/jobs/<job_id>", methods=["GET"])
def job(job_id):
    from backend.services import audio_engines
    record = audio_engines.job_status(job_id)
    if record is None:
        return jsonify({"success": False, "error": "No such job"}), 404
    record.pop("params", None)
    # "success" is the render's outcome once it has one; a job still running has none.
    record.pop("success", None)
    if record["status"] in ("done", "failed"):
        record["success"] = record["status"] == "done"
    return jsonify(record), 200
