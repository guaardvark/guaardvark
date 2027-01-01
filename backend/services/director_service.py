"""Unified Director / Storyboard service — one planner for all three video features.

Guaardvark historically grew THREE separate "director" subsystems that all do the same
job (turn a high-level brief into per-clip VISUAL prompts via an Ollama JSON call) in three
different shapes:

  * ``music_video_director`` — song cut-plan -> treatment + per-cut prompts (the richest;
    owns the batching / tolerant-parse / energy-arc machinery that survived real failures).
  * ``video_director``       — batch sibling: enrich N independent prompts / expand 1 concept.
  * ``swarm/agents/{screenwriter,cinematographer}`` — film-crew script -> shot plans (the
    weakest per-shot step: single call, no treatment, no continuity guard).

This module is the single seam they converge on. It does NOT re-implement the vetted
primitives — it *delegates* to ``music_video_director`` (SONG_CUTPLAN engine + helpers) and
``media_director`` (CONCEPT_EXPANSION / PROMPT_LIST engines), and adds ONE new batched
planner for the film-crew SCRIPT_SCENES path. SCENE is the fifth shape: one brief to a row of
shots in a fixed form (who, framing, action, surroundings, detail: the shot book's fields),
which the Citizen Cane pack plans through; VarkVid sends a form of its own through ``ask``.
Long Take still plans with its own prompts (``long_shot.choreograph``). On top of that it
centralizes the two things that were divergent everywhere:

  1. **Cast identity-lock at PLAN time** — trigger word(s) + bible front-loaded onto every
     shot prompt, uniformly, replacing the three render-time injection sites. Empty cast is a
     no-op, so callers that still inject at render time are unaffected until they migrate.
  2. **Sampling** — story generation is routed through ``sampling_profiles.CREATIVE`` (the
     profile literally designed for story gen) instead of three hardcoded temperatures.
     NOTE: the CREATIVE wiring for the delegated engines lands in a follow-up step
     (additive ``sampling=`` param on those engines); the new SCRIPT_SCENES planner here
     already honors it.

``plan()`` never raises — every branch degrades to a best-effort result, matching the
never-raise contract the downstream renderers and the film-crew state machine depend on.

DESIGN GUARDRAILS (see plan cozy-growing-grove.md):
  * Planning != rendering: this module must NEVER import a video generator (there are three
    ``get_video_generator`` symbols — picking one here would be a footgun).
  * Always import the film-crew agents by full path (``backend.services.swarm.agents...``) —
    ``backend/services/swarm/`` collides by leaf-name with the unrelated ``plugins/swarm/``.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional, Sequence

from backend.services import sampling_profiles
from backend.services import media_director
from backend.services.music_video_director import (
    DIRECTOR_MODEL,
    _resolve_model,
    _director_chat,
    _generate_storyline_and_prompts,
)

log = logging.getLogger(__name__)


class DirectorMode(str, Enum):
    """Which input shape the brief carries — selects the engine ``plan()`` dispatches to."""
    SONG_CUTPLAN = "song_cutplan"            # music video: timed cuts + beat energy
    CONCEPT_EXPANSION = "concept_expansion"  # one idea -> N distinct-but-connected shots
    PROMPT_LIST = "prompt_list"              # enrich N independent prompts
    SCRIPT_SCENES = "script_scenes"          # film-crew scene/shot breakdown -> shot plans
    SCENE = "scene"                          # one brief -> a row of shots in the fixed scene form


@dataclass
class CastMember:
    """A trained cast identity. ``trigger_word`` + ``bible`` are what lock appearance; the
    LoRA fields ride along so a future unified renderer can resolve them in one place."""
    trigger_word: str
    bible: Optional[str] = None
    lora_path: Optional[str] = None
    lora_strength: Optional[float] = None
    name: Optional[str] = None


@dataclass
class SceneForm:
    """What a product adds to the fixed scene form (``SCENE``). ``rules`` join the system prompt,
    ``facts`` the request; the ``*_fields`` are JSON schema properties."""
    rules: str = ""
    facts: list[str] = field(default_factory=list)
    plan_fields: dict = field(default_factory=dict)
    shot_fields: dict = field(default_factory=dict)
    after_fields: dict = field(default_factory=dict)  # plan fields written after the shots
    max_people: int = 3
    # Several pictures of one place: the place, and the side of the frame each person keeps, are set once
    # and written into every picture, and each shot says whether it sees a person's face, side or back.
    # Off for a single picture.
    staged: bool = True
    # How many places a staged film may move between. More than one: each has an id and each shot names its own.
    max_places: int = 1
    # Problems of a reply only the product can see, as sentences; any sends it back once.
    check: Optional[Callable[[dict], list[str]]] = None


@dataclass
class DirectorBrief:
    """The unified input. Exactly one mode payload is populated per ``mode``."""
    mode: DirectorMode
    style: str = ""                                   # global look/feel (style_prompt)
    creativity: str = sampling_profiles.CREATIVE      # sampling profile name
    cast: list[CastMember] = field(default_factory=list)
    extra_guidance: Optional[str] = None
    user_treatment: Optional[str] = None
    planning_mode: str = "narrative"                  # narrative | visual/mood_arc
    model: Optional[str] = None
    # --- mode-specific payloads (exactly one populated) ---
    cut_plan: Optional[list[dict]] = None             # SONG_CUTPLAN
    concept: Optional[str] = None                     # CONCEPT_EXPANSION
    num_shots: Optional[int] = None                   # CONCEPT_EXPANSION
    prompts: Optional[list[str]] = None               # PROMPT_LIST
    scenes: Optional[list[dict]] = None               # SCRIPT_SCENES (from screenwriter)
    subjects: Optional[list[dict]] = None             # SCRIPT_SCENES (id/name/description)
    scene: Optional[SceneForm] = None                 # SCENE (with concept and num_shots)
    # --- optional MV stretch context (passthrough) ---
    max_stretch: Optional[float] = None
    fill_method: Optional[str] = None


@dataclass
class ShotPrompt:
    """One planned shot. ``prompt`` is always pure-visual (+ cast lock prepended). The rest
    are populated when the engine supplies them (camera/framing/etc. for SCRIPT_SCENES,
    energy/duration for SONG_CUTPLAN)."""
    prompt: str
    index: Optional[int] = None
    duration: Optional[float] = None
    energy: Optional[float] = None
    camera: Optional[str] = None
    framing: Optional[str] = None
    mood: Optional[str] = None
    subjects: Optional[list[int]] = None
    transition_to_next: Optional[str] = None
    filter_preset: Optional[str] = None
    # Spoken lines for models that render dialogue (MiniMax H3): copied from
    # the screenwriter's shot, never written into ``prompt``, which stays
    # pure-visual. Each entry: {"speaker", "text", "lang"?}.
    dialogue: Optional[list[dict]] = None
    speaker: Optional[str] = None


@dataclass
class DirectorResult:
    treatment: Optional[str]
    shots: list[ShotPrompt]
    diagnostics: Optional[dict] = None
    # Native engine dict, passed through verbatim. SONG_CUTPLAN callers use this for a
    # byte-identical migration (they keep reading result["prompts"]/director_diagnostics).
    raw: Optional[dict] = None


# --------------------------------------------------------------------------- cast helpers

# Lifted verbatim from music_video_tasks' plan-time guidance so the director stops "fighting"
# the trained token by re-describing the face. Applied whenever a brief carries cast.
_CAST_GUIDANCE_NOTE = (
    "The hero character(s) are locked by a trained identity token; do NOT describe their "
    "facial features, hair color, eye color, or body type — those are fixed by the token. "
    "Describe only their action, wardrobe, pose, framing, lighting, and environment."
)


def _dedupe(seq: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for s in seq:
        s = (s or "").strip()
        k = s.lower()
        if s and k not in seen:
            seen.add(k)
            out.append(s)
    return out


def _cast_lock(cast: list[CastMember]) -> str:
    """The identity string prepended to every shot prompt: trigger(s) then bible(s), in the
    proven music-video order (trigger -> bible -> scene)."""
    triggers = _dedupe([c.trigger_word for c in cast if c.trigger_word])
    bibles = _dedupe([c.bible for c in cast if c.bible])
    return ", ".join([*triggers, *bibles])


def _has_cast(cast: list[CastMember]) -> bool:
    return any(c.trigger_word for c in cast)


def _cast_descriptors(cast: list[CastMember]) -> Optional[list[str]]:
    """Visual descriptors (bible or name) for engines that weave consistency in softly
    (media_director.enhance_prompts). Distinct from the hard trigger lock."""
    descs = _dedupe([(c.bible or c.name or "") for c in cast])
    return descs or None


def _apply_lock(prompt: str, lock: str) -> str:
    p = (prompt or "").strip()
    if not lock:
        return p
    return f"{lock}, {p}" if p else lock


def _merge_guidance(brief: DirectorBrief) -> Optional[str]:
    parts = []
    if brief.extra_guidance and brief.extra_guidance.strip():
        parts.append(brief.extra_guidance.strip())
    if _has_cast(brief.cast):
        parts.append(_CAST_GUIDANCE_NOTE)
    return "  ".join(parts) if parts else None


def _cut_get(cut: dict, *keys: str) -> Any:
    for k in keys:
        if isinstance(cut, dict) and cut.get(k) is not None:
            return cut.get(k)
    return None


def _sampling(brief: DirectorBrief) -> Optional[dict]:
    """Pure sampling-knob dict for this brief's creativity profile (default CREATIVE — the
    profile designed for story generation). Window/budget keys (num_ctx/num_predict) are NOT
    here: every engine keeps its own batch-sized budget (the gemma JSON-truncation fix).

    ``creativity=None`` ⇒ return None ⇒ engines fall back to their built-in sampling. This is
    how a caller requests a BYTE-IDENTICAL migration (e.g. the fragile music-video path) — no
    sampling change, pure call-site indirection."""
    if not brief.creativity:
        return None
    return sampling_profiles.get_profile(brief.creativity)


# --------------------------------------------------------------------------- public entry

def plan(brief: DirectorBrief) -> DirectorResult:
    """Mode-dispatched director. Never raises; returns a best-effort DirectorResult."""
    try:
        if brief.mode == DirectorMode.SONG_CUTPLAN:
            return _plan_song(brief)
        if brief.mode == DirectorMode.CONCEPT_EXPANSION:
            return _plan_concept(brief)
        if brief.mode == DirectorMode.PROMPT_LIST:
            return _plan_prompt_list(brief)
        if brief.mode == DirectorMode.SCRIPT_SCENES:
            return _plan_script_scenes(brief)
        if brief.mode == DirectorMode.SCENE:
            return _plan_scene(brief)
    except Exception as e:  # noqa: BLE001 — director is best-effort, never sink a caller
        log.warning("director_service.plan(%s) failed (%s); empty result", brief.mode, e)
        return DirectorResult(treatment=None, shots=[], diagnostics={"reason": "plan_error", "error": str(e)[:300]})
    return DirectorResult(treatment=None, shots=[], diagnostics={"reason": "plan_error"})


# --------------------------------------------------------------------------- SONG_CUTPLAN

def _plan_song(brief: DirectorBrief) -> DirectorResult:
    """Delegates to the music-video engine (the only one with batching + energy-arc). Returns
    the native dict in ``.raw`` so the MV adapter can stay byte-identical."""
    cut_plan = brief.cut_plan or []
    raw = _generate_storyline_and_prompts(
        brief.style,
        cut_plan,
        model=_resolve_model(brief.model or DIRECTOR_MODEL),
        planning_mode=brief.planning_mode,
        extra_guidance=_merge_guidance(brief),
        user_treatment=brief.user_treatment,
        max_stretch=brief.max_stretch,
        fill_method=brief.fill_method,
        sampling=_sampling(brief),
    )
    prompts = raw.get("prompts") or []
    lock = _cast_lock(brief.cast)
    shots = [
        ShotPrompt(
            prompt=_apply_lock(p, lock),
            index=i,
            energy=_cut_get(cut_plan[i], "energy") if i < len(cut_plan) else None,
            duration=_cut_get(cut_plan[i], "duration", "length", "dur") if i < len(cut_plan) else None,
        )
        for i, p in enumerate(prompts)
    ]
    return DirectorResult(
        treatment=raw.get("treatment") or raw.get("storyline"),
        shots=shots,
        diagnostics=raw.get("director_diagnostics"),
        raw=raw,
    )


# --------------------------------------------------------------------- CONCEPT / PROMPT_LIST

def _plan_concept(brief: DirectorBrief) -> DirectorResult:
    res = media_director.storyboard_from_concept(
        brief.concept or "",
        brief.num_shots or 1,
        style=brief.style,
        extra_guidance=_merge_guidance(brief) or brief.user_treatment,
        model=brief.model,
        sampling=_sampling(brief),
    )
    prompts = res.get("prompts") or []
    lock = _cast_lock(brief.cast)
    shots = [ShotPrompt(prompt=_apply_lock(p, lock), index=i) for i, p in enumerate(prompts)]
    return DirectorResult(treatment=res.get("treatment"), shots=shots, raw=res)


def _plan_prompt_list(brief: DirectorBrief) -> DirectorResult:
    out = media_director.enhance_prompts(
        brief.prompts or [],
        style=brief.style,
        extra_guidance=_merge_guidance(brief),
        model=brief.model,
        cast_descriptors=_cast_descriptors(brief.cast),
        sampling=_sampling(brief),
    )
    lock = _cast_lock(brief.cast)
    shots = [ShotPrompt(prompt=_apply_lock(p, lock), index=i) for i, p in enumerate(out)]
    return DirectorResult(treatment=None, shots=shots, raw={"prompts": out})


# --------------------------------------------------------------------------- SCRIPT_SCENES

_SCRIPT_SCENES_SYSTEM = """You are a cinematographer for an AI video generator.
Given a TREATMENT/script broken into SCENES and SHOTS, plus a list of SUBJECTS (characters/props,
each with an integer id), produce ONE shot-ready VISUAL prompt per shot AND its camera/framing.

