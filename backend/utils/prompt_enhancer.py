"""
Prompt words for video generation.

Two levels, both pure string work (no model is called):

* ``picks`` (the default): the person's prompt plus what they picked in a
  visible control: the Prompt style's words and the Motion chip's phrase.
* ``full`` (asked for by name, e.g. the Video Director's fallback): also the
  model family's motion terms, base quality terms and the portrait framing hint.

"fidelity_mode" (the Exact text chip) and on-screen text in the prompt leave
the style words out, so rendered lettering is not diluted.
"""

import logging
import re
from typing import Optional


def has_text_intent(prompt: str) -> bool:
    """True if the prompt asks for specific text rendered in the image/video.

    Shared by image and video generation. When on-image text is requested we
    skip (or heavily limit) prompt enhancement: the generic quality/style
    boilerplate dilutes the text tokens and the model drops/garbles letters
    (observed examples: HULK -> HUK, "SALE" rendered as gibberish).

    Examples that trigger:
      - A sign that reads "OPEN"
      - Text "FOO BAR" on the wall
      - The word "HELLO" floating in the air
      - Logo with the letters "ACME"

    Does NOT trigger on casual scare-quotes around a single ordinary word
    (e.g. "no pointy 'crow' styling") — those were false-positives that
    re-routed photoreal batches off Z-Image onto SDXL with turbo settings
    and skipped realistic style enhancement, producing artwork instead of photos.
    """
    if not prompt:
        return False

    # Double quotes (ASCII + curly) almost always mean literal on-image text.
    if re.search(r'["“”].{1,60}?["“”]', prompt):
        return True

    # Single quotes: only count deliberate rendered-text, not scare-quotes.
    # - Multi-word: 'OPEN 24 HOURS', 'ACME Corp'
    # - All-caps short token: 'HULK', 'SALE', 'OPEN' (logo/sign style)
    # - NOT: 'crow', 'it', 'real' (lowercase emphasis)
    single_q = r"['‘’]"
    for m in re.finditer(single_q + r"([^'‘’]{1,60}?)" + single_q, prompt):
        inner = (m.group(1) or "").strip()
        if not inner:
            continue
        if re.search(r"\s", inner):
            return True  # multi-word quoted phrase
        letters = re.sub(r"[^A-Za-z]", "", inner)
        if len(letters) >= 2 and letters.isupper():
            return True  # ALL-CAPS token → likely on-image text

    p = prompt.lower()
    keywords = (
        'text ', 'text:', 'the word', 'the words', 'says ', 'saying ', 'reads ',
        'that reads', 'sign that', 'label', 'caption', 'title ', 'logo', 'letters',
        'written', 'spelled', 'banner', 'headline', 'subtitle', 'billboard', 'slogan',
    )
    return any(k in p for k in keywords)


# Base quality terms (applied once at the end of full enhancements to avoid duplication).
BASE_QUALITY_TERMS = "high quality, masterpiece"

# Light / fidelity-mode terms: safe additions that do not heavily alter style tokens.
# Used for "preserve text fidelity" mode or when has_text_intent is detected but we still
# want to inject light video-quality + motion guidance.
LIGHT_QUALITY_TERMS = "high quality, sharp focus, clean details, good contrast"

# Model-family aware motion/temporal terms (injected to help Wan vs CogVideoX strengths).
logger = logging.getLogger(__name__)

MOTION_TERMS = {
    "default": "smooth coherent motion, temporal consistency",
    "wan": "smooth cinematic motion at native frame rate, strong temporal coherence, natural camera movement and dynamics",
    "cogvideox": "expressive fluid animation, detailed and coherent motion, good timing and pacing",
    "ltx": "natural camera motion, sharp temporal detail, coherent subject movement across frames, cinematic pacing",
}

# Motion preset → prompt phrase. The video UI's Motion control travels as
# ``motion_strength`` (0.5 subtle · 1.0 normal · 1.5 dynamic · 2.0 intense);
# no current video model takes a numeric motion input, so it is expressed in
# the prompt. ``None`` marks the neutral band, which adds nothing.
MOTION_STRENGTH_HINTS = (
    (0.75, "slow, subtle movement, gentle camera drift"),
    (1.25, None),
    (1.75, "dynamic, energetic movement, active camera motion"),
    (float("inf"), "fast, intense movement, rapid action, sweeping camera motion"),
)


