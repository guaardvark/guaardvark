"""A conversation that never runs out of memory.

Every message of a chat is saved in the database (llm_messages). The prompt
carries a running summary of everything older than the recent turns, then the
recent turns word for word. When the part not yet summarized grows past a
share of the window, the chat model folds its oldest messages into the
summary, in the background after a reply has been sent, so nobody waits for
it. A turn that starts while that runs stops it (closing the stream makes
Ollama cancel the request) and it is tried again after the next reply.

The summary call uses the chat model at the window it is loaded with, so it
never reloads the model. Anything the summary left out is still found word
for word by the recall_conversation tool.
"""

import logging
import re
import threading
import time
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# The most recent messages always go to the prompt word for word.
KEEP_RECENT_MESSAGES = 12
# The not-yet-summarized messages older than those are folded into the
# summary once they would take this share of the window.
SUMMARIZE_AT_WINDOW_SHARE = 0.15
SUMMARIZE_AT_LEAST_TOKENS = 1500
# A summary is kept to this share of the window, within these bounds (tokens).
SUMMARY_WINDOW_SHARE = 0.06
SUMMARY_TOKENS_BOUNDS = (400, 2000)
# Messages loaded after the summary; the prompt budget trims beyond this.
MAX_TAIL_MESSAGES = 400
# The most one summary call reads, so it holds the model a few seconds, not
# minutes (qwen4:35b-a3b reads ~700 tokens/s here); a longer backlog folds
# over the next replies.
MAX_FOLD_TOKENS = 6000

_turn_generation = 0
_turn_lock = threading.Lock()
_running: Dict[str, threading.Thread] = {}


def note_turn_started() -> None:
    """A chat turn is starting: a running summary call gives way to it."""
    global _turn_generation
    with _turn_lock:
        _turn_generation += 1


def _generation() -> int:
    with _turn_lock:
        return _turn_generation


def latest_summary(session_id: str):
    from backend.models import LLMSessionSummary
    return (
        LLMSessionSummary.query.filter_by(session_id=session_id)
        .order_by(LLMSessionSummary.created_at.desc(), LLMSessionSummary.id.desc())
        .first()
    )


def tail_messages(session_id: str, after_id: Optional[int], exclude_id: Optional[int] = None) -> Tuple[list, bool]:
    """Messages after ``after_id`` (all when None), oldest first, and whether
    older ones exist beyond what was loaded."""
    from backend.models import LLMMessage
    query = LLMMessage.query.filter_by(session_id=session_id)
    if after_id is not None:
        query = query.filter(LLMMessage.id > after_id)
    if exclude_id is not None:
        query = query.filter(LLMMessage.id != exclude_id)
    rows = query.order_by(LLMMessage.timestamp.desc(), LLMMessage.id.desc()).limit(MAX_TAIL_MESSAGES + 1).all()
    more = len(rows) > MAX_TAIL_MESSAGES
    rows = rows[:MAX_TAIL_MESSAGES]
    rows.reverse()
    return rows, more


def _summary_words(window: int) -> int:
    tokens = min(max(int(window * SUMMARY_WINDOW_SHARE), SUMMARY_TOKENS_BOUNDS[0]), SUMMARY_TOKENS_BOUNDS[1])
    return int(tokens * 0.75)


def _line(message) -> str:
    content = re.sub(r"\s+", " ", message.content or "").strip()
    return f"{message.role}: {content}"


_PROMPT = (
    "You keep the running memory of a conversation between a user and an assistant. "
    "Rewrite the memory so it also covers the new messages below. Keep what a reader would "
    "need to continue the conversation: names, numbers, dates, file paths, decisions, what "
    "the user asked for and prefers, what was done and what came of it, and open questions. "
    "Drop greetings and repetition. Write plain sentences in the order things happened, at most "
    "{words} words. Reply with the memory only.\n\n"
    "Memory so far:\n{previous}\n\nNew messages:\n{lines}"
)


