"""Write a song from a plain-language description: a title, a style caption and lyrics.

The local chat model writes; this module holds it to what ACE-Step 1.5 sings well
(measured, see song_polisher.py and the Audio Foundry notes):
  * the style reads best as 1-3 sentences of prose in ACE-Step's caption register
    (genre, instruments, vocal, mood, production), not a comma tag list, and short
    enough (<= 500 chars) that tempo and key are not cut from the text encoder;
  * the lyrics hold only sung words and short section tags; anything else outside
    brackets gets sung, and long bracket hints sometimes do;
  * one phrase per line: a sentence split over two lines tends to be skipped.

Each answer is checked. On a problem the model is asked once more, told what was
wrong, and whatever is still off is then cleaned up here. ``notes`` says what happened.
Calls only the local Ollama server; a creative call uses temperature 0.8 with a seed.
A new seed writes a new take. The same seed and request come back close but not
always identical (2026-12-02, gemma4:12b partly on CPU: same title, style and first
18 lines, then the endings differed), so a seed recalls a take, it does not pin it.
"""
from __future__ import annotations

import json
import logging
import random
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import requests

from backend.config import OLLAMA_BASE_URL
from backend.services.song_polisher import _TAG_RE, _short_tag, sung_line_count
from backend.utils.llm_service import get_saved_active_model_name
from backend.utils.ollama_resource_manager import request_options, think_payload
from plugins.audio_foundry.backends.music_prompt_facts import (
    LANGUAGE_CODES,
    canonical_language,
    extract_music_facts,
)

logger = logging.getLogger(__name__)

_TIMEOUT_S = 120
TEMPERATURE = 0.8
MAX_STYLE_CHARS = 500
MAX_TITLE_WORDS = 6
MAX_LINE_WORDS = 12
MAX_TAG_WORDS = 3
MIN_SUNG_LINES, MAX_SUNG_LINES = 8, 32
MAX_STRUCTURE = 16

# Subjects and names models reach for by default. Kept out of anything people may
# see unless the person's own request brings them in. Each entry is one subject;
# its pattern covers plurals and the common non-English words for it.
_AI_DEFAULTS: Tuple[Tuple[str, str], ...] = (
    ("Elias", r"elias"), ("Elara", r"elara"), ("Mara", r"mara"), ("Thorne", r"thorne"),
    ("Lyra", r"lyra"), ("Kael", r"kael"), ("Seraphina", r"seraphina"), ("Acme", r"acme"),
    ("fox", r"fox(?:es)?|vixens?|zorros?|renards?|f[uü]chse?"),
    ("lighthouse", r"lighthouses?|lighthouse[- ]?keepers?|faros?|fareros?|phares?|leucht[tü]rme?"),
    ("dragon", r"dragons?|drag[oó]n(?:es)?|drachen?"),
    ("koi", r"koi"),
    ("paper boat", r"paper (?:boats?|ships?)|barcos? de papel"),
    ("paper airplane", r"paper (?:air)?planes?|paper aeroplanes?|aviones? de papel"),
    ("cozy cabin", r"(?:cozy|cosy) cabins?"),
    ("greenhouse", r"greenhouses?|invernaderos?"),
)
_AI_DEFAULT_RES = [(name, re.compile(rf"(?<!\w)(?:{pat})(?!\w)", re.I)) for name, pat in _AI_DEFAULTS]

