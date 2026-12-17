"""A system prompt that stays the same from message to message, and a short read-ahead after each reply.

Ollama reuses what it has already read of a prompt only up to the first
difference. The tools and memories picked for each message sat at the top of
the system prompt, so every message re-read the whole conversation:
gemma4:12b on a 16 GB card took 2.3 s for a short chat and 8.5 s at 40
exchanges before its first word (2026-12-17).

Here the system prompt lists only the tools every message gets, and what is
picked for one message (more tools, memories, the desktop state) goes with
that message. Models with a sliding attention window (gemma) can resume only
from saved points near the end of an earlier prompt, so after a reply the
conversation is read once more without that message's extras, which leaves a
point where the next message starts. First word at any length: about 0.7 s.

Tool choice was measured on gemma4:12b, 39 requests x 2 seeds: 75 of 78 right
this way, 73 of 78 with everything in the system prompt.

Off unless ``GUAARDVARK_STEADY_PROMPT=1``: on gemma4:12b, 35 of 72 follow-up questions about current
information got a tool call Ollama could not parse this way, 0 of 72 with everything in the system prompt
(2026-12-17). The engine now asks for such a call again, but the layout has to stop causing them first.
"""

import logging
import os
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
