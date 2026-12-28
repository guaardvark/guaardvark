"""Music-video Director — the missing storyboard layer.

Before this, every music-video clip reused ONE global ``style_prompt`` with only the
FLUX seed varied (``seed = 1000 + idx``) — "a bunch of videos of the same theme." The
Director turns the song's cut plan (timing + energy + section) plus the global style
into a DISTINCT, narratively-connected shot prompt PER CUT, so the clips read as a
sequence (recurring world/subject, energy-driven intensity, varied scenes/angles)
instead of N reseeds of the same image.

It runs in the ANALYZE stage (before the cost-approval gate, no GPU) using the local
LLM with ``format="json"`` and tolerant parsing — the same shape as the video_editor
plugin's art_director. The plain "repeat global style verbatim for every cut" fallback
is DISABLED for music video (user requirement): on LLM failure / empty / cardinality
problems we still emit energy-aware cue variations of the style (via the deterministic
guard) and surface director_diagnostics so the UI can warn the operator. Only when
director_enabled=False in settings do you get pure repeated global style.

Supports planning_mode ("narrative" vs "visual"/"mood_arc") and extra_guidance so the
same engine can serve both character-driven videos and abstract/soundtrack "visual tone
poems" driven purely by energy and mood arc.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Optional

log = logging.getLogger(__name__)

# Dedicated lightweight model for the Music Video Director.
# The Director is a narrow structured-JSON + visual-storytelling task (treatment + N shot prompts).
# We prefer a small, fast model (good at following the strict "pure visual prompt only", "one entry per cut" contract)
# rather than whatever large model the user has loaded for general chat/brain (e.g. gemma4:12b).
# Users can override per-video with settings_json["director_model"].
DIRECTOR_MODEL = "gemma4:e4b"
DEFAULT_MODEL = DIRECTOR_MODEL  # legacy alias for any direct callers of generate_scene_prompts

# Cuts are generated one LLM call at a time in batches of this size. A small model asked to
# emit ALL N shots in one JSON response overflows its output window once N gets large (~150
# cuts truncated mid-array → unparseable → empty prompts → mechanical energy-cue fallback).
# Batching keeps each JSON response small enough that even the small dedicated model produces
# valid, distinct shots. 20 sits between the largest known good single call (22) and the
# known-failing one (158).
DIRECTOR_BATCH_SIZE = 20


def _is_embedding_model(name: str | None) -> bool:
    """Embedding models (used for RAG/vector search) do not support the chat API
    (or JSON mode) that the Director requires. Filter them aggressively."""
    if not name:
        return False
    n = name.lower()
    bad_substrings = ("embed", "embedding", "bge", "nomic", "snowflake", "e5", "gte", "minilm", "all-minilm")
    return any(b in n for b in bad_substrings)

_SYSTEM = """You are a music-video director and visual screenwriter. You are given a global visual STYLE and an
ordered list of timed CUTS for one song (each cut has: index, duration seconds, section
label like intro/build/drop/outro, and a normalized energy 0..1).

Your job is to create a single, compelling VISUAL STORY that feels like one cohesive music video or short film, not a list of unrelated images.

Step 1 — Write a rich VISUAL TREATMENT / SHORT STORY (aim for 400-1200 words when expanded, but keep the JSON field concise yet evocative).
The treatment must:
- Be written in the exact aesthetic language of the provided STYLE (e.g. "American Hand Drawn Animation, Dark, Gothic..." must produce prose that sounds like it belongs in that visual world — dramatic lines, high contrast, specific textures, etc.).
- Follow the song's emotional and energy arc: intro establishes world/character/mood, build introduces conflict or rising elements, drop is the peak (action, revelation, intensity), outro resolves or transforms with a final image or feeling.
- Include recurring visual motifs, a clear through-line (character journey, place evolving, mood shift, visual metaphor), and explicit "intense vs calm" contrasts where the style prompt calls for them.
- Read like screenwriting — vivid, cinematic, specific about light, composition, movement, and atmosphere. Do not mention the song, music, beats, or "the drop".

Step 2 — Break the treatment into specific, distinct shot plans, one per cut.

CRITICAL SEPARATION OF CONCERNS (strictly enforce):
- The top-level "treatment" field is the ONLY place allowed to contain narrative, character names, backstory, emotional journey, or plot points. It can read like a dreamlike short story or screenplay treatment.
- Every "shots[].prompt" MUST be a PURE VISUAL PROMPT ONLY. 
  - NEVER use character names (use consistent visual descriptors drawn from the treatment instead, e.g. "the pale woman with dark flowing hair and luminous eyes" or simply describe what the camera sees).
  - NEVER include backstory, plot exposition, or "the character is X because of Y".
  - Focus exclusively on what an image generator + i2v needs: subject appearance (visual only), setting, framing/composition, camera angle and movement, lighting, color palette and contrast, texture, atmosphere, mood/emotion as conveyed purely through image, key recurring style elements.
  - These prompts are fed directly to FLUX/SDXL for keyframes and then to i2v, so they must be optimized for visual consistency and cinematic quality.

Each shot plan must:
- Visually realize one specific moment from the treatment.
- Maintain strict visual continuity across all shots (same world, recurring visual motifs, palette, line quality, lighting language, overall style).
- Vary framing, angle, distance, action, and composition.
- Respond to the cut's energy and section (low energy = slower, wider, sparser, calmer; high energy = tighter, more dynamic, denser).
- Be a short, concrete, comma-separated visual description suitable for an image generator: subject appearance (visual descriptors only), setting, framing/composition, camera angle and motion, lighting, color palette and contrast, mood/emotion as conveyed visually, key style elements, atmosphere. Focus on consistency, visuals, motion, style, emotion, color, camera, texture.
- Never mention music, the song, lyrics, beats, or "the drop".
- For EDITING (to make it more dramatic, resource-efficient, and cinematic using the final Shotcut/MLT assembler):
  - duration_seconds: optional float — suggest the ideal source clip length for this visual (0.6s min, typically up to base_cut * 2). Longer holds for calm/intense drama; shorter staccato for peaks. The system will stretch it to the timeline slot.
  - transition_to_next: choose from available (hard-cut for energy/punch, luma-wipe/luma-circle for dramatic shifts, cross-dissolve for smooth builds, etc.). Match energy and mood.
  - filter_preset: choose from available (none, or style-specific like warm-tint, high-contrast, glow, vertigo, cool-tint). Reinforce the visual language and energy without extra generation cost.

