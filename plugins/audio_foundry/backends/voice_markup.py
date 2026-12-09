"""Voice markup parser for Audio Foundry TTS backends.

Parses expressive script markup into an ordered sequence of speech segments and
exact silence pauses so long voiceovers can mix timing, emotions, intensity,
and (on Chatterbox Turbo) paralinguistic reaction tags without the model
reading markup syntax aloud.

Supported syntax (case-insensitive tag names):
  - Pauses:
      [pause 1.5s], [pause 500ms], [pause 2], [break 1.0s]
      Blank lines (double newlines) automatically insert a 0.45s breath pause.
  - Span delivery / emotion tags (nestable, restore previous tone on close):
      [flat]...[/flat], [calm]...[/calm] (aliases: [soft], [whisper]),
      [sad]...[/sad] (alias: [somber]), [narration]...[/narration],
      [warm]...[/warm], [happy]...[/happy] (alias: [excited]),
      [emphatic]...[/emphatic], [dramatic]...[/dramatic],
      [angry]...[/angry], [yell]...[/yell] (aliases: [shout], [scream])
  - Sticky tone directives (apply forward until next directive or [tone: reset]):
      [tone: angry], [emotion: sad], [tone: reset], [reset]
  - Numeric delivery overrides (span or sticky):
      [intensity 1.3]...[/intensity] / [exaggeration 1.3]...[/exaggeration]
      [pace 0.35]...[/pace] / [cfg 0.35]...[/cfg]
      [temperature 0.9]...[/temperature] / [temp 0.9]...[/temp]
  - Paralinguistic reaction tags (natively spoken by Chatterbox Turbo):
      [laugh], [chuckle], [sigh], [gasp], [cough], [sniff],
      [clear throat], [groan], [shush]
    On engines without native support (Standard Chatterbox, Multilingual,
    Kokoro), reaction tags are silently filtered out while leaving the user's
    original script untouched.
  - Escaping:
      \\[laugh] or \\[pause 1s] renders literal bracketed text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional, Union

# Default silence inserted for a blank line (\n\n) between paragraphs.
DEFAULT_PARAGRAPH_PAUSE_S = 0.45
MIN_PAUSE_S = 0.05
MAX_PAUSE_S = 30.0

# Canonical emotion presets over Chatterbox's three sampling controls:
#   exaggeration — emotional intensity (0.0–2.0)
#   cfg_weight   — reference adherence & pacing (0.0–1.0; lower = slower/freer)
#   temperature  — sampling randomness / vocal variety
EMOTION_PRESETS: dict[str, dict[str, float]] = {
    "flat":      {"exaggeration": 0.25, "cfg_weight": 0.60, "temperature": 0.50},
    "calm":      {"exaggeration": 0.20, "cfg_weight": 0.65, "temperature": 0.45},
    "sad":       {"exaggeration": 0.25, "cfg_weight": 0.35, "temperature": 0.55},
    "narration": {"exaggeration": 0.40, "cfg_weight": 0.50, "temperature": 0.60},
    "neutral":   {"exaggeration": 0.50, "cfg_weight": 0.50, "temperature": 0.80},
    "warm":      {"exaggeration": 0.60, "cfg_weight": 0.45, "temperature": 0.80},
    "happy":     {"exaggeration": 0.85, "cfg_weight": 0.45, "temperature": 0.90},
    "emphatic":  {"exaggeration": 0.75, "cfg_weight": 0.40, "temperature": 0.90},
    "dramatic":  {"exaggeration": 1.00, "cfg_weight": 0.30, "temperature": 1.00},
    "angry":     {"exaggeration": 0.90, "cfg_weight": 0.50, "temperature": 0.80},
    "yell":      {"exaggeration": 1.00, "cfg_weight": 0.50, "temperature": 0.60},
}
# angry and yell measured 2026-12-09 on Chatterbox English with a cloned voice (a 16 GB
# card, the pinned chatterbox-tts build): each line spoken after a calm line in one file,
# 6 seeds, transcribed with faster-whisper small.en. Above exaggeration 1.0 words were cut
# off or slurred ("before l- L-", "long-long arching"): angry at 1.25/0.35/0.90 read every
# word in 2 of 6 takes, 1.1/0.5/0.8 in 1 of 6; yell at 1.45/0.30/0.95 in 0 of 6. The values
# above read every word in 6 of 6 (angry, 2.6 dB over the calm line) and 5 of 6 (yell,
# 5.1 dB over; the sixth heard "bell" for "valve"). They are the strongest settings that stayed clean.

DEFAULT_EMOTION = "neutral"

EMOTION_ALIASES: dict[str, str] = {
    "soft": "calm",
    "whisper": "calm",
    "whispering": "calm",
    "somber": "sad",
    "excited": "happy",
    "shout": "yell",
    "scream": "yell",
    "yelling": "yell",
}

ALL_EMOTION_NAMES: frozenset[str] = frozenset(EMOTION_PRESETS) | frozenset(EMOTION_ALIASES)

# Officially supported paralinguistic sound tokens in ResembleAI/chatterbox-turbo.
TURBO_REACTION_TAGS: tuple[str, ...] = (
    "laugh",
    "chuckle",
    "sigh",
    "gasp",
    "cough",
    "sniff",
    "clear throat",
    "groan",
    "shush",
)
TURBO_REACTION_SET: frozenset[str] = frozenset(TURBO_REACTION_TAGS)


def resolve_emotion_name(name: Optional[str]) -> Optional[str]:
    """Map an emotion name or alias to its canonical EMOTION_PRESETS key."""
    if not name:
        return None
    key = str(name).strip().lower()
    if key in EMOTION_PRESETS:
        return key
    return EMOTION_ALIASES.get(key)


def resolve_delivery(
    emotion: Optional[str] = None,
    exaggeration: Optional[float] = None,
    cfg_weight: Optional[float] = None,
    temperature: Optional[float] = None,
) -> dict[str, Any]:
    """Resolve effective emotion label and sampling knobs."""
    canonical = DEFAULT_EMOTION
    if emotion:
        mapped = resolve_emotion_name(emotion)
        if mapped is None:
            raise ValueError(
                f"unknown emotion '{emotion}'; choose one of "
                f"{', '.join(sorted(EMOTION_PRESETS))}"
            )
        canonical = mapped

    values = dict(EMOTION_PRESETS[canonical])
    if exaggeration is not None:
        values["exaggeration"] = max(0.0, min(2.0, float(exaggeration)))
    if cfg_weight is not None:
        values["cfg_weight"] = max(0.0, min(1.0, float(cfg_weight)))
    if temperature is not None:
        values["temperature"] = max(0.05, min(2.0, float(temperature)))
    return {"emotion": canonical, **values}


@dataclass(frozen=True)
class DeliveryState:
    emotion: str
    exaggeration: float
    cfg_weight: float
    temperature: float


@dataclass(frozen=True)
class SpeechSegment:
    text: str
    emotion: str
    exaggeration: float
    cfg_weight: float
    temperature: float


@dataclass(frozen=True)
class PauseSegment:
    duration_s: float
    implicit: bool = False  # True for blank-line paragraph breath pauses


ScriptItem = Union[SpeechSegment, PauseSegment]


@dataclass
class ParsedScript:
    items: list[ScriptItem] = field(default_factory=list)
    used_markup: bool = False
    pauses_count: int = 0
    filtered_reactions: list[str] = field(default_factory=list)
    kept_reactions: list[str] = field(default_factory=list)


# Match escaped \[...], recognized bracket tags, or paragraph breaks (\n\s*\n).
_TOKEN_RE = re.compile(
    r"\\\[([^\[\]\n]+)\]"          # group 1: escaped bracket content
    r"|\[([^\[\]\n]+)\]"           # group 2: bracket tag candidate
    r"|(\r?\n[ \t]*\r?\n+)",       # group 3: blank-line paragraph break
)

_PAUSE_RE = re.compile(
    r"^(?:pause|break)\s*:?\s*(\d+(?:\.\d+)?)\s*(ms|s)?$",
    re.IGNORECASE,
)
_TONE_DIRECTIVE_RE = re.compile(
    r"^(?:tone|emotion)\s*:?\s*([a-z_ -]+)$",
    re.IGNORECASE,
)
_NUMERIC_OPEN_RE = re.compile(
    r"^(intensity|exaggeration|pace|cfg|cfg_weight|temp|temperature)\s*:?\s*(-?\d+(?:\.\d+)?)$",
    re.IGNORECASE,
)
_NUMERIC_CLOSE_RE = re.compile(
    r"^/\s*(intensity|exaggeration|pace|cfg|cfg_weight|temp|temperature)$",
    re.IGNORECASE,
)


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


def _classify_tag(raw_inner: str) -> Optional[tuple[str, Any]]:
    """Return (kind, payload) for a recognized markup tag, or None for ordinary prose."""
    inner = " ".join(raw_inner.strip().split())
    if not inner:
        return None
    low = inner.lower()

    m_pause = _PAUSE_RE.match(low)
    if m_pause:
        amount = float(m_pause.group(1))
        unit = (m_pause.group(2) or "s").lower()
        seconds = amount / 1000.0 if unit == "ms" else amount
        return ("pause", _clamp(seconds, MIN_PAUSE_S, MAX_PAUSE_S))

    if low in TURBO_REACTION_SET:
        return ("reaction", low)

    if low == "reset":
        return ("tone_reset", None)

    m_tone = _TONE_DIRECTIVE_RE.match(low)
    if m_tone:
        target = m_tone.group(1).strip()
        if target in ("reset", "default"):
            return ("tone_reset", None)
        canonical = resolve_emotion_name(target)
        if canonical is not None:
            return ("tone_set", canonical)
        return None

    if low.startswith("/"):
        close_name = low[1:].strip()
        if resolve_emotion_name(close_name) is not None:
            return ("emotion_close", resolve_emotion_name(close_name))
        m_num_close = _NUMERIC_CLOSE_RE.match(low)
        if m_num_close:
            return ("numeric_close", _numeric_key(m_num_close.group(1)))
        return None

    canonical = resolve_emotion_name(low)
    if canonical is not None:
        return ("emotion_open", canonical)

    m_num_open = _NUMERIC_OPEN_RE.match(low)
    if m_num_open:
        return ("numeric_open", (_numeric_key(m_num_open.group(1)), float(m_num_open.group(2))))

    return None


def _numeric_key(token: str) -> str:
    low = token.lower()
    if low in ("intensity", "exaggeration"):
        return "exaggeration"
    if low in ("pace", "cfg", "cfg_weight"):
        return "cfg_weight"
    return "temperature"


def _apply_numeric(state: DeliveryState, key: str, value: float) -> DeliveryState:
    if key == "exaggeration":
        return DeliveryState(state.emotion, _clamp(value, 0.0, 2.0), state.cfg_weight, state.temperature)
    if key == "cfg_weight":
        return DeliveryState(state.emotion, state.exaggeration, _clamp(value, 0.0, 1.0), state.temperature)
    return DeliveryState(state.emotion, state.exaggeration, state.cfg_weight, _clamp(value, 0.05, 2.0))


def _shape_text_for_delivery(text: str, emotion: str, keep_reactions: bool) -> str:
    """Clean whitespace and apply light punctuation hints for intense delivery.

    Single line breaks are kept: Kokoro's pipeline splits at them, so a list of
    unpunctuated lines still reads as separate lines."""
    lines = (" ".join(line.split()) for line in text.splitlines())
    cleaned = "\n".join(line for line in lines if line).strip()
    if not cleaned:
        return ""
    if emotion == "yell":
        # Avoid modifying text that ends purely with a Turbo reaction tag.
        ends_with_reaction = keep_reactions and re.search(r"\[[^\]]+\]$", cleaned)
        if not ends_with_reaction:
            if cleaned.endswith("."):
                cleaned = cleaned[:-1] + "!"
            elif cleaned[-1] not in ("!", "?"):
                cleaned += "!"
    return cleaned


def _append_pause(items: list[ScriptItem], duration_s: float, *, implicit: bool) -> None:
    """Append a pause, letting explicit pauses override adjacent blank-line pauses."""
    if duration_s <= 0:
        return
    if items and isinstance(items[-1], PauseSegment):
        prev = items[-1]
        if implicit:
            # Never stack an automatic paragraph breath onto an explicit or earlier pause.
            return
        if prev.implicit:
            items[-1] = PauseSegment(duration_s=duration_s, implicit=False)
            return
        items[-1] = PauseSegment(duration_s=_clamp(prev.duration_s + duration_s, MIN_PAUSE_S, MAX_PAUSE_S), implicit=False)
        return
    items.append(PauseSegment(duration_s=duration_s, implicit=implicit))


def parse_script(
    text: str,
    *,
    base_emotion: Optional[str] = None,
    base_exaggeration: Optional[float] = None,
    base_cfg_weight: Optional[float] = None,
    base_temperature: Optional[float] = None,
    keep_reactions: bool = False,
    paragraph_pause_s: float = DEFAULT_PARAGRAPH_PAUSE_S,
) -> ParsedScript:
    """Parse ``text`` into ordered SpeechSegment and PauseSegment items."""
    resolved = resolve_delivery(
        emotion=base_emotion,
        exaggeration=base_exaggeration,
        cfg_weight=base_cfg_weight,
        temperature=base_temperature,
    )
    base_state = DeliveryState(
        emotion=resolved["emotion"],
        exaggeration=resolved["exaggeration"],
        cfg_weight=resolved["cfg_weight"],
        temperature=resolved["temperature"],
    )

    state_stack: list[tuple[str, DeliveryState]] = []
    current_state = base_state
    items: list[ScriptItem] = []
    buf: list[str] = []
    used_markup = False
    filtered_reactions: list[str] = []
    kept_reactions: list[str] = []

    def flush_speech() -> None:
        raw = "".join(buf)
        buf.clear()
        shaped = _shape_text_for_delivery(raw, current_state.emotion, keep_reactions)
        if not shaped:
            return
        # Merge consecutive speech segments if they share identical delivery.
        if items and isinstance(items[-1], SpeechSegment):
            prev = items[-1]
            if (
                prev.emotion == current_state.emotion
                and prev.exaggeration == current_state.exaggeration
                and prev.cfg_weight == current_state.cfg_weight
                and prev.temperature == current_state.temperature
            ):
                items[-1] = SpeechSegment(
                    text=f"{prev.text} {shaped}",
                    emotion=prev.emotion,
                    exaggeration=prev.exaggeration,
                    cfg_weight=prev.cfg_weight,
                    temperature=prev.temperature,
                )
                return
        items.append(
            SpeechSegment(
                text=shaped,
                emotion=current_state.emotion,
                exaggeration=current_state.exaggeration,
                cfg_weight=current_state.cfg_weight,
                temperature=current_state.temperature,
            )
        )

    pos = 0
    for match in _TOKEN_RE.finditer(text or ""):
        if match.start() > pos:
            buf.append(text[pos : match.start()])
        pos = match.end()

        if match.group(1) is not None:
            # Escaped \[...] -> literal [...]
            buf.append(f"[{match.group(1)}]")
            used_markup = True
            continue

        if match.group(3) is not None:
            # Double newline -> speech flush + subtle paragraph breath pause
            flush_speech()
            if paragraph_pause_s > 0:
                _append_pause(items, paragraph_pause_s, implicit=True)
                used_markup = True
            continue

        raw_inner = match.group(2)
        classified = _classify_tag(raw_inner)
        if classified is None:
            # Unknown bracket text stays intact as literal prose.
            buf.append(match.group(0))
            continue

        used_markup = True
        kind, payload = classified

        if kind == "pause":
            flush_speech()
            _append_pause(items, payload, implicit=False)
        elif kind == "reaction":
            if keep_reactions:
                buf.append(f"[{payload}]")
                kept_reactions.append(payload)
            else:
                # Non-destructive filter: drop reaction tag cleanly with surrounding space.
                buf.append(" ")
                filtered_reactions.append(payload)
        elif kind == "tone_reset":
            flush_speech()
            state_stack.clear()
            current_state = base_state
        elif kind == "tone_set":
            flush_speech()
            state_stack.clear()
            preset = EMOTION_PRESETS[payload]
            current_state = DeliveryState(
                emotion=payload,
                exaggeration=preset["exaggeration"],
                cfg_weight=preset["cfg_weight"],
                temperature=preset["temperature"],
            )
        elif kind == "emotion_open":
            flush_speech()
            state_stack.append((f"emotion:{payload}", current_state))
            preset = EMOTION_PRESETS[payload]
            current_state = DeliveryState(
                emotion=payload,
                exaggeration=preset["exaggeration"],
                cfg_weight=preset["cfg_weight"],
                temperature=preset["temperature"],
            )
        elif kind == "emotion_close":
            flush_speech()
            tag_key = f"emotion:{payload}"
            for idx in range(len(state_stack) - 1, -1, -1):
                if state_stack[idx][0] == tag_key:
                    current_state = state_stack[idx][1]
                    del state_stack[idx:]
                    break
        elif kind == "numeric_open":
            flush_speech()
            key, val = payload
            state_stack.append((f"num:{key}", current_state))
            current_state = _apply_numeric(current_state, key, val)
        elif kind == "numeric_close":
            flush_speech()
            tag_key = f"num:{payload}"
            for idx in range(len(state_stack) - 1, -1, -1):
                if state_stack[idx][0] == tag_key:
                    current_state = state_stack[idx][1]
                    del state_stack[idx:]
                    break

    if pos < len(text or ""):
        buf.append(text[pos:])
    flush_speech()

    # Trim leading/trailing implicit paragraph pauses if nothing precedes/follows them.
    while items and isinstance(items[0], PauseSegment) and items[0].implicit:
        items.pop(0)
    while items and isinstance(items[-1], PauseSegment) and items[-1].implicit:
        items.pop()

    pauses_count = sum(1 for it in items if isinstance(it, PauseSegment))
    return ParsedScript(
        items=items,
        used_markup=used_markup,
        pauses_count=pauses_count,
        filtered_reactions=filtered_reactions,
        kept_reactions=kept_reactions,
    )


def strip_markup(text: Optional[str]) -> str:
    """Return spoken plain text with all recognized voice markup tags removed."""
    if not text:
        return ""
    parsed = parse_script(text, keep_reactions=False, paragraph_pause_s=0.0)
    return " ".join(seg.text for seg in parsed.items if isinstance(seg, SpeechSegment))