Each shot MUST:
- Be PURE visual: subject action, setting, camera (lens/angle/movement), lighting, color palette,
  mood, and the motion across the clip. No narration, no character NAMES, no dialogue, no quotes.
- Keep world, lighting, and character continuity across the whole sequence.
- Reference subjects ONLY by their given integer ids in "subjects_in_shot".

Return STRICT JSON:
{"treatment": "<one short evocative paragraph>",
 "shots": [{"index": <int>, "prompt": "<pure visual>", "camera_angle": "<e.g. low angle>",
            "framing": "<e.g. medium close-up>", "mood": "<e.g. tense>",
            "duration_seconds": <number>, "subjects_in_shot": [<ids>]}, ...]}
with exactly one entry per input shot, in order. No commentary outside the JSON."""


def _script_dialogue(scenes: list[dict]) -> dict[int, tuple]:
    """Shot index → (character_name, dialogue) in the same flattened order
    _build_script_user numbers the shots, so a planned shot keeps its line."""
    out: dict[int, tuple] = {}
    n = 0
    for sc in scenes or []:
        for sh in sc.get("shots", []) or []:
            line = (sh.get("dialogue") or sh.get("dialogue_text") or "").strip()
            if line:
                out[n] = (sh.get("character_name") or sh.get("speaker") or None, line)
            n += 1
    return out


def _build_script_user(scenes: list[dict], subjects: list[dict]) -> tuple[str, int]:
    """Flatten the screenwriter breakdown into a compact user prompt; returns (text, n_shots)."""
    subj_lines = []
    for s in subjects or []:
        sid = s.get("id", s.get("index"))
        name = s.get("name") or s.get("character") or "?"
        desc = s.get("description") or s.get("appearance") or ""
        subj_lines.append(f"  [{sid}] {name}: {desc}".rstrip())

    shot_lines = []
    n = 0
    for sc in scenes or []:
        loc = sc.get("location") or sc.get("setting") or ""
        mood = sc.get("mood") or ""
        for sh in sc.get("shots", []) or []:
            desc = sh.get("description") or sh.get("action") or sh.get("prompt") or ""
            in_shot = sh.get("subjects_in_shot") or sh.get("subjects") or sh.get("characters") or []
            shot_lines.append(
                f"  shot {n}: {desc} | scene_loc: {loc} | scene_mood: {mood} | subjects: {in_shot}"
            )
            n += 1

    text = (
        "SUBJECTS:\n" + ("\n".join(subj_lines) if subj_lines else "  (none)") +
        f"\n\nSHOTS ({n}), in order:\n" + ("\n".join(shot_lines) if shot_lines else "  (none)") +
        "\n\nTASK: Return ONLY the JSON with a 'treatment' and exactly "
        f"{n} 'shots' (one per input shot, same order)."
    )
    return text, n


def _extract_shot_meta(raw_content: str) -> dict[int, dict]:
    """Best-effort pull of the rich per-shot fields (camera/framing/mood/duration/subjects)
    that the shared tolerant parser drops. Keyed by shot index. Returns {} on any failure."""
    try:
        c = (raw_content or "").strip()
        start, end = c.find("{"), c.rfind("}")
        if start == -1 or end <= start:
            return {}
        data = json.loads(c[start:end + 1])
        shots = data.get("shots") if isinstance(data, dict) else data
        if not isinstance(shots, list):
            return {}
        meta: dict[int, dict] = {}
        for i, item in enumerate(shots):
            if isinstance(item, dict):
                meta[int(item.get("index", i))] = item
        return meta
    except Exception:  # noqa: BLE001
        return {}


def _plan_script_scenes(brief: DirectorBrief) -> DirectorResult:
    """The film-crew cinematographer upgrade: one batched, treatment-driven call that emits
    pure-visual shot prompts + camera/framing, replacing the terse single-shot agent."""
    user, n = _build_script_user(brief.scenes or [], brief.subjects or [])
    if n == 0:
        return DirectorResult(treatment=None, shots=[], diagnostics={"reason": "no_shots"})

    style_line = f"\nGlobal visual style to honor in every shot: {brief.style}." if brief.style else ""
    guidance = _merge_guidance(brief)
    guide_line = f"\nDirector guidance: {guidance}." if guidance else ""
    user = user + style_line + guide_line

    import ollama
    parsed, raw_content = _director_chat(
        ollama=ollama,
        model=_resolve_model(brief.model or DIRECTOR_MODEL),
        system=_SCRIPT_SCENES_SYSTEM,
        user=user,
        batch_len=n,
        rich=True,
        sampling=_sampling(brief),
    )
    prompts_map: dict[int, str] = parsed.get("prompts") or {}
    meta = _extract_shot_meta(raw_content)
    lock = _cast_lock(brief.cast)
    spoken = _script_dialogue(brief.scenes or [])

    shots: list[ShotPrompt] = []
    for i in range(n):
        p = prompts_map.get(i, "")
        m = meta.get(i, {})
        subj = m.get("subjects_in_shot") or m.get("subjects")
        subj_ids = [int(x) for x in subj if isinstance(x, (int, str)) and str(x).lstrip("-").isdigit()] if isinstance(subj, list) else None
        speaker, line = spoken.get(i, (None, None))
        shots.append(ShotPrompt(
            prompt=_apply_lock(p, lock),
            index=i,
            camera=m.get("camera_angle") or m.get("camera"),
            framing=m.get("framing"),
            mood=m.get("mood"),
            duration=m.get("duration_seconds") if isinstance(m.get("duration_seconds"), (int, float)) else None,
            subjects=subj_ids,
            dialogue=[{"speaker": speaker or "the character", "text": line}] if line else None,
            speaker=speaker,
        ))

    # Signal a thin/failed result so the caller can fall back to the swarm Cinematographer.
    diagnostics = None
    if not prompts_map:
        diagnostics = {"reason": "empty", "raw_head": (raw_content or "")[:200]}
    return DirectorResult(treatment=parsed.get("treatment"), shots=shots, diagnostics=diagnostics)


# --------------------------------------------------------------------------- the Director's own model

# The models the Director is written and tuned for, best first, with the card memory each needs
# whole at SCENE_NUM_CTX. The small one also plans on the processor.
DIRECTOR_MODELS = (
    {"name": "gemma4:12b", "needs_vram_mb": 9500},
    {"name": "qwen3.5:4b", "needs_vram_mb": 0},
)
SCENE_NUM_CTX = 8192


def own_model() -> Optional[str]:
    """The first of DIRECTOR_MODELS that is installed and that this machine's card can hold, or None."""
    from backend.utils import ollama_resource_manager as orm
    try:
        tags = orm.ollama_tags_if_up() or []
        total = orm.get_system_resources().get("gpu_total_mb") or 0.0
        for row in DIRECTOR_MODELS:
            name = orm.installed_name_for(row["name"], tags)
            if name and total >= row["needs_vram_mb"]:
                return name
    except Exception as e:  # noqa: BLE001 - the caller's next choice asks Ollama again and fails loudly
        log.info("director model lookup failed: %s", e)
    return None


