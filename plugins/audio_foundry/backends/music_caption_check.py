"""Keep ACE-Step 1.5's planned caption to what the person asked for.

The 1.7B planner (acestep-5Hz-lm-1.7B) expands a description under one fixed
instruction from upstream ACE-Step, "Format the user's input into a more
detailed and specific musical description:", sampled at temperature 0.85. It
was fine-tuned on that instruction, so the instruction cannot be reworded
here, and nothing in it tells the model to stay in the requested style. On
2026-11-28 a request for "gritty 90s grunge rock, distorted guitars, heavy
drums, raspy male vocals" came back with a caption that cut to "contemplative
folk" halfway through, which the DiT then rendered.

This check reads the caption sentence by sentence and drops a sentence that
  - names a genre from a family the request does not name (only when the
    request names a genre; an influence such as "folk-tinged" is detail),
  - names the opposite vocal gender to the one requested, or
  - describes an abrupt switch or a contrasting section when the request did
    not ask for any change.
Added detail that stays in the requested style passes. When nothing is left,
or what is left no longer carries a requested genre, the caption becomes the
person's own text.

Word lists, not a model: it runs in the sidecar's main venv with no GPU and
gives the same answer every time.
"""
from __future__ import annotations

import re
from typing import Any

# Genre terms and the families they belong to. A compound ("blues rock") sits
# in both of its families, so either side of the request accepts it. Only
# words that name a style when they appear are listed: "ambient pads",
# "jazzy chords" or "soulful vocal" are detail, not a genre change.
_GENRES: dict[str, tuple[str, ...]] = {
    # rock
    "rock": ("rock",), "hard rock": ("rock",), "alternative rock": ("rock",),
    "alt-rock": ("rock",), "alt rock": ("rock",), "indie rock": ("rock",),
    "grunge": ("rock",), "post-grunge": ("rock",), "punk": ("rock",),
    "pop-punk": ("rock", "pop"), "pop punk": ("rock", "pop"), "emo": ("rock",),
    "metal": ("rock",), "heavy metal": ("rock",), "nu-metal": ("rock",),
    "nu metal": ("rock",), "shoegaze": ("rock",), "stoner rock": ("rock",),
    "sludge": ("rock",), "post-rock": ("rock",), "math rock": ("rock",),
    "garage rock": ("rock",), "psychedelic rock": ("rock",), "prog rock": ("rock",),
    # folk and country
    "folk": ("folk",), "indie folk": ("folk",), "americana": ("folk", "country"),
    "bluegrass": ("folk", "country"), "singer-songwriter": ("folk",),
    "country": ("country",), "folk rock": ("folk", "rock"),
    "country rock": ("country", "rock"),
    # pop
    "pop": ("pop",), "synth-pop": ("pop", "electronic"), "synthpop": ("pop", "electronic"),
    "k-pop": ("pop",), "j-pop": ("pop",), "dance-pop": ("pop", "electronic"),
    "electropop": ("pop", "electronic"), "indie pop": ("pop",), "pop rock": ("pop", "rock"),
    # electronic
    "edm": ("electronic",), "electronic": ("electronic",), "techno": ("electronic",),
    "trance": ("electronic",), "dubstep": ("electronic",), "drum and bass": ("electronic",),
    "drum & bass": ("electronic",), "dnb": ("electronic",), "synthwave": ("electronic",),
    "deep house": ("electronic",), "tech house": ("electronic",),
    "house music": ("electronic",), "progressive house": ("electronic",),
    "chiptune": ("electronic",), "hardstyle": ("electronic",), "breakbeat": ("electronic",),
    "eurodance": ("electronic",), "electronica": ("electronic",),
    # hip hop
    "hip hop": ("hiphop",), "hip-hop": ("hiphop",), "rap": ("hiphop",), "trap": ("hiphop",),
    "boom bap": ("hiphop",), "grime": ("hiphop",),
    "rap rock": ("hiphop", "rock"), "rap metal": ("hiphop", "rock"),
    # r&b, soul, funk
    "r&b": ("rnb",), "rnb": ("rnb",), "soul": ("rnb",), "neo-soul": ("rnb",),
    "funk": ("rnb",), "disco": ("rnb", "electronic"), "motown": ("rnb",),
    # jazz and blues
    "jazz": ("jazz",), "bebop": ("jazz",), "bossa nova": ("jazz", "latin"),
    "smooth jazz": ("jazz",), "big band": ("jazz",), "jazz fusion": ("jazz",),
    "blues": ("blues",), "delta blues": ("blues",), "blues rock": ("blues", "rock"),
    # classical
    "classical": ("classical",), "baroque": ("classical",), "opera": ("classical",),
    "chamber music": ("classical",),
    # reggae, latin, gospel
    "reggae": ("reggae",), "ska": ("reggae",), "dancehall": ("reggae",), "dub": ("reggae",),
    "reggaeton": ("latin",), "salsa": ("latin",), "bachata": ("latin",),
    "cumbia": ("latin",), "flamenco": ("latin",), "tango": ("latin",), "samba": ("latin",),
    "gospel": ("gospel",),
}