Return ONLY valid JSON, no extra prose:
{
  "treatment": "<rich, evocative visual story / treatment text that could stand alone as the creative foundation for the video (names, backstory, and plot are allowed here)>",
  "shots": [
    {
      "index": <int>,
      "prompt": "<PURE VISUAL PROMPT ONLY — no names, no backstory, no plot. Example: 'ethereal woman with dark flowing hair in flowing white dress, standing at the edge of a still dark lake under fractured silver moonlight, extreme shallow depth of field, soft bokeh, slow drifting camera, deep indigo and warm amber palette, volumetric god rays, dreamlike impressionist atmosphere'>",
      "duration_seconds": <float or null>,
      "transition_to_next": "<hard-cut | luma-wipe | cross-dissolve | ... or null>",
      "filter_preset": "<none | warm-tint | high-contrast | ... or null>"
    }
  ]
}
Exactly one shot per input cut. Indexes must match exactly. Use the EDITING fields to turn this into a real edited music video, not just a slideshow of similar shots."""

# Lightweight system prompt for shots-only batches (every batch after the first, plus any
# recovery call). Small models choke on the full treatment + strict separation + editing
# fields all at once; this tiny contract focuses purely on distinct visual prompts.
_SHOTS_ONLY_SYSTEM = (
    "You are a music-video director. Follow the mode, guidance, and treatment instructions exactly. "
    "Output ONLY valid JSON with a 'shots' array. No prose, no fences, no extra keys."
)


def _installed_model_tags() -> set[str]:
    """Tags currently pulled in Ollama. Robust across ollama-lib versions: newer
    returns ListResponse with Model objects (tag under ``.model``); older returned
    plain dicts (``name``/``model``). Empty set on any failure."""
    import ollama
    resp = ollama.list()
    models = resp.get("models", []) if hasattr(resp, "get") else getattr(resp, "models", [])
    tags: set[str] = set()
    for m in models or []:
        tag = getattr(m, "model", None)
        if tag is None and hasattr(m, "get"):
            tag = m.get("model") or m.get("name")
        if tag is None:
            tag = getattr(m, "name", None)
        if tag:
            tags.add(tag)
    return tags


def _saved_active_model() -> str:
    """The chat model made active on the Settings page ("" when none is saved)."""
    try:
        from backend.utils.llm_service import get_saved_active_model_name
        try:
            from flask import has_app_context
            in_ctx = has_app_context()
        except Exception:  # noqa: BLE001
            in_ctx = True
        if in_ctx:
            return (get_saved_active_model_name() or "").strip()
        # Batch and chat-tool threads run without a request context; the DB read
        # would warn and fall through to the JSON file every call. Push the app
        # context the way verbatim_prompts_enabled does.
        try:
            from backend.app import app as _flask_app
        except Exception:  # noqa: BLE001
            _flask_app = None
        if _flask_app is None:
            return (get_saved_active_model_name() or "").strip()
        with _flask_app.app_context():
            return (get_saved_active_model_name() or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _director_candidates(preferred: str | None = None) -> list[str]:
    """Chat models to try for a Director call, best first.

    Order:
      1. an explicit per-job model (``preferred`` other than the built-in default),
      2. the model made active on the Settings page,
      3. any installed gemma, then any installed qwen (matched anywhere in the tag,
         so a custom build such as ``someone/Gemma-4-custom`` counts),
      4. every other installed chat model.
    Embedding models never qualify (no /api/chat, no JSON mode). When Ollama lists
    nothing the built-in default is returned so the chat call fails loudly.
    """
    try:
        raw_tags = _installed_model_tags() or set()
    except Exception:  # noqa: BLE001
        raw_tags = set()
    tags = sorted(t for t in raw_tags if not _is_embedding_model(t))
    if not tags:
        fallback = (preferred or DIRECTOR_MODEL)
        return [DIRECTOR_MODEL if _is_embedding_model(fallback) else fallback]

    by_lower = {t.lower(): t for t in tags}

    def _installed(name: str | None) -> str | None:
        n = (name or "").strip()
        if not n or _is_embedding_model(n):
            return None
        return by_lower.get(n.lower())

    ordered: list[str] = []

    def _add(tag: str | None) -> None:
        if tag and tag not in ordered:
            ordered.append(tag)

    if preferred and preferred != DIRECTOR_MODEL:
        _add(_installed(preferred))
    _add(_installed(_saved_active_model()))
    for family in ("gemma", "qwen"):
        for t in tags:
            if family in t.lower():
                _add(t)
    for t in tags:
        _add(t)
    return ordered


def _resolve_model(preferred: str) -> str:
    """First entry of :func:`_director_candidates` (see there for the order)."""
    return _director_candidates(preferred)[0]


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_STORY_BEAT_MAX_CHARS = 300


def _story_beats(treatment: str | None) -> list[str]:
    """Split a user's story into its sentences, in order: the beats spread across the song."""
    if not treatment or not treatment.strip():
        return []
    return [b.strip() for b in _SENTENCE_END.split(" ".join(treatment.split())) if b.strip()]


def _beat_for_span(beats: list[str], start_s: float, end_s: float, song_s: float) -> str:
    """The beats that fall in a cut's span when they are spread evenly over the song: beat i
    owns [i/B, (i+1)/B) of it. A cut longer than one beat gets each beat it spans."""
    if not beats or song_s <= 0:
        return ""
    first, last = _beat_range(len(beats), start_s, end_s, song_s)
    text = " ".join(beats[first:last + 1])
    if len(text) > _STORY_BEAT_MAX_CHARS:
        text = text[:_STORY_BEAT_MAX_CHARS].rsplit(" ", 1)[0] + " ..."
    return text


def _beat_range(n: int, start_s: float, end_s: float, song_s: float) -> tuple[int, int]:
    first = min(n - 1, int(n * max(0.0, start_s) / song_s))
    return first, min(n - 1, max(first, int(n * max(0.0, end_s - 1e-6) / song_s)))


def _batch_story_block(cut_subset: list[dict[str, Any]], song_s: float, beats: list[str]) -> str:
    """Where one batch of cuts sits in the user's story: what earlier cuts already showed and
    the only beats these cuts show. Placed right before the task, so a small model asked for
    the last cuts of a video continues the story instead of telling it again from the start."""
    if not beats or not cut_subset or song_s <= 0:
        return ""
    start = float(cut_subset[0]["start_s"])
    end = float(cut_subset[-1]["end_s"])
    first, last = _beat_range(len(beats), start, end, song_s)
    block = (
        f"\n\nTHESE CUTS IN THE STORY: they run from {start / song_s:.0%} to {end / song_s:.0%} of the song."
    )
    if first > 0:
        shown = " ".join(beats[:first])
        if len(shown) > 2 * _STORY_BEAT_MAX_CHARS:
            shown = "... " + shown[-2 * _STORY_BEAT_MAX_CHARS:].split(" ", 1)[-1]
        block += f" Earlier cuts already showed: {shown} Do not show those events again."
    block += (
        f" These cuts show only: {' '.join(beats[first:last + 1])} "
        "Each shots[].prompt shows its own cut's story_beat."
    )
    return block


