"""Polish an ACE-Step 1.5 song request.

A style that describes a sound, and the sung words, go to the model exactly as typed.
What the polisher fills in is what the model would otherwise guess: tempo, key, meter,
sung language and length, plus shorter section tags and the timing sketch. Every value
it sets is returned with where it came from, and a value the person set always wins.

A style that names something instead (a known piece, a film, an artist, an occasion) or
gives an instruction is a request the music model cannot read: it knows sounds, not
names. For those the chat model writes the sound asked for, returned as ``caption`` for
the person to read and edit before it is sent in place of the style.

Measured on 2026-11-02 (one blues song, 17 sung lines, five seeds each):
  * ACE-Step's own planner rewrote the same description to 130, 71 and 79 bpm and once
    to a male singer, so it is not used here.
  * A tempo, key and meter given to the model held (52 bpm measured 52.7 on every seed).
  * With all of them set, the timing sketch sang 14.4 of 17 lines on average against
    11.6 without it, and changed none of them.
  * Takes that sang every line used about 1.75 bars per line (42 and 52 bpm); a longer
    song only stretches the lines, so the length is sized to the lyric.
The judgement calls (tempo, key and meter for a description) are made by the local chat
model at temperature 0 with a fixed seed, so the same request polishes the same way.
"""
from __future__ import annotations

import json
import logging
import math
import re
from typing import Any, Dict, List, Optional

import requests

from backend.config import OLLAMA_BASE_URL
from backend.utils.llm_service import get_saved_active_model_name
from backend.utils.ollama_resource_manager import request_options, think_payload
from plugins.audio_foundry.backends.music_prompt_facts import (
    LANGUAGE_CODES,
    canonical_key,
    canonical_language,
    canonical_meter,
    extract_music_facts,
)

logger = logging.getLogger(__name__)

BARS_PER_LINE = 1.75
ENDING_SECONDS = 12
MIN_SECONDS, MAX_SECONDS = 30, 240
# The answer took 34-41 s on a 12B chat model sharing the card with ACE-Step
# (2026-12-26); at 60 s two of eight requests were cut off.
_TIMEOUT_S = 150
# The caption shares ACE-Step's 256-token text window with the tempo, key and meter,
# which come last and drop off silently past roughly 900 characters.
MAX_CAPTION_CHARS = 500

_TAG_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")

_SYSTEM_PROMPT = """You set up a song for a music model. You never change the person's lyrics.
Given a style and the section tags of a lyric, choose what a well-informed session musician would choose.

Return JSON with exactly these keys:
- "about": when the style names or asks for something, one or two sentences of what you know about it as music:
  who or what plays the part people remember, on which instrument, how fast, in which key, from which era.
  An empty string when the style already describes a sound.
- "caption": see Caption below. An empty string when the style already describes a sound.
- "bpm": whole number, 30-300.
- "key": a note and major or minor, e.g. "C minor", "F# major", "Bb minor".
- "meter": one of "4/4", "3/4", "6/8", "2/4".
- "language": two-letter code of the language the lyrics are written in ("en", "es", ...); if there are no lyrics, the description's language, else "en".
- "tags": an object mapping each tag number given to a short tag.

Caption: the music model knows sounds, not names, titles or requests. Read the style first.
If it only describes a sound (genres, instruments, moods, tempo and production words), "caption" is "".
If it names or points at anything (a song, a theme tune, a film, show or game, an artist, band or composer, a
place, an event or occasion) or asks for something ("a song for my daughter's birthday", "make it sound like..."),
write the sound it calls for in "caption": 1 to 3 plain sentences, under 400 characters, the way a producer
describes a finished recording: genre and era, the lead and supporting instruments and what they play, the rhythm
and tempo feel, the mood, the production sound, and the kind of voice. Say it is instrumental only when Voice says so.
Build it from "about": the real instrumentation of the thing named, its signature figure and its feel, not a
generic guess at the genre. Name the instrument that carries the part people remember.
Keep every sound the person asked for alongside it (an added instrument, a mood, a voice, a language).
Never put the name of an artist, band, composer, title, film or character in the caption; describe the sound.
When you write a caption, the bpm, key and meter are the ones that fit it (the named piece's own, when you know them).

Tempo: very slow or crawling 40-55; slow ballad 56-75; mid-tempo 76-105; upbeat 106-130; fast 131-170; very fast 171+.
Without a tempo word, use the genre's usual tempo (slow blues 50-65, reggae 70-90, hip-hop 85-100, house 120-128, punk 160-200).
Key: minor for sad, dark, desperate, tense or haunting; major for happy, bright, hopeful or triumphant.
Prefer keys the genre's lead instrument favours: guitar E, A, D, G; piano, horns and soul C, F, Bb, Eb.
Meter: 4/4 unless the style says otherwise: waltz 3/4; a rolling slow blues, doo-wop or shuffle ballad may be 6/8; march 2/4.
Tags: keep the section name and add at most a dash and one or two words on how to perform it,
e.g. "[Chorus: Voice breaks with emotion]" -> "[Chorus - emotional]", "[Guitar Solo: slow, weeping, raw]" -> "[Guitar Solo]".
A tag that is already short stays as it is.
Output only the JSON object."""


