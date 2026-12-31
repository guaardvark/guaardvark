"""The plan: one fixed shape, checked and repaired by code.

A small model on a CPU writes good sentences and unreliable structure, so nothing
downstream trusts what it returns. ``normalise`` turns any reply into a plan that
will render: every field bounded, every shot a real template, every piece of text
measured against the layout that will draw it. What it changes is reported, and a
number the person never gave is either removed from a chart or stat or flagged on
the plan card, so a video does not state a figure nobody supplied.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from backend.services.varkvid import design
from backend.services.varkvid.scene import STOP_WORDS, Frame, Scene, SceneContext, parse_number, word_key
from backend.services.varkvid.templates import BUILDERS, FIELDS, Overflow

# Spoken pace in words per second, measured on Kokoro am_michael and Piper ryan-high
# over the 2026-11-01 sample scripts: 2.4 to 2.7 with sentence gaps.
WORDS_PER_SECOND = 2.5
SECONDS_PER_SHOT = 7.0
# How long a shot stays up at least: nothing under SHORTEST_SHOT_S, and time for its
# words to arrive and be read beside the captions, with a glance for each row.
SHORTEST_SHOT_S = 4.0
ARRIVE_S = 1.2
READ_WORDS_PER_SECOND = 2.4
ROW_S = 0.45
MAX_HOLD_S = 20.0
MAX_WORDS_PER_SHOT = 42
MIN_SHOTS = 3
MAX_SHOTS = 16
LENGTHS = (30, 60, 90, 120)
# The length a brief gets when it says too little to size the video by.
DEFAULT_LENGTH = 60
# The hook and the close take about ten seconds between them (writer.shot_count).
ENDS_SECONDS = 10.0
_POINT = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)])\s+\S", re.MULTILINE)

MOODS = {
    # mood -> (style, music mood)
    "upbeat": ("cool", "upbeat"),
    "calm": ("calm", "calm"),
    "serious": ("serious", "tense"),
    "warm": ("inspiration", "calm"),
    "playful": ("fun", "playful"),
    "natural": ("calm", "calm"),
    "techy": ("high-tech", "tense"),
    "bold": ("badass", "tense"),
    "elegant": ("suave", "calm"),
    "driven": ("motivation", "upbeat"),
}

PLANNED_KINDS = ("title", "statement", "stat", "list", "steps", "compare", "quote", "chart", "closing")

_MARKUP = re.compile(r"[*_#`~|]|\[[^\]]*\]|\([^)]*(?:music|pause|sfx|beat)[^)]*\)", re.IGNORECASE)
# A speaker or shot label opens a line, or follows a stage direction on the same
# line ("[music swells] Narrator: ..."). The same words inside a sentence are
# the person's own text and stay.
_LABEL = re.compile(
    r"(?:^|(?<=[\]\)]))[ \t]*(?:narrator|voice\s*over|vo|shot\s*\d+|scene\s*\d+)[ \t]*[:\-][ \t]*",
    re.IGNORECASE | re.MULTILINE)
_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿]")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100, "thousand": 1000,
}


# A field name typed inside a sentence marks where a small model lost the thread.
_FIELD_LEAK = re.compile(r"\b(?:show|say|items|kind|number|bars|left_?title|right_?title|left_?items|right_?items)\s*:", re.IGNORECASE)


def clean_text(value: Any) -> str:
    text = str(value or "")
    leak = _FIELD_LEAK.search(text)
    if leak:
        text = text[:leak.start()]
    text = _LABEL.sub(" ", text)
    text = _EMOJI.sub("", _MARKUP.sub("", text))
    text = " ".join(text.split()).strip(" -–—:;,")
    return text.strip('"“”')


def shorten(text: str, limit: int) -> str:
    """Trim to ``limit`` characters at a word boundary, never mid-word and with no dots added."""
    text = clean_text(text)
    if len(text) <= limit:
        return text
    cut = text[:limit + 1].rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:-–—")


def _known_numbers(text: str) -> Set[str]:
    """Numbers a text contains, normalised, with spelled-out ones as digits."""
    found = {n.replace(",", "").rstrip(".") for n in _NUMBER.findall(text)}
    for word in re.findall(r"[a-z]+", text.lower()):
        if word in _NUMBER_WORDS:
            found.add(str(_NUMBER_WORDS[word]))
    return found


def _unbacked(text: str, known: Set[str]) -> List[str]:
    return [n for n in (x.replace(",", "").rstrip(".") for x in _NUMBER.findall(text)) if n not in known]


def _strings(value: Any) -> List[str]:
    if isinstance(value, str):
        value = re.split(r"\n|;", value)
    if not isinstance(value, list):
        return []
    return [t for t in (clean_text(v) for v in value) if t]


def _ensure_sentence(text: str) -> str:
    if text and text[-1] not in ".!?":
        return text + "."
    return text


def _first_sentence(text: str) -> str:
    match = re.match(r"(.+?[.!?])(\s|$)", text)
    return match.group(1) if match else text


def _highlight(heading: str) -> List[str]:
    """The word of a heading worth colouring: its longest word that carries meaning."""
    words = [w for w in heading.split() if len(word_key(w)) >= 5 and word_key(w) not in STOP_WORDS]
    if not words:
        return []
    return [max(words, key=lambda w: len(word_key(w))).strip(".,:;!?\"'")]


def _spoken_words(shots: Sequence[Dict]) -> int:
    return sum(len(s.get("narration", "").split()) for s in shots)


def _on_screen(shot: Dict) -> Tuple[int, int]:
    """The words a shot puts on screen, captions aside, and the rows they come in."""
    rows = [row for name in ("items", "left_items", "right_items") for row in shot.get(name) or []]
    rows += [str(bar.get("label") or "") for bar in shot.get("bars") or [] if isinstance(bar, dict)]
    lines = [shot.get(name) for name in ("heading", "kicker", "value", "label", "left_title", "right_title",
                                         "attribution", "action")]
    return sum(len(str(text or "").split()) for text in [*lines, *rows]), len(rows)


def shortest_seconds(shot: Dict) -> float:
    """The least time a shot stays up, however short its narration: long enough to read what is on it.

    A nine-word line over a three-row list was gone in 4.4 s, before the last row could be read.
    """
    words, rows = _on_screen(shot)
    return max(SHORTEST_SHOT_S, ARRIVE_S + words / READ_WORDS_PER_SECOND + rows * ROW_S)


def held_seconds(shot: Dict) -> float:
    """The extra time a person asked a shot to stay up."""
    try:
        return min(MAX_HOLD_S, max(0.0, float(shot.get("hold") or 0)))
    except (TypeError, ValueError):
        return 0.0


def estimated_seconds(shots: Sequence[Dict]) -> float:
    return sum(max(len(s.get("narration", "").split()) / WORDS_PER_SECOND + 0.95, shortest_seconds(s)) + held_seconds(s)
               for s in shots)


def auto_seconds(brief: str) -> int:
    """The length to ask for when the caller names none, read from the brief.

    An outline (two or more lines opening with -, *, a bullet or "1.") gets a
    shot per point, SECONDS_PER_SHOT each plus ENDS_SECONDS for the hook and
    close. Anything else is taken as the script and gets its reading time at
    WORDS_PER_SECOND, but never less than DEFAULT_LENGTH: a sentence or a
    paragraph describing the video is not a 30-second script. An outline's
    reading time is its floor too. The result is rounded up to the next of
    LENGTHS and capped at the longest, so a long document is condensed rather
    than refused.
    """
    text = brief or ""
    reading = len(text.split()) / WORDS_PER_SECOND
    points = len(_POINT.findall(text))
    if points >= 2:
        wanted = max(ENDS_SECONDS + points * SECONDS_PER_SHOT, reading)
    else:
        wanted = max(DEFAULT_LENGTH, reading)
    return next((length for length in LENGTHS if length >= wanted), LENGTHS[-1])


_LENGTH_SECONDS = re.compile(r"\b(\d{1,3})(?:\s*|-)(?:s|secs?|seconds?)\b", re.IGNORECASE)
_LENGTH_MINUTES = re.compile(r"\b(\d)(?:\s*|-)(?:mins?|minutes?)\b", re.IGNORECASE)
# A number under this in an instruction is about one shot ("make shot 2 3 seconds
# longer"), not the length of the whole video.
_MIN_NAMED_LENGTH = 20


def length_in(instruction: str) -> Optional[int]:
    """The video length a change instruction names ("about 30 seconds", "2 minutes"),
    as the nearest of LENGTHS; None when it names none."""
    text = instruction or ""
    found = _LENGTH_SECONDS.search(text)
    wanted = int(found.group(1)) if found else None
    if wanted is None:
        found = _LENGTH_MINUTES.search(text)
        wanted = int(found.group(1)) * 60 if found else None
    if wanted is None or wanted < _MIN_NAMED_LENGTH:
        return None
    return min(LENGTHS, key=lambda length: abs(length - wanted))


class _Report:
    def __init__(self) -> None:
        self.notes: List[Dict] = []
        self.repairs = 0

    def changed(self, code: str, shot: Optional[int] = None, **detail: Any) -> None:
        self.repairs += 1
        self.notes.append({"level": "changed", "code": code, "shot": shot, **detail})

    def check(self, code: str, shot: Optional[int] = None, **detail: Any) -> None:
        self.notes.append({"level": "check", "code": code, "shot": shot, **detail})


def _shape_shot(raw: Dict, index: int, known: Set[str], report: _Report) -> Optional[Dict]:
    """One shot of the reply as a template's fields, or None when nothing usable came back."""
    kind = str(raw.get("kind") or raw.get("template") or "").strip().lower()
    if kind not in PLANNED_KINDS:
        report.changed("unknown_kind", index, kind=kind)
        kind = "statement"
    if _FIELD_LEAK.search(str(raw.get("say") or "")):
        report.changed("field_name_cut_from_narration", index)
    say = clean_text(raw.get("say") or raw.get("narration"))
    show = clean_text(raw.get("show") or raw.get("heading") or raw.get("title"))
    items = _strings(raw.get("items"))
    if not say and not show:
        report.changed("empty_shot", index)
        return None
    say = _ensure_sentence(say or show)
    show = show or _first_sentence(say)

    shot: Dict[str, Any] = {"template": kind, "narration": say}

    if kind == "stat":
        value = clean_text(raw.get("number") or raw.get("value"))
        if not value:
            value, show = _number_in(show, known, show)
        info = parse_number(value)
        if not info or _unbacked(value, known):
            report.changed("stat_number_not_given", index, value=value)
            kind = "statement"
            shot["template"] = kind
        else:
            shot.update(value=shorten(value, FIELDS["stat"]["value"]["chars"]),
                        label=shorten(show, FIELDS["stat"]["label"]["chars"]))
            return shot

    if kind == "chart":
        bars = []
        for bar in raw.get("bars") or []:
            if isinstance(bar, dict) and parse_number(str(bar.get("value", ""))):
                value = clean_text(bar.get("value"))
                if not _unbacked(value, known):
                    bars.append({"label": shorten(bar.get("label", ""), 24), "value": value})
        if len(bars) >= FIELDS["chart"]["bars"]["min"] and len({b["value"] for b in bars}) > 1:
            shot.update(heading=shorten(show, FIELDS["chart"]["heading"]["chars"]),
                        bars=bars[:FIELDS["chart"]["bars"]["max"]])
            return shot
        report.changed("chart_numbers_not_given", index)
        kind = "list" if len(items) >= 2 else "statement"
        shot["template"] = kind

    if kind in ("list", "steps"):
        spec = FIELDS[kind]["items"]
        trimmed = [shorten(i, spec["chars"]) for i in items[:spec["max"]]]
        if len(trimmed) >= spec["min"]:
            shot.update(heading=shorten(show, FIELDS[kind]["heading"]["chars"]), items=trimmed)
            return shot
        report.changed("list_too_short", index)
        kind = "statement"
        shot["template"] = kind

    if kind == "compare":
        left, right = _strings(raw.get("left_items")), _strings(raw.get("right_items"))
        lt, rt = clean_text(raw.get("left_title")), clean_text(raw.get("right_title"))
        if left and right and lt and rt:
            spec = FIELDS["compare"]["left_items"]
            shot.update(left_title=shorten(lt, 22), right_title=shorten(rt, 22),
                        left_items=[shorten(i, spec["chars"]) for i in left[:spec["max"]]],
                        right_items=[shorten(i, spec["chars"]) for i in right[:spec["max"]]])
            return shot
        report.changed("compare_incomplete", index)
        kind = "statement"
        shot["template"] = kind

    limit = FIELDS[kind]["heading"]["chars"]
    if len(show) > limit:
        show = shorten(_first_sentence(show), limit)
    shot["heading"] = show
    if kind in ("title", "statement", "closing"):
        shot["highlight"] = _highlight(show)
    if kind == "quote" and raw.get("attribution"):
        shot["attribution"] = shorten(raw["attribution"], 50)
    return shot


