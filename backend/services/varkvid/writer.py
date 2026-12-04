"""The writer: a brief becomes a script and a shot list, in one model call.

One call keeps the wait short on a CPU. Ollama's schema output holds the reply to
the fixed shape, and plan.normalise repairs whatever still comes back wrong.

The planner runs on the active chat model. Measured 2026-11-02 on the two models a
machine without a big GPU gets, CPU only (Ryzen 7 9800X3D, busy with other work),
8 briefs at 30, 60 and 90 seconds, 24 runs each:

    model        median   slowest  fell back  length within 30%  repairs per plan
    qwen3.5:4b   38 s     65 s     0          24 of 24           3.0
    qwen3.5:2b   28 s     44 s     0          24 of 24           1.9

Before each layout had its own schema branch, qwen3.5:2b left 74 of 80 lists and
step shots empty and most of its plans were plain lines. It now fills them. Both models still invent
small details in sentences, so the plan card is where a person catches those;
figures in a stat or chart are checked against the brief by code.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

from backend.services.varkvid.plan import MAX_SHOTS, MOODS, SECONDS_PER_SHOT, normalise

logger = logging.getLogger(__name__)

# The longest text a person may give the planner, checked by the API, the chat tool and the page
# (GET /api/varkvid/status serves them as "limits"). In English the three together come to about
# 14,000 tokens by estimate_tokens; with the prompt, a previous plan and the reply that stays inside
# MAX_NUM_CTX (32,768). Text that tokenizes denser than that is refused by window_for, never cut.
MIN_BRIEF_CHARS = 10
MAX_BRIEF_CHARS = 20000
MAX_FACTS_CHARS = 20000
MAX_NOTES_CHARS = 2000

# The smallest window a plan runs at. Most prompts fit it, so most plans share one loaded size
# rather than making Ollama reload the model.
BASE_NUM_CTX = 8192
REPLY_TOKENS = 2400
# Rounding for a grown window, so nearby prompt sizes share one size and one loaded model.
NUM_CTX_STEP = 2048

SYSTEM = """You write short narrated explainer videos. You return one JSON object and nothing else.

Write the way a sharp person talks to a friend. Short sentences. Concrete words. One idea per shot.
Use only what the brief says. Never invent a number, a date, a name, a study or a statistic.
{numbers}

The video has three parts:
- "open": the hook. "show" is the headline on screen and "say" pulls the viewer in with two sentences.
- "middle": the body, a list of shots.
- "close": the last shot. "show" says what to do or remember and "say" ends the video with two sentences.

Each shot has "say" (what the narrator reads, two or three full sentences) and "show" (the words on
screen, under 9 words, never a copy of "say").

Each middle shot also has a "kind":
- statement: one strong line on screen.
- list: "show" is a heading, "items" holds 2 to 5 short phrases, and "say" talks through every item.
- steps: things in order. "show" is a heading, "items" holds 2 to 4 short phrases, "say" walks through them.
- compare: two sides. Fill "left_title", "right_title", "left_items", "right_items".
- quote: a line worth repeating, in "show".{number_kinds}

Use a different kind from the shot before it. "mood" is one of: {moods}.{dialogue}"""

_DIALOGUE = """

This video is a conversation. Put two short first names in "speakers". Write every "say" as their
lines, each line starting with the speaker's name and a colon, like "Sam: Have you tried it? Ana: Every
morning, for a year." The names never go in "show"."""

# A brief that asks for people talking, rather than one narrator.
_CONVERSATION = re.compile(
    r"\b(?:conversation|dialog(?:ue)?|interview|podcast|back[- ]and[- ]forth|two (?:people|voices|speakers|hosts|friends)"
    r"|(?:talk|chat|argue)s? (?:between|with each other))\b", re.IGNORECASE)

_NO_NUMBERS = 'The brief gives no figures, so do not write any number that is not in it.'
_NUMBER_KINDS = """
- stat: the brief's most striking number in "number", and "show" says what it measures.
- chart: 2 to 6 numbers from the brief in "bars", each with "label" and "value"."""

