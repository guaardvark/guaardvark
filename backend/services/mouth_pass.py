"""The mouth pass over footage that already exists: word shapes and their timing.

Imports nothing from Long Take, so any caller with a clip and its words can use it.
"""
from __future__ import annotations

import json
import os
import subprocess
from typing import Optional, Sequence

import numpy as np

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


# --- Mouth shapes and the raw events that place them ------------------------------------------

# REST is the footage as shot; the other ten are painted. The symbols are the ones misaki writes.
SHAPES = ("REST", "BREATH", "MBP", "FV", "TEETH", "EE", "EH", "AH", "OH", "OO", "SH")
VOWELS = ("AH", "EH", "EE", "OH", "OO")

VOWEL_SHAPES = {
    "ɑ": "AH", "æ": "AH",                                   # AH: father, cat (tall open jaw)
    "ʌ": "EH", "ə": "EH", "ᵊ": "EH", "ɛ": "EH", "ɜ": "EH",  # EH: cup, about, bed, bird (medium open, relaxed)
    "ɪ": "EE", "i": "EE",                                   # EE: sit, see (lips spread, small opening)
    "ɔ": "OH",                                              # OH: law (rounded oval)
    "ʊ": "OO", "u": "OO",                                   # OO: book, moon (small pucker)
}
# A diphthong is two shapes, the first held and the second closing the vowel.
DIPHTHONGS = {
    "A": ("EH", "EE"),  # day
    "I": ("AH", "EE"),  # my
    "W": ("AH", "OO"),  # now
    "O": ("OH", "OO"),  # go
    "Y": ("OH", "EE"),  # boy
}
CONSONANT_SHAPES = {
    "m": "MBP", "b": "MBP", "p": "MBP",                         # MBP: lips pressed together
    "f": "FV", "v": "FV",                                       # FV: lower lip under the upper teeth
    "w": "OO",                                                  # w is the OO pucker
    "ʃ": "SH", "ʒ": "SH", "ʧ": "SH", "ʤ": "SH", "ɹ": "SH",      # SH: she, vision, church, judge, red (lips pushed forward)
    # TEETH: s and z, and the tongue and throat sounds (t d k g n ng l th h y, the flap) that have
    # no lip shape of their own.
    **{symbol: "TEETH" for symbol in "tdszkɡgnŋlθðhjTɾ"},
}
# The spelled letters that can carry each consonant. A vowel takes the next vowel letter.
PHONEME_LETTERS = {"m": "m", "b": "b", "p": "p", "f": "fp", "v": "vf", "w": "wo", "ʃ": "sct", "ʒ": "sgz",
                   "ʧ": "ct", "ʤ": "jgd", "ɹ": "r", "t": "t", "d": "dt", "s": "sc", "z": "zs", "k": "kcq",
                   "ɡ": "g", "g": "g", "n": "n", "ŋ": "n", "l": "l", "θ": "t", "ð": "t", "h": "h", "j": "yu",
                   "T": "td", "ɾ": "td"}
VOWEL_LETTERS = "aeiouy"

LOUD_RATE = 16000
LOUD_FRAME = 640
LOUD_HOP = 160  # 10 ms

# Provisional: these are the values the first cue tracks were made with on one sung take; none
# has been judged on picture across voices yet.
GLIDE_SHARE = 0.25   # a diphthong's glide is the last quarter of the vowel,
GLIDE_MAX_S = 0.18   # and no longer than this, so a held note stays on its first shape
BREATH_S = 0.3       # the parted-lips breath before a phrase
REST_GAP_S = 0.06    # a silence longer than this between sounds closes the mouth
BREATH_GAP_S = 0.45  # a silence longer than this ends in a breath
QUIET_HOPS = 8       # 80 ms under the gate means the voice has stopped


def shape_of(phoneme: str):
    """The mouth shape of a phoneme symbol, or a diphthong's (first, glide) pair. A symbol the
    tables do not know reads as TEETH, the least committed open shape."""
    if phoneme in DIPHTHONGS:
        return DIPHTHONGS[phoneme]
    return VOWEL_SHAPES.get(phoneme) or CONSONANT_SHAPES.get(phoneme, "TEETH")


def loudness_db(samples) -> np.ndarray:
    """Loudness of mono samples at LOUD_RATE, in dB, one value per LOUD_HOP."""
    import librosa
    rms = librosa.feature.rms(y=np.asarray(samples, dtype=np.float32), frame_length=LOUD_FRAME, hop_length=LOUD_HOP)[0]
    return 20 * np.log10(rms + 1e-6)


def voice_gate(db) -> float:
    """The loudness above which the voice counts as sounding: 35 percent of the way from the
    quiet floor of the curve to its loud top."""
    db = np.asarray(db, dtype=float)
    if not db.size:
        return 0.0
    heard = db[db > -80]
    floor = np.percentile(heard if heard.size else db, 10)
    return float(floor + 0.35 * (np.percentile(db, 95) - floor))


def _voice_end(db, gate: float, after: float, limit: float) -> float:
    """Where the voice stops between ``after`` and ``limit``: the start of the first QUIET_HOPS
    hops in a row under the gate. ``limit`` when it never stops, or the end of the curve."""
    hop = LOUD_HOP / LOUD_RATE
    quiet = 0
    for k in range(int(after * LOUD_RATE / LOUD_HOP), min(int(limit * LOUD_RATE / LOUD_HOP), len(db))):
        quiet = quiet + 1 if db[k] < gate else 0
        if quiet >= QUIET_HOPS:
            return (k - QUIET_HOPS + 1) * hop
    return min(limit, max(after, len(db) * hop))