# Section words a model writes as labels, in English and the languages it most often
# answers in; tags go to ACE-Step in English, the form it was trained on.
_SECTION_NAMES = {
    "intro": "Intro", "verse": "Verse", "pre-chorus": "Pre-Chorus", "prechorus": "Pre-Chorus",
    "pre chorus": "Pre-Chorus", "chorus": "Chorus", "post-chorus": "Post-Chorus",
    "hook": "Hook", "refrain": "Chorus", "bridge": "Bridge", "outro": "Outro",
    "interlude": "Interlude", "breakdown": "Breakdown", "solo": "Solo",
    "guitar solo": "Guitar Solo", "instrumental": "Instrumental", "drop": "Drop",
    "build": "Build", "build-up": "Build", "coda": "Outro", "final chorus": "Final Chorus",
    "estrofa": "Verse", "verso": "Verse", "coro": "Chorus", "estribillo": "Chorus",
    "pre-coro": "Pre-Chorus", "precoro": "Pre-Chorus", "puente": "Bridge", "final": "Outro",
    "couplet": "Verse", "pont": "Bridge", "refrão": "Chorus", "ponte": "Bridge",
    "strophe": "Verse", "ritornello": "Chorus", "strofa": "Verse",
}
_SECTION_ALT = "|".join(sorted((re.escape(k) for k in _SECTION_NAMES), key=len, reverse=True))
_LABEL_RE = re.compile(
    rf"^[\[(]?\s*({_SECTION_ALT})(?:\s+(\d{{1,2}}|[ivx]{{1,4}}))?\s*[\])]?\s*(?::\s*(.*))?$", re.I)
_TAG_THEN_TEXT_RE = re.compile(r"^\s*(\[[^\]]{1,40}\])\s*(\S.*)$")

# Words that mark a parenthesis as a direction to the band, not something sung.
_DIRECTION_RE = re.compile(
    r"\b(solo|instrumental|repeat|x\s?\d|\d\s?x|fade|fades|spoken|whisper\w*|softly|slowly|guitar|"
    r"drums?|beat|music|pause|chorus|verse|bridge|harmon\w*|tempo|key change|crescendo|"
    r"riff|strings|piano|synth\w*|bass|outro|intro|ad[- ]lib\w*|backing|vocals?|sings?|sung)\b", re.I)
_PAREN_RE = re.compile(r"\(([^()]*)\)")
_INLINE_BRACKET_RE = re.compile(r"\s*\[[^\]]*\]\s*")
_MARKDOWN_LEAD_RE = re.compile(r"^\s*(?:#{1,6}\s+|>\s*|[-*•·]\s+|\d{1,2}[.)]\s+)")
_QUOTES = "\"'“”‘’«»„`"
_META_LINE_RE = re.compile(r"^\s*(title|style|lyrics|song|language|notes?|tempo|key|bpm)\s*:", re.I)

# A reference to a real recording: "in the style of X", "reminiscent of X", "à la X"...
# The whole clause goes, so the sentence around it still reads.
_REFERENCE_RE = re.compile(
    r"[,;]?\s*\b(?i:in the (?:style|vein|spirit|manner|tradition) of|reminiscent of|inspired by|"
    r"influenced by|a la|à la|evoking|evokes|channell?ing|channell?s|think|similar to|"
    r"like|recalls?|echoing|echoes of|nods? to)\s+(?:early |late |classic |the )?"
    r"(?:[\"“«][^\"”»]{1,60}[\"”»]|[A-Z])"
    r"(?:(?!\s(?:with|over|featuring|and an?|under|behind)\s)[^,;.!?]|(?<=\b[A-Z])\.)*")
_QUOTED_RE = re.compile(r"[\"“«][^\"”»]{1,60}[\"”»]")
_VOCAL_RE = re.compile(
    r"\b(vocals?|voice[ds]?|singer|singing|sung|sings|vocalist|choir|crooner|crooning|rapp\w*|"
    r"falsetto|baritone|tenor|soprano|alto|harmon\w*|voz|cantante|voix|chant)\b", re.I)

