"""The shot book (shots/shotbook.json) and the model profiles (shots/models.json).

A recipe's 'sources' note is private: public_recipe() drops it, and named_sources() finds the
names from the notes in a prompt, so the writer can refuse any prompt that mentions one.

A clean copy of the pack (tools/dist.py) carries no notes. In their place the book holds
"refuses": the sha256 of each name, lower-cased, and the length of the longest. The writer then
refuses the same prompts without the copy saying where a technique was studied. A digest keeps
the list from being read off the file; it does not stop someone testing a name they guess.
"""
from __future__ import annotations

import hashlib
import json
import re
from bisect import bisect_left, bisect_right
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from ..style import ROOT

SHOTS_DIR = ROOT / "shots"
BOOK_PATH = SHOTS_DIR / "shotbook.json"
MODELS_PATH = SHOTS_DIR / "models.json"

SLOTS = ("subject", "wardrobe", "setting", "action", "detail")
REQUIRED = ("id", "name", "use", "aspect", "story", "defaults", "frame", "light", "atmosphere", "grade",
            "texture", "motion")
FRAME_KEYS = ("shot", "lens", "height", "angle", "composition", "focus")
LIGHT_KEYS = ("key", "fill", "rim", "practicals", "time")
MOTION_KEYS = ("camera", "subject", "world", "pace")

# Words that start a capitalised run in a sources note but are not names on their own.
_NOT_NAMES = {"The", "A", "An", "Of", "And", "In", "On", "For", "With", "Same", "Attitude", "Street", "Michael",
              "Painting", "Steadicam", "Kubrick", "American"}
# Ordinary words that are also titles; a prompt may use them as words.
_COMMON_TITLES = {"casino", "climax", "legend", "drive", "heat", "jaws", "her", "dune", "creed", "vertigo",
                  "matrix", "shining", "blade"}
# Phrases that point at a borrowed style whatever name follows them.
REFERENCE_PHRASES = ("in the style of", "inspired by", "reminiscent of", "directed by", "shot by",
                     "cinematographer", "film by", "movie by", "homage to", "a scene from", "like the film",
                     "like the movie")


