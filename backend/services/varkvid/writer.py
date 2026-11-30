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

from backend.services.varkvid.plan import MOODS, SECONDS_PER_SHOT, normalise

logger = logging.getLogger(__name__)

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

Use a different kind from the shot before it. "mood" is one of: {moods}."""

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


def schema(middle_shots: int, has_numbers: bool = False) -> Dict:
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
    return {
        "type": "object",
        "properties": {
            "title": text, "summary": text,
            "mood": {"type": "string", "enum": list(MOODS)},
            "open": end,
            "middle": {"type": "array", "minItems": max(1, middle_shots - 1), "maxItems": middle_shots + 1,
                       "items": {"anyOf": branches}},
            "close": end,
        },
        "required": ["title", "summary", "mood", "open", "middle", "close"],
    }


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


def build_messages(brief: str, seconds: int, facts: str, notes: str = "") -> List[Dict]:
    shots = shot_count(seconds)
    has_numbers = _has_numbers(f"{brief} {facts}")
    system = SYSTEM.format(moods=", ".join(MOODS), numbers="" if has_numbers else _NO_NUMBERS,
                           number_kinds=_NUMBER_KINDS if has_numbers else "")
    user = (f"Brief: {brief.strip()}\n"
            + (f"Facts you may use: {facts.strip()}\n" if facts.strip() else "")
            + (f"Change from the last plan: {notes.strip()}\n" if notes.strip() else "")
            + f"Length: about {seconds} seconds, so {shots} middle shots.")
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": f"Brief: {EXAMPLE_BRIEF}\nLength: about 25 seconds, so 2 middle shots."},
        {"role": "assistant", "content": json.dumps(EXAMPLE)},
        {"role": "user", "content": user},
    ]


def ask(model: str, messages: Sequence[Dict], middle_shots: int, *, has_numbers: bool = False,
        timeout: float = 900.0, cpu_only: bool = False,
        keep_alive: Optional[Any] = None) -> Tuple[Optional[Dict], Dict]:
    """One planner call. Returns the parsed reply (None if unusable) and what it cost."""
    options: Dict[str, Any] = {"temperature": 0.5, "num_ctx": 8192, "num_predict": 2400}
    if cpu_only:
        options["num_gpu"] = 0
    body = {"model": model, "messages": list(messages), "stream": False, "think": False,
            "format": schema(middle_shots, has_numbers), "options": options}
    if keep_alive is not None:
        body["keep_alive"] = keep_alive
    started = time.monotonic()
    response = requests.post(f"{_ollama_url()}/api/chat", json=body, timeout=(5, timeout))
    elapsed = time.monotonic() - started
    response.raise_for_status()
    payload = response.json()
    content = payload.get("message", {}).get("content", "")
    info = {"seconds": round(elapsed, 1), "tokens": payload.get("eval_count"),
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


def write_plan(brief: str, *, model: str, seconds: int = 60, shapes: Sequence[str] = ("wide",),
               look: Optional[str] = None, facts: str = "", notes: str = "", cpu_only: bool = False,
               keep_alive: Optional[Any] = None) -> Dict:
    """Brief to checked plan. A planner that fails still gives a plan, from the brief itself."""
    messages = build_messages(brief, seconds, facts, notes)
    try:
        raw, info = ask(model, messages, shot_count(seconds), has_numbers=_has_numbers(f"{brief} {facts}"),
                        cpu_only=cpu_only, keep_alive=keep_alive)
    except requests.exceptions.RequestException as e:
        logger.warning("VarkVid planner call failed: %s", e)
        raw, info = None, {"error": str(e)[:200]}
    plan = normalise(raw, brief, seconds=seconds, shapes=shapes, look=look, facts=facts)
    plan["planner"] = {"model": model, **info}
    return plan