_SYSTEM_PROMPT = """You write original songs for a music model. Return one JSON object with exactly these keys:
"title", "style", "lyrics", "language".

"title": 1 to 6 words, no quotation marks.

"style": 1 to 3 sentences of plain prose, under 450 characters, written the way a producer describes a finished
recording: the genre and era, the main instruments, the lead vocal (sex, character, delivery), the mood, and the
production sound. Prose sentences, never a comma-separated list of tags. Never name a real artist, band, album or
song, even when the person names one: describe the sound instead.

"lyrics": only the words to be sung, in the requested language, plus short section tags.
- Each section starts with a tag on its own line: [Intro], [Verse 1], [Pre-Chorus], [Chorus], [Verse 2], [Bridge],
  [Outro]. A tag holds only the section name, at most three words. Nothing else goes in square brackets.
- An instrumental section ([Intro], [Guitar Solo], [Interlude]) is the tag alone, with no lines under it.
- One phrase or sentence per line, at most 10 words. Never split one sentence across two lines.
- No stage directions, performance notes, speaker names, numbering, markdown, quotation marks or "x2".
  Write every repeat out in full; when the chorus returns, repeat its words.
- A blank line between sections.
- For a 2-3 minute song: 12 to 24 sung lines in all; a verse or chorus 4 lines, a bridge 2 to 4.
- Concrete, fresh images taken from the person's subject. Rhyme or near-rhyme where it sounds natural.

"language": the two-letter code of the language the lyrics are sung in ("en", "es", "fr", ...).

Never use the names Elias, Elara, Mara, Thorne, Lyra, Kael or Seraphina, and do not bring in foxes, lighthouses or
their keepers, dragons, koi, paper boats or paper airplanes, cozy cabins or greenhouses unless the person asked for
them. Output only the JSON object."""

_INSTRUMENTAL_NOTE = """This is an instrumental: "lyrics" must be an empty string, and the style must say it is
instrumental with no vocals (name the lead instrument instead of a voice)."""

_REWRITE_NOTE = """The person wrote the lyrics below. Keep each of their lines word for word wherever it already
follows the rules; change only what breaks them. Put their lines in fitting sections, fix or add the section tags,
and write the missing sections around them in the same voice and language."""


# ---------------------------------------------------------------- small helpers

def _words(text: str) -> List[str]:
    return [w for w in re.split(r"\s+", text.strip()) if w]


def _norm_line(text: str) -> str:
    return re.sub(r"[^\w\s]", "", (text or "").lower()).strip()


def _strip_quotes(text: str) -> str:
    text = text.strip()
    while len(text) >= 2 and text[0] in _QUOTES and text[-1] in _QUOTES:
        text = text[1:-1].strip()
    return text.strip(_QUOTES).strip() if text and (text[0] in "\"“«`" or text[-1] in "\"”»`") else text


def _section_key(tag_or_name: str) -> str:
    """Comparable section name: "[Verse 2 - soft]" and "verse" -> "verse"."""
    inner = (tag_or_name or "").strip().strip("[]")
    inner = re.split(r"\s+[-–—]\s+|\s*[:(]\s*", inner, maxsplit=1)[0]
    inner = re.sub(r"\b(\d+|[ivx]{1,4})$", "", inner.strip(), flags=re.I)
    inner = re.sub(r"[\s_-]+", " ", inner.lower()).strip()
    return _SECTION_NAMES.get(inner, inner).lower().replace("-", " ")


def _tag_from_label(name: str, number: Optional[str]) -> str:
    base = _SECTION_NAMES.get(re.sub(r"\s+", " ", name.lower()), name.title())
    return f"[{base} {number}]" if number else f"[{base}]"


def ai_default_subjects(text: str, allowed_in: str = "") -> List[str]:
    """AI-default names and subjects in ``text`` that ``allowed_in`` (the person's own
    request) does not mention."""
    return [name for name, rx in _AI_DEFAULT_RES if rx.search(text or "") and not rx.search(allowed_in or "")]


def _parse_json(content: str) -> Optional[Dict[str, Any]]:
    try:
        parsed = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        block = re.search(r"\{.*\}", content or "", re.S)
        try:
            parsed = json.loads(block.group(0)) if block else None
        except json.JSONDecodeError:
            parsed = None
    return parsed if isinstance(parsed, dict) else None