_LEADING_NUMBER = re.compile(r"^(?P<prefix>[$€£]?)(?P<number>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>%|percent\b)?\s*(?P<rest>.*)$", re.IGNORECASE)


def _number_in(text: str, known: Set[str], fallback_label: str) -> Tuple[str, str]:
    """A figure at the front of a line, split from what it measures, if the person gave it."""
    match = _LEADING_NUMBER.match(text.strip())
    if not match or not match.group("rest").strip():
        return "", fallback_label
    number = match.group("number").replace(",", "")
    if number not in known:
        return "", fallback_label
    unit = "%" if match.group("unit") else ""
    return f'{match.group("prefix")}{match.group("number")}{unit}', match.group("rest").strip()


_PERCENT_INSIDE = re.compile(r"^(?P<before>.*?)\b(?P<number>\d[\d,]*(?:\.\d+)?)\s*(?:%|percent\b)(?P<after>.*)$", re.IGNORECASE)


def _percent_in(text: str, known: Set[str]) -> Tuple[str, str]:
    """A percentage anywhere in a line, as the figure and the words around it."""
    match = _PERCENT_INSIDE.match(text.strip())
    if not match or match.group("number").replace(",", "") not in known:
        return "", ""
    label = " ".join(f'{match.group("before")} {match.group("after")}'.split()).strip(" ,.:;-")
    return (f'{match.group("number")}%', label) if label else ("", "")


