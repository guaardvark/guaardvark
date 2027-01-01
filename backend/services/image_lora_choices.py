"""The image LoRAs a person picked for a video's keyframe and storyboard stills.

Music Video, Film Crew and Long Take keep the choice in their settings JSON
(``image_loras``); the Video page sends it with a batch. A still renders on
one image-model family: its cast's LoRA base when it has a cast, else its
keyframe model. A picked LoRA reaches a still when it names that family in
``applies_to``, the test the Image Gen page offers LoRAs by, and loads beside
the cast's LoRAs at its own strength (character_still_pipeline).
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

IMAGE_LORAS_KEY = "image_loras"

# Keyframe model names that stand for "whatever the cast was trained on".
CAST_MODELS = ("", "auto", "from-lora", "from_lora")


def _generator():
    from backend.services.offline_image_generator import get_image_generator
    return get_image_generator()


def clean(value: Any) -> list:
    """``[{"id", "strength"?}]`` from what a request sent; ValueError with a
    sentence for the person when the shape is wrong."""
    from backend.services import video_adapter_choices as video
    try:
        return video.clean_adapters(value)
    except ValueError as e:
        raise ValueError(str(e).replace(video.ADAPTERS_KEY, IMAGE_LORAS_KEY)) from None


def family_label(family: Optional[str]) -> str:
    from backend.services.user_image_models import GENERATION_FAMILIES
    return GENERATION_FAMILIES.get(family or "", {}).get("label") or str(family or "this model")


def model_lora_family(model: Optional[str]) -> Optional[str]:
    """The LoRA family of an image model id or keyframe model name, or None
    for a name that only means "the cast's own"."""
    key = (model or "").strip().lower()
    if key in CAST_MODELS:
        return None
    from backend.services.stills_defaults import model_family
    family = model_family(key)
    return {"krea2-turbo": "krea2", "krea2-raw": "krea2"}.get(family, family)


def cast_family(subjects: Iterable | None = None, lora_paths: Iterable[str] | None = None) -> Optional[str]:
    """The family a cast's LoRAs render on, as the still pipeline routes: the
    base the first member's file was trained on, else that member's train base,
    else the base the LoRA files name."""
    from backend.services.media_model_registry import (
        get_profile, lora_file_base, resolve_inference_for_loras, subject_base_model_id,
    )
    for subject in subjects or []:
        try:
            base = lora_file_base(getattr(subject, "lora_path", None))
            profile = (get_profile(base) if base else None) or get_profile(subject_base_model_id(subject)) or {}
        except Exception:  # noqa: BLE001 - an unread base falls through to the files
            profile = {}
        if profile.get("family"):
            return str(profile["family"]).lower()
    paths = [p for p in (lora_paths or []) if p]
    if paths:
        try:
            return str(resolve_inference_for_loras(paths).get("family") or "").lower() or None
        except Exception:  # noqa: BLE001
            return None
    return None


def keyframe_model_refusal(keyframe_model: Optional[str]) -> Optional[str]:
    """Why a keyframe model takes no LoRAs, or None. Declared on the Music
    Video keyframe table (``"loras": False``), next to the model it limits."""
    from backend.services.music_video_service import KEYFRAME_MODELS
    key = (keyframe_model or "").strip().lower()
    for entry in KEYFRAME_MODELS:
        if entry["id"] == key and entry.get("loras") is False:
            return (f"The {key} keyframe model loads no LoRAs. Pick another keyframe model "
                    "to use image LoRAs.")
    return None


def cast_still_family(subjects: Iterable, lora_paths: Iterable[str] | None = None,
                      image_model: Optional[str] = None) -> Optional[str]:
    """The family one still of these Cast members together renders on: the base
    they all hold a LoRA for (cast_lora_selection, as render_character_still
    picks it), which need not be the first member's default. CastLoraRefusal
    when they share none, as the render refuses them."""
    from backend.services.cast_lora_selection import select_cast_loras
    subjects = list(subjects or [])
    paths = [p for p in (lora_paths or []) if p]
    if subjects:
        selection = select_cast_loras(subjects, image_model, pin_paths=paths)
        if not selection.legacy:
            subjects = [s for s in selection.subjects if getattr(s, "lora_path", None)]
    return cast_family(subjects, paths)


def request_families(keyframe_model: Optional[str] = None, subject_ids: Iterable | None = None,
                     lora_paths: Iterable[str] | None = None,
                     default_family: Optional[str] = "zimage",
                     image_model: Optional[str] = None) -> tuple[list, Optional[str]]:
    """``(families, None)`` for a still asked for with these settings, or
    ``([], why it takes no image LoRAs)``. A cast decides the family by the
    LoRAs its members share (for ``image_model`` when the person picked one);
    otherwise the keyframe model does, and a name that only means "the cast's
    own" with no cast falls to ``default_family``. Needs an app context when
    ``subject_ids`` are given."""
    from backend.services.cast_lora_selection import CastLoraRefusal
    subjects = []
    ids = [i for i in (subject_ids or []) if str(i).strip()]
    if ids:
        from backend.models import Subject, db
        subjects = [s for s in (db.session.get(Subject, int(i)) for i in ids) if s is not None]
    try:
        family = cast_still_family(subjects, lora_paths, image_model)
    except CastLoraRefusal as e:
        return [], str(e)
    if family:
        return [family], None
    refusal = keyframe_model_refusal(keyframe_model)
    if refusal:
        return [], refusal
    family = model_lora_family(keyframe_model) or default_family
    return ([family] if family else []), None


def cast_render_families(subject_ids: Iterable, image_model: Optional[str] = None) -> tuple[list, Optional[str]]:
    """``(families, None)`` for an Image Gen render of these Cast members with
    this model, or ``([], why there is none)``. Goes by the LoRA each member
    renders with (cast_lora_selection), which for a member holding LoRAs for
    several bases need not be the base it trains on. Needs an app context."""
    from backend.models import Subject, db
    from backend.services.cast_lora_selection import (
        CastLoraRefusal, select_cast_loras, selected_lora_paths,
    )
    subjects = [s for s in (db.session.get(Subject, int(i)) for i in subject_ids) if s is not None]
    trained = [s for s in subjects if getattr(s, "lora_path", None)]
    if not trained:
        return [], None
    try:
        selection = select_cast_loras(trained, image_model)
    except CastLoraRefusal as e:
        return [], str(e)
    paths = [s.lora_path for s in trained] if selection.legacy else selected_lora_paths(selection)
    family = cast_family(None, paths)
    return ([family] if family else []), None


def for_family(picks: Any, family: Optional[str]) -> list:
    """The picks that are LoRAs for ``family``, in the order they were picked."""
    entries = getattr(_generator(), "user_entries", {}) or {}
    out = []
    for row in picks if isinstance(picks, (list, tuple)) else []:
        aid = row if isinstance(row, str) else (row or {}).get("id")
        entry = entries.get(aid or "") or {}
        if family and entry.get("role") == "lora" and family in (entry.get("applies_to") or []):
            out.append({"id": aid} if isinstance(row, str) else dict(row))
    return out


def problem(picks: Any, families: Iterable[Optional[str]]) -> Optional[str]:
    """Why a choice cannot be saved for stills that render on ``families``, in
    a sentence for the person, or None. Each pick must be an installed LoRA the
    person added, made for at least one of the families."""
    from backend.services.user_image_models import user_files_present, user_sentinel
    try:
        rows = clean(picks)
    except ValueError as e:
        return str(e)
    if not rows:
        return None
    gen = _generator()
    entries = getattr(gen, "user_entries", {}) or {}
    families = [f for f in dict.fromkeys(families) if f]
    names = ", ".join(family_label(f) for f in families) or "this video's keyframe model"
    for row in rows:
        entry = entries.get(row["id"]) or {}
        label = entry.get("name") or row["id"]
        if entry.get("role") != "lora":
            return f"'{row['id']}' is not an image LoRA you added."
        blocked = gen.commercial_block_reason(row["id"])
        if blocked:
            return blocked
        applies = entry.get("applies_to") or []
        if not any(f in applies for f in families):
            kind = family_label(applies[0]) if applies else "another model's"
            return f"{label} is a {kind} LoRA and does not apply to {names} keyframes."
        if not user_files_present(gen, user_sentinel(row["id"])):
            return f"{label} is not installed. Open Manage Image Models to download it."
    return None


def store(settings: dict, picks: Any, key: str = IMAGE_LORAS_KEY) -> dict:
    """Write a checked choice into ``settings``; an empty one removes its key."""
    rows = clean(picks)
    if rows:
        settings[key] = rows
    else:
        settings.pop(key, None)
    return settings


def effective(settings: Optional[dict], override: Any = None) -> list:
    """The picks one still renders with: its own list when it has one
    (``override``, even empty), else the video's."""
    picks = (settings or {}).get(IMAGE_LORAS_KEY) if override is None else override
    return list(picks) if isinstance(picks, (list, tuple)) else []