def _place(letters: list, symbols: list) -> list:
    """[symbol, start or None, score] per phoneme, read off a word's timed letters in order: a
    consonant takes its own next letter, a vowel the next vowel letter, and a sound the spelling
    does not show takes none."""
    placed, cursor = [], 0
    for symbol in symbols:
        if symbol in VOWEL_SHAPES or symbol in DIPHTHONGS:
            carriers = VOWEL_LETTERS
        else:
            carriers = PHONEME_LETTERS.get(symbol, "")
        at = next((i for i in range(cursor, len(letters)) if letters[i][0] in carriers), None)
        if at is None:
            placed.append([symbol, None, 0.0])
            continue
        placed.append([symbol, float(letters[at][1]), float(letters[at][3])])
        cursor = at + 1
    return placed


def _line_phonemes(row: Optional[dict]):
    """A lookup that hands out a line's phoneme lists by folded word, in the order they were
    written, and falls back to spelling for a word the line does not have."""
    entries = list((row or {}).get("words") or [])
    cursor = 0

    def take(word: str) -> list:
        nonlocal cursor
        folded = _fold(word)
        for index in range(cursor, len(entries)):
            if entries[index][0] == folded:
                cursor = index + 1
                return list(entries[index][1] or [])
        return letter_phonemes(word)
    return take


def raw_events(lines: list, phones: list, db, gate: float, *, t0: float, t1: float) -> dict:
    """Timed words and their phonemes as mouth-shape events, before any timing rule.

    ``lines`` are aligned lines as music_video_lyrics.align_letters returns them, ``phones`` the
    ``lines`` of phonemes() for the same lines in the same order, ``db`` a loudness_db curve on
    the same clock and ``gate`` its voice_gate. Returns ``{"events": [[start_s, end_s, shape,
    phoneme, word, score], ...], "words": [{"word", "start", "voice_end", "score", "line",
    "first", "events": [first index, last index]}]}``.

    A phoneme starts at its letter (midway between its neighbors when the spelling has no letter
    for it) and runs to the next phoneme; the word's last runs until the voice stops, the next
    word starts or the line's span ends, whichever is first. A diphthong is two events. Events
    that reach into (t0, t1) are kept whole, and each silence before one is filled with REST, and
    with a BREATH before a phrase. Nothing follows the last event. Only words with an event in
    the window are listed. A line with no ``letters`` carries loosely timed ``[word, start_s,
    end_s]`` rows: its phonemes share each word's time evenly with score 1.0.
    """
    db = np.asarray(db, dtype=float)
    starts = sorted(float(word[1]) for line in lines or [] for word in line.get("words") or [])
    events, words = [], []  # an event carries the index of its word as a seventh value until the end
    for line_index, line in enumerate(lines or []):
        take = _line_phonemes(phones[line_index] if line_index < len(phones or []) else None)
        letters = list(line.get("letters") or [])
        span_end = float((line.get("span") or [0.0, t1])[1])
        cursor = 0
        for word_index, row in enumerate(line.get("words") or []):
            word, start = str(row[0]), float(row[1])
            symbols = take(word)
            if letters:
                own = letters[cursor:cursor + len(word)]
                cursor += len(word)
                placed = _place(own, symbols)
                later = next((s for s in starts if s > start + 1e-6), span_end)
                end = _voice_end(db, gate, max([start] + [float(l[1]) for l in own[-1:]]), min(later, span_end))
                times = [p[1] for p in placed]
                for i, at in enumerate(times):
                    if at is None:
                        before = times[i - 1] if i else start
                        after = next((t for t in times[i + 1:] if t is not None), end)
                        times[i] = round((before + after) / 2, 2)
                score = float(row[3]) if len(row) > 3 else 1.0
            else:
                end = float(row[2])
                share = (end - start) / max(1, len(symbols))
                placed = [[symbol, None, 1.0] for symbol in symbols]
                times = [start + i * share for i in range(len(symbols))]
                score = 1.0
            words.append({"word": word, "start": start, "voice_end": round(end, 2), "score": score,
                          "line": line_index, "first": word_index == 0, "events": None})
            for i, (symbol, _, letter_score) in enumerate(placed):
                a, b = times[i], times[i + 1] if i + 1 < len(placed) else end
                shape = shape_of(symbol)
                if isinstance(shape, tuple):
                    glide = max(b - GLIDE_SHARE * (b - a), b - GLIDE_MAX_S)
                    events.append([a, glide, shape[0], symbol, word, letter_score, len(words) - 1])
                    events.append([glide, b, shape[1], symbol + "-glide", word, letter_score, len(words) - 1])
                else:
                    events.append([a, b, shape, symbol, word, letter_score, len(words) - 1])

    events = sorted((e for e in events if e[1] > e[0] and e[1] > t0 and e[0] < t1), key=lambda e: (e[0], e[1]))
    filled, last = [], float(t0)
    for event in events:
        gap = event[0] - last
        if gap > BREATH_GAP_S:
            filled.append([last, event[0] - BREATH_S, "REST", "", "", 1.0, None])
            filled.append([event[0] - BREATH_S, event[0], "BREATH", "", "", 1.0, None])
        elif gap > REST_GAP_S:
            filled.append([last, event[0], "REST", "", "", 1.0, None])
        filled.append(event)
        last = max(last, event[1])
    for index, event in enumerate(filled):
        if event[6] is not None:
            owner = words[event[6]]
            owner["events"] = [owner["events"][0] if owner["events"] else index, index]
    return {"events": [[round(a, 2), round(b, 2), shape, symbol, word, score]
                       for a, b, shape, symbol, word, score, _ in filled],
            "words": [word for word in words if word["events"]]}
