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
"""

import hashlib
import logging
import os
import threading
from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Optional, Tuple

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


# What each chat's system prompt starts with: {(session, project): (memory stamp, memories)}.
_PINNED: "OrderedDict[Tuple[str, Any], Tuple[str, str]]" = OrderedDict()
_PINNED_MAX = 200
_pinned_lock = threading.Lock()


def _memory_stamp() -> str:
    """Changes when a memory is added, edited, switched off or deleted; recalling one does not change it."""
    from backend.models import AgentMemory, db

    rows = db.session.query(AgentMemory.id, AgentMemory.status, AgentMemory.type, AgentMemory.content).order_by(
        AgentMemory.id).all()
    return hashlib.sha1(repr([tuple(r) for r in rows]).encode("utf-8", "replace")).hexdigest()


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


def pin_memories(session_id: Optional[str], project_id: Any, text: str) -> Tuple[str, str]:
    """(memories for the top of the system prompt, more memories to send with this message).

    A chat keeps the memories its first message brought at the top, so the prompt does not change; one only
    a later message brings goes with that message. Any change to the stored memories starts over, so an
    edited or deleted memory is never repeated from here. Call inside an app context."""
    if not session_id:
        return text, ""
    try:
        stamp = _memory_stamp()
    except Exception as e:
        logger.debug("memories not pinned: %s", e)
        return text, ""
    key = (session_id, project_id)
    with _pinned_lock:
        held = _PINNED.get(key)
        if held is None or held[0] != stamp:
            held = _PINNED[key] = (stamp, text)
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
