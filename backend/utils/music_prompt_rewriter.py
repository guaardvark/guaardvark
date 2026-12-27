"""Natural-language → ACE-Step v1 tag-prompt rewriter.

ACE-Step 1.5 does not use this module. Its own 1.7B planner expands a
description (plugins/audio_foundry/backends/music_gen_acestep15.py). v1 is
tag-trained: it expects a comma-separated genre/instrument/mood
vocabulary, the way SD1.5 expects danbooru tags. Vague descriptors like
"professional" or "futuristic" without a genre anchor let the model fall to
its strongest training prior — frequently country/folk — even when the user
asks for piano and cello.

This module asks the local Ollama chat model to translate user prose into a
clean tag prompt. ACE-Step v1 has no negative conditioning, so no "avoid" list
is produced; RewriteResult.negative_prompt stays "" for API compatibility.
Instrumentals are handled by the "[instrumental]" lyrics marker the Audio
Foundry sends, not by tags. The rewriter runs on the main
backend (where Ollama lives), BEFORE we hit the audio_foundry plugin's
`/generate/music` endpoint — that endpoint will request VRAM via the
orchestrator and evict Ollama, so we have to get our LLM call in first
while it's still hot.

Returns None on any failure (Ollama down, model refused, JSON parse error)
so the caller can transparently fall back to the user's raw prompt.

While a render or training job holds the GPU the rewrite is answered the way a
chat turn is then (``render_time_chat.for_turn``): by the render-time model, on
the CPU unless it is already on the card, so the job keeps the memory it sized
itself for.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Optional, TypedDict

import requests

from backend.config import OLLAMA_BASE_URL
from backend.utils.ollama_resource_manager import request_options, think_payload
from backend.utils.llm_service import get_saved_active_model_name

logger = logging.getLogger(__name__)


class RewriteResult(TypedDict, total=False):
    style_prompt: str
    negative_prompt: str
    tags_used: list[str]
    # The render-time status line when a job on the GPU picked the model.
    status: Optional[str]


# A short, opinionated vocabulary lesson. The few-shot examples are the load-
# bearing part — they teach the model both the format (comma-separated tags)
# and the *kinds* of tags that work (genre + mood + instrument + tempo +
# production texture). Examples are drawn from common ACE-Step prompt patterns
# observed on the StepFun model card and in user demos.
_SYSTEM_PROMPT = """You are a music prompt translator for ACE-Step, a tag-based music generation model.

ACE-Step expects comma-separated tags, not natural language. Vague modifiers like "professional" or "futuristic" alone produce country/folk drift — every prompt MUST include at least one explicit GENRE anchor.

Tag vocabulary (use these as anchors):
- Genres: cinematic, ambient, synthwave, lo-fi, classical, orchestral, jazz, electronic, hip-hop, rock, folk, cyberpunk, drum and bass, trip-hop, post-rock, neoclassical, dark ambient
- Moods: dark, uplifting, melancholy, energetic, calm, epic, romantic, tense, ethereal, dreamy, hopeful, ominous
- Instruments: piano, cello, violin, synth pads, electric guitar, acoustic guitar, drums, strings, brass, choir, harp, glockenspiel, 808 bass, analog synth
- Tempo/feel: slow tempo, mid-tempo, fast tempo, driving rhythm, sparse, lush
- Production: reverb-heavy, dry mix, lo-fi texture, polished mix, vinyl crackle, sidechained

You MUST output a JSON object with exactly these keys:
- "style_prompt": comma-separated tags, 6-12 tags total, anchored by a genre
- "tags_used": JSON array listing each tag in style_prompt

Rules:
- Describe only what should be heard. Never write negative tags such as "no vocals" or "no drums": the model reads every tag as something to include.
- If the user names instruments (e.g. "piano, cello"), include them as tags.
- Translate vague mood words: "professional" → "polished mix"; "futuristic" → "synthwave" or "cinematic electronic"; "epic" → "epic, orchestral, lush strings"; "for working" or "for studying" → "calm, steady, minimal".
- Add a vocal tag (e.g. "female vocals") only when the user wants singing.
- If the user names something instead of describing a sound (a song, a theme tune, a film, show or game, an artist, an occasion) or asks for something ("music for a kid's birthday"), write the tags of the sound it means: its real genre and era, the instrument that carries the part people remember, its tempo feel and mood. Never output the name itself: ACE-Step knows sounds, not names.
- Never invent lyrics. Never add a genre the user didn't imply; a name implies the genre of the thing named.

Examples:

User: "futuristic professional piano cello"
Output: {"style_prompt": "cinematic, ambient electronic, piano, cello, slow tempo, ethereal pads, polished mix, reverb-heavy", "tags_used": ["cinematic", "ambient electronic", "piano", "cello", "slow tempo", "ethereal pads", "polished mix", "reverb-heavy"]}

User: "dark synth driving for a chase scene"
Output: {"style_prompt": "synthwave, dark, driving rhythm, analog synth, 808 bass, fast tempo, cinematic, tense", "tags_used": ["synthwave", "dark", "driving rhythm", "analog synth", "808 bass", "fast tempo", "cinematic", "tense"]}

User: "chill lofi study beats with rain"
Output: {"style_prompt": "lo-fi, hip-hop, mid-tempo, jazzy piano, vinyl crackle, sparse drums, dreamy, lo-fi texture", "tags_used": ["lo-fi", "hip-hop", "mid-tempo", "jazzy piano", "vinyl crackle", "sparse drums", "dreamy", "lo-fi texture"]}

User: "uplifting orchestral epic with choir"
Output: {"style_prompt": "orchestral, cinematic, epic, lush strings, brass, choir, uplifting, mid-tempo, hopeful", "tags_used": ["orchestral", "cinematic", "epic", "lush strings", "brass", "choir", "uplifting", "mid-tempo", "hopeful"]}