def motion_strength_hint(strength: Optional[float]) -> Optional[str]:
    """Prompt phrase for a Motion preset value; None for the neutral band or no value."""
    if strength is None:
        return None
    try:
        value = float(strength)
    except (TypeError, ValueError):
        return None
    for upper, phrase in MOTION_STRENGTH_HINTS:
        if value < upper:
            return phrase
    return None


# Style-specific descriptors (style flavor only — base quality and motion appended at runtime).
# Kept shorter to reduce boilerplate duplication.
STYLE_SUFFIXES = {
    "cinematic": (
        "Cinematic lighting, shallow depth of field, film grain, "
        "color graded, 35mm film, professional cinematography, smooth natural motion"
    ),
    "realistic": (
        "Photorealistic, natural lighting, ultra detailed, 8K, "
        "sharp focus, realistic textures, lifelike motion"
    ),
    "artistic": (
        "Artistic, painterly, vivid colors, expressive brushstrokes, "
        "dramatic composition, creative motion"
    ),
    "anime": (
        "Anime style, cel shaded, vibrant colors, dynamic poses, "
        "fluid animation, detailed linework"
    ),
    "3d_animation": (
        "3D-animated, Pixar-style polished CGI, expressive characters, "
        "soft global illumination, subsurface scattering, smooth rigging, "
        "appealing character design"
    ),
    "stop_motion": (
        "stop-motion animation, tactile clay textures, handcrafted miniatures, "
        "slight handcraft imperfection between frames, warm practical lighting, "
        "shallow depth of field"
    ),
    "hand_drawn": (
        "hand-drawn 2D animation, Studio Ghibli aesthetic, painterly watercolor "
        "backgrounds, expressive line work, gentle character motion, "
        "soft natural color palette"
    ),
    "western_cartoon": (
        "classic western animated cartoon style, bold outlines, flat shading, "
        "vibrant saturated palette, exaggerated expressions, snappy keyframed motion"
    ),
}

# Every style a request may name; "none" sends the prompt as written. A model can
# withhold some of these (video_model_registry prompt_styles_withheld).
PROMPT_STYLE_IDS = tuple(STYLE_SUFFIXES) + ("none",)

# Quality-focused negative prompts per style.
# These target only technical defects — no content restrictions.
# Video-specific defects (flicker, jitter, temporal inconsistency) added to help motion models.
NEGATIVE_PROMPTS = {
    "cinematic": (
        "blurry, low quality, pixelated, oversaturated, static, "
        "jerky motion, flickering, temporal artifacts, artifacts, distorted, poorly rendered, "
        "low resolution, watermark, text overlay"
    ),
    "realistic": (
        "blurry, low quality, pixelated, overexposed, underexposed, "
        "artifacts, distorted, poorly rendered, plastic skin, "
        "flickering, frame jitter, low resolution, watermark, text overlay"
    ),
    "artistic": (
        "blurry, low quality, pixelated, muddy colors, flat lighting, "
        "artifacts, distorted, poorly rendered, low resolution, "
        "watermark, text overlay, flickering motion"
    ),
    "anime": (
        "blurry, low quality, pixelated, bad anatomy, deformed, "
        "artifacts, distorted, poorly rendered, low resolution, "
        "watermark, text overlay, 3d render, inconsistent animation"
    ),
    "3d_animation": (
        "blurry, low quality, flat shading, low-poly, jagged edges, "
        "artifacts, distorted, poorly rendered, low resolution, "
        "watermark, text overlay, uncanny valley, temporal inconsistency"
    ),
    "stop_motion": (
        "blurry, low quality, smooth digital motion, CGI look, "
        "artifacts, distorted, poorly rendered, low resolution, "
        "watermark, text overlay, overly smooth frames"
    ),
    "hand_drawn": (
        "blurry, low quality, photorealistic, 3d render, plastic textures, "
        "artifacts, distorted, poorly rendered, low resolution, "
        "watermark, text overlay, digital artifacts"
    ),
    "western_cartoon": (
        "blurry, low quality, photorealistic, soft shading, muddy colors, "
        "artifacts, distorted, poorly rendered, low resolution, "
        "watermark, text overlay, inconsistent frame timing"
    ),
    "none": (
        "blurry, low quality, pixelated, artifacts, distorted, "
        "poorly rendered, low resolution, flickering, jerky motion"
    ),
}