# Longest first, so "blues rock" is read before "blues" and "rock". "rock" in
# "rock-solid" is not a genre.
_GENRE_RE = re.compile(
    r"(?<![\w-])("
    + "|".join(re.escape(term) for term in sorted(_GENRES, key=len, reverse=True))
    + r")(?![\w&]|-(?:solid|steady))",
    re.IGNORECASE,
)

# A genre written as an influence on the requested style is detail.
_INFLUENCE_AFTER_RE = re.compile(
    r"^(?:-|\s)?(?:tinged|inspired|influenced|flavou?red|leaning|infused)\b"
    r"|^\s+(?:influences?|undertones?|elements?|touches|flavou?rs?|accents?)\b",
    re.IGNORECASE,
)
_INFLUENCE_BEFORE_RE = re.compile(
    r"\b(?:hints? of|touch(?:es)? of|elements? of|nods? to|shades? of|flavou?rs? of|"
    r"influences? (?:of|from)|dash of|traces? of|a bit of)\s+(?:\w+\s+){0,2}$",
    re.IGNORECASE,
)

# A genre naming one instrument's colour ("funk bass", "trap hi-hats").
_ELEMENT_AFTER_RE = re.compile(
    r"^\s+(?:guitars?|bass(?:line)?s?|drums?|beats?|hi-?hats?|chords?|horns?|piano|organ|"
    r"samples?|riffs?|grooves?|rhythms?|percussion|fiddles?|banjos?|strings|synths?|licks?)\b",
    re.IGNORECASE,
)

# Only the plain words: "tenor", "alto" and "baritone" are saxophones as often
# as voices.
_MALE_RE = re.compile(r"\bmale\b", re.IGNORECASE)
_FEMALE_RE = re.compile(r"\bfemale\b", re.IGNORECASE)

# Wording that describes the song turning into something else. Section
# names the lyrics already carry ("builds into the chorus") are not here.
_SWITCH_RES = (
    re.compile(r"\b(?:half-?way|midway|mid-way|second half)\b", re.IGNORECASE),
    re.compile(r"\bcontrasting\s+(?:section|part|passage|segment|half)\b", re.IGNORECASE),
    re.compile(
        r"\babrupt(?:ly)?\b[^.]*\b(?:cuts?|switch(?:es)?|shifts?|changes?|transition(?:s|ing)?)\b"
        r"|\b(?:cuts?|switch(?:es)?|shifts?|changes?|transition(?:s|ing)?)\s+abruptly\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:genre|style|stylistic)\s+(?:shift|change|switch)\b", re.IGNORECASE),
)

