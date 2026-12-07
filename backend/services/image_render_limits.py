"""The one place a still-image request is held to its model's limits.

The numbers live in media_model_registry (IMAGE_FAMILY_SPECS, IMAGE_MODEL_LIMITS);
this module only reads them. A model id is a stills catalog key
("zimage-turbo", "krea2-raw", "sd-xl", ...), an HF repo id, a Comfy tag
("flux-dev", "flux-schnell") or a family name; each resolves to one family row
and, when it has one, its own row on top.

Two paths render differently from what the rows declare, and keep doing so
until ``GUAARDVARK_IMAGE_STRICT_LIMITS=1`` asks for the declared values:

- FLUX stills sent to ComfyUI (stills_pipeline, Cast stills) go out at the size
  asked, with no canvas clamp; strict clamps them like every other family.
- A Cast still rendered in ComfyUI starts from Z-Image's defaults (a FLUX
  route's offline key falls back to "zimage-turbo": 9 steps, guidance 0) and is
  sent no guidance, so the graph uses its own 7.0 (FluxGuidance 7.0 on
  FLUX-dev, whose value is 3.5); strict starts from the ComfyUI model's own
  defaults (FLUX-dev 28 steps / 3.5) and sends that guidance.
- sdxl-turbo, realistic-vision and epic-realism start from their family's
  steps and guidance (SDXL 25/7.0, SD 20/7.5); strict starts from their own.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Callable, List, Optional, Tuple

from backend.services.media_model_registry import IMAGE_FAMILY_SPECS, IMAGE_MODEL_LIMITS

logger = logging.getLogger(__name__)

STRICT_LIMITS_ENV = "GUAARDVARK_IMAGE_STRICT_LIMITS"


def strict_limits_enabled() -> bool:
    return (os.environ.get(STRICT_LIMITS_ENV) or "").strip().lower() in ("1", "true", "yes", "on")


# ── Which row ────────────────────────────────────────────────────────────────

def family_of(model: Optional[str]) -> str:
    """The family row for a catalog key, HF id, Comfy tag or family name."""
    key = (model or "").strip().lower()
    if key in IMAGE_MODEL_LIMITS:
        return IMAGE_MODEL_LIMITS[key]["family"]
    if not key:
        return "sd"
    if key in ("zimage", "zimage-turbo", "z-image-turbo") or "zimage" in key or "z-image" in key:
        return "zimage"
    if key.startswith("krea") or "krea2" in key or "krea-2" in key:
        return "krea2"
    # Every Qwen-Image 2.1 spelling the paste matcher knows (repo ids, file
    # names), so this mapper and comfy_t2i_family agree.
    from backend.services.user_model_families import (
        _FLUX3_TOKENS, _IDEOGRAM4_TOKENS, _MOSS_TOKENS, _QWEN21_TOKENS,
    )
    if any(tok in key for tok in _QWEN21_TOKENS):
        return "qwen-image-21"
    if any(tok in key for tok in _MOSS_TOKENS):
        return "moss-image"
    if any(tok in key for tok in _IDEOGRAM4_TOKENS):
        return "ideogram4"
    if "minimax-h3-t2i" in key:
        return "minimax-h3-t2i"
    if any(tok in key for tok in _FLUX3_TOKENS):
        return "flux3-klein"
    if key.startswith("flux") or "flux" in key:
        return "flux"
    if "sana" in key:
        return "sana"
    if "xl" in key or "sdxl" in key or key in ("sd-xl", "sdxl-turbo", "sdxl-legacy"):
        return "sdxl"
    return "sd"


def model_key(model: Optional[str]) -> Optional[str]:
    """The IMAGE_MODEL_LIMITS row a model reads, or None for family-only ids."""
    key = (model or "").strip().lower()
    if key in IMAGE_MODEL_LIMITS:
        return key
    if "krea" in key:
        from backend.services.stills_defaults import is_krea2_raw
        return "krea2-raw" if is_krea2_raw(key) else "krea2-turbo"
    if family_of(key) == "zimage":
        # Every Z-Image build (HF id, user entry) samples like the Turbo catalog row.
        return "zimage-turbo"
    if family_of(key) == "sana":
        return "sana-sprint-0.6b" if "0.6b" in key else "sana-sprint"
    return None


def limits_for(model: Optional[str]) -> dict:
    """The family row with the model's own row on top, plus ``family``."""
    family = family_of(model)
    limits = dict(IMAGE_FAMILY_SPECS.get(family) or IMAGE_FAMILY_SPECS["sd"])
    row = IMAGE_MODEL_LIMITS.get(model_key(model) or "")
    if row:
        limits.update({k: v for k, v in row.items() if k != "family"})
    limits["family"] = family
    return limits


def family_values(field: str) -> dict:
    """``{family: value}`` for every family row that declares ``field``."""
    return {fam: spec[field] for fam, spec in IMAGE_FAMILY_SPECS.items() if field in spec}



# ── VRAM ─────────────────────────────────────────────────────────────────────