def _promote_numbers(shots: List[Dict], known: Set[str]) -> None:
    """A big line built on a real figure reads better as that figure counting up."""
    for i, shot in enumerate(shots):
        if shot["template"] != "statement" or (i and shots[i - 1]["template"] == "stat"):
            continue
        value, label = _number_in(shot.get("heading", ""), known, "")
        if not value:
            value, label = _percent_in(shot.get("heading", ""), known)
        if value and len(value) <= FIELDS["stat"]["value"]["chars"]:
            shot.pop("heading", None)
            shot.pop("highlight", None)
            shot.update(template="stat", value=value, label=shorten(label, FIELDS["stat"]["label"]["chars"]))


def _limit_words(shot: Dict, index: int, report: _Report) -> None:
    words = shot["narration"].split()
    if len(words) <= MAX_WORDS_PER_SHOT:
        return
    sentences = re.split(r"(?<=[.!?])\s+", shot["narration"])
    kept: List[str] = []
    count = 0
    for sentence in sentences:
        length = len(sentence.split())
        if kept and count + length > MAX_WORDS_PER_SHOT:
            break
        kept.append(sentence)
        count += length
    text = " ".join(kept)
    if len(text.split()) > MAX_WORDS_PER_SHOT:
        text = _ensure_sentence(" ".join(text.split()[:MAX_WORDS_PER_SHOT]).rstrip(",;:"))
    shot["narration"] = text
    report.changed("narration_shortened", index)