def summarize_if_due(app, session_id: str, model: str, num_ctx: int, keep_alive=None) -> bool:
    """Fold the oldest unsummarized messages into the summary when they have
    grown past the threshold. Returns True when a new summary was saved."""
    from backend.services import context_budget
    from backend.models import LLMSessionSummary, db

    with app.app_context():
        summary = latest_summary(session_id)
        after = summary.end_message_id if summary else None
        rows, _more = tail_messages(session_id, after)
        older = rows[:-KEEP_RECENT_MESSAGES] if len(rows) > KEEP_RECENT_MESSAGES else []
        if not older:
            return False
        lines = [_line(m) for m in older]
        threshold = max(SUMMARIZE_AT_LEAST_TOKENS, int(num_ctx * SUMMARIZE_AT_WINDOW_SHARE))
        pending = context_budget.estimate(model, [{"content": "\n".join(lines)}])
        if pending < threshold:
            return False
        previous = (summary.summary if summary else "").strip() or "(nothing yet)"
        words = _summary_words(num_ctx)
        # The call must fit the loaded window: previous memory, the new lines
        # and the reply. Lines beyond that wait for the next round.
        room = min(MAX_FOLD_TOKENS,
                   int(num_ctx * 0.7) - context_budget.estimate(model, [{"content": previous}]) - words * 2)
        chosen, used = [], 0
        for message, line in zip(older, lines):
            cost = context_budget.estimate(model, [{"content": line}])
            if chosen and used + cost > room:
                break
            chosen.append(message)
            used += cost
        start_id, end_id = chosen[0].id, chosen[-1].id
        text_lines = "\n".join(_line(m)[:6000] for m in chosen)

    generation = _generation()
    prompt = _PROMPT.format(words=words, previous=previous, lines=text_lines)
    from backend.utils.ollama_resource_manager import request_options, think_payload
    import ollama
    kwargs = {"keep_alive": keep_alive} if keep_alive is not None else {}
    started = time.time()
    stream = ollama.chat(
        model=model, messages=[{"role": "user", "content": prompt}], stream=True,
        options=request_options(model, num_ctx=num_ctx, num_predict=words * 2, temperature=0.2),
        **think_payload(model), **kwargs,
    )
    parts: List[str] = []
    done_reason = None
    try:
        for chunk in stream:
            if _generation() != generation:
                logger.info(f"Conversation summary for {session_id} gave way to a new turn")
                return False
            piece = (chunk.get("message") or {}).get("content") or ""
            if piece:
                parts.append(piece)
            if chunk.get("done"):
                done_reason = chunk.get("done_reason")
    finally:
        close = getattr(stream, "close", None)
        if close:
            close()
    new_summary = "".join(parts).strip()
    if not new_summary or done_reason not in (None, "stop"):
        logger.info(f"Conversation summary for {session_id} not saved (done_reason={done_reason})")
        return False

    with app.app_context():
        db.session.add(LLMSessionSummary(
            session_id=session_id, start_message_id=start_id, end_message_id=end_id,
            summary=new_summary, message_count=len(chosen),
        ))
        db.session.commit()
    logger.info(
        f"Conversation summary for {session_id}: folded {len(chosen)} messages "
        f"(ids {start_id}-{end_id}) in {time.time() - started:.1f}s, {len(new_summary)} chars"
    )
    return True


def schedule(app, session_id: str, llm, keep_alive=None) -> None:
    """Run :func:`summarize_if_due` for ``session_id`` in the background, once at a time."""
    if app is None or llm is None or not session_id:
        return
    existing = _running.get(session_id)
    if existing and existing.is_alive():
        return
    model = getattr(llm, "model", None)
    if not model:
        return

    def _run():
        try:
            from backend.utils.ollama_resource_manager import chat_num_ctx
            num_ctx = chat_num_ctx(llm)
            # One fold per pass; a long backlog folds over the next replies.
            summarize_if_due(app, session_id, model, num_ctx, keep_alive=keep_alive)
        except Exception as exc:  # noqa: BLE001 - memory upkeep never breaks a chat
            logger.warning(f"Conversation summary for {session_id} failed: {exc}")
        finally:
            _running.pop(session_id, None)

    thread = threading.Thread(target=_run, daemon=True, name=f"chat-memory-{session_id[:8]}")
    _running[session_id] = thread
    thread.start()


def search(session_id: str, query: str, limit: int = 6, excerpt_chars: int = 700) -> List[dict]:
    """Saved messages of ``session_id`` that contain the most words of ``query``."""
    from backend.models import LLMMessage
    from sqlalchemy import or_
    words = [w for w in re.findall(r"[\w./-]{3,}", (query or "").lower())][:8]
    if not words:
        return []
    rows = (
        LLMMessage.query.filter_by(session_id=session_id)
        .filter(or_(*[LLMMessage.content.ilike(f"%{w}%") for w in words]))
        .order_by(LLMMessage.id.asc()).limit(500).all()
    )
    scored = []
    for row in rows:
        text = row.content or ""
        lower = text.lower()
        hits = sum(1 for w in words if w in lower)
        first = min((lower.find(w) for w in words if w in lower), default=0)
        start = max(0, first - excerpt_chars // 3)
        excerpt = text[start:start + excerpt_chars].strip()
        scored.append((hits, row.id, {
            "id": row.id, "role": row.role,
            "when": row.timestamp.isoformat(timespec="minutes") if row.timestamp else None,
            "excerpt": ("..." if start else "") + excerpt + ("..." if start + excerpt_chars < len(text) else ""),
        }))
    scored.sort(key=lambda item: (-item[0], item[1]))
    picked = sorted((item for item in scored[:limit]), key=lambda item: item[1])
    return [item[2] for item in picked]
