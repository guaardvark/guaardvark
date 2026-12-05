"""The words of an uploaded song, with when each is sung.

Whisper misses most of a song when it is given the whole mix or left to find
the voice itself. Given the separated lead vocal one sung phrase at a time
(the spans music_video_performance.vocal_activity finds), it returns nearly
every line. Measured 2026-12-04 on a 4:12 ballad's vocal stem, CPU int8:
large-v3-turbo returned all 19 phrases in 38 s; with its own voice detection
over the whole stem it stopped at 2:49 and dropped a third of the lines.

Speech models are never downloaded here: the best one already installed is
used, and a machine with none makes its video without timed words.
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

# Best first. medium.en misheard more of the same stem ("Beds singing in the
# sick of my trees") but kept every phrase.
MODELS = ("large-v3-turbo", "large-v3", "medium.en", "medium", "small.en", "small")
PHRASE_PAD_S = 0.3
SAMPLE_RATE = 16000
NOTE = ("Each cut's `sung_here` holds the words sung while it plays. Let a shot picture what its words say "
        "(a tree with birds for a line about birds in a tree); never show the words as text.")


def installed_model() -> Optional[str]:
    from backend.utils.faster_whisper_utils import is_model_installed
    for name in MODELS:
        try:
            if is_model_installed(name):
                return name
        except Exception:  # noqa: BLE001 - an unreadable cache is "not installed"
            logger.debug("speech model check failed for %s", name, exc_info=True)
    return None


def transcribe(stem_path: str, spans: list) -> Optional[dict]:
    """``{"model", "words": [[start_s, end_s, word], ...]}`` for the vocal
    stem, or None when no speech model is installed. Runs on the CPU, so it
    never competes with a render for the card."""
    model_name = installed_model()
    if not model_name or not spans:
        return None
    from faster_whisper import WhisperModel
    from backend.utils.faster_whisper_utils import decode_audio
    audio = decode_audio(stem_path, sampling_rate=SAMPLE_RATE)
    model = WhisperModel(model_name, device="cpu", compute_type="int8", local_files_only=True)
    words = []
    for start, end in spans:
        a = max(0.0, float(start) - PHRASE_PAD_S)
        piece = audio[int(a * SAMPLE_RATE):int((float(end) + PHRASE_PAD_S) * SAMPLE_RATE)]
        if len(piece) < SAMPLE_RATE // 4:
            continue
        segments, _info = model.transcribe(piece, beam_size=5, word_timestamps=True, vad_filter=False,
                                           condition_on_previous_text=False)
        for segment in segments:
            for w in segment.words or []:
                text = (w.word or "").strip()
                if text:
                    words.append([round(a + float(w.start), 2), round(a + float(w.end), 2), text])
    del model
    return {"model": model_name, "words": words}


def words_between(words: list, start: float, end: float) -> str:
    """The words whose middle falls inside [start, end), in order."""
    out = []
    for item in words or []:
        try:
            a, b, text = float(item[0]), float(item[1]), str(item[2])
        except (TypeError, ValueError, IndexError):
            continue
        if start <= (a + b) / 2.0 < end:
            out.append(text)
    return " ".join(out)


def with_sung_words(plan: list, words: list) -> list:
    """Copy of ``plan`` with ``sung`` on each cut that has words sung in it."""
    out = []
    for c in plan:
        c = dict(c)
        start, end = float(c.get("start_s", c.get("start", 0.0))), float(c.get("end_s", c.get("end", 0.0)))
        sung = words_between(words, start, end)
        if sung:
            c["sung"] = sung
        else:
            c.pop("sung", None)
        out.append(c)
    return out


def full_text(words: list) -> str:
    return " ".join(str(w[2]) for w in words or [] if len(w) > 2)