EXAMPLE_BRIEF = "A short video on why sourdough needs a starter, for home bakers."
EXAMPLE = {
    "title": "Why sourdough needs a starter",
    "summary": "What a starter does and how to keep one alive.",
    "mood": "calm",
    "open": {"show": "Why sourdough needs a starter",
             "say": "Every loaf of sourdough begins with a jar of something alive. Without it, you just have wet flour."},
    "middle": [
        {"kind": "statement", "show": "Wild yeast does the lifting",
         "say": "That jar holds wild yeast and friendly bacteria. They are what make the bread rise without a packet from the shop."},
        {"kind": "steps", "show": "Feeding a starter", "items": ["Pour some off", "Add flour and water", "Leave it somewhere warm"],
         "say": "Keeping it going is simple. Pour some off, add flour and water, then leave it somewhere warm until it bubbles."},
    ],
    "close": {"show": "Feed it and it will feed you",
              "say": "A starter asks for a few minutes a day. Feed it, and it will feed you for years."},
}


def conversation(brief: str) -> bool:
    """Whether the brief asks for speakers talking to each other."""
    return bool(_CONVERSATION.search(brief or ""))


def schema(middle_shots: int, has_numbers: bool = False, speakers: bool = False) -> Dict:
    # The floor on "say" sets the video's length: with none, a 60 s brief came back about
    # 45 s long. Too high and the grammar pushes short sentences on until the model writes
    # the next fields inside the string (qwen3.5:4b, every plan at 50 with figures, 2026-11-01).
    said = {"type": "string", "minLength": 35, "maxLength": 260}
    shown = {"type": "string", "maxLength": 70}
    phrase = {"type": "string", "minLength": 3, "maxLength": 58}
    text = {"type": "string"}

    def phrases(low: int, high: int) -> Dict:
        return {"type": "array", "items": phrase, "minItems": low, "maxItems": high}

    def kind(name: str, **extra: Dict) -> Dict:
        # One branch per layout, so choosing a layout commits the model to filling it.
        properties = {"kind": {"type": "string", "enum": [name]}, "show": shown, **extra, "say": said}
        return {"type": "object", "properties": properties, "required": list(properties)}

    bars = {"type": "array", "minItems": 2, "maxItems": 6,
            "items": {"type": "object", "properties": {"label": text, "value": text}, "required": ["label", "value"]}}
    branches = [
        kind("statement"),
        kind("list", items=phrases(2, 5)),
        kind("steps", items=phrases(2, 4)),
        kind("compare", left_title=text, right_title=text, left_items=phrases(1, 3), right_items=phrases(1, 3)),
        kind("quote"),
    ]
    if has_numbers:
        branches += [kind("stat", number=text), kind("chart", bars=bars)]
    end = {"type": "object", "properties": {"show": shown, "say": said}, "required": ["show", "say"]}
    properties: Dict[str, Any] = {"title": text, "summary": text}
    if speakers:
        properties["speakers"] = {"type": "array", "minItems": 2, "maxItems": 3,
                                  "items": {"type": "string", "minLength": 2, "maxLength": 12}}
    properties.update({
        "mood": {"type": "string", "enum": list(MOODS)},
        "open": end,
        "middle": {"type": "array", "minItems": max(1, middle_shots - 1), "maxItems": middle_shots + 1,
                   "items": {"anyOf": branches}},
        "close": end,
    })
    return {"type": "object", "properties": properties, "required": list(properties)}


def _ollama_url() -> str:
    try:
        from backend.config import OLLAMA_BASE_URL
        return OLLAMA_BASE_URL.rstrip("/")
    except ImportError:
        return os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")


def _has_numbers(text: str) -> bool:
    return bool(re.search(r"\d", text))


def shot_count(seconds: int) -> int:
    """Middle shots for a length: the hook and close take about ten seconds between them."""
    return max(1, min(12, int(round((seconds - 10) / SECONDS_PER_SHOT))))


def _text(value: Any, limit: int = 300) -> str:
    return str(value or "")[:limit]