def _as_text(value: Any) -> str:
    if isinstance(value, list):
        return "\n".join(str(v) for v in value)
    return "" if value is None else str(value)


# ---------------------------------------------------------------- cleanup

def clean_title(title: str) -> str:
    title = re.sub(r"^\s*(title|título|titre)\s*:\s*", "", str(title or ""), flags=re.I)
    title = re.sub(r"[*_#`]", "", title).strip()
    title = _strip_quotes(title).strip(" .,:;!-–—")
    title = " ".join(_words(title)[:MAX_TITLE_WORDS])
    return title.strip(" .,:;-–—")


def clean_style(style: str) -> Tuple[str, List[str]]:
    """Style prose without artist or title references, markdown or a label, within
    MAX_STYLE_CHARS. Returns the style and what was changed."""
    changed: List[str] = []
    text = re.sub(r"^\s*(style|caption)\s*:\s*", "", str(style or ""), flags=re.I)
    text = re.sub(r"[*_#`]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = _strip_quotes(text)
    without = _REFERENCE_RE.sub("", text)
    without = _QUOTED_RE.sub("", without)
    if without != text:
        changed.append("Removed a reference to a real artist or song from the style.")
        text = re.sub(r"\s+([,.;])", r"\1", re.sub(r"\s{2,}", " ", without))
        text = re.sub(r"([.,;])(?:\s*[.,;])+", r"\1", text).strip(" ,;")
    if len(text) > MAX_STYLE_CHARS:
        cut = text[:MAX_STYLE_CHARS]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("; "))
        text = cut[: end + 1] if end > MAX_STYLE_CHARS // 3 else cut[: cut.rfind(" ")].rstrip(" ,;") + "."
        changed.append(f"Shortened the style to {MAX_STYLE_CHARS} characters.")
    if text and text[-1] not in ".!?":
        text += "."
    return text, changed


def _split_long(line: str) -> List[str]:
    """A line over MAX_LINE_WORDS split at the punctuation or conjunction nearest
    its middle, so each half is still a phrase; [line] when there is no such place."""
    words = _words(line)
    if len(words) <= MAX_LINE_WORDS:
        return [line]
    mid = len(words) / 2
    cuts = []
    for i in range(3, len(words) - 2):
        if re.search(r"[,;:—–-]$", words[i - 1]):
            cuts.append((abs(i - mid), i))
        elif words[i].lower() in ("and", "but", "so", "when", "while", "y", "pero", "que", "et", "mais"):
            cuts.append((abs(i - mid) + 0.5, i))
    if not cuts:
        return [line]
    i = min(cuts)[1]
    first = " ".join(words[:i]).rstrip(",;:—–- ")
    return [first] + _split_long(" ".join(words[i:]))


