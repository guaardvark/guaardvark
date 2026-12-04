"""The prompt wand: rewrite the prompt in its box with the local chat model,
the way generation would rewrite it, so the person reads, edits or undoes it.

Images use the stills rewrite (``stills_policy.apply_enhance_to_prompts``): the
model family picks the contract, prose for natural-language encoders such as
Z-Image and phrases for tag-style models. Video uses the Video Director's
PROMPT_LIST call (``director_service._plan_prompt_list``) with its sampling
profile. Both run through ``media_director.enhance_prompts``.

While a render or training job holds the GPU the rewrite is answered the way a
chat turn is then (``render_time_chat.for_turn``): by the render-time model, on
the CPU unless it is already on the card, so the job keeps the memory it sized
itself for. With no job on the card the director's own model ladder answers,
as it does before a render.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MEDIA = ("image", "video")

# Most prompts one wand press rewrites: a bulk box of more lines is refused
# rather than left waiting on minutes of chat-model time.
MAX_PROMPTS = 24


class WandRefused(ValueError):
    """A request the wand does not take; the message is shown as given."""


def _render_time_route() -> Dict[str, Any]:
    """``enhance_prompts`` keywords for a rewrite that starts now, and the status line.

    Empty keywords when no job holds the GPU or chat would answer as usual.
    """
    try:
        from backend.services import render_time_chat
        from backend.utils.llm_service import get_saved_active_model_name
        turn = render_time_chat.for_turn(get_saved_active_model_name() or "")
    except Exception as e:  # noqa: BLE001 - without the probe the rewrite runs as before a render
        logger.debug("Render-time model lookup failed for the prompt wand: %s", e)
        turn = None
    if turn is None:
        return {"kwargs": {}, "status": None}
    return {
        "kwargs": {"models": [turn.model], "keep_alive": turn.keep_alive, "options": turn.options},
        "status": turn.status,
    }


def rewrite_prompts(
    prompts: List[str],
    *,
    medium: str,
    model: Optional[str] = None,
    style: str = "",
    extra_guidance: Optional[str] = None,
) -> Dict[str, Any]:
    """Rewrite ``prompts`` for ``medium`` ("image" or "video").

    Returns ``{"prompts", "changed", "status"}``: one prompt per input in order
    (an input no model rewrote comes back as given), how many changed, and the
    render-time status line when a job on the GPU decided the model.
    """
    if medium not in MEDIA:
        raise WandRefused(f"medium must be one of {', '.join(MEDIA)}")
    cleaned = [p.strip() for p in prompts if isinstance(p, str)]
    if not cleaned or not all(cleaned):
        raise WandRefused("Nothing to rewrite: every prompt needs text.")
    if len(cleaned) > MAX_PROMPTS:
        raise WandRefused(f"The wand rewrites up to {MAX_PROMPTS} prompts at a time; this box has {len(cleaned)}.")

    from backend.services import media_director, sampling_profiles

    route = _render_time_route()
    kwargs = dict(route["kwargs"])
    options = kwargs.pop("options", {}) or {}

    if medium == "image":
        from backend.services.stills_policy import prompt_style_for_model
        sampling = dict(options) or None
        prompt_style = prompt_style_for_model(model or "auto")
    else:
        sampling = sampling_profiles.get_profile(sampling_profiles.CREATIVE, overrides=options or None)
        prompt_style = None

    rewritten = media_director.enhance_prompts(
        cleaned,
        style=style or "",
        extra_guidance=extra_guidance,
        sampling=sampling,
        prompt_style=prompt_style,
        honor_verbatim=False,
        **kwargs,
    )
    if len(rewritten) != len(cleaned):
        rewritten = list(cleaned)
    out = [(r or "").strip() or p for r, p in zip(rewritten, cleaned)]
    changed = sum(1 for r, p in zip(out, cleaned) if r != p)
    logger.info("Prompt wand (%s): %d/%d prompt(s) rewritten%s", medium, changed, len(cleaned),
                f"; {route['status']}" if route["status"] else "")
    return {"prompts": out, "changed": changed, "status": route["status"]}
