"""Art Director — vision-model client that turns sampled frames into a ClipAnalysis.

Uses Ollama's /api/generate endpoint with the `images` parameter (list of
base64-encoded JPEGs) and `format: "json"` for structured output. JSON parsing
is tolerant — if the model returns extra prose or fenced code blocks, we
extract the first JSON object we can find.

The model is whichever installed Ollama model can see: the preferred one when
it is installed, otherwise one picked by `resolve_vision_model`.

A clip that could not be watched (no frames, no vision model, Ollama down, an
answer that is not JSON) comes back as the neutral reading with `problem` set
to the reason, so the caller can say so and never mistakes it for a reading.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from pathlib import Path
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)


DEFAULT_MODEL = "gemma4:e4b"
DEFAULT_TIMEOUT_S = 60.0
# The first call also loads the model, which can take longer than a reading.
LOAD_TIMEOUT_S = 300.0


def resolve_vision_model(ollama_url: str, preferred: str = DEFAULT_MODEL, timeout_s: float = 10.0) -> tuple[Optional[str], str]:
    """The installed model that watches clips: (name, "") or (None, why not).

    `preferred` wins when it is installed. Otherwise the installed models that
    report Ollama's "vision" capability are ranked: the preferred model's family
    first, then the smallest, since the reading is a coarse classification of a
    few frames and the model has to load beside whatever else is resident.
    """
    try:
        tags = httpx.get(f"{ollama_url}/api/tags", timeout=timeout_s)
        tags.raise_for_status()
        installed = tags.json().get("models") or []
    except (httpx.HTTPError, ValueError) as e:
        return None, f"Ollama did not answer at {ollama_url} ({e.__class__.__name__})"
    names = [m.get("name") or m.get("model") or "" for m in installed]
    if preferred and preferred in names:
        return preferred, ""

    family = (preferred or "").split(":")[0]
    seeing = []
    for entry, name in zip(installed, names):
        if not name:
            continue
        try:
            shown = httpx.post(f"{ollama_url}/api/show", json={"model": name}, timeout=timeout_s)
            shown.raise_for_status()
            capabilities = shown.json().get("capabilities") or []
        except (httpx.HTTPError, ValueError):
            continue
        if "vision" in capabilities:
            seeing.append((name.split(":")[0] != family, entry.get("size") or 0, name))
    if not seeing:
        return None, "no installed Ollama model can read pictures; install one with vision (for example gemma4) on the Models page"
    return sorted(seeing)[0][2], ""


# Allowed enum values — keep these in sync with the prompt schema below.
_ALLOWED_SUBJECTS = {"wide-landscape", "character-closeup", "object-detail", "crowd", "text-or-ui", "abstract"}
_ALLOWED_ENERGY = {"calm", "medium", "high", "frenetic"}
_ALLOWED_PALETTES = {"warm", "cool", "neutral", "high-contrast"}
_ALLOWED_MOTION = {"static", "slow", "medium", "fast"}
_ALLOWED_MOODS = {"uplifting", "tense", "nostalgic", "aggressive", "mysterious", "playful"}
_ALLOWED_SECTIONS = {"intro", "build", "drop", "outro", "any"}


PROMPT_TEMPLATE = """You are an Art Director analyzing a B-roll clip for inclusion in a music video.
Look at these {n_frames} frames sampled evenly across the clip.
Return JSON only, no prose, no markdown fences:

{{
  "subject": one of {subjects},
  "energy": one of {energies},
  "dominant_palette": one of {palettes},
  "motion": one of {motions},
  "mood": one of {moods},
  "recommended_filter": one of {filters} or "none",
  "best_section_fit": array of one or more from {sections}
}}"""


def build_prompt(n_frames: int, available_filter_slugs: list[str]) -> str:
    return PROMPT_TEMPLATE.format(
        n_frames=n_frames,
        subjects=sorted(_ALLOWED_SUBJECTS),
        energies=sorted(_ALLOWED_ENERGY),
        palettes=sorted(_ALLOWED_PALETTES),
        motions=sorted(_ALLOWED_MOTION),
        moods=sorted(_ALLOWED_MOODS),
        filters=available_filter_slugs,
        sections=sorted(_ALLOWED_SECTIONS),
    )


def analyze_frames(
    frame_paths: list[Path],
    *,
    available_filter_slugs: list[str],
    model: str = DEFAULT_MODEL,
    ollama_url: str = "http://localhost:11434",
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """Run a single vision-model call on `frame_paths` and return a normalized analysis dict.

    Returns the dict shape that ClipAnalysis expects (subject, energy,
    dominant_palette, motion, mood, recommended_filter, best_section_fit).
    Never raises: a clip that could not be watched returns the neutral reading
    with `problem` saying why.
    """
    if not frame_paths:
        return _not_watched("no frames could be taken from it")

    encoded = []
    for p in frame_paths:
        try:
            encoded.append(base64.b64encode(p.read_bytes()).decode("ascii"))
        except OSError as e:
            logger.warning("could not read frame %s: %s", p, e)
    if not encoded:
        return _not_watched("its sampled frames could not be read")

    prompt = build_prompt(len(encoded), available_filter_slugs)
    payload = {
        "model": model,
        "prompt": prompt,
        "images": encoded,
        "format": "json",
        "stream": False,
        "options": {"temperature": 0.3, "top_p": 0.9},
    }

    try:
        response = httpx.post(f"{ollama_url}/api/generate", json=payload, timeout=timeout_s)
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError) as e:
        logger.warning("Art Director Ollama call failed: %s", e)
        status = getattr(getattr(e, "response", None), "status_code", None)
        if status == 404:
            return _not_watched(f"the model {model} is not installed in Ollama")
        return _not_watched(f"the model {model} did not answer ({e.__class__.__name__})")

    raw = (body.get("response") or "").strip()
    parsed = _parse_response_json(raw)
    if parsed is None:
        logger.warning("Art Director response was not parseable as JSON: %r", raw[:200])
        return _not_watched(f"the model {model} did not answer in the form asked for")

    return _normalize(parsed, available_filter_slugs)


def _parse_response_json(raw: str) -> Optional[dict[str, Any]]:
    """Tolerantly extract the first JSON object from `raw`."""
    if not raw:
        return None
    # Strip markdown fences.
    stripped = raw.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\n?", "", stripped)
        stripped = re.sub(r"\n?```\s*$", "", stripped)
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass
    # Find the first {...} block.
    match = re.search(r"\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", stripped, re.DOTALL)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None


def _normalize(parsed: dict[str, Any], available_filter_slugs: list[str]) -> dict[str, Any]:
    """Clamp every field to an allowed value; unknown values → neutral default."""
    def pick(value: Any, allowed: set[str], default: str) -> str:
        s = str(value).strip().lower() if value is not None else ""
        return s if s in allowed else default

    section_fit = parsed.get("best_section_fit") or []
    if not isinstance(section_fit, list):
        section_fit = [section_fit] if section_fit else []
    cleaned_sections = [
        str(s).strip().lower() for s in section_fit
        if str(s).strip().lower() in _ALLOWED_SECTIONS
    ]
    if not cleaned_sections:
        cleaned_sections = ["any"]

    rec_filter = parsed.get("recommended_filter") or "none"
    rec_filter_str = str(rec_filter).strip().lower()
    if rec_filter_str != "none" and available_filter_slugs and rec_filter_str not in available_filter_slugs:
        rec_filter_str = "none"

    return {
        "subject":            pick(parsed.get("subject"), _ALLOWED_SUBJECTS, "abstract"),
        "energy":             pick(parsed.get("energy"), _ALLOWED_ENERGY, "medium"),
        "dominant_palette":   pick(parsed.get("dominant_palette"), _ALLOWED_PALETTES, "neutral"),
        "motion":             pick(parsed.get("motion"), _ALLOWED_MOTION, "medium"),
        "mood":               pick(parsed.get("mood"), _ALLOWED_MOODS, "uplifting"),
        "recommended_filter": rec_filter_str,
        "best_section_fit":   cleaned_sections,
    }


def _not_watched(why: str) -> dict[str, Any]:
    return {**_neutral_defaults(), "problem": why}


def _neutral_defaults() -> dict[str, Any]:
    return {
        "subject": "abstract",
        "energy": "medium",
        "dominant_palette": "neutral",
        "motion": "medium",
        "mood": "uplifting",
        "recommended_filter": "none",
        "best_section_fit": ["any"],
    }