# Identity / anatomy-bleed guard for character-LoRA clips. Targets the specific failure mode
# we saw on the first sage_harlow runs — the character's head turning into a horse, or animal
# ears/fur fusing onto a human face — i.e. the LoRA-overfit face bleeding onto wrong anatomy
# under motion. It is deliberately scoped to HYBRID/ANATOMY artifacts (not "horse" wholesale),
# so a character legitimately *riding* a horse still renders the horse; only the person growing
# animal features is pushed away. The real fix is full-body training data (see DATASET_SPEC.md);
# this is the cheap, zero-GPU stopgap. get_default_negative_prompt says when it is appended.
IDENTITY_BLEED_NEGATIVE = (
    "animal head, horse head, animal ears, animal face, fur on face, snout, muzzle, whiskers, "
    "human-animal hybrid, anthropomorphic, creature hybrid, deformed face, fused features, "
    "extra head, two heads, extra limbs, mutated anatomy, malformed body"
)


# Families whose prompt has a shape of its own get a compiler instead of the
# suffix path below. The value is "module:function"; the function receives the
# same arguments plus whatever context the caller passes (duration, frames,
# a structured intent) and returns the prompt to send. Import is lazy so a
# missing compiler never breaks enhancement for the other families.
FAMILY_COMPILERS = {
    "minimax": "backend.services.h3_prompt_compiler:enhance_for_family",
    "pan2": "backend.services.pan2_prompt_compiler:enhance_for_family",
}


def _family_compiler(model_family: Optional[str]):
    target = FAMILY_COMPILERS.get((model_family or "").lower().strip())
    if not target:
        return None
    module_name, func_name = target.split(":")
    import importlib
    return getattr(importlib.import_module(module_name), func_name)


# Levels enhance_video_prompt takes; see the module docstring.
VIDEO_ENHANCE_LEVELS = ("picks", "full")


def video_enhance_level(value) -> str:
    """A request's level: "full" when it names full (or the stills word
    "offline"), else "picks"."""
    v = str(value or "").strip().lower()
    return "full" if v in ("full", "offline") else "picks"


def _picks_prompt(prompt: str, style: str, *, fidelity: bool,
                  motion_strength: Optional[float]) -> str:
    """The prompt plus the Prompt style's words and the Motion chip's phrase."""
    parts = []
    if not fidelity:
        parts.append(STYLE_SUFFIXES.get(style) or "")
    parts.append(motion_strength_hint(motion_strength) or "")
    added = ", ".join(p for p in parts if p)
    if not added:
        return prompt
    trimmed = prompt.rstrip()
    if trimmed and trimmed[-1] not in ".!?":
        trimmed += "."
    return f"{trimmed} {added}"