def resolved(picks: Any, family: Optional[str]) -> tuple[list, Optional[str]]:
    """``([{"path", "strength"}], None)`` for the picks made for ``family``,
    each at the strength it asked for or its own; ``([], message)`` when one
    of them cannot load (not installed, a layout the engine cannot read)."""
    from backend.services.user_image_models import GENERATION_FAMILIES, resolve_user_loras
    rows = for_family(picks, family)
    if not rows:
        return [], None
    gen = _generator()
    model = GENERATION_FAMILIES.get(family or "", {}).get("like") or family
    out = []
    for row in rows:
        paths, strength, err = resolve_user_loras(gen, model, [row], family=family)
        if err:
            return [], err
        out.extend({"path": p, "strength": strength} for p in paths)
    return out, None


def signature(picks: Any, family: Optional[str]) -> list:
    """What a hash records for the picks that reach a still of ``family``."""
    return [[row["id"], row.get("strength")] for row in for_family(picks, family)]


def with_trigger_words(prompt: str, picks: Any, family: Optional[str]) -> str:
    """``prompt`` with the trigger words of the picked LoRAs it lacks put in
    front. Keyframe prompts are written by the Director or the screenplay, so
    nobody is there to add a LoRA's word by hand.

    A trigger that ends in a colon ("Next Scene:") is an opening phrase: it
    leads the prompt as its first words, and is moved there when the prompt
    has it further in. Measured on Qwen-Image-Edit with the Next Scene LoRA:
    with the phrase mid-instruction the picture came back with black bars top
    and bottom; with it leading, none."""
    entries = getattr(_generator(), "user_entries", {}) or {}
    text = prompt or ""
    missing: list = []
    openers: list = []
    for row in for_family(picks, family):
        for word in (entries.get(row["id"]) or {}).get("trigger_words") or []:
            word = str(word or "").strip()
            if not word or word.lower() in (m.lower() for m in [*missing, *openers]):
                continue
            if word.endswith(":"):
                openers.append(word)
            elif word.lower() not in text.lower():
                missing.append(word)
    for word in openers:
        text = re.sub(r"\s*" + re.escape(word) + r"\s*", " ", text, flags=re.IGNORECASE).strip()
    text = ", ".join([*missing, text]) if missing else text
    return " ".join([*openers, text]) if openers else text