@lru_cache(maxsize=1)
def load_book() -> Dict[str, Any]:
    return json.loads(BOOK_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_models() -> Dict[str, Any]:
    return json.loads(MODELS_PATH.read_text(encoding="utf-8"))["models"]


def recipes() -> List[Dict[str, Any]]:
    return load_book()["recipes"]


def recipe(recipe_id: str) -> Dict[str, Any]:
    for r in recipes():
        if r["id"] == recipe_id:
            return r
    raise KeyError(f"no recipe '{recipe_id}'")


def model(model_id: str) -> Dict[str, Any]:
    models = load_models()
    if model_id not in models:
        raise KeyError(f"no model profile '{model_id}' (have {', '.join(sorted(models))})")
    return models[model_id]


def public_recipe(r: Dict[str, Any]) -> Dict[str, Any]:
    """The recipe as the writer and any LLM may see it: everything but the sources note."""
    return {k: v for k, v in r.items() if k != "sources"}


@lru_cache(maxsize=1)
def _common_words() -> Set[str]:
    """Lower-case words of the system word list; a one-word title or surname that is an ordinary
    word ('Heat', 'Driver') is checked only as part of its full phrase."""
    for path in ("/usr/share/dict/words", "/usr/share/dict/american-english"):
        try:
            return {w.strip() for w in Path(path).read_text(encoding="utf-8", errors="ignore").split()
                    if w.strip() and w.strip().islower()}
        except OSError:
            continue
    return set()


def _names(note: str) -> Set[str]:
    out: Set[str] = set()
    common = _common_words() | _COMMON_TITLES
    for clause in re.split(r"[,;:()]|\.\s+|\.$", note):
        for run in re.findall(r"[A-Z][\w'.-]*(?:\s+(?:of|the|for|in|and)?\s*[A-Z][\w'.-]*)*", clause):
            words = [w.strip(".,'") for w in run.split()]
            while words and words[0] in _NOT_NAMES:
                words = words[1:]
            words = [w for w in words if w]
            if not words:
                continue
            if len(words) >= 2:
                out.add(" ".join(words))
            for w in (words if len(words) >= 2 else words):
                if len(w) >= 4 and w[:1].isupper() and w.lower() not in common and w not in _NOT_NAMES:
                    out.add(w)
    return {n for n in out if n.lower() not in _COMMON_TITLES and len(n) >= 4}


def names_in(book: Dict[str, Any]) -> List[str]:
    """Every film, person and work named in any sources note of a shot book, longest first."""
    terms: Set[str] = set()
    for r in book.get("recipes") or []:
        terms |= _names(str(r.get("sources", "")))
    return sorted(terms, key=lambda t: (-len(t), t))


@lru_cache(maxsize=1)
def leak_terms() -> List[str]:
    """The names in this book's sources notes. Empty in a clean copy, which keeps digests only."""
    return names_in(load_book())


def _digest(name: str) -> str:
    return hashlib.sha256(name.lower().encode("utf-8")).hexdigest()


def seal(names: List[str]) -> Dict[str, Any]:
    """The "refuses" entry a clean copy's book carries in place of its sources notes."""
    return {"sha256": sorted({_digest(n) for n in names}), "longest": max((len(n) for n in names), default=0)}


def sealed() -> Optional[int]:
    """How many names this book keeps as digests only; None for a book that has its notes."""
    kept = load_book().get("refuses")
    return len(kept.get("sha256") or []) if isinstance(kept, dict) else None


@lru_cache(maxsize=1)
def _refused() -> Tuple[Dict[str, Optional[str]], int]:
    """({digest: the name, or None where only the digest is kept}, the longest name's length)."""
    names = leak_terms()
    table: Dict[str, Optional[str]] = {_digest(n): n for n in names}
    longest = max((len(n) for n in names), default=0)
    kept = load_book().get("refuses")
    if isinstance(kept, dict):
        for digest in kept.get("sha256") or []:
            table.setdefault(str(digest), None)
        longest = max(longest, int(kept.get("longest") or 0))
    return table, longest


def named_sources(text: str) -> List[str]:
    """Every source name `text` mentions as whole words, in any case, longest first: spelled as
    its note spells it, or as the text does where only the digest is kept. One way of looking
    for both, so a clean copy refuses exactly what the pack refuses."""
    table, longest = _refused()
    if not table:
        return []
    lowered = text.lower()
    ends = [m.end() for m in re.finditer(r"\w\b", lowered)]
    found: Set[str] = set()
    for m in re.finditer(r"\b\w", lowered):
        start = m.start()
        for end in ends[bisect_left(ends, start + 1):bisect_right(ends, start + longest)]:
            phrase = lowered[start:end]
            digest = _digest(phrase)
            if digest in table:
                found.add(table[digest] or phrase)
    return sorted(found, key=lambda t: (-len(t), t))


def check_book() -> List[str]:
    problems: List[str] = []
    seen: Set[str] = set()
    copy = sealed() is not None
    for i, r in enumerate(recipes()):
        where = r.get("id", f"recipe {i}")
        for k in REQUIRED:
            if k not in r:
                problems.append(f"{where}: missing '{k}'")
        if where in seen:
            problems.append(f"{where}: duplicate id")
        seen.add(where)
        for k in SLOTS:
            if not (r.get("defaults") or {}).get(k):
                problems.append(f"{where}: defaults.{k} empty")
        for group, keys in (("frame", FRAME_KEYS), ("light", LIGHT_KEYS), ("motion", MOTION_KEYS)):
            for k in keys:
                if k not in (r.get(group) or {}):
                    problems.append(f"{where}: {group}.{k} missing")
        for k in ("use", "aspect"):
            if not isinstance(r.get(k), list) or not r.get(k):
                problems.append(f"{where}: '{k}' must be a non-empty list")
        if copy:
            if "sources" in r:
                problems.append(f"{where}: a book that keeps its source names as digests carries no sources note")
        elif "sources" not in r:
            problems.append(f"{where}: missing 'sources'")
        elif not str(r["sources"]).strip():
            problems.append(f"{where}: sources note empty")
    for mid, m in load_models().items():
        for k in ("tokenizer", "target", "rules", "limit_evidence"):
            if k not in m:
                problems.append(f"models.{mid}: missing '{k}'")
    return problems