VRAM_SLOPE_ENV = "GUAARDVARK_VRAM_SLOPE_MB_PER_MP"
# Per-megapixel surcharge for a Diffusers family that declares no measured slope.
UNMEASURED_SLOPE_MB_PER_MP = 1500
# Price of a family name with no row at all.
UNPRICED_FAMILY_MB = 4000


def _is_known(model: Optional[str]) -> bool:
    """True when ``model`` names a row rather than falling through to SD 1.5's."""
    key = (model or "").strip().lower()
    return bool(key) and (model_key(key) is not None or family_of(key) != "sd" or key == "sd")


def extra_megapixels(width: Optional[int], height: Optional[int]) -> float:
    """Megapixels above the 1 MP point the prices are declared at; 0 without dims."""
    if not width or not height:
        return 0.0
    return max(0.0, (int(width) * int(height)) / 1_048_576.0 - 1.0)


def family_still_vram_mb(
    family: str,
    row: Optional[dict] = None,
    *,
    width: Optional[int] = None,
    height: Optional[int] = None,
    total_vram_mb: Optional[float] = None,
    probe: Optional[Callable[[], float]] = None,
    sequential: Optional[bool] = None,
) -> int:
    """VRAM one still on a ``family`` pipeline takes on this card.

    Every admission that prices a still reads this, from the family's
    IMAGE_FAMILY_SPECS row and the model's own IMAGE_MODEL_LIMITS ``row``.
    A ComfyUI family is its flat ``vram_mb``. A Diffusers family is priced for
    the mode it loads in on this card (``vram_mb_sequential`` up to
    ``sequential_at_or_below_vram_gb``, or always when ``sequential`` is True;
    ``vram_mb_group`` up to ``group_offload_at_or_below_vram_gb`` unless
    sequential; ``vram_mb_offload`` under ``offload_below_vram_gb``), else the row's own
    ``vram_mb``, else the family's; above 1 MP it adds the family slope per
    megapixel (``GUAARDVARK_VRAM_SLOPE_MB_PER_MP`` overrides it). The card is
    ``total_vram_mb``, else ``probe()`` when a mode depends on it; unknown (0)
    prices the card as one that holds the model whole.
    """
    lim = limits_for(family)
    if lim.get("engine") == "comfy":
        return int(lim["vram_mb"])
    spec = IMAGE_FAMILY_SPECS.get(family) or {}
    row = row or {}

    card_mb: List[float] = []

    def card() -> float:
        if not card_mb:
            total = total_vram_mb
            if total is None and probe is not None:
                total = probe()
            card_mb.append(float(total or 0))
        return card_mb[0]

    seq_gb = spec.get("sequential_at_or_below_vram_gb")
    below_gb = spec.get("offload_below_vram_gb")
    group_gb = spec.get("group_offload_at_or_below_vram_gb")
    if spec.get("vram_mb_sequential") and (
        sequential or (seq_gb and 0 < card() <= float(seq_gb) * 1024)
    ):
        price = int(spec["vram_mb_sequential"])
    elif (spec.get("vram_mb_group") and group_gb and not sequential
          and 0 < card() <= float(group_gb) * 1024):
        price = int(spec["vram_mb_group"])
    elif spec.get("vram_mb_offload") and below_gb and 0 < card() < float(below_gb) * 1024:
        price = int(spec["vram_mb_offload"])
    elif row.get("vram_mb"):
        price = int(row["vram_mb"])
    else:
        price = int(spec.get("vram_mb") or UNPRICED_FAMILY_MB)
    extra_mp = extra_megapixels(width, height)
    if extra_mp > 0:
        try:
            slope = int(os.environ[VRAM_SLOPE_ENV])
        except (KeyError, ValueError):
            slope = int(spec.get("vram_slope_mb_per_mp") or UNMEASURED_SLOPE_MB_PER_MP)
        price += round(extra_mp * slope)
    return price


def still_vram_mb(
    model: Optional[str],
    *,
    default: int,
    width: Optional[int] = None,
    height: Optional[int] = None,
    total_vram_mb: Optional[float] = None,
) -> int:
    """VRAM one still on ``model`` takes on this card (family_still_vram_mb for
    the row ``model`` names). The card is probed when ``total_vram_mb`` is not
    given and the price depends on it. ``default`` is returned for a model
    with no row.
    """
    if not _is_known(model):
        return int(default)
    from backend.services.video_model_registry import _probe_total_vram_mb
    return family_still_vram_mb(
        family_of(model),
        IMAGE_MODEL_LIMITS.get(model_key(model) or ""),
        width=width,
        height=height,
        total_vram_mb=total_vram_mb,
        probe=_probe_total_vram_mb,
    )


# ── Canvas ───────────────────────────────────────────────────────────────────

