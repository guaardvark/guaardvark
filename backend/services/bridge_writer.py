"""Write a bridge: what a person says should happen between two clips, turned
into the prompt the bridge renders with.

The bridge's video model fills the seconds between the last frames of clip A
and the first frames of clip B. Left with no prompt, or with a description of
the two pictures only, it fades one into the other. A sentence that says who
moves where and what the camera does turns the fade into a scene (measured
2026-12-15 on two Grumpy Duck clips: no prompt gave a dissolve; "The duck
turns around and walks out of the hallway to the window" gave the duck walking
out with the camera following it).

The chat model writes the words from the person's sentence and from a
description of each end picture. Code then holds the rules the same tests
found, rather than trusting the model to keep them:

- plain camera words: film jargon is replaced ("whip pan" rendered as a
  dissolve; "the camera turns quickly to the right" rendered a clean turn);
- two different places need a way from one to the other (a doorway, a corner,
  a quick turn of the camera); without one the model makes a double exposure.
  A prompt that gives none is sent back once, then given a quick turn;
- each character is said to stay the same, or it drifts into another one.

This is the wand for the bridge's prompt box: it runs when the person presses
it, and what it writes goes into the box for them to read and edit.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DIRECTIONS = ("shorter", "variations")
VARIATION_COUNT = 3
MAX_SENTENCE_CHARS = 600
MAX_INSTRUCTION_CHARS = 300
MAX_CHARACTERS = 3

SYSTEM = """You write the prompt for a video model that makes ONE continuous shot, about 5 seconds long, joining
the end of clip A to the start of clip B. The shot starts exactly on clip A's last picture and ends exactly
on clip B's first picture. There are no cuts.

How the video model behaves (measured, follow it):
- Told only what the two pictures show, it fades one into the other like a ghostly double exposure. Say what
  happens: who moves, where to, in which direction, and what the camera does.
- If the two pictures are in different places, the shot must get from one to the other in a way a camera can
  film: the character walks through a doorway or round a corner, or the camera turns quickly to look somewhere
  else. Say which, in plain words.
- Plain camera words work; film jargon does not. Write "the camera turns quickly to the right", "the camera
  follows behind the duck", "the camera moves closer". Never write whip pan, dolly, truck, crash zoom, rack focus.
- Name each character the same way every time, and say that it stays the same character.
- Never write that the scene "transitions", "shifts", "fades", "dissolves" or "morphs" into the next: that asks
  for the fade. Say what the camera and the characters do to get there.
- Write 2 to 4 sentences, present tense, only what is seen. No sound, no text on screen, no story narration.

The person's words decide what happens. Keep every action they ask for; add only what the shot needs to be
filmable. If they gave no words, choose the simplest continuous way from the first picture to the last.

