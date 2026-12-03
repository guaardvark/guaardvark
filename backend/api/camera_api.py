"""Browser camera frames for video chat.

The browser posts one small frame per chat turn while its camera is on and
gets back an id; the chat request names that id and the server attaches the
frame (backend/services/live_camera_store.py). Frames stay in memory for
seconds and are never written to disk or logged.

POST   /api/camera/frames                 multipart: frame (image), camera_session, captured_at
DELETE /api/camera/frames/<camera_session> forget a session's frames (camera stopped)
GET    /api/camera/status                  counts only
POST   /api/camera/warm                    load the chat model if the GPU is free
"""

import logging

from flask import Blueprint, current_app, jsonify, request

from backend.services.live_camera_store import FrameRefused, get_live_camera_store

logger = logging.getLogger(__name__)

camera_bp = Blueprint("camera", __name__, url_prefix="/api/camera")


@camera_bp.route("/frames", methods=["POST"])
def post_frame():
    upload = request.files.get("frame")
    camera_session = request.form.get("camera_session", "")
    captured_at = request.form.get("captured_at")
    try:
        captured_at_ms = float(captured_at) if captured_at else None
    except ValueError:
        captured_at_ms = None
    raw = upload.read() if upload else b""
    try:
        stored = get_live_camera_store().put(camera_session, raw, captured_at_ms)
    except FrameRefused as refused:
        return jsonify({"success": False, "error": str(refused)}), 400
    logger.debug(f"[CAMERA] frame kept ({stored['bytes']} bytes)")
    return jsonify({"success": True, "frame_id": stored["frame_id"]})


@camera_bp.route("/frames/<camera_session>", methods=["DELETE"])
def clear_frames(camera_session):
    removed = get_live_camera_store().clear(camera_session)
    return jsonify({"success": True, "removed": removed})


@camera_bp.route("/status", methods=["GET"])
def camera_status():
    return jsonify({"success": True, **get_live_camera_store().status()})


@camera_bp.route("/warm", methods=["POST"])
def warm():
    """Called when the camera opens: start loading the chat model if it is not
    resident and the GPU is free. Never evicts anything."""
    from backend.services.live_camera_store import warm_for_video_chat
    return jsonify({"success": True, "state": warm_for_video_chat(current_app._get_current_object())})
