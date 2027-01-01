"""
Unified Chat API
Single endpoint that gives the LLM tool access + RAG + conversation history.
Response streamed via Socket.IO events.
"""

import logging
import time
import threading
import uuid
from pathlib import Path

from flask import Blueprint, current_app, request, jsonify
from backend.services.tool_activity import broadcast_tool_activity
from backend.socketio_instance import (
    CHAT_ATTACHMENT_MAX_BYTES,
    chat_attachment_too_large,
    chat_attachments,
)
from backend.utils.response_utils import success_response

logger = logging.getLogger(__name__)

unified_chat_bp = Blueprint("unified_chat", __name__, url_prefix="/api/chat/unified")

# Limits the chat UI needs before it sends. Its own blueprint because the
# unified one is mounted under /api/chat/unified and this is not a chat call.
chat_config_bp = Blueprint("chat_config", __name__, url_prefix="/api/chat")


@chat_config_bp.route("/config", methods=["GET"])
def chat_config():
    """
    GET /api/chat/config
    Returns { success, data: { attachment_max_bytes } }. The attachment limit
    is declared once, in backend/socketio_instance.py, and enforced on both
    POST /api/chat/unified and the chat:send socket event.
    """
    return success_response(data={"attachment_max_bytes": CHAT_ATTACHMENT_MAX_BYTES})


@chat_config_bp.route("/pending-approvals", methods=["GET"])
def pending_approvals():
    """
    GET /api/chat/pending-approvals?session_id=<id>
    Returns { pending: [card] }: the session's tool approval card still waiting,
    for a client that missed chat:tool_approval_request while it was disconnected.
    """
    from backend.services.unified_chat_engine import pending_approval_cards

    session_id = (request.args.get("session_id") or "").strip()
    if not session_id:
        return jsonify({"error": "session_id is required"}), 400
    return jsonify({"pending": pending_approval_cards(session_id)})

# Per-session in-flight chat threads. Without this, a stuck Ollama vision call
# would let retries pile up forever — every retry spawned a fresh thread that
# also hit Ollama, compounding the wedge. New requests for a session that's
# already running get a 409 instead.
_inflight: dict = {}
_inflight_lock = threading.Lock()
# Threads a hard abort released: still running, but already stopped and muted
# (turn_replaced), so the next turn on the session may take their slot.
_released_by_abort: dict = {}
# How long a new turn waits for the previous turn on the session to notice its
# stop flag and exit before replacing it or refusing.
INFLIGHT_GRACE_S = 1.5


def release_turn_slot(session_id: str) -> bool:
    """After a hard abort: let the next turn on the session take the slot.

    A thread that is still running stays in the slot, so the next turn first
    waits for it to exit and only then replaces it; dropping it here let a new
    turn start beside it. Returns True when there was a slot to release.
    """
    with _inflight_lock:
        existing = _inflight.get(session_id)
        if existing is None:
            return False
        if existing.is_alive():
            _released_by_abort[session_id] = existing
        else:
            _inflight.pop(session_id, None)
        return True


def start_turn_thread(session_id: str, target, name: str):
    """Run ``target`` as the session's one chat turn; None when the slot is held.

    Called after begin_new_turn() has stopped the previous turn. Waits up to
    INFLIGHT_GRACE_S for that turn's thread to exit. A thread still running
    after a hard abort is replaced (its events are already dropped by
    turn_replaced); any other live thread keeps the slot and this returns None.
    Shared by POST /api/chat/unified and chat:send so the two never run two
    turns on one session at once.
    """
    with _inflight_lock:
        existing = _inflight.get(session_id)
    if existing is not None and existing.is_alive() and existing is not threading.current_thread():
        existing.join(timeout=INFLIGHT_GRACE_S)

    def _run():
        try:
            target()
        finally:
            with _inflight_lock:
                if _inflight.get(session_id) is threading.current_thread():
                    _inflight.pop(session_id, None)

    with _inflight_lock:
        existing = _inflight.get(session_id)
        if existing is not None and existing.is_alive():
            if _released_by_abort.get(session_id) is not existing:
                return None
            logger.warning(
                f"[UNIFIED_CHAT] session {session_id}: replacing a turn that was "
                f"hard-aborted and has not exited yet"
            )
        _released_by_abort.pop(session_id, None)
        thread = threading.Thread(target=_run, daemon=True, name=name)
        _inflight[session_id] = thread
        thread.start()
        return thread


