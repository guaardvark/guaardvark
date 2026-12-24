"""The mouth pass over footage that already exists: word shapes and their timing.

Imports nothing from Long Take, so any caller with a clip and its words can use it.
"""
from __future__ import annotations

import json
import os
import subprocess
from typing import Optional, Sequence

# --- Phonemes for written words ---------------------------------------------------------------

STRESS_MARKS = "ˈˌ"
LETTER_VOWELS = {"a": "æ", "e": "ɛ", "i": "ɪ", "o": "ɔ", "u": "u"}
LETTER_CONSONANTS = {"c": "k", "q": "k", "x": "s", "r": "ɹ", "g": "ɡ", "j": "ʤ"}
PHONEME_TIMEOUT_S = 120

_NO_ENVIRONMENT = "The Audio Foundry environment is not installed, so mouth shapes are read from spelling."
_NO_PACKAGE = ("The Audio Foundry environment has no phoneme package (misaki), "
               "so mouth shapes are read from spelling.")
_NO_PACK = ("The English language pack (en_core_web_sm) is not installed in the Audio Foundry "
            "environment, so mouth shapes are read from spelling.")
_CHILD_FAILED = "The phoneme script did not finish, so mouth shapes are read from spelling."


def _fold(word: str) -> str:
    return "".join(ch for ch in str(word).lower() if ch.isalnum())


def letter_phonemes(word: str) -> list:
    """Phoneme symbols guessed from a word's spelling, one per sounded letter.

    This mis-shapes words whose spelling misleads ("Christmas" gets a t, "me" gets EH). It exists
    so an install without the Audio Foundry venv still gets closures and rough vowels: m, b, p,
    f, v and w keep their lip shapes, and the other consonants fall to the tongue and teeth
    classes of the shape table.
    """
    letters = [ch for ch in str(word).lower() if "a" <= ch <= "z"]
    if len(letters) > 2 and letters[-1] == "e" and letters[-2] not in "aeiouy":
        letters.pop()
    out = []
    for index, letter in enumerate(letters):
        if index and letter == letters[index - 1]:
            continue
        if letter == "y":
            out.append("ɪ" if index else "j")
        elif letter in LETTER_VOWELS:
            out.append(LETTER_VOWELS[letter])
        else:
            out.append(LETTER_CONSONANTS.get(letter, letter))
    return out


def _from_letters(lines: Sequence[str], reason: Optional[str]) -> dict:
    return {"source": "letters", "reason": reason,
            "lines": [{"line": line, "words": [[_fold(w), letter_phonemes(w)] for w in line.split() if _fold(w)]}
                      for line in lines]}


def _last_json(text: str) -> Optional[dict]:
    """The last JSON object printed, whatever a library printed before it."""
    for row in reversed((text or "").splitlines()):
        try:
            value = json.loads(row)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


def phonemes(lines: Sequence[str]) -> dict:
    """The phonemes of each written line's words: {"source": "misaki" | "letters", "reason",
    "lines": [{"line", "words": [[folded word, [symbols]], ...]}]}.

    misaki reads them when the Audio Foundry venv has it and its English pack; the script is not
    started without the pack, because misaki would download it. In every other case, and when
    the script fails, the words are read from their spelling and ``reason`` says why.
    """
    from backend.services import audio_foundry_models

    lines = [str(line) for line in lines]
    python = audio_foundry_models.plugin_venv_python()
    if python is None:
        return _from_letters(lines, _NO_ENVIRONMENT)
    if not audio_foundry_models.venv_has_package("misaki"):
        return _from_letters(lines, _NO_PACKAGE)
    if not audio_foundry_models.venv_has_package("en_core_web_sm"):
        return _from_letters(lines, _NO_PACK)
    script = audio_foundry_models.PLUGIN_DIR / "scripts" / "phonemes.py"
    try:
        child = subprocess.run(
            [str(python), "-I", str(script)], input=json.dumps({"lines": lines}),
            capture_output=True, text=True, encoding="utf-8", timeout=PHONEME_TIMEOUT_S,
            env={**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PYTHONIOENCODING": "utf-8"})
    except (OSError, subprocess.SubprocessError):
        return _from_letters(lines, _CHILD_FAILED)
    answer = _last_json(child.stdout)
    if not answer or answer.get("error") or child.returncode != 0:
        error = (answer or {}).get("error")
        return _from_letters(lines, f"{str(error).rstrip('.')}, so mouth shapes are read from spelling."
                             if error else _CHILD_FAILED)
    rows = answer.get("lines")
    if not isinstance(rows, list) or len(rows) != len(lines):
        return _from_letters(lines, _CHILD_FAILED)
    out = []
    for line, row in zip(lines, rows):
        words = []
        for text, symbols in (row or {}).get("tokens") or []:
            if not any(ch.isalpha() for ch in str(text)):
                continue
            if symbols is None:
                words.append([_fold(text), letter_phonemes(text)])
            else:
                words.append([_fold(text), [s for s in str(symbols) if s not in STRESS_MARKS and not s.isspace()]])
        out.append({"line": line, "words": words})
    return {"source": "misaki", "reason": None, "lines": out}