def clean_lyrics(lyrics: str) -> Tuple[str, List[str]]:
    """Lyrics holding only sung lines and short section tags. Returns the lyrics and
    what was changed."""
    changed: set = set()
    out: List[str] = []
    text = re.sub(r"```\w*", "", str(lyrics or "")).replace("\r\n", "\n").replace("\\n", "\n")

    def add_tag(tag: str) -> None:
        if out and out[-1] != "":
            out.append("")
        out.append(tag)

    for raw in text.split("\n"):
        line = raw.strip()
        if not line:
            if out and out[-1] != "":
                out.append("")
            continue
        line = _MARKDOWN_LEAD_RE.sub("", line)
        line = re.sub(r"\*\*|__|[*`]", "", line).strip()
        if line != raw.strip():
            changed.add("Removed markdown or numbering from the lyrics.")
        if _META_LINE_RE.match(line) or (line.endswith(":") and not _LABEL_RE.match(line)):
            changed.add("Removed a label line that would have been sung.")
            continue
        label = _LABEL_RE.match(line)
        if label and not _TAG_RE.match(line):
            add_tag(_tag_from_label(label.group(1), label.group(2)))
            changed.add('Turned section labels such as "Verse 1:" into tags.')
            rest = (label.group(3) or "").strip()
            if not rest:
                continue
            line = rest
        both = _TAG_THEN_TEXT_RE.match(line)
        if both:
            add_tag(both.group(1))
            line = both.group(2).strip()
        if _TAG_RE.match(line):
            tag = _short_tag(line, None)
            label = _LABEL_RE.match(tag)
            if label and label.group(1).lower() in _SECTION_NAMES:
                tag = _tag_from_label(label.group(1), label.group(2))
            if len(_words(tag.strip("[]"))) > MAX_TAG_WORDS:
                tag = "[" + " ".join(_words(tag.strip("[]"))[:MAX_TAG_WORDS]) + "]"
            if tag != line:
                changed.add("Shortened long section tags.")
            add_tag(tag)
            continue
        # A whole-line direction: a solo becomes a tag, anything else is dropped.
        whole = re.fullmatch(r"\(([^()]*)\)", line)
        if whole and _DIRECTION_RE.search(whole.group(1)):
            inner = whole.group(1).strip()
            if re.search(r"\b(solo|instrumental|interlude|break)\b", inner, re.I) and len(_words(inner)) <= 3:
                add_tag("[" + inner.title() + "]")
            changed.add("Removed stage directions from the lyrics.")
            continue

        def paren(m: "re.Match[str]") -> str:
            inner = m.group(1).strip()
            if _DIRECTION_RE.search(inner) or len(_words(inner)) > 4 or not inner:
                changed.add("Removed stage directions from the lyrics.")
                return " "
            return m.group(0)

        cleaned = _PAREN_RE.sub(paren, line)
        cleaned = _INLINE_BRACKET_RE.sub(" ", cleaned)
        cleaned = re.sub(r"\s*(?:[x×]\s?\d|\d\s?[x×])\s*$", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s+", " ", _strip_quotes(cleaned)).strip()
        if cleaned != line:
            changed.add("Removed text that would have been sung by mistake.")
        if not cleaned or not re.search(r"\w", cleaned):
            continue
        parts = _split_long(cleaned)
        if len(parts) > 1:
            changed.add(f"Split lines over {MAX_LINE_WORDS} words at a natural break.")
        out.extend(parts)

    while out and out[-1] == "":
        out.pop()
    while out and out[0] == "":
        out.pop(0)
    collapsed: List[str] = []
    for line in out:
        if line == "" and collapsed and collapsed[-1] == "":
            continue
        collapsed.append(line)
    if collapsed and not any(_TAG_RE.match(l) for l in collapsed):
        collapsed.insert(0, "[Verse 1]")
        changed.add("Added a [Verse 1] tag to lyrics that had none.")
    return "\n".join(collapsed), sorted(changed)


# ---------------------------------------------------------------- checks

def find_problems(answer: Dict[str, Any], *, instrumental: bool, structure: List[str],
                  person_text: str, person_lines: List[str]) -> List[str]:
    """What is wrong with a written song, worded for the model to fix."""
    problems: List[str] = []
    title = _as_text(answer.get("title")).strip()
    style = _as_text(answer.get("style")).strip()
    lyrics = _as_text(answer.get("lyrics"))

    if not title:
        problems.append("The title is missing.")
    elif len(_words(clean_title(title))) > MAX_TITLE_WORDS or len(_words(title)) > MAX_TITLE_WORDS:
        problems.append(f"The title has more than {MAX_TITLE_WORDS} words.")

    if not style:
        problems.append("The style is missing.")
    else:
        if len(style) > MAX_STYLE_CHARS:
            problems.append(f"The style is {len(style)} characters; keep it under 450.")
        parts = [p for p in re.split(r"[,;]", style) if p.strip()]
        if len(parts) >= 5 and sum(len(_words(p)) for p in parts) / len(parts) <= 2.5:
            problems.append("The style is a comma list of tags; write it as 1-3 prose sentences.")
        if _REFERENCE_RE.search(style) or _QUOTED_RE.search(style):
            problems.append("The style names a real artist, band or song; describe the sound instead.")
        if not instrumental and not _VOCAL_RE.search(style):
            problems.append("The style does not describe the lead vocal.")
        if instrumental and not re.search(r"instrumental|no vocals|without vocals", style, re.I):
            problems.append("The style must say the piece is instrumental with no vocals.")

    if instrumental:
        if lyrics.strip():
            problems.append('This is an instrumental: "lyrics" must be an empty string.')
    else:
        lines = [l.strip() for l in lyrics.splitlines() if l.strip()]
        tags = [l for l in lines if _TAG_RE.match(l)]
        sung = [l for l in lines if not _TAG_RE.match(l)]
        if not sung:
            problems.append("The lyrics are missing.")
        else:
            if not tags:
                problems.append("The lyrics have no section tags such as [Verse 1] and [Chorus].")
            long_tags = [t for t in tags if ":" in t or len(_words(t.strip("[]"))) > MAX_TAG_WORDS]
            if long_tags:
                problems.append(f"These tags are too long; use only the section name: {', '.join(long_tags[:3])}.")
            long_lines = [l for l in sung if len(_words(l)) > MAX_LINE_WORDS]
            if long_lines:
                problems.append(f"These lines have more than {MAX_LINE_WORDS} words; make each line one short "
                                f"phrase: {' | '.join(long_lines[:3])}")
            # A whole-line direction such as "(Slide guitar)" is not listed: clean_lyrics
            # drops it or turns a solo into a tag, which is all a retry would do.
            junk = [l for l in sung if _LABEL_RE.match(l) or _META_LINE_RE.match(l)
                    or re.match(r"^\s*(?:[-*•#>]|\d{1,2}[.)])\s", l)]
            if junk:
                problems.append("Some lines are labels, directions or list markers, which would be sung: "
                                + " | ".join(junk[:3]))
            if structure:
                wanted = [_section_key(s) for s in structure]
                got = [_section_key(t) for t in tags]
                if got != wanted:
                    problems.append("Follow this section order exactly, one tag per section: "
                                    + " ".join(f"[{s}]" for s in structure) + ".")
            else:
                keys = [_section_key(t) for t in tags]
                if keys.count("intro") > 1 or keys.count("outro") > 1 or (
                        "outro" in keys and keys.index("outro") != len(keys) - 1):
                    problems.append("Use [Intro] at most once at the start and [Outro] once, as the last section.")
            if not structure and not MIN_SUNG_LINES <= len(sung) <= MAX_SUNG_LINES:
                problems.append(f"The lyrics have {len(sung)} sung lines; write 12 to 24.")
            if person_lines:
                have = {_norm_line(l) for l in sung}
                missing = [l for l in person_lines if _norm_line(l) not in have]
                if missing:
                    problems.append("Keep the person's lines word for word: " + " | ".join(missing[:4]))

    found = ai_default_subjects(" ".join((title, style, lyrics)), person_text)
    if found:
        problems.append(f"Remove {', '.join(found)}: the person did not ask for them. Pick a subject of your own "
                        "from the person's request.")
    return problems


# ---------------------------------------------------------------- model call

def _chat(messages: List[Dict[str, str]], model: str, seed: int) -> Tuple[Optional[str], Optional[str]]:
    """(content, error) from one Ollama chat call."""
    payload = {
        "model": model,
        "messages": messages,
        "format": "json",
        "stream": False,
        "options": request_options(model, temperature=TEMPERATURE, seed=seed, num_predict=2048),
        **think_payload(model),
    }
    try:
        resp = requests.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload, timeout=_TIMEOUT_S)
        resp.raise_for_status()
        return resp.json()["message"]["content"], None
    except (requests.RequestException, ValueError, KeyError) as e:
        logger.warning("Song writer: chat model unavailable: %s", e)
        return None, str(e)