def _cut_brief(
    cut_plan: list[dict[str, Any]], *, max_stretch: float | None = None, fill_method: str | None = None,
    song_s: float | None = None, story_beats: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Build the compact CUTS list sent to the Director LLM.

    P1 (story-arc plan): optionally include the per-video Clip Stretch settings so the
    model can intelligently suggest `duration_seconds` (the *pre-stretch* source motion
    length) that will produce the desired final pacing after `fill_clip_to_duration`
    applies k = min(..., max_stretch).

    ``song_s`` is the whole song's length, so a batch of cuts sees where it sits in the song
    rather than within the batch; ``story_beats`` adds the part of the user's story each cut shows.
    """
    if not song_s:
        song_s = max((float(c["end_s"]) for c in cut_plan), default=0.0)
    out = []
    for c in cut_plan:
        item = {
            "index": c["index"],
            "starts_at_s": round(float(c["start_s"]), 1),
            # 0 = the first moment of the song, 1 = its end; a batch of cuts sees where it sits
            "song_position": round(float(c["start_s"]) / song_s, 2) if song_s else 0.0,
            "seconds": round(float(c["end_s"]) - float(c["start_s"]), 2),
            "section": c.get("section_label", ""),
            "energy": round(float(c.get("energy", 0.0)), 3),
        }
        if c.get("sung"):
            item["sung_here"] = c["sung"]
        if story_beats:
            item["story_beat"] = _beat_for_span(story_beats, float(c["start_s"]), float(c["end_s"]), song_s)
        if max_stretch is not None:
            item["max_stretch"] = round(float(max_stretch), 2)
        if fill_method:
            item["fill_method"] = fill_method
        out.append(item)
    return out


# --------------------------------------------------------------------------- continuity
# The video's fixed cast and places, decided once before any shot is written.
# Each shot names its subject and location by id; the sheet's wording is added
# to the shot's picture prompt by continuity_suffix, so every keyframe of the
# same person or place is described in the same words.
SHEET_MAX_SUBJECTS = 3
SHEET_MAX_LOCATIONS = 4
_SHEET_TEXT_MAX_CHARS = 220
# How many of the shots written so far a later batch is shown.
PREVIOUS_SHOTS_SHOWN = 4

_SHEET_SYSTEM = """You are the production designer of a music video. Before any shot is written you fix who and
what the video shows, so every shot can show the same people in the same clothes in the same places.

Answer with JSON only:
{"subjects": [{"id": "S1", "look": "<who the camera sees: age, build, face, hair, under 20 words>",
               "wardrobe": "<what they wear in this video, under 12 words>"}],
 "locations": [{"id": "L1", "look": "<the place and the things in it that will be seen again, under 18 words>",
                "time_of_day": "<like dusk, night, overcast noon>"}],
 "palette": "<the colors that recur, under 10 words>"}

Rules:
- At most 3 subjects and at most 4 locations. Fewer is better: one or two people and two or three places make a
  video that holds together. A video with no people has an empty subjects list.
- Visual words only, as an image generator needs them. No names, no backstory, no plot.
- "look" holds only what stays the same in every shot: no expression, emotion, pose or action.
- When the guidance says a person's face is already fixed by a photo or an identity system, leave "look" empty
  for that subject and write only the wardrobe.
- Keep every person, creature, vehicle and object a supplied story names.
- Do not mention music, the song or lyrics."""

_REVIEW_SYSTEM = """You are the script supervisor of a music video. You are given the CONTINUITY SHEET (the video's
fixed subjects and places) and a list of SHOTS. Each shot names its subject and its location by sheet id. The
system adds the sheet's own description of that subject and place to the picture, so a shot's prompt must not
describe them a second, different way. Correct the shots:

1. A prompt that gives a sheet subject another face, hair, age, build or clothing than the sheet: take those words
   out. Keep the pose, action, framing, camera and light.
2. A prompt that shows some other person or place where the sheet's subject or location was meant: set the right
   id and rewrite the prompt to match.
3. A shot whose "subject" or "location" is missing or is not an id on the sheet: set it. "subject" is null for a
   shot with no person in it. "face" is false only for a close-up of hands, feet, clothing or an object; it is true for
   every other shot, wide shots and shots from behind included.
4. Time of day and weather stay as the sheet gives them for that location.
5. Keep each shot's own framing and action; never make two shots alike. Keep every index. Keep each prompt under
   25 words, visual words only, no names.

Answer with JSON only:
{"shots": [{"index": <int>, "subject": "<id or null>", "location": "<id>", "face": <true or false>, "prompt": "..."}]}"""


def _sheet_text(value: Any) -> str:
    text = " ".join(str(value or "").split()).strip(" ,.;")
    if len(text) > _SHEET_TEXT_MAX_CHARS:
        text = text[:_SHEET_TEXT_MAX_CHARS].rsplit(" ", 1)[0]
    return text


def clean_continuity_sheet(data: Any) -> Optional[dict]:
    """A model's sheet as ``{"subjects": [{id, look, wardrobe}], "locations":
    [{id, look, time_of_day}], "palette"}`` with ids S1.. and L1.. in the order
    given, or None when it names no usable subject or location."""
    if not isinstance(data, dict):
        return None
    subjects, locations = [], []
    for row in (data.get("subjects") if isinstance(data.get("subjects"), list) else [])[:SHEET_MAX_SUBJECTS]:
        if not isinstance(row, dict):
            continue
        look, wardrobe = _sheet_text(row.get("look")), _sheet_text(row.get("wardrobe"))
        if look or wardrobe:
            subjects.append({"id": f"S{len(subjects) + 1}", "look": look, "wardrobe": wardrobe})
    for row in (data.get("locations") if isinstance(data.get("locations"), list) else [])[:SHEET_MAX_LOCATIONS]:
        if not isinstance(row, dict):
            continue
        look = _sheet_text(row.get("look"))
        if look:
            locations.append({"id": f"L{len(locations) + 1}", "look": look,
                              "time_of_day": _sheet_text(row.get("time_of_day"))})
    if not subjects and not locations:
        return None
    return {"subjects": subjects, "locations": locations, "palette": _sheet_text(data.get("palette"))}


def _shot_ids(value: Any, known: set) -> list[str]:
    """The sheet ids a shot field names (one id, or a list of them), known ones only."""
    raw = value if isinstance(value, (list, tuple)) else [value]
    out = []
    for item in raw:
        text = str(item or "").strip().upper()
        if text in known and text not in out:
            out.append(text)
    return out


def _face_in_frame(value: Any) -> bool:
    """A shot's ``face`` field; a shot that does not say shows the face."""
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "no", "0", "none", "null")
    return value is None or bool(value)


def continuity_suffix(sheet: Optional[dict], subject: Any, location: Any, face: Any = True) -> str:
    """The sheet's wording for a shot's subject(s) and location, as the comma
    phrase added to that shot's picture prompt; "" when the shot names none.

    A shot whose ``face`` is false (hands, feet, clothing, an object) gets the
    wardrobe without the look. Measured 2026-12-12 on MOSS-Image, 1280x768: "close
    up on the coat fabric" with the face and hair words appended rendered a
    medium shot of the woman; with the wardrobe words alone it stayed a detail
    shot in the same coat, dress and boots."""
    if not sheet:
        return ""
    subjects = {r["id"]: r for r in sheet.get("subjects") or []}
    locations = {r["id"]: r for r in sheet.get("locations") or []}
    parts = []
    for sid in _shot_ids(subject, set(subjects))[:2]:
        row = subjects[sid]
        wearing = f"wearing {row['wardrobe']}" if row.get("wardrobe") else ""
        look = row.get("look") if _face_in_frame(face) else ""
        parts.append(", ".join(x for x in (look, wearing) if x))
    for lid in _shot_ids(location, set(locations))[:1]:
        row = locations[lid]
        parts.append(", ".join(x for x in (row.get("look"), row.get("time_of_day")) if x))
    return ", ".join(x for x in parts if x)


def _sheet_block(sheet: Optional[dict]) -> str:
    """The sheet as the Director reads it, with what each shot must do with it."""
    if not sheet:
        return ""
    return (
        "\n\nCONTINUITY SHEET (the video's fixed subjects and places; the system adds each one's description to "
        f"the picture of every shot that names it):\n{json.dumps(sheet)}\n"
        'Every shot carries "subject": the sheet id of who it shows (null when no person is in the shot), '
        '"location": the sheet id of where it is, and "face": false when the subject\'s face is not in the '
        "picture (ONLY a close-up of hands, feet, clothing or an object); true for every other shot, wide shots and "
        "shots from behind included. "
        "Do NOT describe a sheet subject's face, hair, age, build or "
        "clothes in shots[].prompt, and do not describe the place again: write what happens in THIS shot, the "
        "pose and action, the framing, the camera and the light. Stay with one location for a run of shots "
        "before moving to the next."
    )


def _previous_shots_block(shots: list[dict]) -> str:
    """The last shots already written, so a later batch continues from them."""
    recent = [s for s in shots if isinstance(s, dict) and s.get("prompt")][-PREVIOUS_SHOTS_SHOWN:]
    if not recent:
        return ""
    rows = [{k: s.get(k) for k in ("index", "subject", "location", "face", "prompt") if s.get(k) is not None}
            for s in recent]
    return ("\n\nPREVIOUS SHOTS (already written, the cuts just before these; continue from them and do not "
            f"repeat their framing):\n{json.dumps(rows)}")


def _json_chat(*, ollama, model: str, system: str, user: str, num_predict: int, num_ctx: int | None,
               temperature: float) -> Any:
    """One JSON-mode chat for a continuity step; the parsed answer, or None."""
    from backend.utils.ollama_resource_manager import request_options, think_payload
    resp = ollama.chat(
        model=model, format="json",
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        options=request_options(model, temperature=temperature, num_ctx=num_ctx, num_predict=num_predict),
        **think_payload(model),
    )
    try:
        return json.loads(resp["message"]["content"])
    except (ValueError, TypeError, KeyError):
        return None