def _project_root_dir(value) -> str | None:
    """value when it names an existing folder, else None.

    The chat page guesses a root from the first /x/y path in the message, so
    an API route or a file path can arrive here; only a folder may root
    GUAARDVARK.md and code search for the turn.
    """
    if not value:
        return None
    try:
        if Path(str(value)).expanduser().is_dir():
            return str(value)
    except (OSError, ValueError, RuntimeError):
        pass
    logger.debug("[UNIFIED_CHAT] project_root %r is not a folder; ignored", value)
    return None


def _merge_session_mode_options(session_id: str, options: dict | None) -> dict:
    """Merge persisted session mode into per-request routing options."""
    from backend.services.plan_mode import SERVER_ONLY_OPTIONS, default_plan_mode, plan_mode_supported

    merged = {k: v for k, v in (options or {}).items() if k not in SERVER_ONLY_OPTIONS}
    client_agent_screen_active = bool(merged.get("agent_screen_active", False))
    merged["agent_screen_active"] = client_agent_screen_active

    try:
        from backend.models import LLMSession, db

        session = db.session.get(LLMSession, session_id)
        session_mode = (session.mode if session and session.mode else "chat").strip()
        merged["session_mode"] = session_mode
        if session_mode == "agent":
            merged["agent_screen_active"] = True
        if session is None and default_plan_mode() and plan_mode_supported(session_id):
            # "Start new chats in plan mode": the row is made now so the
            # setting holds for every turn of the chat, not just its first.
            session = LLMSession(id=session_id, user="default", plan_mode=True)
            db.session.add(session)
            db.session.commit()
        merged["plan_mode"] = bool(session is not None and session.plan_mode)
    except Exception as exc:
        logger.warning(
            "[UNIFIED_CHAT] Failed to load session mode for %s: %s",
            session_id,
            exc,
        )

    return merged


def _note_caller(session_id: str) -> None:
    """Tell the engine whether the device behind this request may approve tools."""
    from backend.services.unified_chat_engine import note_turn_caller
    from backend.utils.auth_guard import caller_may_approve_tools
    note_turn_caller(session_id, caller_may_approve_tools())


def _save_chat_image(image_data) -> str | None:
    """Write one base64 chat picture under the uploads folder and return its
    history URL, or ``None`` when it could not be saved (the turn still runs)."""
    try:
        import os, base64 as b64mod
        from backend.config import UPLOAD_DIR
        img_dir = os.path.join(UPLOAD_DIR, "chat_images")
        os.makedirs(img_dir, exist_ok=True)
        raw_bytes = b64mod.b64decode(image_data)
        # Detect actual image format from magic bytes
        ext = "png"  # default
        if raw_bytes[:4] == b"\x89PNG":
            ext = "png"
        elif raw_bytes[:3] == b"\xff\xd8\xff":
            ext = "jpg"
        elif raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
            ext = "webp"
        elif b"ftypavif" in raw_bytes[:32] or b"ftypavis" in raw_bytes[:32]:
            ext = "avif"
        elif b"ftypheic" in raw_bytes[:32] or b"ftypheix" in raw_bytes[:32]:
            ext = "heic"
        fname = f"chat_image_{uuid.uuid4().hex[:12]}.{ext}"
        with open(os.path.join(img_dir, fname), "wb") as f:
            f.write(raw_bytes)
        logger.info(f"Saved unified chat image: {fname} ({ext})")
        return f"/api/enhanced-chat/vision/image/{fname}"
    except Exception as img_err:
        logger.warning(f"Failed to save chat image: {img_err}")
        return None