def _user_message(description: str, style: str, lyrics: str, mode: str, structure: List[str],
                  instrumental: bool, language: Optional[str]) -> str:
    parts = [f"The person's request:\n{description}"]
    if style:
        parts.append(f"Style the person already wrote (keep everything it asks for, as prose):\n{style}")
    if instrumental:
        parts.append(_INSTRUMENTAL_NOTE)
    else:
        if language:
            parts.append(f'Sing the lyrics in the language with code "{language}".')
        else:
            parts.append("Sing the lyrics in the language the request is written in, unless it asks for another.")
        if structure:
            parts.append("Use exactly these sections, in this order, one tag each:\n"
                         + "\n".join(f"[{s}]" for s in structure))
        if mode == "rewrite" and lyrics.strip():
            parts.append(f"{_REWRITE_NOTE}\n\nThe person's lyrics:\n{lyrics.strip()}")
    return "\n\n".join(parts)


# ---------------------------------------------------------------- fallback

def _fallback_title(description: str) -> str:
    m = re.search(r"\b(?:about|sobre|sur|über|on)\s+(.+)", description, re.I)
    words = _words(re.split(r"[,.;:!?]", (m.group(1) if m else description))[0])
    return clean_title(" ".join(words[:5]).title()) or "Untitled"


def _normalize_structure(structure: Any) -> List[str]:
    if not isinstance(structure, (list, tuple)):
        return []
    names = []
    for item in structure[:MAX_STRUCTURE]:
        name = " ".join(_words(str(item or "").strip().strip("[]")))[:30]
        if name:
            names.append(" ".join(_words(name)[:MAX_TAG_WORDS]))
    return names