Answer with JSON only:
{"same_place": true or false (are the two pictures in the same place?),
 "way": "none" or "door" or "corner" or "quick_turn" or "walk" or "camera_move" (how the shot gets from A's place to B's),
 "characters": ["each character that appears, named the way the prompt names it, e.g. the white cartoon duck"],
 "prompt": "the prompt"}"""

# Film words the video model reads poorly, with the plain words that worked.
# Ordered: longer phrases first.
JARGON: List[Tuple[str, str]] = [
    # verbs ("the camera whip pans to the right")
    (r"\bwhip[- ]?pans? (?:quickly )?to the (left|right)\b", r"turns quickly to the \1"),
    (r"\b(?:whip|swish)[- ]?pans\b", "turns quickly"),
    (r"\b(?:whip|swish)[- ]?panning\b", "turning quickly"),
    (r"\bcrash[- ]?zooms (?:in|into|onto|to)\b", "rushes closer to"),
    (r"\bcrash[- ]?zooms\b", "rushes closer"),
    (r"\bdollies (?:in|forward)\b", "moves forward"),
    (r"\bdollies (?:out|back)\b", "moves back"),
    (r"\bdollying (?:in|forward)\b", "moving forward"),
    (r"\bdollying (?:out|back)\b", "moving back"),
    (r"\btrucks (left|right)\b", r"slides \1"),
    (r"\brack[- ]?focuses\b", "shifts focus"),
    # nouns ("a whip pan to the window")
    (r"\b(?:whip|swish)[- ]?pan\b", "quick turn"),
    (r"\bcrash[- ]?zoom (?:in|into|onto|to)\b", "fast move closer to"),
    (r"\bcrash[- ]?zoom\b", "fast move closer"),
    (r"\bdolly (?:in|forward)\b", "move forward"),
    (r"\bdolly (?:out|back)\b", "move back"),
    (r"\btruck (left|right)\b", r"slide \1"),
    (r"\brack[- ]?focus\b", "focus change"),
    (r"\bmotion blur\b", "speed"),
]

# Words that show the prompt gives a way from one place to another.
WAY_WORDS = re.compile(
    r"\b(door|doorway|corner|turns? quickly|quick turn|through the|walks? (?:out|into|in|through|past|to)|"
    r"steps? (?:out|into|through)|enters?|leaves?|hallway|archway|opening|around the|round the)\b", re.I)

STAYS_WORDS = re.compile(r"\b((?:stays?|remains?) (?:the same|itself|herself|himself|themselves|unchanged))\b", re.I)

# Sentences that narrate a change of scene ("The scene transitions from the
# hallway into a cozy room") ask the model for the fade the bridge exists to
# avoid. They are dropped when the rest of the prompt still says what happens.
# Inferred from the dissolves the lab's picture-only prompts gave; a sentence
# of this kind has not been rendered on its own.
FADE_SENTENCE = re.compile(r"\b(transition(?:s|ing)?|shifts?|fades?|fading|dissolves?|dissolving|morph(?:s|ing)?|"
                           r"blends?|cross-?fades?)\b", re.I)


class BridgeWriteError(ValueError):
    """A request the writer does not take, or no usable answer; shown as given."""


# ── the two end pictures ──────────────────────────────────────────────────

def _work_dir() -> Path:
    from backend.services import clip_bridge
    d = clip_bridge.root_dir() / "_write"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _frame(video: str, at: Optional[float], last: bool) -> Path:
    """One picture from ``video``: at ``at`` seconds, else its first or last
    frame. Kept under clip_bridges/_write, named by the video and moment, so a
    second press reads the same file and its description."""
    p = Path(video)
    try:
        stamp = p.stat().st_mtime
    except OSError as e:
        raise BridgeWriteError(f"{p.name} cannot be read") from e
    key = hashlib.sha1(f"{p.resolve()}|{stamp}|{at}|{last}".encode()).hexdigest()[:16]
    out = _work_dir() / f"{key}.png"
    if out.exists():
        return out
    if at is not None:
        # The bridge leaves from the frame just before clip A's cut.
        seek = max(float(at) - (0.05 if last else 0.0), 0.0)
        args = ["-ss", f"{seek:.3f}", "-i", str(p), "-frames:v", "1"]
    elif last:
        args = ["-sseof", "-0.5", "-i", str(p), "-update", "1"]
    else:
        args = ["-i", str(p), "-frames:v", "1"]
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", *args, str(out)], check=True, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        raise BridgeWriteError(f"a picture could not be taken from {p.name}") from e
    if not out.exists():
        raise BridgeWriteError(f"a picture could not be taken from {p.name}")
    return out


def _describe(picture: Path) -> str:
    """What the picture shows, from the vision model; cached beside it."""
    cached = picture.with_suffix(".txt")
    if cached.exists():
        return cached.read_text().strip()
    from backend.services import long_shot
    text = (long_shot._caption(str(picture)) or "").strip()
    if text:
        cached.write_text(text)
    return text


# ── the chat model ────────────────────────────────────────────────────────

def _route() -> Dict[str, Any]:
    """The chat model to ask and how: the render-time model while a job holds
    the GPU (as the prompt wand does), else the director's first choice."""
    from backend.services.music_video_director import _director_candidates
    from backend.services.prompt_wand import _render_time_route
    route = _render_time_route()
    kw = route["kwargs"]
    model = (kw.get("models") or [None])[0] or _director_candidates(None)[0]
    return {"model": model, "keep_alive": kw.get("keep_alive"), "options": dict(kw.get("options") or {}),
            "status": route["status"]}


