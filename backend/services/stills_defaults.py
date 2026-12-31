"""Shared family defaults for still image generation (chat / CLI / batch).

Callers pass model id (or \"auto\"); when width/height/steps/guidance are None
or left at legacy SD placeholders, resolve from this table so all surfaces
start with the same canvas and sampling policy.

Keep in sync with OfflineImageGenerator._apply_family_sampling — that method
still corrects mid-flight; this module is the *caller-side* source of truth
so UI/API defaults are not SD-era 20/7.5/512 for modern models.
"""
from __future__ import annotations

import re
from typing import Any


# Family sampling + canvas (PoA image gen unification §4).
# Z-Image Turbo: official HF recipe is num_inference_steps=9 (→ 8 DiT forwards),
# guidance_scale=0.0 (CFG distilled out).
#
# prompt_style says what kind of text the family's encoder was trained on, and
# therefore what the product may add to a person's prompt:
#   "tags"    CLIP-era models (SD 1.5 / SDXL). Comma-separated quality and
#             anatomy tags are how these were captioned, so appending them helps.
#   "natural" LLM text encoders (Z-Image: Qwen3). Trained on prose captions; the
#             model card asks for long natural-language descriptions and states
#             that negative prompts have no effect (CFG-distilled). Tag suffixes
#             are read as scene content: measured 2026-09-07 on this box, "full
#             body shot, realistic stance, correct anatomy, ..." appended to
#             "A man and woman watching a movie on a couch" produced posed,
#             camera-facing figures with tangled legs on 4/4 seeds, while the
#             same seeds with the bare sentence or a prose rewrite were clean.
#             Natural families get an LLM rewrite (media_director) or nothing.
# Krea 2 also uses an LLM encoder (Qwen3-VL per its model_index) but has not
# been A/B'd here yet, so it keeps "tags" until it is.


def _build_family_defaults() -> dict[str, dict[str, Any]]:
    """The caller-side defaults per sampling family, from the registry rows
    (media_model_registry.IMAGE_FAMILY_SPECS / IMAGE_MODEL_LIMITS, where the
    measurements behind each number are recorded)."""
    from backend.services.image_render_limits import defaults_for

    table: dict[str, dict[str, Any]] = {}
    for key in ("zimage", "krea2-turbo", "krea2-raw", "sdxl", "sd", "flux", "sana", "qwen-image-21",
                "moss-image", "flux3-klein", "ideogram4", "minimax-h3-t2i"):
        d = defaults_for(key, strict=False)
        entry: dict[str, Any] = {}
        if d["min_steps"] is not None:
            entry["min_steps"] = int(d["min_steps"])
        entry.update({"width": d["width"], "height": d["height"], "steps": d["steps"],
                       "guidance": d["guidance"], "prompt_style": d["prompt_style"]})
        table[key] = entry
    # The generic "comfyui" selector samples the first installed engine, which is
    # Z-Image, so it inherits Z-Image's measured floor instead of the legacy SD
    # 512/20/7.5 row a default or an agent could otherwise pick.
    table["comfyui"] = dict(table.get("zimage") or {})

    return table


# min_steps: the no-bad-knob floor for steps a default or an agent chose; only
# families with a measured floor carry one.
_FAMILY_DEFAULTS: dict[str, dict[str, Any]] = _build_family_defaults()

# Generator-side family names (OfflineImageGenerator._model_family) that do not
# carry the turbo/raw split used above.
_GENERATOR_FAMILY_ALIASES = {"krea2": "krea2-turbo"}


def prompt_style_for_family(family: str | None) -> str:
    """'natural' or 'tags' for a stills family name from either naming scheme."""
    fam = (family or "").strip().lower()
    fam = _GENERATOR_FAMILY_ALIASES.get(fam, fam)
    entry = _FAMILY_DEFAULTS.get(fam)
    if not entry:
        return "tags"
    return str(entry.get("prompt_style", "tags"))


def prompt_style(model: str | None = "auto") -> str:
    """'natural' or 'tags' for a catalog key / HF id / auto."""
    return prompt_style_for_family(model_family(model))

# When callers still ship classic SD-era "unset" markers, treat as None so
# family defaults win for modern models.
_LEGACY_SIZE = 512
_LEGACY_STEPS = 20
_LEGACY_GUIDANCE = 7.5


_RAW_SEGMENT = re.compile(r"(?:^|[^a-z0-9])raw(?:$|[^a-z0-9])")


def is_krea2_raw(model: str | None) -> bool:
    """Whether a Krea 2 id names the Raw checkpoint: "raw" as a whole id segment
    (krea2-raw, krea/Krea-2-Raw), not inside a word of a user model's name
    ("drawing", "strawberry"), which samples like Turbo."""
    return bool(_RAW_SEGMENT.search((model or "").lower()))