def _as_middle(shot: Dict) -> Dict:
    """One edited shot back in the shape the planner writes."""
    kind = shot.get("template")
    if kind == "stat":
        out = {"kind": "stat", "show": _text(shot.get("label")), "number": _text(shot.get("value"), 20)}
    elif kind == "chart":
        bars = [{"label": _text(b.get("label"), 40), "value": _text(b.get("value"), 20)}
                for b in (shot.get("bars") or [])[:6] if isinstance(b, dict)]
        out = {"kind": "chart", "show": _text(shot.get("heading")), "bars": bars}
    elif kind in ("list", "steps"):
        out = {"kind": kind, "show": _text(shot.get("heading")),
               "items": [_text(i, 80) for i in (shot.get("items") or [])[:6]]}
    elif kind == "compare":
        out = {"kind": "compare", "show": f'{_text(shot.get("left_title"), 30)} or {_text(shot.get("right_title"), 30)}',
               "left_title": _text(shot.get("left_title"), 30), "right_title": _text(shot.get("right_title"), 30),
               "left_items": [_text(i, 80) for i in (shot.get("left_items") or [])[:4]],
               "right_items": [_text(i, 80) for i in (shot.get("right_items") or [])[:4]]}
    else:
        # A picture or clip a person added has no planner kind; its words survive as a line.
        out = {"kind": kind if kind == "quote" else "statement", "show": _text(shot.get("heading"))}
    out["say"] = _text(shot.get("narration"), 600)
    return out


def as_reply(planned: Dict) -> Dict:
    """A plan, as the person last left it, written back as the planner's own reply."""
    shots = [s for s in (planned.get("shots") or [])[:MAX_SHOTS] if isinstance(s, dict)]
    reply: Dict[str, Any] = {"title": _text(planned.get("title"), 120), "summary": _text(planned.get("summary"))}
    cast = planned.get("cast")
    if isinstance(cast, dict) and cast:
        reply["speakers"] = [_text(name, 24) for name in list(cast)[:3]]
    reply["mood"] = planned.get("mood") if planned.get("mood") in MOODS else "upbeat"
    if shots and shots[0].get("template") == "title":
        first = shots.pop(0)
        reply["open"] = {"show": _text(first.get("heading")), "say": _text(first.get("narration"), 600)}
    last = shots.pop() if shots and shots[-1].get("template") == "closing" else None
    reply["middle"] = [_as_middle(s) for s in shots]
    if last is not None:
        reply["close"] = {"show": _text(last.get("heading")), "say": _text(last.get("narration"), 600)}
    return reply


def _revising(notes: str, previous: Optional[Dict]) -> bool:
    return bool(notes.strip() and isinstance(previous, dict) and previous.get("shots"))


def wants_speakers(brief: str, notes: str = "", previous: Optional[Dict] = None) -> bool:
    """A conversation is asked for in the brief, or is being changed by a note."""
    return conversation(brief) or (_revising(notes, previous) and bool(previous.get("cast")))


def build_messages(brief: str, seconds: int, facts: str, notes: str = "",
                   previous: Optional[Dict] = None) -> List[Dict]:
    """The planner's conversation. With ``notes`` and the ``previous`` plan, the model
    is shown that plan as its own last answer and asked to change it."""
    shots = shot_count(seconds)
    has_numbers = _has_numbers(f"{brief} {facts}")
    revising = _revising(notes, previous)
    speakers = wants_speakers(brief, notes, previous)
    system = SYSTEM.format(moods=", ".join(MOODS), numbers="" if has_numbers else _NO_NUMBERS,
                           number_kinds=_NUMBER_KINDS if has_numbers else "",
                           dialogue=_DIALOGUE if speakers else "")
    user = (f"Brief: {brief.strip()}\n"
            + (f"Facts you may use: {facts.strip()}\n" if facts.strip() else "")
            + (f"Change from the last plan: {notes.strip()}\n" if notes.strip() and not revising else "")
            + f"Length: about {seconds} seconds, so {shots} middle shots.")
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"Brief: {EXAMPLE_BRIEF}\nLength: about 25 seconds, so 2 middle shots."},
        {"role": "assistant", "content": json.dumps(EXAMPLE)},
        {"role": "user", "content": user},
    ]
    if revising:
        # A change that names a new length (plan.length_in) restates it here, so the
        # length in the first turn is not the one the model keeps.
        relength = seconds != (previous.get("asked") or {}).get("seconds")
        messages += [
            {"role": "assistant", "content": json.dumps(as_reply(previous), ensure_ascii=False)},
            {"role": "user", "content": f"Change that plan: {notes.strip()}\n"
                                        + (f"Length now: about {seconds} seconds, so {shots} middle shots.\n"
                                           if relength else "")
                                        + "Keep every shot the change does not touch as it is."},
        ]
    return messages