def _vision_plugin_running() -> bool:
    try:
        from backend.plugins.plugin_base import PluginStatus
        from backend.plugins.plugin_manager import get_plugin_manager
        return get_plugin_manager().get_status("vision_pipeline") == PluginStatus.RUNNING
    except Exception:
        return False


def _camera_frame_options(camera_frame_id) -> dict:
    """``camera_frame`` (and its age) for this turn, or nothing.

    A frame id from the browser camera wins; a stale or unknown id attaches
    nothing rather than falling back to another camera.
    """
    if isinstance(camera_frame_id, str) and camera_frame_id.strip():
        from backend.services.live_camera_store import get_live_camera_store
        frame = get_live_camera_store().take_for_turn(camera_frame_id)
        if not frame:
            logger.info("[UNIFIED_CHAT] camera frame id unknown or stale; no frame attached")
            return {}
        return {"camera_frame": frame["b64"], "camera_frame_age_s": frame["age_s"]}
    if not _vision_plugin_running():
        return {}
    try:
        from backend.utils.vision_context_utils import get_active_camera_frame
        camera_frame = get_active_camera_frame()
        if camera_frame:
            return {"camera_frame": camera_frame}
    except Exception:
        pass
    return {}


@unified_chat_bp.route("", methods=["POST"])
def unified_chat():
    """
    POST /api/chat/unified
    Body: { session_id, message, options: { use_rag, chat_mode }, wait? }
    Returns immediate ack; actual response streamed via Socket.IO.

    With ``wait: true`` the request holds until the turn answers and returns
    the reply as ``data.response`` (the same turn, for a caller with no
    socket: a script, ``guaardvark chat --no-stream``). ``wait_timeout``
    (seconds, default 900) bounds the hold; the turn keeps running past it
    and its reply is in the history. Approval cards are declined, since the
    caller cannot show one.
    """
    data = request.get_json(silent=True)
    if not data:
        return jsonify({"success": False, "error": "Invalid JSON body"}), 400

    message = data.get("message", "").strip()
    # Optional base64-encoded pictures: ``images`` (several) or ``image`` (one).
    # The first is the turn's primary picture; the rest ride along as
    # ``attached_images`` for the model to see. Image tools edit the first.
    attached_images = chat_attachments(data)
    image_data = attached_images[0] if attached_images else None
    raw_options = data.get("options", {})
    options = raw_options if isinstance(raw_options, dict) else {}
    has_direct_tool = bool(
        options.get("direct_tool")
        or options.get("slash_command")
    )

    if not message and not image_data and not has_direct_tool:
        return jsonify({"success": False, "error": "Message or image is required"}), 400

    too_large = chat_attachment_too_large(attached_images)
    if too_large:
        return jsonify({
            "success": False,
            "error": too_large,
            "code": "attachment_too_large",
            "attachment_max_bytes": CHAT_ATTACHMENT_MAX_BYTES,
        }), 413

    # If image provided but no message, set a default
    if not message and image_data:
        message = "Describe these images." if len(attached_images) > 1 else "Describe this image."
    if not message and has_direct_tool:
        slash = (options.get("slash_command") or options.get("direct_tool") or "").strip()
        args = (options.get("slash_args") or "").strip()
        message = f"/{slash.lstrip('/')} {args}".strip() if slash else "direct tool"

    session_id = data.get("session_id") or str(uuid.uuid4())
    from backend.utils.session_ids import session_id_refusal
    _too_long = session_id_refusal(session_id)
    if _too_long:
        return jsonify({"error": _too_long}), 400
    is_voice_message = bool(data.get("is_voice_message", False))
    request_id = str(uuid.uuid4())
    project_id = data.get("project_id")
    # Support project_root for loading GUAARDVARK.md and project-specific context.
    # This enables consistent "analyze dragged folder" experience in CLI and GUI.
    options_root = options.pop("project_root", None)
    options_camel_root = options.pop("projectRoot", None)
    project_root = _project_root_dir(
        data.get("project_root") or data.get("projectRoot")
        or options_root or options_camel_root
    )
    if not project_root and project_id:
        # A chat in a project with a folder works in that folder: its
        # instructions file is loaded and the code tools look there.
        from backend.services.project_root import project_root_for
        project_root = project_root_for(project_id)
    if project_root:
        options["project_root"] = project_root
    options = _merge_session_mode_options(session_id, options)
    _note_caller(session_id)
    # The same id must reach the brain and the engine, so the ack, the socket
    # events and the saved row all name one turn.
    options["request_id"] = request_id
    try:
        from backend.services.turn_router import chat_surface
        options["surface"] = chat_surface(session_id, is_voice_message).value
    except Exception as e:
        logger.debug(f"chat surface not set: {e}")

    # Also forward to direct-tool for slash commands etc.
    if project_root and "project_root" not in options:
        options["project_root"] = str(project_root)

    # Abort any still-running generation on this session — a new message from
    # the user means "stop what you're doing and listen to this instead."
    # Without this, the old thread keeps running (and its agent_task_execute
    # keeps the agent locked, so the new task gets "Agent already active").
    # The new turn's mark is taken now, so a Stop that arrives while it is
    # still starting up is not lost.
    from backend.services.unified_chat_engine import begin_new_turn
    turn_mark = begin_new_turn(session_id)

    logger.info(
        f"[UNIFIED_CHAT] request_id={request_id[:8]} session={session_id} "
        f"project={project_id} message={message[:80]!r}"
    )
    if project_id is not None:
        try:
            project_id = int(project_id)
        except (ValueError, TypeError):
            project_id = None

    # AgentBrain routes every turn while it is enabled; the legacy engine only
    # when GUAARDVARK_AGENT_BRAIN=false. Never a silent fallback.
    from backend.services.chat_turn import build_router, make_session_emit, route_turn, run_chat_turn
    app = current_app._get_current_object()
    agent_brain, engine, router_error = build_router(app)
    if router_error:
        logger.error(f"[UNIFIED_CHAT] {router_error}")
        return jsonify({"success": False, "error": router_error}), 503

    emit_fn = make_session_emit(session_id, turn_mark)
    waited_reply = None
    if data.get("wait"):
        from backend.services.chat_turn import collecting_emit
        emit_fn, waited_reply = collecting_emit(emit_fn, session_id)

    # Save the attached pictures for chat history, one URL per picture in
    # attach order, ``None`` where a save failed so the positions stay
    # aligned with the pictures (and their names). The first one's URL is
    # the row's ``imageUrl``; all of them are ``imageUrls`` when there are
    # several.
    image_urls = [_save_chat_image(img) for img in attached_images]
    image_url = image_urls[0] if image_urls else None

    # The server alone decides what the engine sees as attached this turn.
    options.pop("attached_images", None)
    options.pop("attached_image_urls", None)
    if len(attached_images) > 1:
        options["attached_images"] = attached_images
        if any(image_urls):
            options["attached_image_urls"] = image_urls

    # The live camera frame rides along as camera context, not as the user's
    # picture (which would skip RAG and make the frame an edit_image source).
    # Only the server sets it: the browser names a frame it posted to
    # /api/camera/frames, and without one the Vision Pipeline plugin's camera
    # is asked, but only while that plugin is running.
    options.pop("camera_frame", None)
    options.pop("camera_frame_age_s", None)
    camera_frame_id = options.pop("camera_frame_id", None)
    if not image_data:
        options.update(_camera_frame_options(camera_frame_id))

    # Written now, before the turn can stall, so a refresh or a restart never
    # loses it and the next turn sees it even if this one never answers.
    from backend.services.chat_turn import forget_arrived_question, save_question_on_arrival
    save_question_on_arrival(
        app, session_id=session_id, turn_mark=turn_mark, message=message, options=options,
        project_id=project_id, image_url=image_url, image_urls=image_urls,
        has_image=bool(image_data),
    )

    def run_engine():
        run_chat_turn(
            session_id=session_id,
            turn_mark=turn_mark,
            emit_fn=emit_fn,
            is_voice_message=is_voice_message,
            body=lambda: route_turn(
                session_id=session_id,
                message=message,
                options=options,
                emit_fn=emit_fn,
                app=app,
                project_id=project_id,
                image_data=image_data,
                image_url=image_url,
                is_voice_message=is_voice_message,
                agent_brain=agent_brain,
                engine=engine,
            ),
        )

    # The previous turn was stopped above (begin_new_turn); give its thread a
    # moment to notice and exit. A thread that is still alive and was not
    # hard-aborted is wedged (stuck Ollama call, frozen tool): refuse.
    thread = start_turn_thread(session_id, run_engine, f"unified-chat-{request_id[:8]}")
    if thread is None:
        forget_arrived_question(session_id, turn_mark)
        logger.warning(
            f"[UNIFIED_CHAT] Rejecting request {request_id[:8]} — session "
            f"{session_id} has a wedged chat thread that didn't unwind "
            f"after abort signal"
        )
        return jsonify({
            "success": False,
            "error": "The last answer in this chat is still being stopped. "
                     "Send your message again in a moment, or start a new chat.",
            "request_id": request_id,
        }), 409

    if waited_reply is not None:
        try:
            wait_s = max(1.0, min(float(data.get("wait_timeout") or 900), 3600.0))
        except (TypeError, ValueError):
            wait_s = 900.0
        deadline = time.monotonic() + wait_s
        while not waited_reply.done.wait(timeout=1.0):
            if not thread.is_alive() or time.monotonic() >= deadline:
                break
        if waited_reply.error:
            return jsonify({"success": False, "error": waited_reply.error,
                            "request_id": request_id, "session_id": session_id}), 500
        if waited_reply.complete is None:
            running = thread.is_alive()
            return jsonify({
                "success": False,
                "error": ("The reply is still being written; read it from the chat history when it is done."
                          if running else "The turn ended without a reply."),
                "still_running": running, "request_id": request_id, "session_id": session_id,
            }), 504 if running else 500
        return jsonify({"success": True, "request_id": request_id, "session_id": session_id,
                        "data": waited_reply.result()})

    return jsonify({
        "success": True,
        "request_id": request_id,
        "session_id": session_id,
    })


