"""The prompt wand: rewrite the prompt in its box with the local chat model, on
the person's command, so they read, edit or step back through the result.
Generation itself sends the prompt as typed; this is the one place a chat
model rewrites it.

Images use the stills contract for the model's family (prose for
natural-language encoders such as Z-Image, phrases for tag-style models).
Video uses the Video Director's PROMPT_LIST call with its sampling profile.
A motion prompt for image-to-video uses the motion contract, which says what
moves and how the camera behaves and never describes the picture. All three
run through ``media_director.enhance_prompts``. Music uses the ACE-Step v1 tag
rewriter (``music_prompt_rewriter``).

A direction ("More detail", "Shorter", "More cinematic", "Variations") or a
typed instruction is guidance handed to that same rewrite; there is no other
model call.

While a render or training job holds the GPU the rewrite is answered the way a
chat turn is then (``render_time_chat.for_turn``): by the render-time model, on
the CPU unless it is already on the card, so the job keeps the memory it sized
itself for. With no job on the card the director's own model ladder answers.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MEDIA = ("image", "video", "motion", "music")

# Most prompts one wand press rewrites: a bulk box of more lines is refused
# rather than left waiting on minutes of chat-model time.
MAX_PROMPTS = 24

# Longest typed instruction ("make it night time") the wand passes on.
MAX_INSTRUCTION_CHARS = 300

# Alternatives one "Variations" press offers.
VARIATION_COUNT = 3

# Guidance each direction adds to the rewrite, per medium. A medium without a
# direction does not offer it. Word limits in "shorter" are stated as
# overriding the contract's own length rule, which otherwise wins.
_DIRECTION_GUIDANCE: Dict[str, Dict[str, str]] = {
    "detail": {
        "image": ("Add more concrete visual detail: materials and textures, the light and where it comes from, "
                  "the background and what is in it, and small specific details. Keep every subject, count, "
                  "action and fact as given"),
        "video": ("Add more concrete detail: what the subject does from moment to moment, materials and textures, "
                  "the light, the background, and how the camera frames and follows the action. Keep every subject, "
                  "count, action and fact as given"),
        "motion": ("Describe the motion in more detail: how each moving part moves, its direction and speed, the "
                   "motion that follows from it, and the camera's pace. Still never describe the picture itself"),
        "music": ("Be more specific: name the lead and supporting instruments, the tempo feel, the production and "
                  "mix texture, still 8 to 12 tags and anchored by the same genre"),
    },
    "shorter": {
        "image": ("Make it much shorter: at most 35 words in one or two sentences. Keep the subject, the action, the "
                  "setting and the most important visual details and drop everything else. This length overrides "
                  "any other length rule"),
        "video": ("Make it much shorter: at most 25 words. Keep the subject, the action, the setting and the camera "
                  "and drop everything else. This length overrides any other length rule"),
        "motion": ("Make it shorter: one sentence of at most 20 words with the main motion and the camera. This "
                   "length overrides any other length rule"),
        "music": ("Make it shorter: 4 to 6 tags only, the genre, the lead instruments and the mood. This overrides "
                  "the 6-12 tag rule"),
    },
    "cinematic": {
        "image": ("Make it more cinematic: a deliberate camera angle and lens, dramatic directional light, depth "
                  "from foreground to background, a graded color palette and a strong composition. Keep every "
                  "subject, count, action and fact as given"),
        "video": ("Make it more cinematic: a clear camera move and framing, dramatic directional light, depth, a "
                  "graded color palette, and action that reads on screen. Keep every subject, count, action and "
                  "fact as given"),
        "motion": ("Give it a bolder camera: one deliberate move such as a slow push-in, an orbit or a crane up, "
                   "with its pace, while the subject's motion stays as described"),
    },
    "variations": {
        "image": ("The input ideas are one idea given {n} times. Write {n} clearly different versions of it: each "
                  "keeps the subject, its count and the facts, and changes the setting details, the moment, the "
                  "camera angle or the light, so that no two read alike"),
        "video": ("The input ideas are one idea given {n} times. Write {n} clearly different versions of it: each "
                  "keeps the subject, its count and the action, and changes the setting details, the camera move "
                  "or the light, so that no two read alike"),
        "motion": ("The input motion ideas are one idea given {n} times. Write {n} clearly different versions: each "
                   "keeps what the idea says moves, and changes the pace, the follow-through motion or the camera "
                   "move, so that no two read alike"),
        "music": ("Write a different take: keep the genre and the mood, and {axis}"),
    },
}

DIRECTIONS = tuple(_DIRECTION_GUIDANCE)

# Sampling for each music variation: one call per take, warmer than the
# rewriter's own 0.3 and on its own seed. Warmth alone gave takes one tag
# apart, so each take also changes a different part of the sound.
_MUSIC_VARIATION_TEMPERATURE = 0.9
_MUSIC_VARIATION_AXES = (
    "build it on different lead and supporting instruments than the obvious choice",
    "give it a clearly different tempo feel and rhythm",
    "give it a clearly different production texture and era of sound",
)


class WandRefused(ValueError):
    """A request the wand does not take; the message is shown as given."""


def directions_for(medium: str) -> List[str]:
    """The directions ``medium`` offers, in menu order."""
    return [d for d in DIRECTIONS if medium in _DIRECTION_GUIDANCE[d]]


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


def _guidance(medium: str, direction: Optional[str], instruction: Optional[str],
              extra_guidance: Optional[str], n: int = VARIATION_COUNT) -> Optional[str]:
    """The guidance text for one press: the direction's, the typed instruction, the page's."""
    parts: List[str] = []
    if direction:
        text = _DIRECTION_GUIDANCE.get(direction, {}).get(medium)
        if text is None:
            raise WandRefused(f"The wand has no '{direction}' for {medium} prompts.")
        # Music variations fill {axis} per take (_rewrite_music).
        parts.append(text.format(n=n, axis="{axis}"))
    if instruction:
        parts.append(f'Apply this change the person asked for: "{instruction}". Change only what it asks and keep '
                     "everything else as it is")
    if extra_guidance and extra_guidance.strip():
        parts.append(extra_guidance.strip())
    return ". ".join(parts) if parts else None


def _clean_instruction(instruction: Optional[str]) -> str:
    text = " ".join(str(instruction or "").split())
    if len(text) > MAX_INSTRUCTION_CHARS:
        raise WandRefused(f"Keep the instruction under {MAX_INSTRUCTION_CHARS} characters.")
    return text


def rewrite_prompts(
    prompts: List[str],
    *,
    medium: str,
    model: Optional[str] = None,
    style: str = "",
    extra_guidance: Optional[str] = None,
    direction: Optional[str] = None,
    instruction: Optional[str] = None,
    instrumental: bool = True,
) -> Dict[str, Any]:
    """Rewrite ``prompts`` for ``medium`` ("image", "video", "motion" or "music").

    Returns ``{"prompts", "changed", "status"}``: one prompt per input in order
    (an input no model rewrote comes back as given), how many changed, and the
    render-time status line when a job on the GPU decided the model.

    ``direction="variations"`` takes one prompt and adds ``"variations"``: up to
    ``VARIATION_COUNT`` distinct alternatives, none equal to the input.
    """
    if medium not in MEDIA:
        raise WandRefused(f"medium must be one of {', '.join(MEDIA)}")
    if direction is not None and direction not in DIRECTIONS:
        raise WandRefused(f"direction must be one of {', '.join(DIRECTIONS)}")
    cleaned = [p.strip() for p in prompts if isinstance(p, str)]
    if not cleaned or not all(cleaned):
        raise WandRefused("Nothing to rewrite: every prompt needs text.")
    if len(cleaned) > MAX_PROMPTS:
        raise WandRefused(f"The wand rewrites up to {MAX_PROMPTS} prompts at a time; this box has {len(cleaned)}.")
    variations = direction == "variations"
    if variations and len(cleaned) != 1:
        raise WandRefused("Variations work on one prompt at a time.")
    instruction = _clean_instruction(instruction)
    guidance = _guidance(medium, direction, instruction, extra_guidance)

    if medium == "music":
        return _rewrite_music(cleaned, guidance=guidance, instrumental=instrumental, variations=variations)

    from backend.services import media_director, sampling_profiles

    route = _render_time_route()
    kwargs = dict(route["kwargs"])
    options = kwargs.pop("options", {}) or {}

    if medium == "image":
        from backend.services.stills_policy import prompt_style_for_model
        sampling = dict(options) or None
        prompt_style = prompt_style_for_model(model or "auto")
    elif medium == "motion":
        sampling = dict(options) or None
        prompt_style = "motion"
    else:
        sampling = sampling_profiles.get_profile(sampling_profiles.CREATIVE, overrides=options or None)
        prompt_style = None

    sent = cleaned * VARIATION_COUNT if variations else cleaned
    rewritten = media_director.enhance_prompts(
        sent,
        style=style or "",
        extra_guidance=guidance,
        sampling=sampling,
        prompt_style=prompt_style,
        honor_verbatim=False,
        **kwargs,
    )
    if len(rewritten) != len(sent):
        rewritten = list(sent)
    out = [(r or "").strip() or p for r, p in zip(rewritten, sent)]

    if variations:
        takes = _distinct(out, cleaned[0])
        logger.info("Prompt wand (%s variations): %d distinct take(s)%s", medium, len(takes),
                    f"; {route['status']}" if route["status"] else "")
        return {"prompts": list(cleaned), "variations": takes, "changed": len(takes), "status": route["status"]}

    changed = sum(1 for r, p in zip(out, cleaned) if r != p)
    logger.info("Prompt wand (%s%s): %d/%d prompt(s) rewritten%s", medium,
                f", {direction}" if direction else "", changed, len(cleaned),
                f"; {route['status']}" if route["status"] else "")
    return {"prompts": out, "changed": changed, "status": route["status"]}


def _distinct(takes: List[str], original: str) -> List[str]:
    """Takes in order with repeats and the original dropped (compared loosely)."""
    seen = {" ".join(original.lower().split())}
    out: List[str] = []
    for take in takes:
        key = " ".join(take.lower().split())
        if key and key not in seen:
            seen.add(key)
            out.append(take)
    return out


def _rewrite_music(prompts: List[str], *, guidance: Optional[str], instrumental: bool,
                   variations: bool) -> Dict[str, Any]:
    """The ACE-Step v1 tag rewrite, one call per prompt (for variations, the plain
    rewrite and then one call per take)."""
    from backend.utils.music_prompt_rewriter import rewrite_music_prompt

    status = None
    if variations:
        text = prompts[0]
        # The plain rewrite is what each take must move away from; told only
        # to differ, the model returned the same tags with one swapped.
        base = rewrite_music_prompt(text, instrumental=instrumental)
        avoid = (f" Start from this version: {base['style_prompt']}. Keep its genre tags, its mood tags and any "
                 "instrument the person named, and replace at least three of its other tags"
                 if base and base.get("style_prompt") else "")
        takes: List[str] = []
        for i in range(VARIATION_COUNT):
            axis = _MUSIC_VARIATION_AXES[i % len(_MUSIC_VARIATION_AXES)]
            res = rewrite_music_prompt(text, instrumental=instrumental,
                                       guidance=(guidance or "").replace("{axis}", axis) + "." + avoid,
                                       temperature=_MUSIC_VARIATION_TEMPERATURE, seed=1000 + i)
            if res and res.get("style_prompt"):
                takes.append(res["style_prompt"])
                status = status or res.get("status")
        takes = _distinct(takes, text)
        logger.info("Prompt wand (music variations): %d distinct take(s)", len(takes))
        return {"prompts": list(prompts), "variations": takes, "changed": len(takes), "status": status}

    out: List[str] = []
    for text in prompts:
        res = rewrite_music_prompt(text, instrumental=instrumental, guidance=guidance)
        out.append((res or {}).get("style_prompt") or text)
        if res:
            status = status or res.get("status")
    changed = sum(1 for r, p in zip(out, prompts) if r != p)
    logger.info("Prompt wand (music): %d/%d prompt(s) rewritten", changed, len(prompts))
    return {"prompts": out, "changed": changed, "status": status}