def _plan_continuity_sheet(*, ollama, model: str, style_prompt: str, mode_instruction: str, guidance_block: str,
                           treatment_block: str, num_ctx: int | None) -> Optional[dict]:
    """Ask for the sheet. None on any failure; the Director then plans without one."""
    user = (f"STYLE: {style_prompt}\n\n{mode_instruction}{guidance_block}{treatment_block}\n\n"
            "TASK: Fix this video's subjects, locations and palette as the JSON described.")
    try:
        return clean_continuity_sheet(_json_chat(
            ollama=ollama, model=model, system=_SHEET_SYSTEM, user=user, num_predict=1024, num_ctx=num_ctx,
            temperature=0.6))
    except Exception as e:  # noqa: BLE001 - the sheet is an addition; planning goes on without it
        log.info("director continuity sheet unavailable (%s)", e)
        return None


def _review_batch(*, ollama, model: str, sheet: dict, shots: list[dict], previous: list[dict],
                  style_prompt: str, num_ctx: int | None) -> Optional[list[dict]]:
    """One script-supervisor pass over a batch of shots against the sheet.

    Returns the shots with corrected ``subject``, ``location`` and ``prompt``
    (the editing fields are the draft's), or None when the review is unusable:
    a shot missing, an empty prompt, a prompt that is only the style, or more
    repeated prompts than the draft had. The draft then stands."""
    rows = [{"index": s.get("index"), "subject": s.get("subject"), "location": s.get("location"),
             "face": _face_in_frame(s.get("face")), "prompt": s.get("prompt")} for s in shots]
    user = (f"CONTINUITY SHEET:\n{json.dumps(sheet)}{_previous_shots_block(previous)}\n\n"
            f"SHOTS ({len(rows)}):\n{json.dumps(rows)}\n\nReturn every shot, corrected where the rules ask for it.")
    try:
        data = _json_chat(ollama=ollama, model=model, system=_REVIEW_SYSTEM, user=user,
                          num_predict=min(3072, 120 * len(rows) + 512), num_ctx=num_ctx, temperature=0.3)
    except Exception as e:  # noqa: BLE001 - a review never fails the plan
        log.info("director continuity review unavailable (%s)", e)
        return None
    fixed = data.get("shots") if isinstance(data, dict) else data
    if not isinstance(fixed, list):
        return None
    by_index = {}
    for row in fixed:
        if isinstance(row, dict):
            try:
                by_index[int(row.get("index"))] = row
            except (TypeError, ValueError):
                continue
    subject_ids = {r["id"] for r in sheet.get("subjects") or []}
    location_ids = {r["id"] for r in sheet.get("locations") or []}
    out = []
    for draft in shots:
        row = by_index.get(draft.get("index"))
        prompt = " ".join(str((row or {}).get("prompt") or "").split())
        if not prompt or _is_mostly_style(prompt, style_prompt):
            return None
        subject = _shot_ids(row.get("subject"), subject_ids)
        location = _shot_ids(row.get("location"), location_ids)
        out.append({**draft, "prompt": prompt,
                    "face": _face_in_frame(row.get("face", draft.get("face"))),
                    "subject": subject if subject or row.get("subject") is None else draft.get("subject"),
                    "location": location[0] if location else draft.get("location")})

    def _repeats(items: list[dict]) -> int:
        texts = [" ".join(str(i.get("prompt") or "").lower().split()) for i in items]
        return len(texts) - len(set(texts))

    return out if _repeats(out) <= _repeats(shots) else None


def _director_options(batch_len: int, *, rich: bool, sampling: dict | None = None,
                      num_ctx_override: int | None = None) -> dict:
    """Single source of truth for the Ollama sampling/window options per Director call.

    ``num_ctx_override`` (optional) is computed once per video run by the GPU resource
    manager (``compute_optimal_num_ctx``) and passed down through the call chain — so the
    orchestrator drives context sizing based on real VRAM availability rather than
    hardcoded values. Fallbacks are used only when the resource manager is unavailable.

    ``sampling`` (optional) is a pure sampling-knob dict — e.g.
    ``sampling_profiles.get_profile(CREATIVE)`` — whose keys (temperature, top_p, top_k,
    min_p, repeat/presence/frequency penalties) override the built-in defaults. It must
    NOT carry ``num_ctx``/``num_predict``: those stay authoritative here because the
    batch-sized output budget is the gemma JSON-truncation fix. Any window keys in
    ``sampling`` are dropped defensively. ``sampling=None`` ⇒ byte-identical to before.
    """
    bl = max(1, batch_len)
    if rich:
        # Fallback: 16K (was 8K) — safe for models that fit in GPU.
        _ctx = num_ctx_override if num_ctx_override else 16384
        opts = {"temperature": 0.7, "num_ctx": _ctx, "num_predict": min(4096, 200 * bl + 2048)}
    else:
        # Fallback: 8K (was 4K) — shots-only batches need less room but benefit from headroom.
        _ctx = num_ctx_override if num_ctx_override else 8192
        opts = {"temperature": 0.65, "num_ctx": _ctx, "num_predict": min(3072, 200 * bl + 512)}
    if sampling:
        knobs = {k: v for k, v in sampling.items() if k not in ("num_ctx", "num_predict")}
        opts.update(knobs)
    return opts


def _parse_prompts(content: str, n: int) -> dict[int, str]:
    """Pull {index: prompt} out of the model's JSON, tolerantly. Returns {} on failure."""
    try:
        data = json.loads(content)
    except (ValueError, TypeError):
        # Fallback: grab the first {...} block (model wrapped it in prose/fences).
        start, end = content.find("{"), content.rfind("}")
        if start == -1 or end <= start:
            return {}
        try:
            data = json.loads(content[start:end + 1])
        except (ValueError, TypeError):
            return {}
    shots = data.get("shots") if isinstance(data, dict) else data
    if not isinstance(shots, list):
        return {}
    out: dict[int, str] = {}
    for i, item in enumerate(shots):
        if not isinstance(item, dict):
            continue
        idx = item.get("index", i)
        prompt = item.get("prompt") or item.get("description")
        if isinstance(idx, int) and isinstance(prompt, str) and prompt.strip():
            out[idx] = prompt.strip()
    return out


def _is_mostly_style(text: str, style: str) -> bool:
    """Heuristic: does this text appear to be (mostly) a copy of the global style prompt?
    Used to sanitize LLM outputs that echo the STYLE into a per-shot 'prompt' field,
    and to make the energy guard produce clean "cue, style" (no full style duplicated)
    when the director LLM fails to invent distinct scenes."""
    if not text or not style:
        return False
    t = text.strip()
    s = style.strip()
    if not t or not s:
        return False
    tl = t.lower()
    sl = s.lower()
    if tl == sl:
        return True
    if len(t) > 30 and sl in tl:
        return True
    # High token overlap (handles minor punctuation/added commas)
    twords = set(w for w in tl.split() if len(w) > 2)
    swords = set(w for w in sl.split() if len(w) > 2)
    if swords and len(twords & swords) / max(1, len(swords)) > 0.65:
        return True
    return False


def generate_scene_prompts(
    style_prompt: str,
    cut_plan: list[dict[str, Any]],
    *,
    model: str = DEFAULT_MODEL,
    planning_mode: str = "narrative",
    extra_guidance: str | None = None,
) -> list[str]:
    """One visual prompt per cut, in cut order. Never raises.

    Each returned prompt is the Director's per-cut scene with the global ``style_prompt``
    appended as a suffix (so the look stays consistent while the scene varies). When the
    LLM produces no usable distinct shots we still emit energy-cued variations of the
    style (e.g. "tighter dynamic framing, {style}") — the old "all identical global style
    repeated verbatim" fallback is disabled for the music-video feature.

    planning_mode:
      - "narrative" (default): strong continuity of world/subjects + energy-responsive variation.
      - "visual" or "mood_arc": optimized for abstract / soundtrack / thinking music.
        Emphasizes evolving visual language, recurring motifs/textures/light, energy-driven
        intensity and mood shifts, "visual poem" or "mood arc" progression. Less insistence
        on persistent characters; more on camera energy, palette movement, and pure visuals.
    extra_guidance: free-text instructions appended to the user prompt (e.g. operator feedback
        like "more landscape and light play, slow and dreamy in the intro, sharp strobing at the drop").
    """
    result = _generate_storyline_and_prompts(
        style_prompt, cut_plan, model=model, planning_mode=planning_mode, extra_guidance=extra_guidance
    )
    return result["prompts"]


