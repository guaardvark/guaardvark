"""Start and route one chat turn, the same way for every entry point.

POST /api/chat/unified, the chat:send socket event and the plan routes all
begin turns here, so a gate added in ``route_turn`` (plan mode, for one)
covers every path into the brain, including the slash-command shortcut that
runs before any routing.
"""

import contextlib
import logging
import threading
from typing import Any, Callable, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

# The message each session's current turn wrote on arrival, as
# {session_id: (turn_mark, row_id, text)}. The routes downstream (brain tiers,
# intercepts, the engine) each used to save the question themselves, late in
# the turn; they now find it here and do not write it twice, and the engine's
# history leaves it out because the turn sends it as the new message.
_ARRIVED: Dict[str, Tuple[int, int, str]] = {}
_ARRIVED_LOCK = threading.Lock()


def save_question_on_arrival(app, *, session_id: str, turn_mark: int, message: str,
                             options: Optional[Dict[str, Any]] = None, project_id=None,
                             image_url: Optional[str] = None, image_urls=None,
                             has_image: bool = False) -> Optional[int]:
    """Write the person's message before the turn does anything else.

    A turn can stall in retrieval, a model load or a wedged previous turn; the
    message must survive that, a refresh and a restart, and be in the history
    the next turn reads. Returns the row id, or None when nothing was saved.

    ``options["resend"]``: the same message sent again after a turn that could
    not be answered (Ollama was stopped, the chat model was not installed).
    Its row is already the last one in the conversation and becomes this
    turn's; a second copy is not written.
    """
    text = (message or "").strip()
    if not text or (options or {}).get("persist", True) is False:
        return None
    if (options or {}).get("resend"):
        row_id = _unanswered_question(app, session_id, text)
        if row_id is not None:
            with _ARRIVED_LOCK:
                _ARRIVED[session_id] = (turn_mark, row_id, text)
            return row_id
    extra = None
    if has_image:
        extra = {"hasImage": True, "imageUrl": image_url, "messageType": "image_upload"}
        if isinstance(image_urls, list) and len(image_urls) > 1:
            extra["imageUrls"] = list(image_urls)
    try:
        with app.app_context():
            from backend.models import LLMMessage, LLMSession, db
            session = db.session.get(LLMSession, session_id)
            if session is None:
                db.session.add(LLMSession(id=session_id, user="default", project_id=project_id))
                db.session.flush()
            elif project_id and not session.project_id:
                session.project_id = project_id
            row = LLMMessage(session_id=session_id, role="user", content=message,
                             extra_data=extra, project_id=project_id)
            db.session.add(row)
            db.session.commit()
            row_id = row.id
    except Exception:
        logger.exception("Could not save the message for session %s on arrival", session_id)
        return None
    with _ARRIVED_LOCK:
        _ARRIVED[session_id] = (turn_mark, row_id, text)
    return row_id


def _unanswered_question(app, session_id: str, text: str) -> Optional[int]:
    """Row id of ``text`` when it is the conversation's last message and the
    person's own, else None."""
    try:
        with app.app_context():
            from backend.models import LLMMessage
            last = (LLMMessage.query.filter_by(session_id=session_id)
                    .order_by(LLMMessage.timestamp.desc(), LLMMessage.id.desc()).first())
            if last is not None and last.role == "user" and (last.content or "").strip() == text:
                return last.id
    except Exception:
        logger.exception("Could not look up the last message of session %s", session_id)
    return None


def arrived_question(session_id: str, text: Optional[str] = None) -> Optional[int]:
    """Row id of the message the session's current turn saved on arrival.

    With ``text``, only when that is the same message: a save of anything else
    (a slash command's display line, a plan step) is a different row.
    """
    with _ARRIVED_LOCK:
        entry = _ARRIVED.get(session_id)
    if not entry:
        return None
    if text is not None and (text or "").strip() != entry[2]:
        return None
    return entry[1]


def forget_arrived_question(session_id: str, turn_mark: int) -> None:
    """The turn is over (or never started): its message is ordinary history now."""
    with _ARRIVED_LOCK:
        entry = _ARRIVED.get(session_id)
        if entry and entry[0] == turn_mark:
            _ARRIVED.pop(session_id, None)


