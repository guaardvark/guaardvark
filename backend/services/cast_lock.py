"""Shared character identity-lock helper — the single source of truth for how a trained
cast member's LoRA + trigger + bible are applied to a generation prompt.

Three video features independently grew the same logic:
  * music-video  (music_video_tasks._keyframe_loras_and_prompt) — trigger + bible + strength;
  * film-crew    (production_swarm_tasks._shot_loras_and_prompt)  — trigger only;
  * batch        — none (bare lora_name passthrough).

This module unifies that. **Injection stays at RENDER time on purpose** — that is strictly more
robust than injecting at plan/storyboard time:
  - it survives a user editing a clip/shot prompt afterward (the trigger can never be lost);
  - it is naturally PER-SHOT scoped, so a multi-character production only locks the characters
    actually present in a given shot (a global plan-time cast would over-lock every shot).
The Director already receives a "do NOT describe the hero's face" guidance note, so plan-time
injection's only real benefit is already captured without giving up render-time's guarantees.

The pieces:
  * ``resolve_lora_strength(model, override)`` — model-aware default strength (Z-Image ~0.9,
    FLUX-dev ~0.9, SDXL rank-16 ~0.25); operator override or Settings wins.
  * ``subjects_to_lock(subjects, include_bible)`` — Subject objects → (deduped lora_paths,
    "trigger, bible, …" prefix).
  * ``apply_lock(base_prompt, lock_prefix)`` — front-load the lock onto a prompt.
  * ``lock_that_fits(subjects, base_prompt, …)`` — the lock with the bibles cut to the
    room the model's prompt has left after the request.
"""

from __future__ import annotations

import logging
import re
import sys
from typing import Callable, Iterable, Optional

logger = logging.getLogger(__name__)

# Model-aware default keyframe/storyboard LoRA strength. SDXL rank-16 character LoRAs sit at
# ~0.25 (higher fries them); Z-Image and FLUX-dev hold identity near ~0.9.
DEFAULT_ZIMAGE_STRENGTH = 0.9
DEFAULT_FLUX_DEV_STRENGTH = 0.9
DEFAULT_SDXL_STRENGTH = 0.25
# Ideogram 4 LoRAs from ai-toolkit are trained and sampled at 1.0 (ai-toolkit's
# own samples; ostris/ideogram_4_* LoRAs). Not yet measured on a cast LoRA here.
DEFAULT_IDEOGRAM4_STRENGTH = 1.0
# MOSS-Image LoRAs trained by ai-toolkit, applied model-only like Ideogram 4's.
# 1.0 is the strength a LoRA is trained at; not yet compared with lower values.
DEFAULT_MOSS_IMAGE_STRENGTH = 1.0

# Per-LoRA strength when several cast LoRAs stack on one Z-Image render, as a
# share of the single-LoRA strength. Each at 0.9 dissolves the frame into
# speckle. Measured 2026-11-08 on three Z-Image Turbo cast LoRAs (a character, a
# prop, an environment; rank 16, 512 px), 1024x576, 9 steps, seeds 3101/3102:
# two at 0.75 grainy (prop + environment), at 0.6 clean; three at 0.6 grainy,
# at 0.45 clean. More than three: the same total, split evenly (unmeasured).
ZIMAGE_STACKED_STRENGTH = {2: 0.6, 3: 0.45}
ZIMAGE_STACKED_TOTAL = 1.35
_MIN_STRENGTH, _MAX_STRENGTH = 0.0, 1.5

# A head-to-toe Z-Image picture, one cast LoRA: at 0.9 a small face can melt. Measured 2026-12-29
# on Image Gen at 832x1216: one seed melted at 0.9 both times it was drawn and came out clean at
# 0.75; eight other seeds kept the same likeness at both.
FULL_BODY_ZIMAGE_STRENGTH = 0.75

# SystemSetting keys (optional operator overrides).
SETTING_STRENGTH_ZIMAGE = "character_lora_strength_zimage"
SETTING_STRENGTH_SDXL = "character_lora_strength_sdxl"
SETTING_STRENGTH_FLUX = "character_lora_strength_flux"
SETTING_STRENGTH_IDEOGRAM4 = "character_lora_strength_ideogram4"
SETTING_STRENGTH_MOSS_IMAGE = "character_lora_strength_moss_image"


def _read_setting_float(key: str) -> Optional[float]:
    from backend.models import SystemSetting
    row = SystemSetting.query.filter_by(key=key).first()
    if row is None or row.value in (None, ""):
        return None
    return float(row.value)


