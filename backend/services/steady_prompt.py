"""A system prompt that stays the same from message to message, and a short read-ahead after each reply.

Ollama reuses what it has already read of a prompt only up to the first
difference. The tools and memories picked for each message sat at the top of
the system prompt, so every message re-read the whole conversation:
gemma4:12b on a 16 GB card took 2.3 s for a short chat and 8.5 s at 40
exchanges before its first word (2026-12-17).

Here the system prompt lists only the tools every message gets and keeps the
memories the chat started with. What one message adds (more tools, memories
only it brings) goes with that message. Models with a sliding attention window
(gemma) can resume only from saved points near the end of an earlier prompt, so
after a reply the conversation is read once more without that message's extras,
which leaves a point where the next message starts.

The memories stay at the top for a reason. With them moved to the message,
gemma4:12b wrote tool calls Ollama could not parse in short chats. Follow-up
questions at several depths of real conversations, with and without memories
(2026-12-17): no such call in 580, the right tool 578 times. With everything in
the system prompt: 1 in 420, the right tool 395 times. Test a change to this
layout on follow-ups in short chats, not only on opening messages.

Off unless ``GUAARDVARK_STEADY_PROMPT=1``.

With a fixed tool list (``GUAARDVARK_CHAT_TOOLS``, a profile's ``chat_tools``) every new chat starts with the
same words, so ``opening_pass`` has them read before the person writes. On a computer without a graphics card
that read is most of the wait: qwen3.5:4b reads about 40 tokens a second on six cores, 65 s for this prompt.
Read ahead, a new chat's first word came in under a second (qwen3.5:2b, 1,232-token opening, 2026-12-28).
"""

import hashlib
import logging
import os
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

MORE_TOOLS_HEADER = "More tools you can call for this message, in the same format as the TOOLS list:"

# Offered by message, not always: it is withheld when the app stores the fact itself.
_NOT_STEADY = frozenset({"save_memory"})


def enabled() -> bool:
    return os.environ.get("GUAARDVARK_STEADY_PROMPT", "0").strip().lower() not in ("0", "false", "no", "off")


def split_tools(selected: Iterable[str], core: Iterable[str], registered: Iterable[str]) -> Tuple[List[str], List[str]]:
    """(tools the system prompt always lists, the rest of this message's tools)."""
    known = set(registered)
    steady = [t for t in core if t in known and t not in _NOT_STEADY]
    return steady, [t for t in selected if t not in steady]


TOOLS_ENV = "GUAARDVARK_CHAT_TOOLS"
ALREADY_SAVED_NOTE = "The app has already saved this fact to memory. Do not call save_memory for it."


def fixed_tools_on() -> bool:
    return enabled() and bool(os.environ.get(TOOLS_ENV, "").strip())


def fixed_tools(registered: Iterable[str]) -> List[str]:
    """The tools every chat message gets, in the order given; [] when tools are picked for each message."""
    if not fixed_tools_on():
        return []
    known = set(registered)
    names = [t.strip() for t in os.environ[TOOLS_ENV].split(",")]
    return [t for t in dict.fromkeys(names) if t in known]


# Characters of document excerpts sent with a message when the chat model runs on the processor. At 800, about
# 190 tokens, qwen3.5:4b on six cores starts its answer about 5 s after the question; the usual five passages
# of up to 1,500 took it 10 to 40 s. The answer to 10 of 10 test questions was inside (2026-12-28).
SLOW_READ_EXCERPT_CHARS = 800


def excerpt_chars(model: Optional[str]) -> Optional[int]:
    """How much of the person's documents goes with a message, None for the usual passages. Only a chat with a
    fixed tool list on a model that is not on a graphics card is limited."""
    if not model or not fixed_tools_on():
        return None
    try:
        from backend.services.chat_keep_ready import _loaded_entry
        entry = _loaded_entry(model)
    except Exception:  # noqa: BLE001 - no answer means no limit
        return None
    if entry and entry.get("size_vram") and entry["size_vram"] >= 0.5 * (entry.get("size") or 0):
        return None
    return SLOW_READ_EXCERPT_CHARS


# What each chat's system prompt starts with: {(session, project): (memory stamp, memories)}.
_PINNED: "OrderedDict[Tuple[str, Any], Tuple[Dict[Any, str], str]]" = OrderedDict()
_PINNED_MAX = 200
_pinned_lock = threading.Lock()
# What a new chat starts with, with a fixed tool list: {project: (memory stamp, memories)}.
_OPENING: Dict[Any, Tuple[Dict[Any, str], str]] = {}
# Set while opening_pass lays out an opening with the memories added since: {project: (memory stamp, memories)}.
_refreshing = threading.local()
# When a message last came in, and how long the chat is left alone before added memories are read into the opening.
_last_message = 0.0
_QUIET_S = 60