def _build_rich_user(
    style_prompt: str, cuts_json: str, b: int, n_total: int,
    mode_instruction: str, guidance_block: str, treatment_block: str, story_block: str = "",
    sheet_block: str = "",
) -> str:
    """The full TASK prompt: treatment + distinct per-cut shots for the first batch."""
    return (
        f"STYLE: {style_prompt}\n\n"
        f"CUTS ({b} of {n_total} total):\n{cuts_json}\n\n"
        f"{mode_instruction}{guidance_block}{treatment_block}{sheet_block}{story_block}\n\n"
        "TASK:\n"
        "1. Produce (or lightly refine) the top-level 'treatment' field using the provided user treatment as the main source. This field can contain the full dreamlike story and artistic directives. The treatment covers the WHOLE video, not just these cuts.\n"
        "2. For the 'shots' array: Create **one completely unique visual prompt for each individual cut** in the CUTS list above.\n"
        "   - The prompts MUST be different from each other.\n"
        "   - **NEVER copy or echo the STYLE text (or large parts of it) into any shots[].prompt** — the STYLE is the global aesthetic and will be appended automatically by the caller after your prompt. Your shots[].prompt must be the *varying part only* (subject appearance, specific framing/composition, camera move, lighting for this exact moment, texture, atmosphere).\n"
        "   - Vary them according to each cut's 'section' label and 'energy' value.\n"
        "   - Low energy cuts: calmer, more atmospheric, wider framing, slower implied motion.\n"
        "   - High energy cuts: more intense, dynamic compositions, tighter framing, stronger contrast.\n"
        "   - Keep every prompt short and tight (aim <25 words / one comma phrase) so the full JSON fits in the model output window.\n"
        "   - Every shots[].prompt must be a PURE VISUAL PROMPT ONLY — no character names, no backstory, no plot points. Use only visual descriptors for consistency (e.g. recurring visual motifs like 'fractured silver moonlight on still water').\n"
        "   - Focus exclusively on: subject visuals, setting, framing, camera angle/motion, lighting, color palette, texture, atmosphere, mood as pure image, style elements from the treatment.\n"
        "Use the EXACT 'index' value from each entry in the CUTS list above for the matching shots[].index — DO NOT renumber from zero. Return ONLY the JSON with 'treatment' and 'shots' (one shot per cut, in the exact order of the CUTS list)."
    )


def _build_shots_only_user(
    style_prompt: str, cuts_json: str, b: int, n_total: int,
    mode_instruction: str, guidance_block: str, treatment_block: str,
    treatment_context: str | None, story_block: str = "", sheet_block: str = "", previous_block: str = "",
) -> str:
    """The lean TASK prompt: distinct per-cut shots only, fed the already-written treatment
    as read-only continuity context. Used for every batch after the first and for recovery.

    ``sheet_block`` and ``previous_block`` add the continuity sheet and the shots just before these."""
    shot_shape = '{"index": <the cut index from the CUTS list>, "prompt": "pure visual for that cut ..."'
    if sheet_block:
        shot_shape += ', "subject": "<sheet id or null>", "location": "<sheet id>", "face": <true or false>'
    tctx = ""
    if treatment_context and treatment_context.strip():
        tctx = (
            "\n\nSTORY TREATMENT (for continuity only — DO NOT output it, DO NOT copy it into the prompts; "
            "use it to keep these shots on the same arc/world as the rest of the video):\n"
            f"{treatment_context.strip()[:1500]}\n"
        )
    return (
        f"STYLE: {style_prompt}\n\n"
        f"CUTS ({b} of {n_total} total):\n{cuts_json}\n\n"
        f"{mode_instruction}{guidance_block}{treatment_block}{tctx}{sheet_block}{previous_block}{story_block}\n\n"
        "TASK: Return ONLY this exact JSON shape (one entry per cut). Use the EXACT 'index' value from each CUTS entry above — DO NOT renumber from zero:\n"
        f'{{"shots": [{shot_shape}}}, ...]}}\n'
        "CRITICAL: Every shots[].prompt MUST be visually DISTINCT from all others AND MUST NOT BE A COPY (or near-copy) OF THE STYLE TEXT. "
        "The STYLE is the global look and will be appended by the system; your shots[].prompt is ONLY the varying subject/framing/lighting/motion/atmosphere specific to THIS cut's energy and place in the arc. "
        "Vary framing, angle, density, motion implication, lighting, and color according to the mode instruction, the cut's energy, and its position in the arc/treatment. "
        "Keep prompts concise (under ~25 words). Pure visual descriptors only (no names, no backstory, no plot)."
    )


def _director_chat(*, ollama, model: str, system: str, user: str, batch_len: int, rich: bool,
                   sampling: dict | None = None, num_ctx: int | None = None):
    """One ``ollama.chat(format='json')`` with a small transient-error retry loop (connection
    refused / server just came up). Returns ``(parsed_dict, raw_content)``. Raises only if all
    transient retries are exhausted; an unparseable-but-returned response yields empty prompts.

    ``sampling`` (optional) overrides the sampling knobs (e.g. CREATIVE profile); window/budget
    keys stay authoritative — see ``_director_options``.
    ``num_ctx`` (optional) is the orchestrator-computed context window for this model run."""
    import time
    from backend.utils.ollama_resource_manager import think_payload
    opts = _director_options(batch_len, rich=rich, sampling=sampling, num_ctx_override=num_ctx)
    resp = None
    for attempt in range(3):
        try:
            resp = ollama.chat(
                model=model,
                format="json",
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                options=opts,
                **think_payload(model),
            )
            break
        except Exception as e:  # connection, server busy, etc.
            if attempt == 2:
                raise
            log.info("director ollama.chat attempt %d failed (%s), retrying after short delay", attempt + 1, e)
            time.sleep(1.5 * (attempt + 1))
    content = resp["message"]["content"]
    return _parse_full_director_output(content, batch_len), content