def full_body_lora_strength(model: Optional[str], strength: float) -> float:
    """The default strength for a head-to-toe picture. A strength saved in Settings stays."""
    if "zimage" not in (model or "").lower() or _setting_float(SETTING_STRENGTH_ZIMAGE) is not None:
        return strength
    return min(strength, FULL_BODY_ZIMAGE_STRENGTH)


def _setting_float(key: str) -> Optional[float]:
    """The saved strength for ``key``, or None when nothing is saved.

    Batch images render in the ``batch-image-worker`` thread, which has no app
    context. The query used to raise there, the error was swallowed and every
    Cast render took the family default, whatever Settings held. Outside a
    context the app the process already loaded is used; a process that never
    loaded it (a script, a test) has no saved settings to read.
    """
    try:
        from flask import has_app_context
        if has_app_context():
            return _read_setting_float(key)
        app_module = sys.modules.get("backend.app")
        if app_module is None or not hasattr(app_module, "get_or_create_app"):
            return None
        with app_module.get_or_create_app().app_context():
            return _read_setting_float(key)
    except Exception as e:  # noqa: BLE001 - a render must not fail on a setting
        logger.warning(
            "Character LoRA strength: could not read %s (%s); using the default", key, e
        )
        return None


def resolve_lora_strength(model: Optional[str], override=None) -> float:
    """Model-aware character-LoRA strength, clamped to [0, 1.5].

    ``model`` is a keyframe/storyboard/offline model name or family tag
    (e.g. 'zimage-turbo', 'flux-dev', 'sdxl'). Explicit ``override`` wins;
    else optional Settings per family; else family defaults.
    """
    kfm = (model or "").lower()
    if "ideogram4" in kfm:
        family = "ideogram4"
        default = DEFAULT_IDEOGRAM4_STRENGTH
        setting_key = SETTING_STRENGTH_IDEOGRAM4
    elif "moss-image" in kfm or "moss_image" in kfm:
        family = "moss-image"
        default = DEFAULT_MOSS_IMAGE_STRENGTH
        setting_key = SETTING_STRENGTH_MOSS_IMAGE
    elif "zimage" in kfm or kfm in ("z-image", "z_image"):
        family = "zimage"
        default = DEFAULT_ZIMAGE_STRENGTH
        setting_key = SETTING_STRENGTH_ZIMAGE
    elif "flux" in kfm and "dev" in kfm:
        family = "flux"
        default = DEFAULT_FLUX_DEV_STRENGTH
        setting_key = SETTING_STRENGTH_FLUX
    elif "flux" in kfm:
        # flux-schnell etc. rarely take cast LoRAs; use FLUX-dev-ish strength if forced
        family = "flux"
        default = DEFAULT_FLUX_DEV_STRENGTH
        setting_key = SETTING_STRENGTH_FLUX
    else:
        family = "sdxl"
        default = DEFAULT_SDXL_STRENGTH
        setting_key = SETTING_STRENGTH_SDXL

    if override is not None:
        try:
            val = float(override)
        except (TypeError, ValueError):
            val = default
    else:
        from_settings = _setting_float(setting_key)
        val = from_settings if from_settings is not None else default
    return max(_MIN_STRENGTH, min(_MAX_STRENGTH, val))


def stacked_lora_strength(model: Optional[str], strength: float, n_loras: int) -> float:
    """Per-LoRA strength for ``n_loras`` cast LoRAs on one render.

    Scales the resolved single-LoRA ``strength`` by the measured stacking share
    for the family; families without a measurement keep ``strength``.
    """
    if n_loras < 2 or "zimage" not in (model or "").lower():
        return strength
    stacked = ZIMAGE_STACKED_STRENGTH.get(n_loras, ZIMAGE_STACKED_TOTAL / n_loras)
    return max(_MIN_STRENGTH, strength * stacked / DEFAULT_ZIMAGE_STRENGTH)