def from_refs(refs: Any) -> list:
    """``[{"id", "strength"?}]`` from what a chat, CLI or MCP request wrote: a
    list, or one comma-separated string, of image LoRA ids or names, each
    optionally followed by ``:strength``."""
    if refs in (None, "", [], ()):
        return []
    if isinstance(refs, str):
        refs = refs.split(",")
    if not isinstance(refs, (list, tuple)):
        raise ValueError(f"{IMAGE_LORAS_KEY} must be a list of LoRA ids or names")
    entries = getattr(_generator(), "user_entries", {}) or {}

    def _id(ref: str) -> str:
        if ref in entries:
            return ref
        named = [aid for aid, e in entries.items()
                 if e.get("role") == "lora" and str(e.get("name") or "").strip().lower() == ref.lower()]
        return named[0] if len(named) == 1 else ref

    rows = []
    for raw in refs:
        if isinstance(raw, dict):
            rows.append({**raw, "id": _id(str(raw.get("id") or "").strip())})
            continue
        text = str(raw or "").strip()
        if not text:
            continue
        strength = None
        head, sep, tail = text.rpartition(":")
        if sep:
            try:
                strength = float(tail)
                text = head.strip()
            except ValueError:
                strength = None
        rows.append({"id": _id(text), **({"strength": strength} if strength is not None else {})})
    return clean(rows)