def _generate_shots_for_batch(
    *,
    ollama,
    model: str,
    style_prompt: str,
    cut_subset: list[dict[str, Any]],
    n_total: int,
    mode_instruction: str,
    guidance_block: str,
    treatment_block: str,
    treatment_context: str | None,
    max_stretch: float | None,
    fill_method: str | None,
    rich: bool,
    sampling: dict | None = None,
    num_ctx: int | None = None,
    song_s: float | None = None,
    story_beats: list[str] | None = None,
    sheet: Optional[dict] = None,
    previous_shots: Optional[list] = None,
) -> dict:
    """Generate per-shot prompts for ONE batch of cuts.

    ``sheet`` is the video's continuity sheet (each shot then names its subject and location);
    ``previous_shots`` are the shots already written, the last of which a later batch is shown.

    Returns ``{"prompts": {global_index: prompt}, "shots": [...], "treatment": str|None,
    "raw_head": str|None}``. Never raises — on any failure returns empty maps so the caller's
    loop continues. Those cuts then degrade to energy-cued style variations while the rest of
    the video keeps its unique LLM prompts (per-batch failure isolation).

    ``rich=True`` runs the full treatment+shots contract (first batch only). ``rich=False`` runs
    the lean shots-only contract, fed the already-produced treatment as continuity context. If a
    batch parses empty, one shots-only recovery call is attempted for the same cuts."""
    b = len(cut_subset)
    if b == 0:
        return {"prompts": {}, "shots": [], "treatment": None, "raw_head": None}
    cuts_json = json.dumps(_cut_brief(
        cut_subset, max_stretch=max_stretch, fill_method=fill_method, song_s=song_s, story_beats=story_beats,
    ))
    story_block = _batch_story_block(cut_subset, song_s or 0.0, story_beats or [])
    sheet_block = _sheet_block(sheet)
    previous_block = _previous_shots_block(previous_shots or [])
    try:
        if rich:
            system = _SYSTEM
            user = _build_rich_user(style_prompt, cuts_json, b, n_total, mode_instruction, guidance_block, treatment_block, story_block, sheet_block)
        else:
            system = _SHOTS_ONLY_SYSTEM
            user = _build_shots_only_user(style_prompt, cuts_json, b, n_total, mode_instruction, guidance_block, treatment_block, treatment_context, story_block, sheet_block, previous_block)
        data, content = _director_chat(ollama=ollama, model=model, system=system, user=user, batch_len=b, rich=rich, sampling=sampling, num_ctx=num_ctx)
        prompts_map = data.get("prompts", {}) or {}
        treatment = data.get("treatment")
        shots = data.get("shots", []) or []

        # Recovery: nothing parsed — try once more with the lean shots-only contract.
        if not prompts_map:
            try:
                rec_user = _build_shots_only_user(style_prompt, cuts_json, b, n_total, mode_instruction, guidance_block, treatment_block, treatment_context, story_block, sheet_block, previous_block)
                data2, _ = _director_chat(ollama=ollama, model=model, system=_SHOTS_ONLY_SYSTEM, user=rec_user, batch_len=b, rich=False, sampling=sampling, num_ctx=num_ctx)
                if data2.get("prompts"):
                    prompts_map = data2.get("prompts", {})
                    treatment = treatment or data2.get("treatment")
                    if data2.get("shots"):
                        shots = data2.get("shots")
            except Exception:  # noqa: BLE001 — recovery is best-effort
                pass

        if not prompts_map:
            return {"prompts": {}, "shots": [], "treatment": treatment, "raw_head": (content or "")[:600].replace("\n", "\\n")}
        return {"prompts": prompts_map, "shots": shots, "treatment": treatment, "raw_head": None}
    except Exception as e:  # noqa: BLE001 — one batch must never sink the whole director
        log.info("director batch (%d cuts, rich=%s) failed (%s); those cuts will use energy cues", b, rich, e)
        return {"prompts": {}, "shots": [], "treatment": None, "raw_head": f"(batch error: {str(e)[:200]})"}


def _generate_storyline_and_prompts(
    style_prompt: str,
    cut_plan: list[dict[str, Any]],
    *,
    model: str = DEFAULT_MODEL,
    planning_mode: str = "narrative",
    extra_guidance: str | None = None,
    user_treatment: str | None = None,
    max_stretch: float | None = None,
    fill_method: str | None = None,
    sampling: dict | None = None,
) -> dict:
    """Internal: returns {'prompts': list[str], 'storyline': str | None}.
    The storyline is the actual narrative arc the model invented for this video.
    """
    n = len(cut_plan)
    if n == 0:
        return {"prompts": [], "storyline": None}
    fallback_prompts = [style_prompt] * n

    # Build mode-specific instructions (appended to the base system guidance)
    mode = (planning_mode or "narrative").lower()
    if mode in ("visual", "mood", "mood_arc", "abstract", "visual_mood_arc"):
        mode_instruction = (
            "PLANNING MODE: VISUAL / MOOD ARC. This is primarily abstract, textural, or "
            "soundtrack-driven music where literal story/characters matter less than visual "
            "progression and feeling. Focus on: evolving visual motifs and recurring textures "
            "or light phenomena; strong energy-driven shifts in density, speed, color temperature, "
            "and camera language (slow floating vs. pulsing handheld vs. vertigo moves); "
            "a clear mood arc across the sections that mirrors the energy contour without needing "
            "a single consistent 'subject'. Treat the sequence like a visual tone poem or abstract "
            "film. Still maintain overall stylistic cohesion from the global STYLE."
        )
    else:
        mode_instruction = (
            "PLANNING MODE: NARRATIVE CONTINUITY. Maintain a coherent world, recurring subjects "
            "or characters (described via the style), locations, and palette across cuts. Vary "
            "specific shots for visual interest while preserving the sense of one continuous scene "
            "or story world."
        )

    guidance_block = ""
    if extra_guidance and extra_guidance.strip():
        guidance_block = f"\n\nOPERATOR GUIDANCE / FEEDBACK:\n{extra_guidance.strip()}\nApply this direction when shaping the visual progression and specific shot choices."

    treatment_block = ""
    if user_treatment and user_treatment.strip():
        treatment_block = (
            f"\n\nUSER-PROVIDED VISUAL TREATMENT / STORY (this is the authoritative screenplay. "
            f"Use its visual language, motifs, atmosphere, and emotional arc as the source of truth. "
            f"Map its beats and progression to the specific song sections and energy values in the CUTS list below):\n"
            f"{user_treatment.strip()}\n\n"
            "Respect this treatment exactly. Do not invent a different story. Adapt the pacing and visuals to the CUTS. "
            "Tell its events in the order written, across the whole song. Each cut's story_beat is the part of the "
            "story that cut shows: show that moment in that cut, not an earlier or later one, and never start the "
            "story over. song_position (0 = start of the song, 1 = its end) says where the cut falls. "
            "Keep every person, their gender, and every vehicle, "
            "creature and object the story names, and describe each the same way in every shot. "
            "The treatment may contain narrative elements — those belong ONLY in the top-level treatment field."
        )

    try:
        import ollama
        model = _resolve_model(model)

        # Ask the GPU resource manager for the optimal context window for this model —
        # it knows actual VRAM headroom and whether the model fits in GPU. Computed
        # once here and threaded through every batch call so the orchestrator drives
        # context sizing (not hardcoded guesses). Falls back to _director_options
        # defaults on any failure.
        _director_num_ctx: int | None = None
        try:
            from backend.utils.ollama_resource_manager import compute_optimal_num_ctx, MAX_NUM_CTX
            _director_num_ctx = min(compute_optimal_num_ctx(model), MAX_NUM_CTX)
            log.info("director: adaptive num_ctx=%d for model=%s (orchestrator-computed)",
                     _director_num_ctx, model)
        except Exception as _ctx_err:  # noqa: BLE001 — never block generation
            log.debug("director: could not compute adaptive num_ctx (%s); using defaults", _ctx_err)

        # Batch the cuts: a small model can't emit all N shots as one valid JSON object once N
        # gets large (it truncates → empty prompts → mechanical fallback). Each batch is a
        # separate, small-enough ollama.chat. The first (rich) batch writes the whole-video
        # treatment; later (shots-only) batches reuse it as continuity context.
        batches = [cut_plan[i:i + DIRECTOR_BATCH_SIZE] for i in range(0, n, DIRECTOR_BATCH_SIZE)]
        song_s = max((float(c["end_s"]) for c in cut_plan), default=0.0)
        story_beats = _story_beats(user_treatment)
        log.info(
            "music video director using ollama model=%s for %d cuts in %d batch(es) of <=%d (has_user_treatment=%s)",
            model, n, len(batches), DIRECTOR_BATCH_SIZE, bool(user_treatment),
        )

        sheet = _plan_continuity_sheet(
            ollama=ollama, model=model, style_prompt=style_prompt, mode_instruction=mode_instruction,
            guidance_block=guidance_block, treatment_block=treatment_block, num_ctx=_director_num_ctx)
        subject_ids = {r["id"] for r in (sheet or {}).get("subjects") or []}
        location_ids = {r["id"] for r in (sheet or {}).get("locations") or []}
        reviewed_batches = 0
        log.info("director continuity sheet: %s", json.dumps(sheet) if sheet else "none (planning without one)")

        prompts_map: dict[int, str] = {}
        merged_shots: list = []
        treatment: str | None = None
        last_head: str | None = None
        failed_batches = 0

        for bi, batch in enumerate(batches):
            res = _generate_shots_for_batch(
                ollama=ollama,
                model=model,
                style_prompt=style_prompt,
                cut_subset=batch,
                n_total=n,
                mode_instruction=mode_instruction,
                guidance_block=guidance_block,
                treatment_block=treatment_block,
                treatment_context=treatment,
                max_stretch=max_stretch,
                fill_method=fill_method,
                rich=(bi == 0),
                sampling=sampling,
                num_ctx=_director_num_ctx,
                song_s=song_s,
                story_beats=story_beats,
                sheet=sheet,
                previous_shots=merged_shots,
            )
            if bi == 0 and res.get("treatment"):
                treatment = res.get("treatment")
            batch_prompts = res.get("prompts") or {}
            if batch_prompts:
                batch_shots = [s for s in (res.get("shots") or []) if isinstance(s, dict)]
                if sheet and batch_shots:
                    for shot in batch_shots:
                        shot["subject"] = _shot_ids(shot.get("subject"), subject_ids)
                        shot["location"] = (_shot_ids(shot.get("location"), location_ids) or [None])[0]
                        shot["face"] = _face_in_frame(shot.get("face"))
                    reviewed = _review_batch(
                        ollama=ollama, model=model, sheet=sheet, shots=batch_shots, previous=merged_shots,
                        style_prompt=style_prompt, num_ctx=_director_num_ctx)
                    if reviewed is None:
                        log.info("director continuity review unusable for batch %d; keeping its draft shots", bi)
                    else:
                        reviewed_batches += 1
                        batch_shots = reviewed
                        batch_prompts = {**batch_prompts, **{s["index"]: s["prompt"] for s in reviewed}}
                prompts_map.update(batch_prompts)
                merged_shots.extend(batch_shots)
            else:
                failed_batches += 1
                if res.get("raw_head"):
                    last_head = res.get("raw_head")

        # Total failure: not a single usable prompt across all batches → energy-cued variations
        # for the whole video (the old "all identical global style" fallback stays disabled).
        if not prompts_map:
            head = last_head or "(no usable model output across all batches)"
            log.warning(
                "director returned no usable prompts across %d batch(es); using energy-cued variations "
                "of global style for all %d cuts. raw_head=%s",
                len(batches), n, head,
            )
            cued = fallback_prompts
            try:
                cued = _ensure_distinct_and_energy_aware(
                    fallback_prompts, cut_plan, style_prompt, max_stretch=max_stretch
                )
            except Exception:  # noqa: BLE001
                pass
            return {
                "prompts": cued,
                "treatment": treatment,
                "shots": [],
                "director_diagnostics": {
                    "reason": "empty_prompts_map",
                    "raw_head": head,
                    "note": "LLM produced no usable shots across all batches; energy cues applied for variation",
                },
            }

        shot_by_index = {s.get("index"): s for s in merged_shots}
        out: list[str] = []
        for c in cut_plan:
            scene = prompts_map.get(c["index"])
            # Sanitize: if the model echoed the global STYLE (or mostly the style) into the
            # per-shot prompt, treat it as empty variation so we don't do "style, style" on combine.
            if scene and _is_mostly_style(scene, style_prompt):
                scene = None
            if scene and sheet:
                # The sheet's own words for who and where, the same in every shot that names them.
                shot = shot_by_index.get(c["index"]) or {}
                same = continuity_suffix(sheet, shot.get("subject"), shot.get("location"), shot.get("face"))
                if same:
                    scene = f"{scene.rstrip(', .')}, {same}"
            out.append(f"{scene}, {style_prompt}" if scene else style_prompt)

        # P0 guard (per approved story-arc plan): guarantee distinctness + energy responsiveness
        # + consistent style suffix, even if the LLM produced near-duplicates or weak variation.
        # This also differentiates any cuts whose batch failed (they came in as bare style above).
        # On any internal failure it is a safe no-op (never produces worse/less distinct output).
        try:
            out = _ensure_distinct_and_energy_aware(
                out, cut_plan, style_prompt,
                max_stretch=None  # caller can pass from settings if desired; injected descriptors only
            )
        except Exception:  # noqa: BLE001 — guard must never break the Director
            log.warning("director post-distinctness guard failed (safe no-op); using raw LLM output")

        if treatment:
            log.info("director produced visual treatment for music video (len=%d): %s",
                     len(treatment), treatment[:300])

        result = {"prompts": out, "treatment": treatment, "shots": merged_shots}
        if sheet:
            result["continuity"] = {"sheet": sheet, "reviewed_batches": reviewed_batches, "batches": len(batches)}
        # Partial failure: some batches degraded to energy cues; surface it for the UI/diagnostics
        # so a half-mechanical result is visible rather than silently passing as a clean run.
        if failed_batches:
            result["director_diagnostics"] = {
                "reason": "partial_batches",
                "raw_head": last_head or "",
                "note": (
                    f"{len(prompts_map)}/{n} cuts got unique LLM prompts; "
                    f"{failed_batches} of {len(batches)} batch(es) fell back to energy cues"
                ),
            }
        return result
    except Exception as e:  # noqa: BLE001 — director is best-effort; never sink the analyze stage
        log.warning("director failed (%s); producing energy-cued style variations (plain identical global fallback disabled)", e)
        cued = fallback_prompts
        try:
            cued = _ensure_distinct_and_energy_aware(
                fallback_prompts, cut_plan, style_prompt, max_stretch=max_stretch
            )
        except Exception:  # noqa: BLE001
            pass
        err = str(e)[:300]
        return {
            "prompts": cued,
            "storyline": None,
            "director_diagnostics": {
                "reason": "llm_exception",
                "error": err,
                "note": "energy-cued variations applied",
                "raw_head": f"(no model reply — {err})",
            },
        }