def _ask(route: Dict[str, Any], messages: List[Dict[str, str]], temperature: float, seed: Optional[int]) -> Dict[str, Any]:
    import ollama
    from backend.utils.ollama_resource_manager import request_options, think_payload
    # The model's sized window unless the render-time route set one: a fixed
    # window reloads a model Keep ready pinned, and Ollama then hangs.
    options = request_options(route["model"], **{"temperature": temperature, "num_predict": 1024, **route["options"]})
    if seed is not None:
        options["seed"] = seed
    extra = {"keep_alive": route["keep_alive"]} if route.get("keep_alive") is not None else {}
    try:
        resp = ollama.chat(model=route["model"], format="json", messages=messages, options=options,
                           **think_payload(route["model"]), **extra)
    except Exception as e:  # noqa: BLE001 — shown to the person as the wand's error
        raise BridgeWriteError(f"the chat model ({route['model']}) did not answer: {e}") from e
    try:
        data = json.loads(resp["message"]["content"])
    except (KeyError, TypeError, ValueError):
        data = None
    return data if isinstance(data, dict) else {}


# ── the rules, held in code ───────────────────────────────────────────────

def plain_words(prompt: str) -> str:
    """``prompt`` with film jargon replaced by the plain camera words that rendered."""
    for pattern, plain in JARGON:
        prompt = re.sub(pattern, plain, prompt, flags=re.I)
    return prompt


def drop_fade_sentences(prompt: str) -> str:
    """``prompt`` without sentences that narrate a change of scene, unless
    nothing else would be left."""
    sentences = re.split(r"(?<=[.!?])\s+", prompt.strip())
    kept = [x for x in sentences if not FADE_SENTENCE.search(x)]
    return " ".join(kept) if kept and len(kept) < len(sentences) else prompt


def gives_a_way(prompt: str) -> bool:
    return bool(WAY_WORDS.search(prompt))


def _first_sentence(text: str) -> str:
    s = re.split(r"(?<=[.!?])\s", (text or "").strip(), maxsplit=1)[0].rstrip(".!? ")
    return s[:1].lower() + s[1:] if s else ""


def quick_turn(prompt: str, b_caption: str) -> str:
    """``prompt`` with a quick turn of the camera onto clip B's picture added,
    the way across that rendered cleanly when nothing else was given."""
    landing = _first_sentence(b_caption)
    if not landing:
        return f"{prompt.rstrip()} The camera then turns quickly to the right to the next place."
    return f"{prompt.rstrip()} The camera then turns quickly to the right and lands on the next view: {landing[:1].upper() + landing[1:]}."


def stays_the_same(prompt: str, characters: List[str]) -> str:
    """``prompt`` with each named character said to stay the same, unless it says so already."""
    if STAYS_WORDS.search(prompt):
        return prompt
    names = [c.strip().rstrip(".") for c in characters if isinstance(c, str) and c.strip()][:MAX_CHARACTERS]
    if not names:
        return prompt
    said = " and ".join(names)
    said = said[:1].upper() + said[1:]
    verb = "stays" if len(names) == 1 else "each stay"
    return f"{prompt.rstrip()} {said} {verb} the same throughout."


def finish(data: Dict[str, Any], b_caption: str) -> Tuple[Optional[str], List[str]]:
    """The prompt from one answer with the rules applied, and which rule
    changed it; None when the answer has no prompt or gives no way between
    two places (the caller asks again once)."""
    prompt = " ".join(str(data.get("prompt") or "").split())
    if not prompt:
        return None, []
    applied = []
    plain = plain_words(prompt)
    if plain != prompt:
        applied.append("plain_words")
        prompt = plain
    unfaded = drop_fade_sentences(prompt)
    if unfaded != prompt:
        applied.append("no_fade_words")
        prompt = unfaded
    if data.get("same_place") is False and not gives_a_way(prompt):
        return None, applied
    chars = data.get("characters") if isinstance(data.get("characters"), list) else []
    stayed = stays_the_same(prompt, chars)
    if stayed != prompt:
        applied.append("stays_the_same")
    return stayed, applied


def _user_message(sentence: str, a_caption: str, b_caption: str, guidance: List[str]) -> str:
    lines = [f"Clip A ends on: {a_caption or '(no description could be made)'}",
             f"Clip B starts on: {b_caption or '(no description could be made)'}",
             f"The person wants: {sentence}" if sentence else "The person gave no words."]
    lines += guidance
    return "\n".join(lines)