def resolve_canvas(width: int, height: int, model: Optional[str]) -> Tuple[int, int, List[str]]:
    """Hold W x H to the model's max side and area, then snap each side to its
    grid. Returns (width, height, warnings). Aspect is kept when shrinking."""
    lim = limits_for(model)
    fam = lim["family"]
    max_side = int(lim["max_side"])
    max_pixels = int(lim["max_pixel_area"])
    min_side = int(lim.get("min_side") or 256)
    grid = int(lim.get("dimension_alignment") or 16)
    warnings: List[str] = []

    w = max(min_side, int(width or min_side))
    h = max(min_side, int(height or min_side))
    if w > max_side or h > max_side:
        warnings.append(f"{fam}: side {w}x{h} exceeds max side {max_side}; clamping sides")
        w, h = min(w, max_side), min(h, max_side)

    pixels = w * h
    if pixels > max_pixels:
        scale = (max_pixels / float(pixels)) ** 0.5
        nw = max(min_side, int(w * scale))
        nh = max(min_side, int(h * scale))
        warnings.append(
            f"{fam}: {w}x{h} ({pixels} px) exceeds max area {max_pixels}; scaling to {nw}x{nh}"
        )
        w, h = nw, nh

    w = max(min_side, (max(min_side, w) // grid) * grid)
    h = max(min_side, (max(min_side, h) // grid) * grid)
    while w * h > max_pixels and (w > min_side or h > min_side):
        if w >= h and w > min_side:
            w = max(min_side, w - grid)
        elif h > min_side:
            h = max(min_side, h - grid)
        else:
            break

    if w * h > 1024 * 1024 and fam in ("zimage", "krea2", "flux"):
        warnings.append(f"{fam}: {w}x{h} is >1MP — higher VRAM use; may OOM on 16GB cards")
    return w, h, warnings


# ── Sampling ─────────────────────────────────────────────────────────────────

def defaults_for(model: Optional[str], *, strict: Optional[bool] = None) -> dict:
    """Canvas, steps and guidance a request starts from. Outside strict limits a
    model starts from its family row (see the module docstring)."""
    strict = strict_limits_enabled() if strict is None else strict
    row = IMAGE_MODEL_LIMITS.get(model_key(model) or "") or {}
    lim = limits_for(family_of(model)) if row.get("starts_from_family") and not strict else limits_for(model)
    return {
        "width": int(lim["width"]),
        "height": int(lim["height"]),
        "steps": int(lim["default_steps"]),
        "guidance": float(lim["cfg_when_unset"]),
        "min_steps": lim.get("min_steps"),
        "prompt_style": lim.get("prompt_style", "tags"),
    }


def envelope_steps(model: Optional[str], steps, *, explicit: bool = False) -> int:
    """Steps inside the model's working envelope. A typed count stands; an unset
    or runaway count takes the default; a count under the envelope is raised to
    the measured floor where there is one, else it takes the default."""
    lim = limits_for(model)
    steps = int(steps or 0)
    if explicit:
        return steps
    lo, hi = lim.get("steps_range") or (1, 100)
    default = int(lim["default_steps"])
    if steps <= 0 or steps > hi:
        return default
    if steps < lo:
        floor = lim.get("min_steps")
        return max(steps, int(floor)) if floor else default
    return steps


def envelope_cfg(model: Optional[str], guidance) -> float:
    """Guidance inside the model's range, else its default."""
    lim = limits_for(model)
    lo, hi = lim.get("cfg_range") or (0.0, 30.0)
    try:
        g = float(guidance)
    except (TypeError, ValueError):
        return float(lim["cfg_when_unset"])
    return g if lo <= g <= hi else float(lim["cfg_when_unset"])


def resolve_cfg(model: Optional[str], requested) -> Optional[float]:
    """Guidance for the render: the request, else the model's value."""
    if requested is not None:
        return float(requested)
    return float(limits_for(model)["cfg_when_unset"])


def validator_settings() -> dict:
    """The numeric part of settings_validator.MODEL_SETTINGS, per catalog id."""
    out: dict[str, dict[str, Any]] = {}
    for mid, row in IMAGE_MODEL_LIMITS.items():
        lim = limits_for(mid)
        entry: dict[str, Any] = {
            "guidance_range": tuple(lim["cfg_range"]),
            "recommended_guidance": float(lim["cfg_when_unset"]),
            "min_dimensions": tuple(lim["min_dimensions"]),
            "recommended_dimensions": (int(lim["width"]), int(lim["height"])),
            "steps_range": tuple(lim["steps_range"]),
            "recommended_steps": int(lim["default_steps"]),
            "max_dimensions": (int(lim["max_side"]), int(lim["max_side"])),
        }
        if "hard_clamp" in row:
            entry["hard_clamp"] = bool(row["hard_clamp"])
            # Only a soft-clamped model reads max_pixels (its absolute ceiling).
            if not row["hard_clamp"]:
                entry["max_pixels"] = int(lim["max_pixel_area"])
        if lim.get("engine") == "comfy":
            entry["engine"] = "comfy"
        if row.get("force_max_workers"):
            entry["force_max_workers"] = int(row["force_max_workers"])
        out[mid] = entry
    return out