def enhance_video_prompt(
    prompt: str,
    style: str = "cinematic",
    width: int = 0,
    height: int = 0,
    *,
    fidelity_mode: bool = False,
    model_family: Optional[str] = None,
    motion_strength: Optional[float] = None,
    level: str = "picks",
    **context,
) -> str:
    """The prompt a video render sends.

    ``level="picks"`` (default) appends the Prompt style's words and the
    Motion chip's phrase and nothing else; ``"none"`` as the style leaves out
    the style words only. ``level="full"`` is the older fixed enhancement
    described below, where the ``"none"`` style returns the prompt unchanged.
    A family with a compiler (FAMILY_COMPILERS) gets its own prompt shape at
    either level.

    Full level: preserves the user's original intent and appends style-specific
    quality descriptors.

    When portrait/vertical dimensions are detected (height > width), adds
    composition guidance so the model frames content for vertical viewing.

    fidelity_mode=True (or when has_text_intent is detected) switches to a
    light enhancement path: only safe video-quality + motion + orientation
    hints are added. This is the "preserve text fidelity" / "Exact text mode"
    behavior — the heavy style boilerplate is skipped so on-screen text
    renders reliably.

    model_family ("wan" or "cogvideox") injects tailored temporal/motion terms
    that play to the strengths of each architecture.

    Args:
        prompt: The user's original prompt text.
        style: One of "cinematic", "realistic", "artistic", "anime",
            "3d_animation", "stop_motion", "hand_drawn", "western_cartoon",
            or "none".
        width: Video width in pixels (used for orientation detection).
        height: Video height in pixels (used for orientation detection).
        fidelity_mode: If True, force the light/partial enhancement path even
            for non-text prompts (user-controlled "preserve text fidelity").
        model_family: Optional hint ("wan" | "cogvideox") for motion-term selection.
        motion_strength: Motion preset value (0.5–2.0); outside the neutral band
            a matching movement phrase is added ahead of the model motion terms.
        level: "picks" or "full" (VIDEO_ENHANCE_LEVELS).

    Returns:
        The enhanced prompt string.
    """
    if not prompt or not prompt.strip():
        return prompt

    style = (style or "cinematic").lower().strip()
    full = video_enhance_level(level) == "full"

    compiler = _family_compiler(model_family)
    if style == "none" and (full or compiler is not None):
        return prompt

    if compiler is not None:
        try:
            return compiler(
                prompt, style=style, width=width, height=height,
                fidelity_mode=fidelity_mode, motion_strength=motion_strength, **context,
            )
        except Exception as e:  # noqa: BLE001 — fall back to the generic path
            logger.warning("family prompt compiler failed for %s: %s", model_family, e)

    if not full:
        return _picks_prompt(
            prompt, style, fidelity=fidelity_mode or has_text_intent(prompt),
            motion_strength=motion_strength,
        )

    suffix = STYLE_SUFFIXES.get(style)
    if not suffix:
        # Unknown style — return unmodified
        return prompt

    # Normalise trailing punctuation so the join reads naturally
    trimmed = prompt.rstrip()
    if trimmed and trimmed[-1] not in ".!?":
        trimmed += "."

    # Determine whether to use the light fidelity path.
    # has_text_intent triggers it automatically (to protect rendered lettering).
    # fidelity_mode allows the user (via UI toggle) to request light enhancement
    # even when no explicit text is present.
    is_text_intent = has_text_intent(prompt)
    use_fidelity = fidelity_mode or is_text_intent

    # Portrait/vertical orientation hint (always useful for video framing)
    portrait_hint = ""
    if height > width and width > 0:
        portrait_hint = (
            "Vertical portrait composition, tall framing, subject centered "
            "in frame, close-up or medium shot, no important content at "
            "the left or right edges."
        )

    # Pick motion terms (model-aware when possible)
    fam = (model_family or "default").lower().strip()
    motion = MOTION_TERMS.get(fam, MOTION_TERMS["default"])
    strength_hint = motion_strength_hint(motion_strength)
    if strength_hint:
        motion = f"{strength_hint}, {motion}"

    if use_fidelity:
        # LIGHT / FIDELITY PATH — minimal safe additions only.
        # Still gives the model useful video guidance without drowning text tokens.
        parts = [trimmed]
        if portrait_hint:
            parts.append(portrait_hint)
        parts.append(f"{LIGHT_QUALITY_TERMS}, {motion}")
        return " ".join(parts)

    # FULL STYLE PATH
    # Append the (now leaner) style suffix + base quality + model motion.
    # Avoid double-adding if motion language already present (rare).
    full_suffix = suffix
    if motion.lower() not in full_suffix.lower():
        full_suffix = f"{full_suffix}, {motion}"

    # Always end with the single BASE_QUALITY_TERMS (de-duped from old per-style lists)
    if BASE_QUALITY_TERMS.lower() not in full_suffix.lower():
        full_suffix = f"{full_suffix}, {BASE_QUALITY_TERMS}"

    if portrait_hint:
        return f"{trimmed} {portrait_hint} {full_suffix}"

    return f"{trimmed} {full_suffix}"


def get_default_negative_prompt(style: str = "cinematic", *, identity_guard: bool = True) -> str:
    """Get a quality-focused negative prompt (no content restrictions).

    Only targets technical defects: blur, artifacts, distortion, flickering,
    temporal issues, etc. Safe to use alongside user negative prompts.

    Args:
        style: One of "cinematic", "realistic", "artistic", "anime",
            "3d_animation", "stop_motion", "hand_drawn", "western_cartoon",
            or "none".
        identity_guard: Append IDENTITY_BLEED_NEGATIVE. It names animal heads,
            snouts and "anthropomorphic", so it also pushes against a clip whose
            subject is an animal or a cartoon animal character; with
            GUAARDVARK_VIDEO_REFERENCE_DEFAULTS on it is sent only when a cast
            member or LoRA is in the request.

    Returns:
        A negative prompt string focused on quality issues.
    """
    style = (style or "cinematic").lower().strip()
    base = NEGATIVE_PROMPTS.get(style, NEGATIVE_PROMPTS["none"])
    if not identity_guard:
        return base
    return f"{base}, {IDENTITY_BLEED_NEGATIVE}"