def _dedup(seq: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for s in seq:
        s = (s or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


# What a picture reads of a bible on a model family that declares no
# ``max_bible_chars`` (media_model_registry.IMAGE_FAMILY_SPECS).
DEFAULT_BIBLE_LOCK_MAX_CHARS = 480
# A head-to-toe picture gets a shorter description, no marks list, and the framing and the
# prompt ahead of the description. Measured 2026-12-29 on Image Gen with one Z-Image Turbo
# cast LoRA, every picture counted. The whole lock ahead of the prompt (about 600 characters):
# 11 headshots in 11. This short one ahead of the prompt: 8 of 8 cut off at the thigh or higher
# for "full body photo of" and "standing in a bar"; with the framing between them, 4 of 4 head to
# toe but 2 hunched. Framing and prompt first: 3 of 3 standing, head to toe, with her face.
FULL_BODY_BIBLE_MAX_CHARS = 280
FULL_BODY_FRAMING = "full body shot, head to toe, the entire figure in frame, feet on the ground"
_IDENTITY_CORE_RE = re.compile(r"(a photo of [^,]+, [^,]+), (.+)", re.IGNORECASE | re.DOTALL)


_PHRASE_END_RE = re.compile(r"[,.;](?=\s)")


def bible_max_chars(family: Optional[str], members: int = 1) -> Optional[int]:
    """Characters of each bible a picture of ``members`` cast members on
    ``family`` reads, or None for as much as its prompt has room for
    (``lock_that_fits``)."""
    from backend.services.image_render_limits import limits_for
    key = "max_bible_chars_shared" if members > 1 else "max_bible_chars"
    return limits_for(family).get(key, DEFAULT_BIBLE_LOCK_MAX_CHARS)


def _cut_at_phrase(text: str, max_chars: int) -> str:
    """The whole phrases in the first ``max_chars`` of ``text``, or its whole
    words when not one phrase ends there. utils/bibleLimit.js cuts the same way."""
    if len(text) <= max_chars:
        return text
    ends = [m.start() for m in _PHRASE_END_RE.finditer(text[:max_chars + 1])]
    return text[:ends[-1]] if ends else text[:max_chars].rpartition(" ")[0]


def bible_for_lock(subject, *, max_chars: Optional[int] = DEFAULT_BIBLE_LOCK_MAX_CHARS, full_body: bool = False) -> str:
    """Clean subject.bible for prompt lock: strip name prefix, collapse whitespace,
    cap length at the end of a phrase. ``max_chars`` None keeps all of it.

    ``full_body`` leaves out the fine facial detail, which pulls the picture up to the face."""
    raw = (getattr(subject, "bible", None) or "").replace("\n", " ").strip()
    if not raw:
        return ""
    name = (getattr(subject, "name", None) or "").strip()
    # "Batman 2: The character is …" → drop leading "Name:" label
    if name and raw.lower().startswith(name.lower()):
        rest = raw[len(name):].lstrip(" :,-")
        if rest:
            raw = rest
    # Collapse spaces
    raw = " ".join(raw.split())
    if full_body:
        from backend.services.character_generator_service import _soften_face_detail
        raw = _soften_face_detail(raw)
        max_chars = FULL_BODY_BIBLE_MAX_CHARS if max_chars is None else min(max_chars, FULL_BODY_BIBLE_MAX_CHARS)
    if max_chars is not None:
        raw = _cut_at_phrase(raw, max_chars)
    return raw.strip().strip(",")


def subjects_to_lock(
    subjects: Iterable,
    *,
    include_bible: bool = True,
    include_marks: bool = True,
    full_body: bool = False,
    max_chars: Optional[int] = DEFAULT_BIBLE_LOCK_MAX_CHARS,
) -> tuple[list[str], str]:
    """Given trained cast Subject objects (anything with ``.lora_path``, ``.trigger_word`` /
    ``.name``, and optionally ``.bible``), return ``(lora_paths, lock_prefix)``.

    Only subjects that actually have a ``lora_path`` contribute — an untrained subject can't lock
    anything.

    Lock shape for LoRA subjects:
      ``a photo of {trigger}, {class}[, short marks][, vision bible]``

    Short marks come from ``training_settings_json.bible_identity_marks``.
    When ``include_bible`` is True (default), the stored vision bible is appended so
    costume detail (armor, cowl, emblem color, …) reaches Batch/Chat/Video — not only
    the weak one-line marks. Callers that pre-compose the full prompt (Cast sheet) should
    pass ``include_bible=False`` to avoid doubling. ``full_body`` shortens the lock for a
    head-to-toe picture (``FULL_BODY_BIBLE_MAX_CHARS``). ``max_chars`` is the most
    each bible gives (``bible_max_chars``).
    """
    from backend.services.character_identity_prompt import (
        compose_identity_core,
        resolve_class_token,
        short_marks_from_subject,
    )

    lora_paths: list[str] = []
    lock_parts: list[str] = []
    for subj in subjects or []:
        if not getattr(subj, "lora_path", None):
            continue
        lora_paths.append(subj.lora_path)
        trigger = (
            getattr(subj, "trigger_word", None) or getattr(subj, "name", None) or ""
        ).strip()
        bible_txt = bible_for_lock(subj, max_chars=max_chars, full_body=full_body) if include_bible else ""
        # Marks repeat the face and hair; with a full figure they crowd out the body.
        use_marks = include_marks and not (full_body and bible_txt)
        marks = short_marks_from_subject(subj) if use_marks else ""
        # Marks taken from the description itself would only say it twice.
        if marks and " ".join(marks.lower().split()) in bible_txt.lower().replace(". ", ", "):
            marks = ""
        cls = resolve_class_token(subj)
        # Prefer class-anchored core so FilmCrew/chat match Cast generate shape.
        core = compose_identity_core(trigger, cls, marks)
        piece_parts: list[str] = []
        if core:
            piece_parts.append(core)
        elif trigger:
            piece_parts.append(trigger)
        if include_bible:
            if bible_txt:
                # Avoid repeating the entire core / marks if bible starts the same way.
                bl = bible_txt.lower()
                already = " ".join(piece_parts).lower()
                if bl not in already and not already.endswith(bl[:40]):
                    piece_parts.append(bible_txt)
        if piece_parts:
            lock_parts.append(", ".join(piece_parts))
    return _dedup(lora_paths), ", ".join(_dedup(lock_parts))


def lock_that_fits(
    subjects: Iterable,
    base_prompt: str,
    *,
    max_chars: Optional[int],
    token_limit: Optional[int],
    count: Callable[[str], int],
    full_body: bool = False,
) -> str:
    """The lock for ``base_prompt`` on a model that reads ``token_limit`` tokens
    and drops the rest, which is the end of the prompt: the request itself.

    The request always keeps its room. The bibles share what is left: each may
    be as long as the others, and what a short one leaves goes to the rest. The
    short marks go too when even they do not fit. ``token_limit`` None: no limit.
    """
    members = list(subjects or [])

    def lock(chars: Optional[int]) -> str:
        return subjects_to_lock(members, full_body=full_body, max_chars=chars)[1]

    def fits(text: str) -> bool:
        return count(apply_lock(base_prompt, text, full_body=full_body)) <= token_limit

    whole = lock(max_chars)
    if not token_limit or fits(whole):
        return whole
    low, high = 0, max((len(getattr(s, "bible", None) or "") for s in members), default=0)
    if max_chars is not None:
        high = min(high, max_chars)
    while low < high:
        middle = (low + high + 1) // 2
        if fits(lock(middle)):
            low = middle
        else:
            high = middle - 1
    short = lock(low)
    logger.info("Cast lock: %d characters of each bible fit beside the request in %d tokens", low, token_limit)
    if fits(short):
        return short
    return subjects_to_lock(members, include_bible=False, include_marks=False, full_body=full_body)[1]


def apply_lock(base_prompt: str, lock_prefix: str, *, full_body: bool = False) -> str:
    """Front-load the identity lock onto a prompt. No-op when ``lock_prefix`` is empty.

    With ``full_body`` only the trigger and class stay in front; the framing and the prompt
    come next and the description last.


    Double-lock guard: if the base already starts with the lock (or the same
    ``a photo of {trigger}`` core), do not prefix again — FilmCrew / Cast sheet
    may precompose identity and still pass subjects into the pipeline.
    """
    base = (base_prompt or "").strip()
    if not lock_prefix:
        return base
    lock = lock_prefix.strip()
    if not lock:
        return base
    bl = base.lower()
    ll = lock.lower()
    if bl.startswith(ll):
        return base
    # Core often begins "a photo of {trigger}"; if already present, skip.
    if ll.startswith("a photo of ") and bl.startswith("a photo of "):
        # Same trigger token after "a photo of "
        lock_rest = ll[len("a photo of "):].split(",", 1)[0].strip()
        base_rest = bl[len("a photo of "):].split(",", 1)[0].strip()
        if lock_rest and lock_rest == base_rest:
            return base
    if full_body and base:
        core = _IDENTITY_CORE_RE.fullmatch(lock)
        if core:
            return f"{core[1]}, {FULL_BODY_FRAMING}, {base.rstrip(' .,')}. {core[2]}"
        return f"{lock}, {FULL_BODY_FRAMING}, {base}"
    return f"{lock}, {base}" if base else lock