def _opening(shots: List[Dict], title: str, report: _Report) -> None:
    if shots and shots[0]["template"] == "title":
        return
    if shots and shots[0]["template"] == "statement":
        shots[0]["template"] = "title"
        shots[0]["heading"] = shorten(title or shots[0]["heading"], FIELDS["title"]["heading"]["chars"])
        shots[0]["highlight"] = _highlight(shots[0]["heading"])
        report.changed("opening_made_title", 0)
        return
    shots.insert(0, {"template": "title", "heading": shorten(title, FIELDS["title"]["heading"]["chars"]),
                     "highlight": _highlight(title), "narration": _ensure_sentence(title)})
    report.changed("opening_added", 0)


def _ending(shots: List[Dict], summary: str, report: _Report) -> None:
    last = shots[-1]
    if last["template"] == "closing":
        return
    if last["template"] == "statement" and len(shots) > 1:
        last["template"] = "closing"
        report.changed("ending_made_closing", len(shots) - 1)
        return
    line = _first_sentence(summary) or "Thanks for watching."
    shots.append({"template": "closing", "heading": shorten(line, FIELDS["closing"]["heading"]["chars"]),
                  "highlight": _highlight(line), "narration": _ensure_sentence(line)})
    report.changed("ending_added", len(shots) - 1)