def _parse_full_director_output(content: str, n: int) -> dict:
    """Tolerant parser that extracts the rich 'treatment' (or legacy 'storyline') plus per-shot prompts.
    Returns {'treatment': str|None, 'prompts': {index: prompt}, 'shots': list}.
    Hardened for small models that may: wrap in fences/prose, use alternate keys (visual_prompt etc),
    emit string indexes, use top-level list or 'cuts'/'scenes'/'plan' instead of 'shots', or return
    slightly malformed but salvageable JSON."""
    if not content or not isinstance(content, str):
        return {"treatment": None, "prompts": {}, "shots": []}

    # Strip common markdown fences / prose wrappers so the {..} extract sees real JSON first.
    c = content.strip()
    # Remove leading ```json or ``` and trailing ```
    c = re.sub(r'^```(?:json)?\s*', '', c, flags=re.IGNORECASE)
    c = re.sub(r'\s*```$', '', c)
    c = c.strip()

    data = None
    for candidate in (c, content):  # try cleaned then original
        try:
            data = json.loads(candidate)
            break
        except (ValueError, TypeError):
            pass
    if data is None:
        # Last-chance: locate the largest plausible {...} block
        start, end = c.find("{"), c.rfind("}")
        if start != -1 and end > start:
            try:
                data = json.loads(c[start:end + 1])
            except (ValueError, TypeError):
                pass
    if data is None:
        # Try the legacy tolerant helper (handles some bare-list cases)
        return {"treatment": None, "prompts": _parse_prompts(content, n), "shots": []}

    result = {"treatment": None, "prompts": {}, "shots": []}

    # If the whole thing is a list, treat it as the shots array (some models do this).
    if isinstance(data, list):
        data = {"shots": data}

    if isinstance(data, dict):
        treatment = data.get("treatment") or data.get("storyline")
        if isinstance(treatment, str) and treatment.strip():
            result["treatment"] = treatment.strip()

        # Accept several possible names for the per-cut list
        shots = None
        for key in ("shots", "cuts", "scenes", "plan", "shot_plans", "clips"):
            val = data.get(key)
            if isinstance(val, list):
                shots = val
                break
        if not shots and isinstance(data.get("shots"), list):
            shots = data.get("shots")

        if shots:
            for i, item in enumerate(shots):
                if not isinstance(item, dict):
                    continue
                idx = item.get("index", i)
                if isinstance(idx, str):
                    try:
                        idx = int(idx.strip())
                    except (ValueError, TypeError):
                        idx = i
                if isinstance(idx, (int, float)):
                    idx = int(idx)

                # Try many possible prompt field names small models might emit
                prompt = None
                for pk in ("prompt", "description", "visual_prompt", "image_prompt", "text",
                           "caption", "visual", "scene_prompt", "image", "shot"):
                    p = item.get(pk)
                    if isinstance(p, str) and p.strip():
                        prompt = p.strip()
                        break
                if isinstance(idx, int) and isinstance(prompt, str) and prompt.strip():
                    result["prompts"][idx] = prompt.strip()
                    shot_plan = {
                        "index": idx,
                        "prompt": prompt.strip(),
                        "duration_seconds": item.get("duration_seconds"),
                        "transition_to_next": item.get("transition_to_next"),
                        "filter_preset": item.get("filter_preset"),
                    }
                    # Continuity sheet ids, when the Director was given a sheet.
                    for key in ("subject", "location", "face"):
                        if item.get(key) is not None:
                            shot_plan[key] = item.get(key)
                    result["shots"].append(shot_plan)

    # Final legacy fallback (covers bare list at top level etc.)
    if not result["prompts"]:
        result["prompts"] = _parse_prompts(content, n)

    # P2 strengthening: cardinality/index enforcement. If the model (esp. in recovery)
    # returned wrong number of shots, *keep the partial* (for large N the model often
    # only emits some). Missing indices will receive a style+energy-cue from the builder/guard.
    # We no longer zero the map (that forced full identical global fallback, now disabled).
    if len(result["prompts"]) != n:
        log.warning(
            "director parse returned %d prompts for %d cuts (cardinality mismatch); "
            "keeping partial — missing cuts get style + energy cue (plain global identical fallback disabled)",
            len(result["prompts"]), n
        )
        # keep partial prompts; caller/ensure will differentiate the missing ones.
        # Do NOT clear result["prompts"]

    return result