@unified_chat_bp.route("/direct-tool", methods=["POST"])
def direct_tool_sync():
    """
    POST /api/chat/unified/direct-tool
    Synchronous direct tool execution (CLI /imagine parity with browser slash commands).
    Body: { tool, params, session_id?, slash_command? }
    """
    data = request.get_json(silent=True) or {}
    from backend.services.slash_command_executor import resolve_slash_direct_tool

    options = {
        "direct_tool": data.get("tool"),
        "direct_tool_params": data.get("params") or {},
        "slash_command": data.get("slash_command"),
        "slash_args": data.get("slash_args") or "",
    }
    # Forward project_root for GUAARDVARK.md etc. in direct tool calls too
    project_root = _project_root_dir(data.get("project_root"))
    if project_root:
        options["project_root"] = project_root
    tool_name, params = resolve_slash_direct_tool(options)
    if not tool_name:
        return jsonify({"success": False, "error": "tool or slash_command required"}), 400

    session_id = data.get("session_id") or "cli_direct"
    from backend.utils.session_ids import session_id_refusal
    _too_long = session_id_refusal(session_id)
    if _too_long:
        return jsonify({"error": _too_long}), 400
    from backend.services.plan_mode import plan_mode_refusal
    _registry = getattr(getattr(current_app, "brain_state", None), "tool_registry", None)
    _planning = plan_mode_refusal(session_id, tool_name, _registry)
    if _planning:
        return jsonify({"success": False, "error": _planning, "plan_mode": True}), 409

    # Sanitize image prompts at the API boundary so CLI /imagine and browser
    # direct-tool share the same pure-visual text (and never hit NameError on
    # an undefined project_root).
    if tool_name == "generate_image" and isinstance(params, dict) and params.get("prompt"):
        try:
            from backend.services.image_prompt_sanitize import sanitize_image_prompt
            cleaned = sanitize_image_prompt(params.get("prompt"))
            if cleaned:
                params = {**params, "prompt": cleaned}
        except Exception:
            pass

    if project_root:
        options["project_root"] = project_root

    try:
        from backend.tools.tool_registry_init import initialize_all_tools
        from backend.services.unified_chat_engine import UnifiedChatEngine
        from backend.utils.llm_service import get_llm_for_startup

        registry = initialize_all_tools()
        engine = UnifiedChatEngine(tool_registry=registry, llm_instance=get_llm_for_startup())
        engine.app = current_app._get_current_object()

        def _noop_emit(_event, _payload):
            pass

        display = data.get("message") or f"/{data.get('slash_command', tool_name)}"
        with current_app.app_context():
            result = engine._run_direct_tool_execution(
                tool_name, params, session_id, _noop_emit, str(uuid.uuid4()), display,
                options,
            )
        return jsonify({"success": result.get("success", False), **result})
    except Exception as exc:
        logger.error("direct-tool sync failed: %s", exc, exc_info=True)
        return jsonify({"success": False, "error": str(exc)}), 500