def model_family(model: str | None) -> str:
    """Map catalog key / HF id / auto to a sampling family key."""
    mid = (model or "").strip().lower()
    if mid == "comfyui":
        return "comfyui"
    if not mid or mid == "auto":
        # Product daily driver family for unresolved auto.
        try:
            from backend.services.media_model_registry import resolve_stills_model
            mid = (resolve_stills_model("auto") or "zimage-turbo").strip().lower()
        except Exception:
            mid = "zimage-turbo"
    if "qwen-image-21" in mid:
        return "qwen-image-21"
    if "moss-image" in mid:
        return "moss-image"
    if "ideogram4" in mid:
        return "ideogram4"
    if "minimax-h3-t2i" in mid:
        return "minimax-h3-t2i"
    if "flux3" in mid:
        return "flux3-klein"
    if "flux" in mid:
        return "flux"
    if "krea" in mid:
        if is_krea2_raw(mid):
            return "krea2-raw"
        return "krea2-turbo"
    if "z-image" in mid or "zimage" in mid:
        return "zimage"
    if "sana" in mid:
        return "sana"
    if "xl" in mid or "sdxl" in mid or mid in ("sd-xl", "juggernaut-xl", "realvisxl"):
        return "sdxl"
    return "sd"


def fit_auto_canvas(model: str, width: int | None, height: int | None) -> tuple[int | None, int | None]:
    """The canvas an Auto still renders at on ``model``: the one asked for, or,
    when it is more than the model can hold, the same shape at the model's own
    size. Held to the model's limit instead, an SD 1.5 model asked for 1024x1024
    rendered 768x768, half again its trained side, and drew the subject several
    times over (Realistic Vision, 2026-12-31)."""
    if not width or not height:
        return width, height
    from backend.services.image_render_limits import limits_for
    lim = limits_for(model)
    w, h = int(width), int(height)
    if max(w, h) <= int(lim["max_side"]) and w * h <= int(lim["max_pixel_area"]):
        return width, height
    own = resolve_stills_defaults(model)
    scale = (own["width"] * own["height"] / float(w * h)) ** 0.5
    grid = int(lim.get("dimension_alignment") or 16)
    floor = int(lim.get("min_side") or 256)
    return tuple(max(floor, round(side * scale / grid) * grid) for side in (w, h))


def drop_untyped(basis: str, model: str, *, width, height, steps, steps_explicit, guidance) -> dict[str, Any]:
    """Sampling that was filled in for ``basis``, for a prompt Auto sends to
    ``model``: what is still ``basis``'s own starting value, or outside what
    ``model`` works at, goes back to None so ``model``'s own takes its place.
    Everything else was somebody's choice and stands."""
    from backend.services.image_render_limits import envelope_cfg, envelope_steps
    was = resolve_stills_defaults(basis)
    if width is not None and height is not None and (int(width), int(height)) == (was["width"], was["height"]):
        width = height = None
    if steps is not None and not steps_explicit and (
            int(steps) == was["steps"] or envelope_steps(model, steps) != int(steps)):
        steps = None
    if guidance is not None and (abs(float(guidance) - was["guidance"]) < 1e-6
                                 or abs(envelope_cfg(model, guidance) - float(guidance)) > 1e-6):
        guidance = None
    return {"width": width, "height": height, "steps": steps, "guidance": guidance}