def _middle_only(shots: List[Dict], report: _Report) -> None:
    """A title or closing in the middle reads as the video ending early."""
    for i, shot in enumerate(shots[1:-1], 1):
        if shot["template"] in ("title", "closing"):
            shot["template"] = "statement"
            report.changed("mid_title_made_statement", i)


def _fit_length(shots: List[Dict], seconds: int, report: _Report) -> List[Dict]:
    """Drop shots from the middle until the video is near the asked length."""
    target = seconds * 1.2
    while len(shots) > MIN_SHOTS and estimated_seconds(shots) > target:
        index = max(range(1, len(shots) - 1), key=lambda i: (shots[i]["template"] == "statement", i))
        del shots[index]
        report.changed("shot_dropped_for_length", index)
    if estimated_seconds(shots) < seconds * 0.55:
        report.check("shorter_than_asked", None, seconds=round(estimated_seconds(shots)))
    return shots


class _Dry(SceneContext):
    """A context that lays a shot out and throws the pictures away."""

    dry = True

    def add(self, picture, name, start=0.0, **kwargs):  # noqa: D102
        from backend.services.varkvid.scene import Layer
        return Layer("", start, 1.0)

    def add_sequence(self, pictures, name, start):  # noqa: D102
        from backend.services.varkvid.scene import Layer
        return Layer("", start, 1.0)


def fits(shot: Dict, frame: Frame, look: design.Look) -> Tuple[bool, str]:
    """Whether a shot lays out in ``frame``, by running the code that will draw it."""
    words = [(w, i * 0.3, i * 0.3 + 0.28) for i, w in enumerate(shot.get("narration", "").split())]
    scene = Scene(0, shot["template"], 0.0, 8.0)
    ctx = _Dry(scene, frame, look, Path("."), words, 0.4, 7.4)
    try:
        BUILDERS[shot["template"]](ctx, dict(shot))
    except Overflow as e:
        return False, str(e)
    return True, ""


def _make_fit(shot: Dict, index: int, frames: Sequence[Frame], look: design.Look, report: _Report) -> None:
    """Shorten whatever overflows, a step at a time, in every shape the video will render."""
    for attempt in range(6):
        problems = [reason for ok, reason in (fits(shot, f, look) for f in frames) if not ok]
        if not problems:
            return
        report.changed("text_shortened_to_fit", index)
        for key in ("heading", "label", "action", "left_title", "right_title"):
            if isinstance(shot.get(key), str):
                shot[key] = shorten(shot[key], int(len(shot[key]) * 0.82))
        for key in ("items", "left_items", "right_items"):
            if isinstance(shot.get(key), list):
                shot[key] = [shorten(item, int(len(item) * 0.82)) for item in shot[key]]
    # Still too big: a plain statement of its first spoken sentence always fits.
    shot.clear()
    report.changed("shot_replaced", index)


def _reply_shots(data: Dict) -> List[Dict]:
    """The reply's shots in order, from the open/middle/close shape or a plain list."""
    if isinstance(data.get("shots"), list):
        return data["shots"]
    shots: List[Dict] = []
    if isinstance(data.get("open"), dict):
        shots.append({**data["open"], "kind": "title"})
    if isinstance(data.get("middle"), list):
        shots.extend(s for s in data["middle"] if isinstance(s, dict))
    if isinstance(data.get("close"), dict):
        shots.append({**data["close"], "kind": "closing"})
    return shots


def _covers_items(shot: Dict, index: int, report: _Report) -> None:
    """A list the voice does not read feels unfinished, so read out what it left out."""
    if shot["template"] not in ("list", "steps"):
        return
    said = {word_key(w) for w in shot["narration"].split()}
    missing = []
    for item in shot["items"]:
        words = [word_key(w) for w in item.split() if len(word_key(w)) > 3 and word_key(w) not in STOP_WORDS]
        if words and not any(w in said for w in words):
            missing.append(item)
    if missing:
        shot["narration"] = " ".join([shot["narration"], *(_ensure_sentence(m) for m in missing)])
        report.changed("items_added_to_narration", index)