# Cue vocabulary for the distinctness guard, one list per energy band. Kept small and
# style-agnostic so a cue composes cleanly with any global style suffix.
_LOW_ENERGY_CUES = ("wider calmer framing", "slow atmospheric drift", "soft diffuse light", "sparse open composition")
_MID_ENERGY_CUES = ("steady medium framing", "measured tracking move", "balanced natural light", "layered midground detail")
_HIGH_ENERGY_CUES = ("tighter dynamic framing", "sharp pulsing motion", "high contrast strobing light", "dense layered composition")
# Camera-only axes a repeated cut can add on top of its band cue when the band cue
# alone is already taken; they change the shot, never the subject or the style.
_ANGLE_CUES = ("low angle", "high angle", "eye-level view", "overhead view",
               "profile view", "over-the-shoulder view", "dutch angle", "reverse angle")
_LENS_CUES = ("wide lens", "telephoto compression", "shallow depth of field",
              "deep focus", "handheld feel", "locked-off frame")
# Section labels the song analyzer and LLM plans use, by the band they imply.
_LOW_SECTIONS = ("intro", "build", "outro", "verse")
_HIGH_SECTIONS = ("drop", "chorus", "peak", "bridge")


def _energy_band_cues(cut: dict[str, Any]) -> tuple[str, ...]:
    """Cue list for one cut: the section label decides when it names a band, else energy.

    Cut plans carry ``section_label`` (music_video_service.compute_cut_plan); ``section``
    is read as a fallback for plans built elsewhere.
    """
    section = str(cut.get("section_label") or cut.get("section") or "").lower()
    if any(k in section for k in _HIGH_SECTIONS):
        return _HIGH_ENERGY_CUES
    if any(k in section for k in _LOW_SECTIONS):
        return _LOW_ENERGY_CUES
    try:
        energy = float(cut.get("energy", 0.5))
    except (TypeError, ValueError):
        energy = 0.5
    if energy < 0.4:
        return _LOW_ENERGY_CUES
    if energy > 0.7:
        return _HIGH_ENERGY_CUES
    return _MID_ENERGY_CUES


def _cue_candidates(band: tuple[str, ...], i: int, base: str):
    """Cue phrases for cut ``i`` in preference order: one band cue, then a band cue with
    a camera angle, then with an angle and a lens. Rotating by ``i`` spreads neighbouring
    cuts across the vocabulary."""
    low = (base or "").lower()
    n = len(band)
    rotated = [band[(i + off) % n] for off in range(n)]
    for cue in rotated:
        if cue not in low:
            yield cue
    for a in range(len(_ANGLE_CUES)):
        angle = _ANGLE_CUES[(i + a) % len(_ANGLE_CUES)]
        for cue in rotated:
            yield f"{cue}, {angle}"
    for a in range(len(_ANGLE_CUES)):
        angle = _ANGLE_CUES[(i + a) % len(_ANGLE_CUES)]
        for lens in _LENS_CUES:
            for cue in rotated:
                yield f"{cue}, {angle}, {lens}"


def _ensure_distinct_and_energy_aware(
    prompts: list[str], cut_plan: list[dict[str, Any]], style_prompt: str, *, max_stretch: float | None = None,
    keep_text: bool = False,
) -> list[str]:
    """P0 post-processing guard (story-arc plan): ensure per-cut prompts are textually distinct,
    carry an energy/section-appropriate visual cue, and consistently include the global style suffix.

    This is a cheap, deterministic safety net that runs after the LLM (primary or recovery).
    It never calls the model. On any internal error it returns the input unchanged (safe no-op).

    - Distinctness: strip the common style suffix and compare. Every cut whose text repeats an
      earlier cut's (as written or after cueing) gets a style-preserving cue drawn from its
      section label or, failing that, its energy band; the first occurrence stays as written.
    - Energy cue vocabulary: low energy (intro/build/outro, energy < 0.4) uses calmer/wider/
      slower/atmospheric language; mid energy (0.4-0.7) steadier, measured language; high energy
      (drop/chorus, energy > 0.7) tighter/dynamic/denser/contrasty language. A repeat that the
      band cue alone cannot separate also takes a camera angle, then a lens.
    - Style suffix: every entry ends with ", {style_prompt}" (the UI and i2v expect the global look).
    - max_stretch (optional): currently only for future-proofing / diagnostics; not required for the
      core distinctness logic.
    - keep_text: the prompts were written by a person (a template's shots), so a repeat keeps its
      text and takes the cue after it, even when the text shares most of its words with the style.

    Returns the (possibly lightly rewritten) list of ready-to-use prompts, in cut order.
    """
    if not prompts or not cut_plan or len(prompts) != len(cut_plan):
        return prompts

    # Strip the style suffix for comparison (the suffix is what makes many "look the same").
    style_suffix = f", {style_prompt}" if not style_prompt.startswith(",") else style_prompt
    style_core = style_suffix.lstrip(", ")

    def _key(text: str) -> str:
        return " ".join((text or "").lower().split())

    seen: set[str] = set()
    out: list[str] = []
    cued = 0
    for i, (orig, cut) in enumerate(zip(prompts, cut_plan)):
        base = (orig or "").strip()
        if base.endswith(style_suffix):
            base = base[: -len(style_suffix)].strip()

        if _key(base) in seen:
            # A base that is (mostly) the global style itself (LLM echo, or the plain-style
            # list from the no-usable director path) is replaced by the cue alone, so the
            # suffix below yields "cue, style" rather than "style, cue, style".
            bare = not base or (not keep_text and _is_mostly_style(base, style_prompt))
            for cue in _cue_candidates(_energy_band_cues(cut), i, "" if bare else base):
                candidate = cue if bare else f"{base.rstrip(', ')}, {cue}"
                if _key(candidate) not in seen:
                    base = candidate
                    cued += 1
                    break
        seen.add(_key(base))

        # Guarantee style suffix (some recovery paths or manual edits may have dropped it).
        if not base.endswith(style_core):
            base = f"{base.rstrip(', ')}{style_suffix}"
        out.append(base)

    if cued:
        log.info("director post-guard cued %d/%d repeated cuts", cued, len(out))

    return out