def _section_tags(lyrics: str) -> List[str]:
    return [m.group(0).strip() for line in lyrics.splitlines() if (m := _TAG_RE.match(line))]


def _short_tag(original: str, proposed: Any) -> str:
    """The polisher's tag when it starts with the same section name and is short;
    otherwise the section name alone. A tag that is already short is kept."""
    inner = _TAG_RE.match(original).group(1).strip()
    if ":" not in inner and len(inner.split()) <= 3:
        return original
    if ":" in inner:
        plain = "[" + " ".join(inner.split(":", 1)[0].split()[:3]) + "]"
    else:
        plain = "[" + " ".join(re.split(r"\s*[,(\-–—]\s*", inner, maxsplit=1)[0].split()[:2]) + "]"
    m = _TAG_RE.match(str(proposed or "").strip())
    if not m:
        return plain
    text = m.group(1).strip()
    name = re.split(r"\s*[-–—]\s*", text, maxsplit=1)[0].strip().lower()
    if not name or ":" in text or len(text.split()) > 5 or not inner.lower().startswith(name):
        return plain
    return f"[{text}]"


def clean_caption(caption: Any, style: str) -> str:
    """The model's caption as one paragraph within MAX_CAPTION_CHARS, or "" when it
    is not usable text or only repeats the style."""
    if not isinstance(caption, str):
        return ""
    text = re.sub(r"^\s*(caption|style)\s*:\s*", "", caption, flags=re.I)
    text = re.sub(r"[*_#`]", "", text)
    text = " ".join(text.split()).strip("\"'“”‘’ ")
    if len(text) > MAX_CAPTION_CHARS:
        cut = text[:MAX_CAPTION_CHARS]
        end = max(cut.rfind(". "), cut.rfind("; "))
        text = cut[: end + 1] if end > MAX_CAPTION_CHARS // 3 else cut[: cut.rfind(" ")].rstrip(" ,;") + "."
    same = lambda t: re.sub(r"\W+", " ", t).strip().lower()  # noqa: E731
    return "" if same(text) == same(style) else text


def sung_line_count(lyrics: str) -> int:
    return sum(1 for line in (lyrics or "").splitlines() if line.strip() and not _TAG_RE.match(line))


def song_seconds(lines: int, bpm: int) -> int:
    """Length that fits ``lines`` sung lines at ``bpm`` in 4/4, rounded up to 10 s."""
    seconds = lines * BARS_PER_LINE * 240.0 / bpm + ENDING_SECONDS
    return int(min(MAX_SECONDS, max(MIN_SECONDS, math.ceil(seconds / 10.0) * 10)))


def _ask_model(style: str, tags: List[str], lyrics: str, model: str,
               instrumental: bool = False) -> Optional[Dict[str, Any]]:
    numbered = "\n".join(f"{i}: {t}" for i, t in enumerate(tags)) or "(none)"
    sample = "\n".join(l for l in lyrics.splitlines() if l.strip() and not _TAG_RE.match(l))[:600]
    voice = "instrumental, no voice" if instrumental else ("sung, with the lyrics below" if sample else "not said")
    user = (f"Style:\n{style}\n\nVoice: {voice}\n\nTags:\n{numbered}\n\n"
            f"First lyric lines:\n{sample or '(none)'}")
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": _SYSTEM_PROMPT}, {"role": "user", "content": user}],
        "format": "json",
        "stream": False,
        "options": request_options(model, temperature=0, seed=7, top_k=1),
        **think_payload(model),
    }
    try:
        resp = requests.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload, timeout=_TIMEOUT_S)
        resp.raise_for_status()
        content = resp.json()["message"]["content"]
    except (requests.RequestException, ValueError, KeyError) as e:
        logger.warning("Song polish: chat model unavailable: %s", e)
        return None
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        block = re.search(r"\{.*\}", content or "", re.S)
        try:
            parsed = json.loads(block.group(0)) if block else None
        except json.JSONDecodeError:
            parsed = None
    return parsed if isinstance(parsed, dict) else None