def build_router(app) -> Tuple[Any, Any, Optional[str]]:
    """(agent_brain, legacy_engine, error) for a turn.

    AgentBrain is the router whenever it is enabled; the legacy engine is
    used only when GUAARDVARK_AGENT_BRAIN=false. An enabled brain that is not
    ready is an error, never a silent fallback.
    """
    from backend.config import AGENT_BRAIN_ENABLED

    brain_state = getattr(app, "brain_state", None)
    if AGENT_BRAIN_ENABLED:
        if brain_state and brain_state.is_ready:
            try:
                from backend.services.agent_brain import AgentBrain
                return AgentBrain(state=brain_state), None, None
            except Exception as e:
                logger.error(f"AgentBrain could not be built: {e}", exc_info=True)
        return None, None, "AgentBrain enabled but not ready (brain_state missing or !is_ready)."

    llm = app.config.get("LLAMA_INDEX_LLM")
    if not llm:
        try:
            from backend.utils.llm_service import get_llm_for_startup
            llm = get_llm_for_startup()
            app.config["LLAMA_INDEX_LLM"] = llm
        except Exception as e:
            logger.error(f"Failed to create LLM instance: {e}")
            return None, None, "LLM not available. Check Ollama is running."
    try:
        from backend.tools.tool_registry_init import initialize_all_tools
        registry = initialize_all_tools()
    except Exception as e:
        logger.error(f"Failed to initialize tool registry: {e}")
        return None, None, "Tool registry unavailable"
    from backend.services.unified_chat_engine import UnifiedChatEngine
    return None, UnifiedChatEngine(registry, llm), None


def make_session_emit(session_id: str, turn_mark: int, log_tag: str = "UNIFIED-EMIT") -> Callable:
    """An emit function for a turn: events go to the session's room until a
    newer message replaces the turn."""
    from backend.services.tool_activity import broadcast_tool_activity
    from backend.services.unified_chat_engine import turn_replaced
    from backend.socketio_instance import socketio

    def emit_fn(event, data_payload):
        data_payload["session_id"] = session_id
        if turn_replaced(session_id, turn_mark):
            # Stopped and replaced by a newer message: the room belongs to that
            # turn now, and this one's late events would end or garble it.
            return
        if socketio.server is None:
            logger.warning(f"SocketIO server not initialized, dropping event {event} for session {session_id}")
            return
        try:
            is_think = event == "chat:thinking"
            is_agent_think = is_think and data_payload.get("source") == "agent_loop"
            log_payload = {
                "iter": data_payload.get("iteration"),
                "status": data_payload.get("status"),
                "has_reasoning": bool(data_payload.get("reasoning")) if is_think else None,
                "reasoning_preview": (str(data_payload.get("reasoning", ""))[:80] + "...") if is_agent_think else None,
                "response_preview": (str(data_payload.get("response", ""))[:60] + "...") if event == "chat:complete" else None,
            }
            logger.info(
                f"[{log_tag}] {event} room={session_id} agent_think={is_agent_think} "
                f"keys={list(data_payload.keys()) if isinstance(data_payload, dict) else type(data_payload)} "
                f"payload={log_payload}"
            )
            socketio.emit(event, data_payload, room=session_id)
            broadcast_tool_activity(event, data_payload)
        except Exception as emit_err:
            logger.warning(f"Failed to emit {event}: {emit_err}")

    return emit_fn


class CollectedReply:
    """What a turn answered, for a caller that waits for it instead of
    listening on the socket."""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.complete: Optional[Dict[str, Any]] = None
        self.error: Optional[str] = None
        self.declined: list = []

    def result(self) -> Dict[str, Any]:
        payload = self.complete or {}
        out = {"response": payload.get("response") or ""}
        # aborted: a newer message stopped this turn and the text is not an
        # answer. pending_media: renders still running, to follow by job.
        for key in ("iterations", "request_id", "message_id", "provenance", "generated_images",
                    "generated_videos", "files", "aborted", "pending_media"):
            if payload.get(key) is not None:
                out[key] = payload[key]
        if self.declined:
            out["approval_declined"] = self.declined
        return out


def collecting_emit(emit_fn: Callable, session_id: str) -> Tuple[Callable, CollectedReply]:
    """Wrap a turn's emit function so its final reply can be waited for.

    Events still reach the session's room. A caller that waits cannot show an
    approval card, so a card is answered "no" at once instead of holding the
    turn for the approval timeout; the tools it named are listed in the reply.
    """
    reply = CollectedReply()

    def emit(event, payload):
        emit_fn(event, payload)
        if event == "chat:complete":
            reply.complete = dict(payload or {})
            reply.done.set()
        elif event == "chat:error":
            reply.error = str((payload or {}).get("error") or "the turn failed")
            reply.done.set()
        elif event == "chat:tool_approval_request":
            from backend.services.unified_chat_engine import set_approval_response
            reply.declined.extend((payload or {}).get("tools") or [])
            set_approval_response(session_id, False, approval_id=(payload or {}).get("approval_id"))

    return emit, reply