def _memory_stamp() -> Dict[Any, str]:
    """{memory id: hash}. Changes when a memory is added, edited, switched off or deleted; recalling one does
    not change it."""
    from backend.models import AgentMemory, db

    rows = db.session.query(AgentMemory.id, AgentMemory.status, AgentMemory.type, AgentMemory.content).order_by(
        AgentMemory.id).all()
    return {r[0]: hashlib.sha1(repr(tuple(r)).encode("utf-8", "replace")).hexdigest() for r in rows}


def _still_true(held: Dict[Any, str], now: Dict[Any, str]) -> bool:
    """Whether text made from the memories in ``held`` still stands. With a fixed tool list a memory only
    added since then leaves it standing: starting over makes the computer read the whole chat again."""
    if fixed_tools_on():
        return all(now.get(k) == v for k, v in held.items())
    return held == now


def opening_memories(project_id: Any, fetch: Callable[[], str]) -> str:
    """The memories a new chat starts with, whatever its first message says. ``fetch`` runs again only when
    the stored memories changed, so a new order alone never changes the prompt. Call inside an app context.

    A memory only added since then does not change the opening either: until opening_pass has read the newer
    one in a quiet moment, it goes with the messages it concerns (pin_memories). An edited or deleted memory
    changes it at once."""
    stamp = _memory_stamp()
    newer = getattr(_refreshing, "found", None)
    with _pinned_lock:
        held = _OPENING.get(project_id)
        if held is not None and (held[0] == stamp or (newer is None and _still_true(held[0], stamp))):
            return held[1]
    text = fetch() or ""
    if newer is not None:
        newer[project_id] = (stamp, text)
        return text
    with _pinned_lock:
        _OPENING[project_id] = (stamp, text)
    return text


def _not_in(pinned: str, text: str) -> str:
    """The memories in ``text`` that ``pinned`` does not have, under their own headings."""
    kept = []
    for section in text.split("\n\n"):
        head, entries = [], []
        for line in section.split("\n"):
            if line.startswith("- "):
                entries.append(line)
            elif entries:
                entries[-1] += "\n" + line
            else:
                head.append(line)
        if entries:
            fresh = [e for e in entries if e not in pinned]
            if fresh:
                kept.append("\n".join(head + fresh))
        elif section.strip() and section not in pinned:
            kept.append(section)
    return "\n\n".join(kept)


def pin_memories(session_id: Optional[str], project_id: Any, text: str,
                 opening: Optional[str] = None) -> Tuple[str, str]:
    """(memories for the top of the system prompt, more memories to send with this message).

    ``text`` is what this message brings; ``opening`` is what a chat starts with when that does not depend on
    its first message (opening_memories).

    A chat keeps the memories its first message brought at the top, so the prompt does not change; one only
    a later message brings goes with that message. Any change to the stored memories starts over, so an
    edited or deleted memory is never repeated from here. Call inside an app context."""
    global _last_message
    if not session_id:
        return (text, "") if opening is None else (opening, _not_in(opening, text))
    _last_message = time.monotonic()
    try:
        stamp = _memory_stamp()
    except Exception as e:
        logger.debug("memories not pinned: %s", e)
        return text, ""
    key = (session_id, project_id)
    with _pinned_lock:
        held = _PINNED.get(key)
        if held is None or not _still_true(held[0], stamp):
            held = _PINNED[key] = (stamp, text if opening is None else opening)
        _PINNED.move_to_end(key)
        while len(_PINNED) > _PINNED_MAX:
            _PINNED.popitem(last=False)
    return held[1], _not_in(held[1], text)


def read_ahead(request: Dict[str, Any]) -> bool:
    """Have Ollama read ``request`` (a chat call's model, messages and options) so the next message
    resumes after it. Only on a model already loaded on the GPU at the same window: it never loads or
    reloads one, and on the CPU the read would hold up the next message."""
    import ollama

    from backend.services.chat_keep_ready import _loaded_entry
    from backend.utils.ollama_resource_manager import gpu_job_running

    if gpu_job_running():
        return False
    entry = _loaded_entry(request["model"])
    if not entry or entry.get("context_length") != request["options"].get("num_ctx"):
        return False
    if not entry.get("size_vram") or entry["size_vram"] < 0.95 * (entry.get("size") or 0):
        return False
    reply = ollama.chat(**{**request, "stream": False, "options": {**request["options"], "num_predict": 1}})
    logger.debug("read ahead: %s tokens, %.2f s", reply.get("prompt_eval_count"),
                 (reply.get("prompt_eval_duration") or 0) / 1e9)
    return True