def polish_song(style: str, lyrics: str = "", instrumental: bool = False,
                given: Optional[Dict[str, Any]] = None, model: Optional[str] = None) -> Dict[str, Any]:
    """Settings for a song, with the words left as typed.

    ``given`` holds values the person set (bpm, keyscale, timesignature, vocal_language,
    duration_s); they are returned unchanged. Without the chat model, only the parts that
    need no judgement are filled and ``fallback`` says why.
    """
    given = {k: v for k, v in (given or {}).items() if v not in (None, "")}
    style = (style or "").strip()
    lyrics = lyrics or ""
    sings = bool(lyrics.strip()) and not instrumental
    facts = extract_music_facts(style)
    chosen = model or get_saved_active_model_name() or "gemma4:e4b"
    tags = _section_tags(lyrics) if sings else []
    answer = _ask_model(style, tags, lyrics if sings else "", chosen, instrumental=instrumental) or {}

    fields: Dict[str, Any] = {}
    set_by: Dict[str, str] = {}
    caption = clean_caption(answer.get("caption"), style)

    def put(key: str, value: Any, source: str) -> None:
        if value not in (None, ""):
            fields[key], set_by[key] = value, source

    for key, fact, parse, raw in (
        ("bpm", "bpm", lambda v: int(v) if 30 <= int(v) <= 300 else None, answer.get("bpm")),
        ("keyscale", "keyscale", lambda v: canonical_key(str(v), exact=True) or None, answer.get("key")),
        ("timesignature", "timesignature", lambda v: canonical_meter(str(v), exact=True) or None, answer.get("meter")),
    ):
        if key in given:
            put(key, given[key], "you")
        elif fact in facts:
            put(key, facts[fact], "description")
        else:
            try:
                put(key, parse(raw), "polisher")
            except (TypeError, ValueError):
                pass

    if sings:
        language = given.get("vocal_language")
        if language:
            put("vocal_language", language, "you")
        elif facts.get("vocal_language"):
            put("vocal_language", facts["vocal_language"], "description")
        else:
            code = str(answer.get("language") or "").strip().lower()
            code = code if code in LANGUAGE_CODES else canonical_language(code, exact=True)
            put("vocal_language", code or "en", "polisher" if code else "default")

    if "duration_s" in given:
        put("duration_s", given["duration_s"], "you")
    elif sings and fields.get("bpm"):
        put("duration_s", song_seconds(sung_line_count(lyrics), int(fields["bpm"])), "lyrics length")

    proposals = answer.get("tags")
    if isinstance(proposals, list):
        proposals = {str(i): v for i, v in enumerate(proposals)}
    if not isinstance(proposals, dict):
        proposals = {}
    tag_changes = []
    polished_lyrics = lyrics
    if tags:
        lines = lyrics.splitlines()
        index = 0
        for i, line in enumerate(lines):
            if _TAG_RE.match(line):
                new = _short_tag(line.strip(), proposals.get(str(index)))
                if new != line.strip():
                    tag_changes.append([line.strip(), new])
                    lines[i] = new
                index += 1
        polished_lyrics = "\n".join(lines)

    notes = []
    if sings and fields.get("bpm") and "duration_s" not in given:
        needed = sung_line_count(lyrics) * BARS_PER_LINE * 240.0 / int(fields["bpm"]) + ENDING_SECONDS
        if needed > MAX_SECONDS:
            notes.append("too_long")

    result: Dict[str, Any] = {
        "fields": {**fields, "audio_sketch": sings},
        "set_by": {**set_by, **({"audio_sketch": "polisher"} if sings else {})},
        "lyrics": polished_lyrics if sings else "",
        # The sound the style asks for, when it named something or gave an
        # instruction; "" when the style goes to the model as typed.
        "caption": caption,
        "tag_changes": tag_changes,
        "notes": notes,
        "model": chosen,
    }
    if not answer:
        result.update({"fallback": True, "reason": "chat_model_unavailable"})
    return result