def model_need() -> Optional[dict]:
    """What is missing before the Director can plan on its own model, or None: ``{"message", "model",
    "install"}``, with ``install`` as useModelDownloadsStore.js takes it, or None when Ollama is not running."""
    from backend.utils import ollama_resource_manager as orm
    if own_model():
        return None
    total = orm.get_system_resources().get("gpu_total_mb") or 0.0
    name = next(row["name"] for row in DIRECTOR_MODELS if total >= row["needs_vram_mb"])
    if orm.ollama_tags_if_up() is None:
        return {"message": "Ollama is not running. Start it on the Plugins page, then press the button again.",
                "model": name, "install": None}
    small = "" if name == DIRECTOR_MODELS[0]["name"] else ", the planner for computers without a large graphics card"
    return {"message": f"The shots are written by {name}{small}. It is not installed yet.", "model": name,
            "install": {"kind": "ollama", "body": {"model": name}}}


def scene_model(preferred: Optional[str] = None) -> str:
    """The model a scene is planned with: ``preferred`` when a job names an installed one, else the
    Director's own, else the one planning used before it had its own (``_director_candidates``). The
    chat model in Settings does not change it while the Director's own is installed."""
    from backend.utils.ollama_resource_manager import installed_name_for
    try:
        named = installed_name_for(preferred) if preferred else None
    except Exception:  # noqa: BLE001
        named = None
    return named or own_model() or _resolve_model(preferred or DIRECTOR_MODEL)