@unified_chat_bp.route("/<session_id>/history", methods=["GET"])
def get_history(session_id):
    """
    GET /api/chat/unified/<session_id>/history
    Returns conversation history for a session.
    """
    limit = request.args.get("limit", 50, type=int)

    try:
        from backend.models import LLMSession, LLMMessage, db

        session = db.session.get(LLMSession, session_id)
        if not session:
            return jsonify({"success": True, "messages": []})

        messages = (
            LLMMessage.query
            .filter_by(session_id=session_id)
            .order_by(LLMMessage.timestamp.asc())
            .limit(limit)
            .all()
        )

        from backend.utils.screenshot_urls import sign_screenshot_urls

        # Screenshot links are signed as they go out, so messages saved before
        # a secret change (or before links were signed) still show them.
        return jsonify({
            "success": True,
            "messages": sign_screenshot_urls([m.to_dict() for m in messages]),
            "session_id": session_id,
        })
    except Exception as e:
        logger.error(f"Failed to get history for {session_id}: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@unified_chat_bp.route("/<session_id>/abort", methods=["POST"])
def abort_chat(session_id):
    """
    POST /api/chat/unified/<session_id>/abort

    Hard-kill the current generation for a session: set the cooperative abort
    flag, kill any active agent task, and clear the in-flight slot so a new
    request can claim it even if the old thread is wedged.
    """
    from backend.services.unified_chat_engine import set_abort_flag
    set_abort_flag(session_id)
    # Also kill any running agent task
    try:
        from backend.services.agent_control_service import get_agent_control_service
        service = get_agent_control_service()
        if service._active:
            service.kill()
    except Exception:
        pass

    cleared = release_turn_slot(session_id)

    try:
        from backend.socketio_instance import socketio
        socketio.emit("chat:aborted", {"session_id": session_id}, room=session_id)
    except Exception:
        pass

    return jsonify({
        "success": True,
        "message": f"Abort requested for {session_id}",
        "inflight_cleared": cleared,
    })

def resume_chat_background(session_id: str, state_id: int):
    """Resume a suspended chat session in a background thread."""
    from backend.socketio_instance import socketio
    from flask import current_app
    import threading
    
    app = current_app._get_current_object()
    
    def emit_fn(event, data_payload):
        data_payload["session_id"] = session_id
        if socketio.server is None:
            return
        socketio.emit(event, data_payload, room=session_id)
        broadcast_tool_activity(event, data_payload)
        
    def run_resume():
        with app.app_context():
            from backend.utils.llm_service import get_llm_for_startup
            from backend.tools.tool_registry_init import initialize_all_tools
            from backend.services.unified_chat_engine import UnifiedChatEngine
            
            llm = app.config.get("LLAMA_INDEX_LLM")
            if not llm:
                llm = get_llm_for_startup()
            registry = initialize_all_tools()
            engine = UnifiedChatEngine(registry, llm)
            
            # The message, options, etc are pulled from state, so we pass empty placeholders
            engine.chat(
                session_id=session_id,
                message="",
                options={},
                emit_fn=emit_fn,
                app=app,
                resume_state_id=state_id
            )
            
    socketio.start_background_task(run_resume)