class TurnFailed(RuntimeError):
    """A waited-for turn ended without a reply."""


def run_turn_sync(app, *, session_id: str, message: str, options: Optional[Dict[str, Any]] = None,
                  project_id=None, log_tag: str = "SYNC_TURN") -> Dict[str, Any]:
    """Run one turn on the live path on this thread and return its reply.

    The same route as a message typed in the web UI (plan mode, slash
    shortcuts, the brain), for callers that want the answer as a return value.
    Raises TurnFailed when the turn errors or ends without a reply.
    """
    from backend.services.unified_chat_engine import begin_new_turn

    options = dict(options or {})
    agent_brain, engine, router_error = build_router(app)
    if router_error:
        raise TurnFailed(router_error)
    turn_mark = begin_new_turn(session_id)
    emit_fn, reply = collecting_emit(make_session_emit(session_id, turn_mark, log_tag), session_id)
    save_question_on_arrival(app, session_id=session_id, turn_mark=turn_mark, message=message,
                             options=options, project_id=project_id)
    run_chat_turn(
        session_id=session_id, turn_mark=turn_mark, emit_fn=emit_fn, is_voice_message=False,
        body=lambda: route_turn(session_id=session_id, message=message, options=options,
                                emit_fn=emit_fn, app=app, project_id=project_id,
                                agent_brain=agent_brain, engine=engine, log_tag=log_tag),
        log_tag=log_tag,
    )
    if reply.error:
        raise TurnFailed(reply.error)
    if reply.complete is None:
        raise TurnFailed("the turn ended without a reply")
    return reply.result()


# A prepared prompt (explain this code, resolve this conflict) is answered by
# the chat model and nothing else: its text is material, not a request, so no
# shortcut reads it as "draw ..." and nothing in it is filed as a memory.
ANSWER_ONLY_OPTIONS = {"skip_tools": True, "skip_direct_intercepts": True, "skip_memory_capture": True}


def answer_engine(app) -> Tuple[Any, Any]:
    """(engine, brain_state) for an answer-only reply: the brain's model and
    tool registry when it is ready, else the engine the app runs without the
    brain (GUAARDVARK_AGENT_BRAIN=false). Raises TurnFailed when neither is."""
    from backend.services.unified_chat_engine import UnifiedChatEngine

    brain_state = getattr(app, "brain_state", None)
    if brain_state and brain_state.is_ready:
        return UnifiedChatEngine(tool_registry=brain_state.tool_registry, llm_instance=brain_state.llm,
                                 max_iterations=1), brain_state
    _brain, engine, error = build_router(app)
    if engine is None:
        raise TurnFailed(error or "the chat engine is not ready")
    engine.max_iterations = 1
    return engine, None


def ask_once(app, *, session_id: str, message: str, use_rag: bool = True,
             system_prompt: Optional[str] = None, project_id=None,
             log_tag: str = "ASK_ONCE") -> str:
    """One reply from the chat engine with no tools, for a feature that sends
    the model a prepared prompt (explain this code, write this function).

    Goes through UnifiedChatEngine with the brain's state, so the model, its
    window, the saved memories and the history rules are the chat's own.
    ``system_prompt`` replaces the chat's system prompt. Raises TurnFailed.
    """
    from backend.services.unified_chat_engine import begin_new_turn

    engine, brain_state = answer_engine(app)
    options: Dict[str, Any] = {"use_rag": bool(use_rag), **ANSWER_ONLY_OPTIONS}
    if system_prompt:
        options["system_prompt"] = system_prompt
    turn_mark = begin_new_turn(session_id)
    emit_fn, reply = collecting_emit(make_session_emit(session_id, turn_mark, log_tag), session_id)
    run_chat_turn(
        session_id=session_id, turn_mark=turn_mark, emit_fn=emit_fn, is_voice_message=False,
        body=lambda: engine.chat(session_id=session_id, message=message, options=options,
                                 emit_fn=emit_fn, app=app, project_id=project_id,
                                 brain_state=brain_state, skip_tools=True),
        log_tag=log_tag,
    )
    if reply.error:
        raise TurnFailed(reply.error)
    text = (reply.complete or {}).get("response")
    if not (isinstance(text, str) and text.strip()):
        raise TurnFailed("the model returned no text")
    return text