def _language_code(value: Any) -> str:
    code = str(value or "").strip().lower()
    if not code:
        return ""
    return code if code in LANGUAGE_CODES else canonical_language(code, exact=True)


# ---------------------------------------------------------------- entry point

def write_song(description: str, style: str = "", lyrics: str = "", mode: str = "write",
               structure: Optional[List[str]] = None, instrumental: bool = False,
               language: Optional[str] = None, seed: Optional[int] = None,
               model: Optional[str] = None) -> Dict[str, Any]:
    """A title, style caption and lyrics for ``description``.

    ``mode`` "rewrite" improves and completes ``lyrics`` keeping the person's lines;
    ``structure`` is a section order to follow; ``language`` a two-letter code (else the
    description's language, else "en"); ``seed`` recalls a take (random when absent and
    returned). Raises ValueError for an empty description. Without the chat model the
    result carries ``fallback: True`` and a ``reason``.
    """
    description = (description or "").strip()
    if not description:
        raise ValueError("description is required")
    style = (style or "").strip()
    lyrics = lyrics or ""
    mode = "rewrite" if str(mode or "").strip().lower() == "rewrite" else "write"
    structure_list = [] if instrumental else _normalize_structure(structure)
    notes: List[str] = []
    try:
        seed = int(seed) if seed not in (None, "") else None
    except (TypeError, ValueError):
        seed = None
    if seed is None:
        seed = random.randint(1, 2**31 - 1)

    asked_language = _language_code(language)
    if language and not asked_language:
        notes.append(f'"{language}" is not a language the music model knows; the description decides instead.')
    if not asked_language and not instrumental:
        asked_language = extract_music_facts(description).get("vocal_language") or ""

    if mode == "rewrite" and not lyrics.strip():
        mode = "write"
        notes.append("There were no lyrics to rewrite, so new ones were written.")
    person_lines: List[str] = []
    if mode == "rewrite" and not instrumental:
        person_lines = [l.strip() for l in lyrics.splitlines()
                        if l.strip() and not _TAG_RE.match(l) and len(_words(l)) <= MAX_LINE_WORDS
                        and not ai_default_subjects(l)]
    person_text = "\n".join((description, style, lyrics))
    chosen = model or get_saved_active_model_name() or "gemma4:e4b"

    messages = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": _user_message(description, style, lyrics, mode, structure_list,
                                                  instrumental, asked_language or None)},
    ]
    started = time.monotonic()
    content, error = _chat(messages, chosen, seed)
    answer = _parse_json(content) if content is not None else None
    check = dict(instrumental=instrumental, structure=structure_list,
                 person_text=person_text, person_lines=person_lines)
    if content is not None:
        problems = find_problems(answer or {}, **check) if answer else ["The answer was not a JSON object."]
        if problems:
            notes.append("Asked the model again: " + " ".join(problems))
            retry = messages + [
                {"role": "assistant", "content": content},
                {"role": "user", "content": "Your answer had these problems:\n- " + "\n- ".join(problems)
                 + "\nReturn the whole JSON object again with them fixed."},
            ]
            content2, error = _chat(retry, chosen, seed)
            answer2 = _parse_json(content2) if content2 is not None else None
            if answer2 and (not answer or len(find_problems(answer2, **check)) <= len(problems)):
                answer = answer2
    seconds = round(time.monotonic() - started, 1)

    if not answer:
        reason = "chat_model_unavailable" if content is None else "chat_model_unusable_answer"
        logger.warning("Song writer fell back (%s): %s", reason, error)
        return {
            "title": _fallback_title(description),
            "style": clean_style(style or description)[0],
            "lyrics": "" if instrumental else (clean_lyrics(lyrics)[0] if lyrics.strip() else ""),
            "language": asked_language or "en",
            "seed": seed,
            "model": chosen,
            "notes": notes + ["The chat model did not answer, so nothing was written: the style is your text "
                              "as typed."],
            "fallback": True,
            "reason": reason,
            "seconds": seconds,
        }

    title = clean_title(_as_text(answer.get("title")))
    style_out, style_changes = clean_style(_as_text(answer.get("style")))
    notes.extend(style_changes)
    if instrumental:
        lyrics_out = ""
        if not re.search(r"instrumental|no vocals|without vocals", style_out, re.I):
            addition = " Instrumental throughout, with no vocals."
            if len(style_out) + len(addition) <= MAX_STYLE_CHARS:
                style_out += addition
    else:
        lyrics_out, lyric_changes = clean_lyrics(_as_text(answer.get("lyrics")))
        notes.extend(lyric_changes)

    # Whatever AI-default subject survived the retry is cut here.
    found = ai_default_subjects(" ".join((title, style_out, lyrics_out)), person_text)
    if found:
        if ai_default_subjects(title, person_text):
            title = ""
        style_out = " ".join(s for s in re.split(r"(?<=[.!?])\s+", style_out)
                             if not ai_default_subjects(s, person_text))
        lyrics_out = "\n".join(l for l in lyrics_out.splitlines() if not ai_default_subjects(l, person_text))
        notes.append(f"Removed {', '.join(found)}, which the request did not ask for.")
    if not title:
        first_chorus = re.search(r"\[Chorus[^\]]*\]\n(.+)", lyrics_out)
        title = clean_title(" ".join(_words(first_chorus.group(1))[:5])) if first_chorus else ""
        title = title or _fallback_title(description)

    code = asked_language or _language_code(answer.get("language")) or "en"
    remaining = find_problems({"title": title, "style": style_out, "lyrics": lyrics_out}, **check)
    if remaining:
        notes.append("Still to check by hand: " + " ".join(remaining))
    if not instrumental:
        notes.append(f"{sung_line_count(lyrics_out)} sung lines.")
    return {
        "title": title,
        "style": style_out,
        "lyrics": lyrics_out,
        "language": code,
        "seed": seed,
        "model": chosen,
        "notes": notes,
        "fallback": False,
        "seconds": seconds,
    }