def estimate_tokens(messages: Sequence[Dict]) -> int:
    """A deliberately high token count for the planner's prompt.

    Three characters a token for ASCII (English runs nearer four), and one for
    every other character, so accented and non-Latin scripts are not undercounted.
    """
    total = 0
    for message in messages:
        text = str(message.get("content") or "")
        ascii_chars = sum(1 for ch in text if ord(ch) < 128)
        total += ascii_chars // 3 + (len(text) - ascii_chars) + 8
    return total


def window_for(messages: Sequence[Dict]) -> Optional[int]:
    """The num_ctx that holds this prompt and the reply, or None when no window
    up to MAX_NUM_CTX does: the planner would then read only part of the brief."""
    from backend.utils.ollama_resource_manager import MAX_NUM_CTX
    needed = estimate_tokens(messages) + REPLY_TOKENS
    if needed <= BASE_NUM_CTX:
        return BASE_NUM_CTX
    window = -(-needed // NUM_CTX_STEP) * NUM_CTX_STEP
    return window if window <= MAX_NUM_CTX else None


class BriefTooLong(ValueError):
    """The brief, facts and notes do not fit in the planner's window."""


def ask(model: str, messages: Sequence[Dict], middle_shots: int, *, has_numbers: bool = False,
        speakers: bool = False, timeout: float = 900.0, cpu_only: bool = False,
        keep_alive: Optional[Any] = None) -> Tuple[Optional[Dict], Dict]:
    """One planner call. Returns the parsed reply (None if unusable) and what it cost.

    Raises BriefTooLong when the prompt does not fit any window up to MAX_NUM_CTX.
    """
    num_ctx = window_for(messages)
    if num_ctx is None:
        raise BriefTooLong("The brief and facts are too long for the planner to read at once. Shorten them.")
    options: Dict[str, Any] = {"temperature": 0.5, "num_ctx": num_ctx, "num_predict": REPLY_TOKENS}
    if cpu_only:
        options["num_gpu"] = 0
    body = {"model": model, "messages": list(messages), "stream": False, "think": False,
            "format": schema(middle_shots, has_numbers, speakers), "options": options}
    if keep_alive is not None:
        body["keep_alive"] = keep_alive
    started = time.monotonic()
    response = requests.post(f"{_ollama_url()}/api/chat", json=body, timeout=(5, timeout))
    elapsed = time.monotonic() - started
    response.raise_for_status()
    payload = response.json()
    content = payload.get("message", {}).get("content", "")
    info = {"seconds": round(elapsed, 1), "tokens": payload.get("eval_count"),
            "prompt_tokens": payload.get("prompt_eval_count"), "num_ctx": num_ctx,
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
    logger.warning("VarkVid planner reply was not JSON: %s", content[:200])
    return None, info


def _failure_code(error: requests.exceptions.RequestException) -> str:
    """Why the planner call failed, as a code the page has words for."""
    if isinstance(error, requests.exceptions.Timeout):
        return "timeout"
    if isinstance(error, requests.exceptions.ConnectionError):
        return "unreachable"
    response = getattr(error, "response", None)
    if response is not None and response.status_code == 404:
        return "model_missing"
    return "failed"


def write_plan(brief: str, *, model: str, seconds: int = 60, shapes: Sequence[str] = ("wide",),
               look: Optional[str] = None, facts: str = "", notes: str = "", previous: Optional[Dict] = None,
               cpu_only: bool = False, keep_alive: Optional[Any] = None) -> Dict:
    """Brief to checked plan. A planner that fails still gives a plan, from the brief itself."""
    messages = build_messages(brief, seconds, facts, notes, previous)
    speakers = wants_speakers(brief, notes, previous)
    try:
        raw, info = ask(model, messages, shot_count(seconds), has_numbers=_has_numbers(f"{brief} {facts}"),
                        speakers=speakers, cpu_only=cpu_only, keep_alive=keep_alive)
    except requests.exceptions.RequestException as e:
        logger.warning("VarkVid planner call failed: %s", e)
        raw, info = None, {"error": str(e)[:200], "error_code": _failure_code(e)}
    plan = normalise(raw, brief, seconds=seconds, shapes=shapes, look=look, facts=facts)
    plan["planner"] = {"model": model, **info}
    return plan