def route_turn(
    *,
    session_id: str,
    message: str,
    options: Dict[str, Any],
    emit_fn: Callable,
    app,
    project_id=None,
    image_data=None,
    image_url=None,
    is_voice_message: bool = False,
    agent_brain=None,
    engine=None,
    log_tag: str = "UNIFIED_API",
) -> None:
    """Route one turn: plan mode first, then slash shortcuts, then the brain
    (or the legacy engine). A caller that sends a prepared prompt
    (options["answer_only"]) gets the chat model's reply and no routing."""
    if options.get("answer_only"):
        try:
            answer, brain_state = answer_engine(app)
        except TurnFailed as e:
            emit_fn("chat:error", {"error": str(e), "session_id": session_id})
            return
        answer.chat(session_id=session_id, message=message, options={**options, **ANSWER_ONLY_OPTIONS},
                    emit_fn=emit_fn, app=app, project_id=project_id, brain_state=brain_state,
                    skip_tools=True)
        return

    # Plan mode sits in front of everything that can act, the no-model slash
    # shortcut included. The flag comes from the session row, never the client.
    if options.get("plan_mode") and not options.get("plan_step"):
        from backend.services.plan_mode import handle_turn
        if handle_turn(session_id=session_id, message=message, options=options, emit_fn=emit_fn,
                       app=app, project_id=project_id, image_data=image_data, image_url=image_url,
                       is_voice_message=is_voice_message, agent_brain=agent_brain, engine=engine):
            return

    # Direct tool / slash intercept (/imagine etc.) runs before any routing,
    # with no model involved.
    try:
        from backend.services.slash_command_executor import run_direct_tool_turn
        if run_direct_tool_turn(options, message, session_id, emit_fn, app,
                                project_id=project_id, log_tag=log_tag, image_data=image_data):
            return
    except Exception as _dir_e:
        logger.debug(f"Direct intercept pre-check skipped or failed (will route normally): {_dir_e}")

    if agent_brain is not None:
        agent_brain.process(
            session_id=session_id,
            message=message,
            options=options,
            emit_fn=emit_fn,
            app=app,
            project_id=project_id,
            image_data=image_data,
            image_url=image_url,
            is_voice_message=is_voice_message,
        )
    elif engine is not None:
        engine.chat(session_id, message, options, emit_fn, app=app,
                    project_id=project_id, image_data=image_data, image_url=image_url,
                    is_voice_message=is_voice_message)
    else:
        raise RuntimeError("No routing engine available")


def run_chat_turn(
    *,
    session_id: str,
    turn_mark: int,
    emit_fn: Callable,
    is_voice_message: bool,
    body: Callable[[], None],
    log_tag: str = "UNIFIED_API",
) -> None:
    """Run ``body`` as the session's chat turn on the current thread.

    Binds the turn so Stop reaches it, holds background work while it runs,
    lets the screen agent stream its steps into the chat, and reports a crash
    as chat:error.
    """
    from backend.services import job_arbiter
    from backend.services.agent_control_service import set_chat_emit_fn, set_chat_stop_check
    from backend.services.unified_chat_engine import begin_turn, end_turn, is_aborted

    begin_turn(session_id, turn_mark)
    interactive_turn = contextlib.ExitStack()
    interactive_turn.enter_context(
        job_arbiter.interactive("voice_chat" if is_voice_message else "chat", session_id)
    )
    try:
        logger.info(f"[{log_tag}] chat turn thread start session={session_id}")
        # agent_control tools (agent_task_execute etc.) stream their
        # see-think-act steps through this thread-local emitter.
        set_chat_emit_fn(emit_fn)
        set_chat_stop_check(lambda: is_aborted(session_id))
        body()
    except Exception as e:
        logger.error(f"[{log_tag}] chat turn error: {e}", exc_info=True)
        emit_fn("chat:error", {"error": str(e)})
    finally:
        interactive_turn.close()
        end_turn(session_id)
        forget_arrived_question(session_id, turn_mark)
        # The next turn on this thread gets a fresh emitter.
        try:
            set_chat_emit_fn(None)
            set_chat_stop_check(None)
        except Exception:
            pass