def normalise(raw: Any, brief: str, *, seconds: int = 60, shapes: Sequence[str] = ("wide",),
              look: Optional[str] = None, facts: str = "") -> Dict:
    """Any planner reply, or nothing at all, as a plan that will render."""
    from backend.services.varkvid.render import SHAPES

    report = _Report()
    brief = clean_text(brief)
    known = _known_numbers(f"{brief} {facts}")
    data = raw if isinstance(raw, dict) else {}
    title = shorten(clean_text(data.get("title")) or _first_sentence(brief), FIELDS["title"]["heading"]["chars"])
    summary = clean_text(data.get("summary")) or brief
    mood = str(data.get("mood") or "").strip().lower()
    if mood not in MOODS:
        if mood:
            report.changed("unknown_mood", None, mood=mood)
        mood = "upbeat"
    chosen_look = design.look_id(look) or MOODS[mood][0]

    raw_shots = _reply_shots(data)
    shots: List[Dict] = []
    said_before: Set[str] = set()
    for i, item in enumerate(raw_shots[:MAX_SHOTS]):
        if isinstance(item, dict):
            shot = _shape_shot(item, i, known, report)
            if shot:
                key = word_key(shot["narration"])
                if key in said_before:
                    report.changed("repeated_shot_removed", i)
                    continue
                said_before.add(key)
                _covers_items(shot, i, report)
                _limit_words(shot, i, report)
                shots.append(shot)
    if len(shots) < MIN_SHOTS:
        report.check("planner_fallback", None)
        shots = _from_brief(brief, title)

    _opening(shots, title, report)
    _ending(shots, summary, report)
    _middle_only(shots, report)
    _promote_numbers(shots, known)
    shots = _fit_length(shots, seconds, report)

    look_obj = design.get_look(chosen_look)
    frames = [SHAPES[s] for s in shapes if s in SHAPES] or [SHAPES["wide"]]
    kept: List[Dict] = []
    for i, shot in enumerate(shots):
        spoken = shot.get("narration", "")
        _make_fit(shot, i, frames, look_obj, report)
        if not shot:
            shot = {"template": "statement", "narration": spoken,
                    "heading": shorten(_first_sentence(spoken), 80)}
            shot["highlight"] = _highlight(shot["heading"])
        for number in _unbacked(spoken, known):
            report.check("number_not_in_brief", len(kept), value=number)
        kept.append(shot)

    planned = {"title": title, "summary": shorten(summary, 240), "mood": mood, "look": chosen_look,
               "music": MOODS[mood][1], "seconds": seconds, "shots": kept, "notes": report.notes,
               "repairs": report.repairs, "estimated_seconds": round(estimated_seconds(kept))}
    cast = _speakers(data.get("speakers"), kept)
    if cast:
        planned["cast"] = cast
    return planned


_SPEAKER_NAME = re.compile(r"[A-Za-z][\w ]{0,23}")


def _speakers(value: Any, shots: Sequence[Dict]) -> Dict[str, str]:
    """The speakers a conversation names, when its narration really hands lines to them.

    Voices are left empty here; the service gives each one an installed voice.
    """
    if not isinstance(value, list):
        return {}
    names: List[str] = []
    for item in value[:3]:
        name = clean_text(item)
        if _SPEAKER_NAME.fullmatch(name) and name.lower() not in (n.lower() for n in names):
            names.append(name)
    said = " ".join(s.get("narration", "") for s in shots)
    if len(names) < 2 or not any(re.search(rf"(?:^|\s){re.escape(n)}:\s", said) for n in names):
        return {}
    return {name: "" for name in names}


def _from_brief(brief: str, title: str) -> List[Dict]:
    """A plain plan from the person's own words, when the planner gave nothing usable."""
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", brief) if s.strip()]
    shots: List[Dict] = [{"template": "title", "heading": title, "highlight": _highlight(title),
                          "narration": _ensure_sentence(title)}]
    for sentence in sentences[:4]:
        heading = shorten(sentence, FIELDS["statement"]["heading"]["chars"])
        shots.append({"template": "statement", "heading": heading, "highlight": _highlight(heading),
                      "narration": _ensure_sentence(sentence)})
    closing = "Thanks for watching."
    shots.append({"template": "closing", "heading": closing, "highlight": [], "narration": closing})
    return shots