# A request that asks for a change of its own lets the planner describe one.
_REQUEST_ASKS_FOR_CHANGE_RE = re.compile(
    r"\b(?:contrast\w*|switch\w*|shift\w*|chang\w*|transition\w*|half-?way|midway|"
    r"second half|two[- ]part|medley|breakdown|turns? into|becomes?)\b"
    r"|\bquiet\b.*\bloud\b|\bloud\b.*\bquiet\b|\bsoft\b.*\bheavy\b",
    re.IGNORECASE,
)

_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")


def _genre_families(
    text: str, *, skip_influences: bool, skip_elements: bool = False,
) -> list[tuple[str, frozenset[str]]]:
    found = []
    for match in _GENRE_RE.finditer(text or ""):
        after = text[match.end():]
        if skip_influences and (
            _INFLUENCE_AFTER_RE.match(after)
            or _INFLUENCE_BEFORE_RE.search(text[: match.start()])
        ):
            continue
        if skip_elements and _ELEMENT_AFTER_RE.match(after):
            continue
        term = match.group(1).lower()
        found.append((term, frozenset(_GENRES[term])))
    return found


def _vocal_gender(text: str) -> str:
    male = bool(_MALE_RE.search(text or ""))
    female = bool(_FEMALE_RE.search(text or ""))
    if male and not female:
        return "male"
    if female and not male:
        return "female"
    return ""


def _families(text: str) -> set[str]:
    out: set[str] = set()
    for _term, families in _genre_families(text, skip_influences=False):
        out |= families
    return out


def sentence_problems(sentence: str, request: str, *, opening: bool = True) -> list[str]:
    """Why ``sentence`` departs from ``request``. Empty when it keeps to it.

    ``opening`` is the caption's first sentence, where the planner states the
    track's style: there "jazz piano" is the genre, while in a later sentence
    of a rock caption it is one instrument's colour.
    """
    problems: list[str] = []
    wanted = _families(request)
    if wanted:
        anchored = bool(_families(sentence) & wanted)
        elements_are_detail = anchored or not opening
        for term, families in _genre_families(
            sentence, skip_influences=True, skip_elements=elements_are_detail,
        ):
            if not families & wanted:
                problems.append(f"genre not asked for: {term}")
    asked_voice = _vocal_gender(request)
    if asked_voice:
        other = _FEMALE_RE if asked_voice == "male" else _MALE_RE
        hit = other.search(sentence)
        if hit:
            problems.append(f"vocal not asked for: {hit.group(0).lower()}")
    if not _REQUEST_ASKS_FOR_CHANGE_RE.search(request or ""):
        for pattern in _SWITCH_RES:
            hit = pattern.search(sentence)
            if hit:
                problems.append(f"section change not asked for: {' '.join(hit.group(0).split())[:40]}")
                break
    return problems


def keep_caption_to_request(caption: str, request: str) -> tuple[str, dict[str, Any] | None]:
    """The caption with sentences that leave the request removed.

    Returns ``(caption, report)``. ``report`` is None when the caption passed
    unchanged; otherwise it names each sentence removed and why, the planner's
    caption, and whether the request text replaced the caption.
    """
    caption = " ".join((caption or "").split())
    request = " ".join((request or "").split())
    if not caption or not request:
        return caption, None
    sentences = [s for s in _SENTENCE_RE.split(caption) if s.strip()]
    kept: list[str] = []
    removed: list[dict[str, Any]] = []
    for index, sentence in enumerate(sentences):
        problems = sentence_problems(sentence, request, opening=index == 0)
        if problems:
            removed.append({"sentence": sentence, "reasons": problems})
        else:
            kept.append(sentence)
    if not removed:
        return caption, None

    repaired = " ".join(kept).strip()
    wanted = _families(request)
    fell_back = not repaired or bool(wanted and not (_families(repaired) & wanted))
    if fell_back:
        repaired = request
    return repaired, {
        "removed": removed,
        "planner_caption": caption,
        "fell_back_to_request": fell_back,
    }