def _one(route: Dict[str, Any], user: str, b_caption: str, temperature: float,
         seed: Optional[int]) -> Tuple[str, List[str]]:
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
    data = _ask(route, messages, temperature, seed)
    prompt, applied = finish(data, b_caption)
    if prompt:
        return prompt, applied
    # One corrective turn, saying what was missing.
    why = ("The answer had no prompt." if not str(data.get("prompt") or "").strip() else
           "The two pictures are in different places, but the prompt does not say how the shot gets from one to "
           "the other. Add it: a doorway, a corner, or the camera turning quickly.")
    messages += [{"role": "assistant", "content": json.dumps(data)}, {"role": "user", "content": why}]
    retry = _ask(route, messages, temperature, seed)
    prompt, applied = finish(retry, b_caption)
    if prompt:
        return prompt, applied + ["asked_again"]
    raw = " ".join(str(retry.get("prompt") or data.get("prompt") or "").split())
    if not raw:
        raise BridgeWriteError(f"the chat model ({route['model']}) wrote no prompt for this bridge")
    chars = (retry.get("characters") if isinstance(retry.get("characters"), list) else None) or \
        (data.get("characters") if isinstance(data.get("characters"), list) else [])
    turned = quick_turn(drop_fade_sentences(plain_words(raw)), b_caption)
    return stays_the_same(turned, chars), ["quick_turn"]


def write(clip_a: str, clip_b: str, *, sentence: str = "", a_end: Optional[float] = None,
          b_start: Optional[float] = None, direction: Optional[str] = None,
          instruction: Optional[str] = None) -> Dict[str, Any]:
    """Write the bridge prompt from ``sentence`` (may be empty) and the two
    end pictures. Returns ``{"prompts": [prompt], "changed", "status",
    "rules"}``; with ``direction="variations"``, ``variations`` holds up to
    three different takes instead. ``rules`` names what code changed."""
    sentence = " ".join(str(sentence or "").split())
    instruction = " ".join(str(instruction or "").split())
    if len(sentence) > MAX_SENTENCE_CHARS:
        raise BridgeWriteError(f"Keep what happens under {MAX_SENTENCE_CHARS} characters.")
    if len(instruction) > MAX_INSTRUCTION_CHARS:
        raise BridgeWriteError(f"Keep the instruction under {MAX_INSTRUCTION_CHARS} characters.")
    if direction is not None and direction not in DIRECTIONS:
        raise BridgeWriteError(f"direction must be one of {', '.join(DIRECTIONS)}")

    a_caption = _describe(_frame(clip_a, a_end, last=True))
    b_caption = _describe(_frame(clip_b, b_start, last=False))
    guidance = []
    if direction == "shorter":
        guidance.append("Make the prompt shorter: at most 2 sentences and 40 words, keeping what happens and "
                        "the camera.")
    if instruction:
        guidance.append(f'Apply this change the person asked for: "{instruction}". Change only what it asks.')
    route = _route()
    user = _user_message(sentence, a_caption, b_caption, guidance)

    if direction == "variations":
        takes, seen = [], {" ".join(sentence.lower().split())}
        for i in range(VARIATION_COUNT):
            user_i = user + ("\nWrite a version that differs from the obvious one in how the camera moves "
                             "or the way between the two places.")
            prompt, _ = _one(route, user_i, b_caption, 0.9, 101 + i)
            key = " ".join(prompt.lower().split())
            if key not in seen:
                seen.add(key)
                takes.append(prompt)
        logger.info("Bridge writer (%s): %d variation(s)", route["model"], len(takes))
        return {"prompts": [sentence], "variations": takes, "changed": len(takes), "status": route["status"],
                "a_caption": a_caption, "b_caption": b_caption}

    prompt, applied = _one(route, user, b_caption, 0.3, None)
    logger.info("Bridge writer (%s): written%s", route["model"], f"; code applied {', '.join(applied)}" if applied else "")
    return {"prompts": [prompt], "changed": int(prompt != sentence), "status": route["status"], "rules": applied,
            "a_caption": a_caption, "b_caption": b_caption}