def make_room(model: str, num_ctx: int) -> None:
    """Unload the other chat models when the card cannot hold them beside ``model``. Ollama does not
    unload one that is held loaded (Keep ready), and a request for another then waits without end."""
    from backend.utils import ollama_resource_manager as orm
    try:
        if orm.resident_entry(model) or not orm.resident_models(ttl_s=0):
            return
        info = orm.get_model_info(model) or {}
        needs = float(info.get("size_mb") or 0) + orm.kv_cost(model, info).at(num_ctx)
        if orm.get_system_resources().get("gpu_free_mb", 0.0) < needs:
            from backend.services.gpu_resource_policy import evict_ollama_models
            evict_ollama_models(keep=[model])
    except Exception as e:  # noqa: BLE001 - Ollama still decides; the request has its own time limit
        log.info("no room made for %s: %s", model, e)


def ask(messages: Sequence[dict], schema: dict, *, model: str, reply_tokens: int, temperature: float = 0.6,
        num_ctx: Optional[int] = None, timeout: float = 900.0, cpu_only: bool = False,
        keep_alive: Optional[Any] = None, seed: Optional[int] = None) -> tuple[Optional[dict], dict]:
    """One planning call held to a JSON ``schema``: (the reply or None when unusable, what it cost).

    Every planner's request to Ollama goes out here. Without ``num_ctx`` a loaded model is asked at
    the window it has, so it is not reloaded, and one that is not loaded at SCENE_NUM_CTX. Raises
    requests' exceptions."""
    import requests
    from backend.utils.ollama_resource_manager import (
        get_ollama_base_url, request_options, resident_entry, think_payload,
    )
    num_ctx = num_ctx or (None if resident_entry(model) else SCENE_NUM_CTX)
    if not cpu_only:
        make_room(model, num_ctx or SCENE_NUM_CTX)
    options = request_options(model, temperature=temperature, num_predict=reply_tokens, num_ctx=num_ctx, seed=seed)
    if cpu_only:
        options["num_gpu"] = 0
    body: dict[str, Any] = {"model": model, "messages": list(messages), "stream": False, "format": schema,
                            "options": options, **think_payload(model)}
    if keep_alive is not None:
        body["keep_alive"] = keep_alive
    started = time.monotonic()
    url = f"{get_ollama_base_url().rstrip('/')}/api/chat"
    response = requests.post(url, json=body, timeout=(5, timeout))
    if response.status_code >= 500:
        # Ollama now and then gives up on its own reply part way through; the same request then goes through.
        log.warning("planner request to %s failed with %s, asking once more: %s", model, response.status_code, response.text[:300])
        response = requests.post(url, json=body, timeout=(5, timeout))
    elapsed = time.monotonic() - started
    response.raise_for_status()
    payload = response.json()
    content = (payload.get("message") or {}).get("content") or ""
    info = {"seconds": round(elapsed, 1), "tokens": payload.get("eval_count"),
            "prompt_tokens": payload.get("prompt_eval_count"), "num_ctx": options.get("num_ctx"),
            "load_seconds": round((payload.get("load_duration") or 0) / 1e9, 1)}
    try:
        return json.loads(content), info
    except ValueError:
        match = re.search(r"\{.*\}", content, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0)), info
            except ValueError:
                pass
    log.warning("planner reply from %s was not JSON: %s", model, content[:200])
    return None, info