# Stands for the person's words when the opening is laid out; the read stops where it starts.
_CUT = "@@NEXT-MESSAGE@@"
# The model server keeps a point to resume from four tokens before the end of what it read, and models with
# a running state (qwen3.5) can resume nowhere else. Three short words put that point at the end of the opening.
_PAD = "a b c"
_READ_TIMEOUT_S = 900
_opening_lock = threading.Lock()
_opening_read: Optional[str] = None


def read_opening(model: str, messages: List[Dict[str, str]], num_ctx: int, keep_alive: Any, think: Any = None) -> bool:
    """Have Ollama read ``messages`` up to where the person's next message starts. False when this
    Ollama cannot show how it lays a prompt out."""
    import requests

    from backend.config import OLLAMA_BASE_URL

    base = OLLAMA_BASE_URL.rstrip("/")
    body: Dict[str, Any] = {"model": model, "stream": False, "keep_alive": keep_alive,
                            "options": {"num_ctx": num_ctx, "num_predict": 1}}
    layout = dict(body, messages=messages + [{"role": "user", "content": _CUT}], _debug_render_only=True)
    if think is not None:
        layout["think"] = think
    shown = requests.post(f"{base}/api/chat", json=layout, timeout=_READ_TIMEOUT_S)
    shown.raise_for_status()
    text = (shown.json().get("_debug_info") or {}).get("rendered_template") or ""
    if _CUT not in text:
        return False
    reply = requests.post(f"{base}/api/generate", timeout=_READ_TIMEOUT_S,
                          json=dict(body, prompt=text.split(_CUT)[0] + _PAD, raw=True))
    reply.raise_for_status()
    done = reply.json()
    logger.info("chat read ahead: %s tokens in %.1f s", done.get("prompt_eval_count"),
                (done.get("prompt_eval_duration") or 0) / 1e9)
    return True


def read_conversation(request: Dict[str, Any]) -> bool:
    """read_ahead for a chat with a fixed tool list, on the processor too: the read stops where the next
    message starts, so a message that has to wait for it needed exactly these words. Read as a finished
    exchange instead, qwen3.5 lays the last reply out differently and starts over from the opening."""
    from backend.services.chat_keep_ready import _loaded_entry
    from backend.utils.ollama_resource_manager import gpu_job_running

    entry = _loaded_entry(request["model"])
    num_ctx = request["options"].get("num_ctx")
    if gpu_job_running() or not entry or entry.get("context_length") != num_ctx:
        return False
    return read_opening(request["model"], request["messages"], num_ctx, request.get("keep_alive"),
                        request.get("think"))


def opening_pass() -> bool:
    """Read the opening of a new chat when the loaded model has not read these words yet; True when it did.

    Runs every 30 s beside Keep ready, so a new memory, a changed rule, another model or a reload is picked up
    without the code that made the change knowing about it. Never loads a model and never starts while a reply
    is being written."""
    global _opening_read
    if not fixed_tools_on() or not _opening_lock.acquire(blocking=False):
        return False
    try:
        from backend.config import get_chat_keep_alive
        from backend.services.brain_state import BrainState
        from backend.services.chat_decisions import turns_running
        from backend.services.chat_keep_ready import _loaded_entry
        from backend.utils.ollama_resource_manager import chat_num_ctx, gpu_job_running

        state = BrainState.existing()
        llm = getattr(state, "llm", None) if state is not None else None
        model = getattr(llm, "model", None)
        if not model or turns_running() or gpu_job_running():
            return False
        num_ctx = chat_num_ctx(llm)
        entry = _loaded_entry(model)
        if not entry or entry.get("context_length") != num_ctx:
            _opening_read = None
            return False

        def _key(messages, think):
            return hashlib.sha1(repr((model, entry.get("digest"), num_ctx, think, messages)).encode(
                "utf-8", "replace")).hexdigest()

        newer: Dict[Any, Tuple[Dict[Any, str], str]] = {}
        messages, think = state.opening_messages()
        if not messages:
            return False
        key = _key(messages, think)
        if key == _opening_read:
            if time.monotonic() - _last_message < _QUIET_S:
                return False
            _refreshing.found = newer
            try:
                messages, think = state.opening_messages()
            finally:
                _refreshing.found = None
            key = _key(messages, think)
        if key != _opening_read and not read_opening(model, messages, num_ctx, get_chat_keep_alive(), think):
            logger.info("chat opening not read ahead: this Ollama does not show its prompt layout")
            _opening_read = key
            return False
        with _pinned_lock:
            _OPENING.update(newer)
        if key == _opening_read:
            return False
        _opening_read = key
        return True
    except Exception as e:  # noqa: BLE001 - a read ahead only saves time
        logger.warning("chat opening not read ahead: %s", e)
        return False
    finally:
        _opening_lock.release()