def resolve_stills_defaults(
    model: str | None = "auto",
    *,
    prompt: str | None = None,
    basis: str | None = None,
    width: int | None = None,
    height: int | None = None,
    steps: int | None = None,
    steps_explicit: bool = False,
    guidance: float | None = None,
    replace_legacy_sd_markers: bool = True,
) -> dict[str, Any]:
    """Return family defaults and sampling provenance, applying any measured floor.

    Explicit non-None values are kept unless ``replace_legacy_sd_markers`` is
    True and the value is the classic 512/20/7.5 placeholder (then family wins
    for modern families). ``steps_explicit`` preserves typed steps, including
    legacy markers, and bypasses the floor.

    With ``prompt`` ("" for a neutral one), Auto starts from the model that
    renders it on this machine, not from the product's default family. ``basis``
    is the model the given values were filled in for: None is the product's
    default model, whose values a saved batch or an older client sends without
    saying so, and "" takes the values as chosen for the model that renders.
    """
    asked = (model or "auto").strip() or "auto"
    if prompt is not None and asked.lower() == "auto":
        from backend.services.stills_pipeline import auto_render_model
        pick = auto_render_model(prompt)
        if pick:
            from backend.services.media_model_registry import DEFAULT_STILLS_MODEL
            model = pick
            basis = DEFAULT_STILLS_MODEL if basis is None else basis
            if basis and model_family(basis) != model_family(pick):
                kept = drop_untyped(basis, pick, width=width, height=height, steps=steps,
                                    steps_explicit=steps_explicit, guidance=guidance)
                width, height, steps, guidance = (kept[k] for k in ("width", "height", "steps", "guidance"))
            width, height = fit_auto_canvas(pick, width, height)
    family = model_family(model)
    base = dict(_FAMILY_DEFAULTS.get(family) or _FAMILY_DEFAULTS["sd"])
    from backend.services.image_render_limits import defaults_for, strict_limits_enabled
    if strict_limits_enabled():
        # The model's own starting point (sdxl-turbo 4/0.0, not SDXL's 25/7.0).
        own = defaults_for(model, strict=True)
        base.update({k: own[k] for k in ("width", "height", "steps", "guidance")})

    # Classic "unset" form: all three SD-era placeholders together. Intentional
    # draft sizes (e.g. 512² with Turbo steps/CFG) must NOT be rewritten.
    full_legacy_unset = (
        replace_legacy_sd_markers
        and family != "sd"
        and width is not None
        and height is not None
        and int(width) == _LEGACY_SIZE
        and int(height) == _LEGACY_SIZE
        and steps is not None
        and int(steps) == _LEGACY_STEPS
        and guidance is not None
        and abs(float(guidance) - _LEGACY_GUIDANCE) < 1e-6
    )

    def _pick_size(val: int | None, key: str) -> int:
        if val is None:
            return int(base[key])
        if full_legacy_unset and int(val) == _LEGACY_SIZE:
            return int(base[key])
        return int(val)

    # Steps and guidance follow the same rule as size: only the complete
    # 512/20/7.5 triple is an "unset" marker. A lone 20 steps (SDXL Fast preset)
    # or 7.5 guidance (SDXL High) is a value somebody chose and must survive.
    def _pick_steps(val: int | None) -> int:
        if val is None or int(val) <= 0:
            return int(base["steps"])
        if full_legacy_unset and not steps_explicit and int(val) == _LEGACY_STEPS:
            return int(base["steps"])
        return int(val)

    def _pick_guidance(val: float | None) -> float:
        if val is None:
            return float(base["guidance"])
        if full_legacy_unset and abs(float(val) - _LEGACY_GUIDANCE) < 1e-6:
            return float(base["guidance"])
        return float(val)

    resolved_steps = _pick_steps(steps)
    floor = base.get("min_steps")
    floor = int(floor) if floor is not None else None
    notice = None
    if floor is not None and resolved_steps < floor and not steps_explicit:
        label = {
            "zimage": "Z-Image Turbo", "krea2-turbo": "Krea 2 Turbo",
            "krea2-raw": "Krea 2 Raw", "sdxl": "SDXL",
            "sd": "Stable Diffusion", "flux": "FLUX", "sana": "Sana Sprint",
            "comfyui": "ComfyUI (Z-Image)", "qwen-image-21": "Qwen-Image 2.1",
            "moss-image": "MOSS-Image", "flux3-klein": "FLUX 3 Image Klein", "ideogram4": "Ideogram 4",
            "minimax-h3-t2i": "MiniMax H3 Stills",
        }[family]
        notice = f"{label} needs at least {floor} steps; raised {resolved_steps} to {floor}."
        resolved_steps = floor

    return {
        "model": asked,
        "family": family,
        "width": _pick_size(width, "width"),
        "height": _pick_size(height, "height"),
        "steps": resolved_steps,
        "steps_requested": steps,
        "steps_floor": floor,
        "steps_notice": notice,
        "guidance": _pick_guidance(guidance),
    }


def family_quality_presets(model: str | None = "auto") -> list[dict[str, Any]]:
    """UI quality presets keyed by family (not universal SD 15/20/30)."""
    family = model_family(model)
    if family == "zimage":
        return [
            {"value": "fast", "label": "Fast", "steps": 6, "guidance": 0.0},
            {"value": "standard", "label": "Standard", "steps": 9, "guidance": 0.0},
            {"value": "high", "label": "High Quality", "steps": 9, "guidance": 0.0},
        ]
    if family == "krea2-turbo":
        return [
            {"value": "fast", "label": "Fast", "steps": 6, "guidance": 0.0},
            {"value": "standard", "label": "Standard", "steps": 8, "guidance": 0.0},
            {"value": "high", "label": "High Quality", "steps": 12, "guidance": 0.0},
        ]
    if family == "krea2-raw":
        return [
            {"value": "standard", "label": "Standard", "steps": 40, "guidance": 3.5},
            {"value": "high", "label": "High Quality", "steps": 52, "guidance": 3.5},
            {"value": "ultra", "label": "Ultra", "steps": 60, "guidance": 3.5},
        ]
    if family == "flux":
        return [
            {"value": "flux-fast", "label": "FLUX Fast", "steps": 16, "guidance": 3.0},
            {"value": "flux-quality", "label": "FLUX Quality", "steps": 28, "guidance": 3.5},
            {"value": "flux-ultra", "label": "FLUX Ultra", "steps": 40, "guidance": 4.0},
        ]
    if family == "sdxl":
        return [
            {"value": "fast", "label": "Fast", "steps": 20, "guidance": 6.0},
            {"value": "standard", "label": "Standard", "steps": 25, "guidance": 7.0},
            {"value": "high", "label": "High Quality", "steps": 35, "guidance": 7.5},
        ]
    return [
        {"value": "fast", "label": "Fast", "steps": 15, "guidance": 7.0},
        {"value": "standard", "label": "Standard", "steps": 20, "guidance": 7.5},
        {"value": "high", "label": "High Quality", "steps": 30, "guidance": 8.0},
    ]
