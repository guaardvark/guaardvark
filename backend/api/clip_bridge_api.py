"""Bridge clip API: make the footage between two videos.

GET    /api/clip-bridge                 the recent bridges and what the form offers (sizes, estimates)
GET    /api/clip-bridge/probe?clip=<ref>  a clip's shape and the sizes a bridge from it is offered at
POST   /api/clip-bridge                 start one
    body: {
      "clip_a": <library document id, file name or path>,   # the bridge leaves from its end
      "clip_b": <library document id, file name or path>,   # the bridge arrives at its start
      "prompt": "",        # optional: what happens between them; left out, the two pictures are described
      "size": "quick",     # optional: one of the sizes clip A's shape is offered at
      "a_end": null,       # optional: seconds into clip A where the bridge leaves from
      "b_start": null,     # optional: seconds into clip B where the bridge arrives
      "video_adapters": [{"id", "strength"?}],  # optional: the person's LoRAs for the bridge's video model
      "video_text_encoder": "<id>",             # optional: their text encoder for it
    }
POST   /api/clip-bridge/write           write the prompt from the person's words and the two end pictures
    body: {"clip_a", "clip_b", "prompts": ["what happens"], "a_end", "b_start",
           "direction": null | "shorter" | "variations", "instruction": "a typed change"}
GET    /api/clip-bridge/<id>            its state, progress and results
POST   /api/clip-bridge/<id>/stop       stop its render
POST   /api/clip-bridge/<id>/render     render it again
DELETE /api/clip-bridge/<id>            delete its folder (library copies stay)
GET    /api/clip-bridge/<id>/file/<name>  the bridge or the joined video

See backend/services/clip_bridge.py. Auto-discovered by backend.utils.blueprint_discovery.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from flask import Blueprint, jsonify, request, send_file

from backend.services import clip_bridge
from backend.services.video_adapter_choices import ADAPTERS_KEY, ENCODER_KEY

logger = logging.getLogger(__name__)

bp = Blueprint("clip_bridge_api", __name__, url_prefix="/api/clip-bridge")


def resolve_video(ref: Any, mcp: bool = False) -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[str]]:
    """(path, {name, document_id}, error) for a video given as a library
    document id, a file name or a path."""
    from backend.utils.media_inputs import accepted_forms, document_file, document_id_from_ref, resolve_media_ref
    text = str(ref if ref is not None else "").strip()
    if not text:
        return None, None, "a video is required"
    found = resolve_media_ref(
        text, mcp=mcp, label="video", document_path=document_file, within_install=True,
        accepted=accepted_forms(mcp=mcp, documents=True, within_install=True),
    )
    doc_id, name = document_id_from_ref(text), None
    if not found.path and doc_id is None:
        from backend.services.video_to_gif import pick_video_document
        doc, why = pick_video_document(text)
        if doc is None:
            return None, None, found.error or why
        doc_id, path = doc.id, document_file(doc.id)
        if not path:
            return None, None, f"{doc.filename} is in the library but its file is missing"
        return path, {"name": doc.filename, "document_id": doc_id}, None
    if not found.path:
        return None, None, found.error or "video not found"
    if doc_id is not None:
        from backend.models import Document, db
        doc = db.session.get(Document, doc_id)
        name = doc.filename if doc else None
    return found.path, {"name": name or Path(found.path).name, "document_id": doc_id}, None


def _url(bid: str, path: Optional[str]) -> Optional[str]:
    return f"/api/clip-bridge/{bid}/file/{Path(path).name}" if path else None


def view(b: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(b)
    out["bridge_url"], out["joined_url"] = _url(b["id"], b.get("bridge_path")), _url(b["id"], b.get("joined_path"))
    beat = clip_bridge.heartbeat(b)
    out["heartbeat"] = None
    if b.get("status") == "running":
        out["heartbeat"] = {"phase": (beat or {}).get("phase") or "queued",
                            "elapsed_s": int(time.time() - float(b.get("run") or time.time()))}
    return out


def start_bridge(body: Dict[str, Any], mcp: bool = False) -> Dict[str, Any]:
    """Record and queue a bridge from a request body; raises BridgeError."""
    a, a_info, err = resolve_video(body.get("clip_a"), mcp=mcp)
    if err:
        raise clip_bridge.BridgeError(f"clip A: {err}")
    b, b_info, err = resolve_video(body.get("clip_b"), mcp=mcp)
    if err:
        raise clip_bridge.BridgeError(f"clip B: {err}")

    def seconds(key):
        value = body.get(key)
        return None if value in (None, "") else float(value)

    # Before a bridge is recorded: one that cannot render is not left in the list.
    clip_bridge.refuse_unready()
    made = clip_bridge.create(
        a, b, prompt=body.get("prompt"), size=body.get("size") or None, a_end=seconds("a_end"),
        b_start=seconds("b_start"), seed=body.get("seed"), even_tone=bool(body.get("even_tone")),
        adapters=body.get(ADAPTERS_KEY), text_encoder=body.get(ENCODER_KEY),
        names={"a_name": a_info["name"], "a_document_id": a_info["document_id"],
               "b_name": b_info["name"], "b_document_id": b_info["document_id"]})
    return clip_bridge.start(made["id"])


@bp.get("")
def list_all():
    try:
        return jsonify({"bridges": [view(b) for b in clip_bridge.list_bridges()], "choices": clip_bridge.choices()})
    except clip_bridge.BridgeError as e:
        return jsonify({"error": str(e)}), 400


@bp.get("/probe")
def probe():
    """The shape of a clip and the sizes a bridge from it is offered at."""
    path, info, err = resolve_video(request.args.get("clip"))
    if err:
        return jsonify({"error": err}), 400
    try:
        facts = clip_bridge.probe(path)
        ratio = clip_bridge.shape_of(facts["width"], facts["height"])
        return jsonify({**info, **facts, "ratio": ratio, "sizes": clip_bridge.choices()["sizes"][ratio]})
    except clip_bridge.BridgeError as e:
        return jsonify({"error": str(e)}), 400


def _needs_comfyui(e: clip_bridge.BridgeNeedsComfyUI):
    """The 409 the page answers with the install offer."""
    from backend.services.comfyui_update_service import refusal_body
    return jsonify(refusal_body(e.missing)), 409


@bp.post("")
def create():
    try:
        return jsonify(view(start_bridge(request.get_json(silent=True) or {}))), 202
    except clip_bridge.BridgeNeedsComfyUI as e:
        return _needs_comfyui(e)
    except (clip_bridge.BridgeError, ValueError) as e:
        return jsonify({"error": str(e)}), 400


@bp.post("/write")
def write():
    """The bridge prompt box's wand: the person's words and the two end
    pictures, written into a prompt (backend/services/bridge_writer.py)."""
    from backend.services import bridge_writer
    body = request.get_json(silent=True) or {}
    a, _, err = resolve_video(body.get("clip_a"))
    if err:
        return jsonify({"error": f"clip A: {err}"}), 400
    b, _, err = resolve_video(body.get("clip_b"))
    if err:
        return jsonify({"error": f"clip B: {err}"}), 400
    prompts = body.get("prompts")
    sentence = prompts[0] if isinstance(prompts, list) and prompts else body.get("prompt") or ""

    def seconds(key):
        value = body.get(key)
        return None if value in (None, "") else float(value)

    try:
        return jsonify(bridge_writer.write(
            a, b, sentence=str(sentence), a_end=seconds("a_end"), b_start=seconds("b_start"),
            direction=body.get("direction") or None, instruction=body.get("instruction") or None))
    except (bridge_writer.BridgeWriteError, ValueError) as e:
        return jsonify({"error": str(e)}), 400


@bp.get("/<bid>")
def get(bid):
    try:
        return jsonify(view(clip_bridge.current(bid)))
    except clip_bridge.BridgeError as e:
        return jsonify({"error": str(e)}), 404


@bp.post("/<bid>/stop")
def stop(bid):
    try:
        return jsonify(view(clip_bridge.stop(bid)))
    except clip_bridge.BridgeError as e:
        return jsonify({"error": str(e)}), 404


@bp.post("/<bid>/render")
def render(bid):
    try:
        return jsonify(view(clip_bridge.start(bid))), 202
    except clip_bridge.BridgeNeedsComfyUI as e:
        return _needs_comfyui(e)
    except clip_bridge.BridgeError as e:
        return jsonify({"error": str(e)}), 409


@bp.delete("/<bid>")
def delete(bid):
    try:
        clip_bridge.delete(bid)
    except clip_bridge.BridgeError as e:
        return jsonify({"error": str(e)}), 409
    return jsonify({"deleted": bid})


@bp.get("/<bid>/file/<name>")
def file(bid, name):
    try:
        base = clip_bridge.bridge_dir(bid).resolve()
    except clip_bridge.BridgeError as e:
        return jsonify({"error": str(e)}), 404
    target = (base / name).resolve()
    if target.parent != base or not target.is_file() or target.suffix.lower() != ".mp4":
        return jsonify({"error": "not found"}), 404
    return send_file(str(target), conditional=True)