# --------------------------------------------------------------------------- SCENE

FRAMINGS = ("extreme close-up", "close-up", "medium close-up", "medium shot", "full shot", "wide shot",
            "very wide shot")

_SCENE_SYSTEM = """You are the director of a short film. You turn one brief into a plan that an image model and a
video model follow shot by shot. They know nothing but your words, so write only what a camera sees.
You answer with one JSON object in the shape you are given.

"people" comes first: everyone the brief puts on screen, and nobody else. A brief with nobody in it has an empty
list. Each person is described once and looks the same in every shot:
- "called": what the brief calls them, like "the ranger" or "the older man". Never a name.
- "looks": one phrase saying man, woman, boy or girl, the age, build, skin, hair and face, like "a lean man in his
  fifties with gray stubble and a crooked nose". Only what stays the same: no mood, no expression.
- "wears": their clothes with colors and materials, like "a faded blue work shirt, brown canvas trousers and worn boots".

"look" is the light, hour, weather, colors and film texture that hold for every shot.

Then "shots", in order:
- "who": the ids of the people seen in this shot.
- "framing": how much of them, or of the place, the picture holds.
- "action": one sentence, in the present tense, saying what happens at this moment: where each one is in the
  picture, what their body, hands and eyes do. Write a person as their id: "P1 walks toward us with her head down."
  Do not describe their looks or clothes again. With no people, say what the picture shows.
- "around": what surrounds them in this picture, near and far.
- "detail": one small, particular thing the eye finds.

Keep to the brief. Its people, place, hour and event are in the plan as it says them. Where it leaves something
open, choose what would really be there. Show a feeling through the body: the pace, the shoulders, the hands, where
the eyes go. Never write a name, a number or words to be read that the brief does not give."""

# What a staged form asks for in place of the lines above, as (line, its replacement).
_STAGED_LINES = (
    ("""- "looks": one phrase saying man, woman, boy or girl, the age, build, skin, hair and face, like "a lean man in his
  fifties with gray stubble and a crooked nose". Only what stays the same: no mood, no expression.
""", """- "looks": one phrase saying man, woman, boy or girl, the age, build and skin, as seen from any side, like "a lean,
  sunburned man in his fifties". Nothing of the hair or face, no mood.
- "hair_color": one of the list, or "bald" for no hair.
- "hair": how it is worn, like "cropped hair" or "hair in a low bun".
- "face": the face alone, like "gray stubble and a crooked nose". Only what stays the same: no expression.
- "at": the side of the picture they keep for the whole film, left, middle or right. Two people are never at the same.
"""),
    ("""
"look" is the light,""", """
"place" is the one place all of it happens in, described once and the same in every shot:
- "called": what the brief calls it, like "the bus depot".
- "looks": one phrase saying what it is, its walls, its floor or ground and where its light comes from, like "a long
  brick hall with a wet concrete floor under two rows of tube lights".
- "holds": the two or three large things that stand in it and do not move, each with its color or material and where it
  stands, like "a green ticket booth by the far door". Only things such a place really has. Nobody is in this list.

"look" is the light,"""),
    ("""- "who": the ids of the people seen in this shot.
""", """- "who": the people seen in this shot, each with their id and what of them is "seen": their face, their side or their back.
"""),
    ("""- "around": what surrounds them in this picture, near and far.
- "detail": one small, particular thing the eye finds.
""", """- "around": which part of the place is seen from here, and where its things stand in this picture. It is the same place
  from a little further along: never another room, and no large thing that "holds" does not name.
- "detail": one small thing the eye finds, on one of the people or on a thing already named.
"""),
)

