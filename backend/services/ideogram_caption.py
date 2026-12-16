"""Ideogram 4's structured caption, for the prompts and training captions given to it.

Ideogram 4 reads a JSON caption: an optional ``high_level_description``, an
optional ``style_description`` and a required ``compositional_deconstruction``
with a ``background`` and a list of ``elements``. Its built-in safety filter
answers most prompts that are not such a caption with a gray "Image blocked by
safety filter" picture; on 2026-12-07 a plain prose prompt, a one-element JSON
wrapper and Ideogram's own minimal example caption were all blocked, while full
captions with a style block rendered (ideogram4 render tests, 16 GB card).

``write_caption`` therefore lays a plain prompt out as a full caption with the
local chat model (Ollama), following ai-toolkit's faithful upsampler
instructions: trigger words verbatim, nothing added that the prompt does not
say. A prompt that already is a caption is used as given.

``to_caption`` is the deterministic wrapper used for training captions, where
the safety filter does not run and the text must stay exactly as the Cast
captioner wrote it.

Serialization is compact with non-ASCII kept, as Ideogram's prompting guide and
ai-toolkit's caption helpers write it.
"""

from __future__ import annotations

import json
import logging
from math import gcd

import requests

logger = logging.getLogger(__name__)

# Seconds one caption call may take; a cold 12B model loads in under 10.
CAPTION_TIMEOUT_S = 180


class CaptionUnavailable(RuntimeError):
    """No caption could be written for a plain prompt."""


def _dumps(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def is_caption(text: str | None) -> bool:
    """True when ``text`` parses as a JSON object with a compositional_deconstruction."""
    t = (text or "").strip()
    if not t.startswith("{"):
        return False
    try:
        data = json.loads(t)
    except ValueError:
        return False
    return isinstance(data, dict) and isinstance(data.get("compositional_deconstruction"), dict)


def to_caption(text: str | None, background: str = "") -> str:
    """``text`` as a one-element caption string; an existing caption is returned as given."""
    t = (text or "").strip()
    if is_caption(t):
        return t
    return _dumps({
        "high_level_description": t,
        "compositional_deconstruction": {
            "background": background.strip(),
            "elements": [{"type": "obj", "desc": t}],
        },
    })


def _aspect(width: int, height: int) -> str:
    g = gcd(int(width), int(height)) or 1
    return f"{int(width) // g}:{int(height) // g}"


def _messages(prompt: str, width: int, height: int) -> list[dict]:
    from backend.services.ideogram4_caption_prompt import FAITHFUL_DIRECTIVE, TEMPLATE
    filled = (TEMPLATE.replace("{{mode_directive}}", FAITHFUL_DIRECTIVE)
              .replace("{{user_instructions}}", "None.")
              .replace("{{aspect_ratio}}", _aspect(width, height))
              .replace("{{original_prompt}}", prompt))
    system, user = filled.split("[USER]", 1)
    system = system.split("[SYSTEM]", 1)[1].strip()
    return [{"role": "system", "content": system}, {"role": "user", "content": user.strip()}]


def _parse(raw: str) -> dict | None:
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(raw[start:end + 1])
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("compositional_deconstruction"), dict):
        return None
    data.pop("aspect_ratio", None)
    return data


def write_caption(prompt: str, width: int = 1024, height: int = 1024, *,
                  model: str | None = None, base_url: str | None = None) -> str:
    """A full Ideogram 4 caption for ``prompt``, written by the local chat model.

    A caption is returned as given. The chat model is the saved active one, else
    the configured default, unless ``model`` names another; it is unloaded when it answers (keep_alive 0) so the
    render that follows has the card. Raises CaptionUnavailable when no model
    answers with a caption.
    """
    text = (prompt or "").strip()
    if is_caption(text):
        return text
    if not text:
        raise CaptionUnavailable("The prompt is empty.")
    if model is None:
        from backend.utils.llm_service import get_saved_active_model_name
        model = get_saved_active_model_name()
    if not model:
        from backend.config import DEFAULT_LLM
        model = DEFAULT_LLM
    if not model:
        raise CaptionUnavailable("No chat model is set, and Ideogram 4 needs one to write its caption.")
    if base_url is None:
        from backend.config import OLLAMA_BASE_URL
        base_url = OLLAMA_BASE_URL
    from backend.utils.ollama_resource_manager import request_options
    try:
        resp = requests.post(f"{base_url.rstrip('/')}/api/chat", json={
            "model": model, "stream": False, "think": False, "format": "json", "keep_alive": 0,
            "options": request_options(model, temperature=0.2),
            "messages": _messages(text, width, height),
        }, timeout=CAPTION_TIMEOUT_S)
        resp.raise_for_status()
        raw = (resp.json().get("message") or {}).get("content") or ""
    except (requests.RequestException, ValueError) as e:
        raise CaptionUnavailable(f"The chat model '{model}' could not write the caption: {e}") from e
    data = _parse(raw)
    if data is None:
        raise CaptionUnavailable(f"The chat model '{model}' did not answer with an Ideogram caption.")
    logger.info("Ideogram 4 caption written by %s (%d chars)", model, len(raw))
    return _dumps(data)