User: "something like the Pink Panther theme"
Output: {"style_prompt": "cool jazz, 1960s lounge, tenor saxophone, walking bass, brushed drums, muted brass stabs, sly, mid-tempo, dry mix", "tags_used": ["cool jazz", "1960s lounge", "tenor saxophone", "walking bass", "brushed drums", "muted brass stabs", "sly", "mid-tempo", "dry mix"]}

Output ONLY the JSON object, no commentary."""


# Conservative default model — falls back to whatever is installed if the
# saved active model is gone. We don't pin a specific model because the user
# may be running gemma4, llama3, or ministral, and any of them can
# do this rewrite competently.
_REWRITE_TIMEOUT_S = 30
# A model answering on the CPU beside a render loads from disk and writes far
# slower; this bounds a stall, it is not an expected wait.
_REWRITE_TIMEOUT_CPU_S = 120


def _render_time_turn(chat_model: str):
    """The render-time answer for a rewrite that starts now, or None as usual."""
    try:
        from backend.services import render_time_chat
        return render_time_chat.for_turn(chat_model)
    except Exception as e:  # noqa: BLE001 - without the probe the rewrite runs as before a render
        logger.debug("Render-time model lookup failed for the music rewrite: %s", e)
        return None


def rewrite_music_prompt(
    user_text: str,
    instrumental: bool = True,
    model: Optional[str] = None,
    guidance: Optional[str] = None,
    temperature: Optional[float] = None,
    seed: Optional[int] = None,
) -> Optional[RewriteResult]:
    """Rewrite natural-language music intent into ACE-Step tag prompts.

    Args:
        user_text: The user's free-form description (chips + free text joined).
        instrumental: True for no singing (the default). False asks the model
            for a vocal tag; the lyrics themselves come from the user.
        model: Override the Ollama model. None = the saved active model, or the
            render-time model while a job holds the GPU.
        guidance: An extra direction for this rewrite (the prompt wand's
            "Shorter", a typed instruction), given to the model with the text.
        temperature, seed: Sampling for this call; the prompt wand raises the
            temperature and varies the seed to get different takes.

    Returns:
        A RewriteResult dict on success, or None if anything went wrong —
        callers must handle None by falling back to the raw user prompt.
    """
    text = (user_text or "").strip()
    if not text:
        return None

    chosen_model = model or get_saved_active_model_name() or "gemma4:e4b"
    options = {
        "temperature": 0.3,  # Low — we want consistent tag output, not creative drift
    }
    if temperature is not None:
        options["temperature"] = float(temperature)
    if seed is not None:
        options["seed"] = int(seed)
    extra = {}
    timeout_s = _REWRITE_TIMEOUT_S
    status = None
    turn = None if model else _render_time_turn(chosen_model)
    if turn is not None:
        chosen_model = turn.model
        options.update(turn.options)
        if turn.num_ctx:
            options["num_ctx"] = int(turn.num_ctx)
        extra["keep_alive"] = turn.keep_alive
        status = turn.status
        if turn.on_cpu:
            timeout_s = _REWRITE_TIMEOUT_CPU_S

    user_msg = text
    if not instrumental:
        # The system prompt only adds a vocal tag when singing is wanted.
        user_msg = f"{text}\n\n[The user wants vocals: include a vocal tag.]"
    if guidance and guidance.strip():
        user_msg = f"{user_msg}\n\n[Direction for this rewrite: {guidance.strip()}]"

    payload = {
        "model": chosen_model,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        # Ollama's native JSON mode — guarantees the response.message.content
        # is parseable JSON without us having to strip ```json fences.
        "format": "json",
        "stream": False,
        "options": request_options(chosen_model, **options),
        **extra,
        **think_payload(chosen_model),
    }

    try:
        resp = requests.post(
            f"{OLLAMA_BASE_URL}/api/chat",
            json=payload,
            timeout=timeout_s,
        )
        resp.raise_for_status()
    except (requests.ConnectionError, requests.Timeout) as e:
        logger.warning("Music prompt rewrite — Ollama unreachable: %s", e)
        return None
    except requests.HTTPError as e:
        logger.warning("Music prompt rewrite — Ollama returned %s: %s", resp.status_code, e)
        return None

    try:
        body = resp.json()
        content = body["message"]["content"]
    except (ValueError, KeyError) as e:
        logger.warning("Music prompt rewrite — bad response shape: %s", e)
        return None

    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as e:
        # Some models wrap the object in ```json fences even in Ollama's JSON mode;
        # without this the whole rewrite fell back to the raw prompt.
        block = re.search(r"\{.*\}", content or "", re.S)
        try:
            parsed = json.loads(block.group(0)) if block else None
        except json.JSONDecodeError:
            parsed = None
        if not isinstance(parsed, dict):
            logger.warning("Music prompt rewrite — model didn't return valid JSON: %s; content=%r", e, content[:200])
            return None

    style_prompt = (parsed.get("style_prompt") or "").strip()
    tags_used = parsed.get("tags_used") or []

    if not style_prompt:
        logger.warning("Music prompt rewrite — empty style_prompt; refusing to return")
        return None

    if not isinstance(tags_used, list):
        # Be tolerant — if the model returned a string, split it ourselves.
        tags_used = [t.strip() for t in str(tags_used).split(",") if t.strip()]

    logger.info(
        "Music prompt rewrite — model=%s, style=%r%s",
        chosen_model, style_prompt[:80], f"; {status}" if status else "",
    )

    return RewriteResult(
        style_prompt=style_prompt,
        negative_prompt="",
        tags_used=[str(t) for t in tags_used],
        status=status,
    )