# Subjects a model reaches for when a brief leaves it room. They are fine in a brief that asks for
# one; in any other they make every plan look like the last, so the reply goes back once.
STOCK_SUBJECTS = re.compile(
    r"\b(fox(?:es)?|lighthouses?|dragons?|koi|paper (?:boats?|airplanes?|planes?)|(?:cozy|cosy) cabins?"
    r"|greenhouses?|unicorns?|phoenix|elias|elara|mara|thorne|lyra|kael|seraphina)\b", re.IGNORECASE)


def stock_subjects(text: str, brief: str) -> list[str]:
    """The stock subjects ``text`` brings in that ``brief`` does not."""
    asked = {m.group(0).lower() for m in STOCK_SUBJECTS.finditer(brief or "")}
    return sorted({m.group(0).lower() for m in STOCK_SUBJECTS.finditer(text or "")} - asked)


def _phrase(low: int, high: int) -> dict:
    return {"type": "string", "minLength": low, "maxLength": high}


# What a staged form that moves between places asks for in place of the staged lines.
_PLACES_LINES = (
    ('''"place" is the one place all of it happens in, described once and the same in every shot:
''', '''"opens_at" and "closes_at" name where the brief begins and where it ends, in a few words, like "her kitchen" and
"the beach". When nobody leaves the first place, both are the same words.

"places" are where it happens, each described once and the same in every shot there: where the film opens, where it closes
when that is another place, and a place passed on the way when the brief names one. Outside a building, inside it and in a
car are different places. A brief that stays in one place has one:
'''),
    ('''- "framing": how''', '''- "where": the id of the place.
- "framing": how'''),
    ("never another room", "never a place that is not in the list"),
)


def _scene_system(form: SceneForm) -> str:
    text = _SCENE_SYSTEM
    lines = (*(_STAGED_LINES if form.staged else ()), *(_PLACES_LINES if form.staged and form.max_places > 1 else ()))
    for line, asked in lines:
        text = text.replace(line, asked)
    return f"{text}\n\n{form.rules.strip()}".strip()


SEEN = ("face", "side", "back")
# A choice and not words of the model's own: asked in words, and asked again, it wrote "dark hair",
# which is drawn brown in one picture and black in the next. With "covered" among the answers it put
# eight people of eleven under a hat; a hat the brief has goes in "hair" or "wears".
HAIR_COLORS = ("black", "dark brown", "brown", "light brown", "blond", "red", "auburn", "gray", "white",
               "salt-and-pepper", "pink", "blue", "green", "purple", "bald")
PLACES_IN_FRAME = ("left", "middle", "right")
CLOSE_FRAMINGS = FRAMINGS[:3]


def scene_schema(shots: int, form: SceneForm) -> dict:
    """The fixed form: exactly ``shots`` shots, whatever the model would have written."""
    ids = [f"P{i + 1}" for i in range(form.max_people)]
    person = {"id": {"type": "string", "enum": ids}, "called": _phrase(3, 40), "looks": _phrase(20, 220),
              **({"hair_color": {"type": "string", "enum": list(HAIR_COLORS)}, "hair": _phrase(4, 80), "face": _phrase(8, 120)} if form.staged else {}), "wears": _phrase(8, 180),
              **({"at": {"type": "string", "enum": list(PLACES_IN_FRAME)}} if form.staged else {})}
    one: dict = {"type": "string", "enum": ids}
    if form.staged:
        seen = {"id": one, "seen": {"type": "string", "enum": list(SEEN)}}
        one = {"type": "object", "properties": seen, "required": list(seen)}
    place = {"called": _phrase(3, 50), "looks": _phrase(20, 180),
             "holds": {"type": "array", "items": _phrase(5, 80), "minItems": 2, "maxItems": 3}}
    spots = [f"L{i + 1}" for i in range(form.max_places)] if form.staged and form.max_places > 1 else []
    where = {"type": "string", "enum": spots}
    shot = {"who": {"type": "array", "items": one, "maxItems": form.max_people}, **({"where": where} if spots else {}),
            "framing": {"type": "string", "enum": list(FRAMINGS)}, "action": _phrase(20, 260),
            "around": _phrase(20, 180 if form.staged else 260), "detail": _phrase(8, 130), **form.shot_fields}

    def whole(properties: dict) -> dict:
        return {"type": "object", "properties": properties, "required": list(properties)}

    return whole({
        "title": _phrase(3, 80),
        "people": {"type": "array", "items": whole(person), "maxItems": form.max_people},
        **({"opens_at": _phrase(3, 60), "closes_at": _phrase(3, 60)} if spots else {}),
        **({"places": {"type": "array", "items": whole({"id": where, **place}), "minItems": 1, "maxItems": len(spots)}}
           if spots else {"place": whole(place)} if form.staged else {}),
        "look": _phrase(30, 260),
        **form.plan_fields,
        "shots": {"type": "array", "items": whole(shot), "minItems": shots, "maxItems": shots},
        **form.after_fields,
    })


_PERSON_ID = re.compile(r"\bP([1-9])\b('s)?")


def named_text(text: Any, people: Sequence[dict]) -> str:
    """``text`` with each person's id as what the plan calls them."""
    called = {p.get("id"): str(p.get("called") or "someone").strip() for p in people if isinstance(p, dict)}
    out = _PERSON_ID.sub(lambda m: called.get(f"P{m.group(1)}", "someone") + (m.group(2) or ""), str(text or "").strip())
    return re.sub(r"(^|[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), out)


def seen_people(shot: dict) -> dict:
    """{person's id: what the shot sees of them, or None where the form does not ask}."""
    return {(x.get("id") if isinstance(x, dict) else x): (x.get("seen") if isinstance(x, dict) else None)
            for x in shot.get("who") or []}


_WHERE_IT_STANDS = re.compile(r"\s+(?:by|against|on|in|at|under|near|along|beside|across|behind|from|to|above|over|between"
                              r"|standing|leaning|hanging|mounted|set|next|facing|covering|running|with|of)\b.*$", re.IGNORECASE)


def _place_text(place: Optional[dict], shot: dict) -> str:
    """The plan's place in its own words, the same in every picture. A close picture has room for its
    name and, so that they keep their color and material, the fixed things it speaks of."""
    if not isinstance(place, dict) or not str(place.get("called") or "").strip():
        return ""
    called = str(place["called"]).strip().rstrip(".")
    if not re.match(r"(the|a|an|his|her|their|our|my)\b|[A-Z]", called):
        called = f"the {called}"
    holds = [str(x).strip().rstrip(".") for x in place.get("holds") or [] if str(x).strip()]
    if shot.get("framing") in CLOSE_FRAMINGS:
        said = f"{shot.get('action')} {shot.get('around')} {shot.get('detail')}".lower()
        things = [_WHERE_IT_STANDS.sub("", x) for x in holds]
        things = [x for x in things if x and re.search(rf"\b{re.escape(x.split()[-1].lower())}", said)]
        return f"In {called}" + (f", with {' and '.join(things)}" if things else "")
    listed = " and ".join(x for x in (", ".join(holds[:-1]), holds[-1]) if x) if holds else ""
    return f"The place is {called}, {str(place.get('looks') or '').strip().rstrip('.')}" + (f", with {listed}" if listed else "")


def _hair_text(person: dict) -> str:
    """Someone's hair with its color in it, the same words in every picture."""
    color, hair = str(person.get("hair_color") or ""), str(person.get("hair") or "").strip().rstrip(".")
    if color == "bald":
        return "bald"
    if not color:
        return hair
    worn = re.sub(rf"\b(?:{'|'.join(HAIR_COLORS[:-1])}|gr[ae]y|blonde?|dark|light|fair)\b[- ]?", "", hair, flags=re.IGNORECASE).strip(" ,")
    if re.search(r"\bhair\b", worn, re.IGNORECASE):
        return re.sub(r"\bhair\b", f"{color} hair", worn, count=1, flags=re.IGNORECASE)
    return f"{color} hair, {worn}" if worn else f"{color} hair"


def place_of(data: dict, shot: dict) -> Optional[dict]:
    """The place a shot of the plan ``data`` is in: the plan's one place, or the one the shot names."""
    places = [x for x in data.get("places") or [] if isinstance(x, dict)]
    return next((x for x in places if x.get("id") == shot.get("where")), places[0]) if places else data.get("place")


def picture_text(shot: dict, people: Sequence[dict], place: Optional[dict] = None, keep_sides: bool = True) -> str:
    """One shot as a picture prompt that stands on its own. Each person is written out in full the
    first time and by what they are called after that, in the plan's own words, so every picture of
    someone describes the same person in the same clothes, and every picture the same ``place``.
    Someone whose back is seen has no face in the words: an image model turns them round to show it.
    People seen together are each at their own side of the picture, unless the move takes them from it
    (``keep_sides`` False)."""
    known = {p.get("id"): p for p in people if isinstance(p, dict)}
    told: set = set()
    seen = {pid: side for pid, side in seen_people(shot).items() if pid in known}
    backs = [pid for pid, side in seen.items() if side == "back"]
    at = {pid: known[pid].get("at") for pid in seen}
    sides = keep_sides and len(seen) > 1 and None not in at.values() and len(set(at.values())) == len(at)

    def full(pid: str) -> str:
        p = known[pid]
        told.add(pid)
        looks, face, wears = (str(p.get(k) or "").strip().rstrip(".") for k in ("looks", "face", "wears"))
        looks = ", ".join(x for x in (looks, _hair_text(p)) if x)
        where = f"{'in' if at[pid] == 'middle' else 'on'} the {at[pid]} of the picture" if sides and pid in at else ""
        looks = ", ".join(x for x in (where, "seen from behind" if pid in backs else "", looks, "" if pid in backs else face)
                          if x)
        wears = re.sub(r"^(wears|wearing|in)\s+", "", wears, flags=re.IGNORECASE)
        return ", ".join(x for x in (str(p.get("called") or "someone").strip(), looks, f"wearing {wears}" if wears else "")
                         if x)

    def name(m: re.Match) -> str:
        pid, owns = f"P{m.group(1)}", bool(m.group(2))
        if pid not in known:
            return "someone's" if owns else "someone"
        called = str(known[pid].get("called") or "someone").strip()
        if owns:
            return f"{called}'s"
        return called if pid in told else f"{full(pid)},"

    def sentence(text: str) -> str:
        text = str(text or "").strip()
        for pid, p in known.items():
            # "The man P1", "the girl's P2 knee": the id already says who.
            text = re.sub(rf"\b{re.escape(str(p.get('called') or 'someone'))}('s)?,?\s+{pid}\b(?:'s)?",
                          lambda m: pid + (m.group(1) or ""), text, flags=re.IGNORECASE)
        text = _PERSON_ID.sub(name, text)
        text = re.sub(r",\s*([,.;])", r"\1", text).rstrip(" ,.")
        return f"{text[:1].upper()}{text[1:]}." if text else ""

    action = sentence(shot.get("action"))
    # Someone the shot lists but its action never mentions, or mentions only as an owner.
    missing = [pid for pid in seen if pid not in told]
    framing = str(shot.get("framing") or "")
    if seen and len(backs) == len(seen):
        owner = f"{known[backs[0]].get('called') or 'someone'}'s back" if len(seen) == 1 else "their backs"
        framing = f"{framing} from behind, {owner} to us"
    parts = [sentence(framing), *[sentence(full(pid)) for pid in missing], action,
             sentence(_place_text(place, shot)), sentence(shot.get("around")), sentence(shot.get("detail"))]
    return " ".join(x for x in parts if x)


def _goes_elsewhere(data: dict) -> bool:
    """Whether the plan says it closes in another place than it opens in. Two names that share a word
    ("the diner booth", "the diner door") are one place."""
    opens, closes = ({w for w in re.findall(r"[a-z]{3,}", str(data.get(k) or "").lower())} - {"the", "his", "her", "their", "its"}
                     for k in ("opens_at", "closes_at"))
    return bool(opens and closes and not opens & closes)


def _scene_problems(data: Any, shots: int, brief: DirectorBrief, form: SceneForm) -> list[str]:
    if not isinstance(data, dict) or not isinstance(data.get("shots"), list):
        return ["the answer is not the JSON object that was asked for"]
    problems = []
    if len(data["shots"]) != shots:
        problems.append(f"it has {len(data['shots'])} shots and needs exactly {shots}")
    stock = stock_subjects(json.dumps(data, ensure_ascii=False), f"{brief.concept} {brief.style}")
    if stock:
        problems.append(f"it brings in {', '.join(stock)}, which the brief does not ask for: use something from the "
                        "brief's own world")
    known = {p.get("id") for p in data.get("people") or [] if isinstance(p, dict)}
    for i, shot in enumerate(data["shots"]):
        said = {f"P{m.group(1)}" for m in _PERSON_ID.finditer(f"{shot.get('action')} {shot.get('around')}")}
        unknown = (said | set(seen_people(shot))) - known
        if unknown:
            problems.append(f"shot {i + 1} shows {', '.join(sorted(unknown))}, who is not in \"people\"")
    spots = {x.get("id") for x in data.get("places") or [] if isinstance(x, dict)}
    if _goes_elsewhere(data) and len(data["shots"]) > 1:
        opens, closes = data["opens_at"], data["closes_at"]
        if len(spots) < 2:
            problems.append(f"the film opens at {opens} and closes at {closes}, and \"places\" has only one: add the other, and "
                            "set the last shot there")
        elif data["shots"][0].get("where") == data["shots"][-1].get("where"):
            problems.append(f"the film closes at {closes}, and its last shot is still where the first one is: tell the brief to "
                            "its end")
    lost = [i + 1 for i, s in enumerate(data["shots"]) if s.get("where") and s["where"] not in spots]
    if lost:
        problems.append(f"shot {', '.join(map(str, lost))} is in a place that is not in \"places\"")
    places = [p.get("at") for p in data.get("people") or [] if isinstance(p, dict) and p.get("at")]
    if len(set(places)) < len(places):
        problems.append("two people have the same \"at\": give each their own side of the picture")
    return problems + list(form.check(data) if form.check else [])


def _plan_scene(brief: DirectorBrief) -> DirectorResult:
    """One brief to a row of shots in the fixed form, in one call; a reply with problems goes back once.
    ``raw`` is the reply, ``diagnostics`` what it cost and any problem left."""
    form, shots = brief.scene or SceneForm(), max(1, int(brief.num_shots or 1))
    system = _scene_system(form)
    lines = [f"Brief: {(brief.concept or '').strip()}", f"Shots: exactly {shots}."]
    if brief.style:
        lines.append(f"Look the person asked for: {brief.style.strip()}")
    guidance = _merge_guidance(brief)
    lines += [x for x in (*form.facts, guidance) if x]
    messages = [{"role": "system", "content": system}, {"role": "user", "content": "\n".join(lines)}]
    schema, model = scene_schema(shots, form), scene_model(brief.model)
    budget = 1100 + 340 * shots
    data, info = ask(messages, schema, model=model, reply_tokens=budget)
    problems = _scene_problems(data, shots, brief, form)
    if problems:
        log.info("scene plan from %s goes back: %s", model, "; ".join(problems))
        again, more = ask([*messages, {"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
                           {"role": "user", "content": "Correct that plan and answer with all of it: "
                                                       + "; ".join(problems) + "."}],
                          schema, model=model, reply_tokens=budget)
        left = _scene_problems(again, shots, brief, form)
        info = {**more, "seconds": round(info["seconds"] + more["seconds"], 1), "sent_back": problems}
        if len(left) <= len(problems):
            data, problems = again, left
    diagnostics = {"model": model, **info, **({"problems": problems} if problems else {})}
    if not isinstance(data, dict) or not data.get("shots"):
        return DirectorResult(treatment=None, shots=[], diagnostics={**diagnostics, "reason": "unusable"})
    people, lock = data.get("people") or [], _cast_lock(brief.cast)
    return DirectorResult(
        treatment=data.get("look"), raw=data, diagnostics=diagnostics,
        shots=[ShotPrompt(prompt=_apply_lock(picture_text(s, people, place_of(data, s)), lock), index=i, framing=s.get("framing"))
               for i, s in enumerate(data["shots"])])
