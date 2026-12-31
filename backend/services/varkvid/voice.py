"""The narrator: one sound file per sentence, so the picture can follow the voice.

Kokoro through the Audio Foundry plugin when it is running, otherwise Piper in
the backend's own environment. Both run on a CPU. Kokoro falls back to CPU by
itself on a machine with no GPU.

A saved voice (``clone:<clip>``, a person's own cloned voice) is spoken by
Chatterbox through the same plugin and by nothing else: when the plugin cannot
speak it the render stops with the reason, and no other voice reads the line.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import requests
import soundfile

from backend.services.varkvid.captions import word_times

logger = logging.getLogger(__name__)

SAMPLE_RATE = 48000
# Narration level, written in stereo because melt lowers a mono clip 3 dB when it
# spreads it across two channels. Sets the video near -16 LUFS, where spoken
# video is normally delivered, with peaks under -1 dBFS.
TARGET_RMS_DB = -18.5
PEAK_LIMIT = 0.89

_SENTENCE = re.compile(r"(?<=[.!?])\s+")


class VoiceUnavailable(RuntimeError):
    """No speech engine on this machine can read the script."""


class SpeakingStopped(RuntimeError):
    """The person stopped the render while the script was being read."""


@dataclass
class Spoken:
    text: str
    path: str
    duration: float
    # Each word of ``text`` with its start and end in this file, when the engine reports them.
    words: Optional[List[Tuple[str, float, float]]] = None
    # The voice that read it, when the plan names its speakers.
    voice: Optional[str] = None


def sentences(text: str) -> List[str]:
    return [s.strip() for s in _SENTENCE.split((text or "").strip()) if s.strip()]


def parts(text: str, cast: Optional[Dict[str, str]] = None) -> List[Tuple[str, Optional[str]]]:
    """A shot's narration as (words, voice) runs.

    A plan with a ``cast`` such as ``{"A": "af_heart", "B": "am_michael"}`` writes a
    conversation as ``A: A question? B: The answer.`` Each name hands the lines after
    it to that voice; the names are never spoken or shown. Words before the first
    name, a name with no voice, and every plan without a cast keep the voice chosen
    for the render.
    """
    text = (text or "").strip()
    names = [n for n in (cast or {}) if n]
    if not names:
        return [(text, None)] if text else []
    label = re.compile(r"(?:^|(?<=\s))(" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r"):\s+")
    out: List[Tuple[str, Optional[str]]] = []
    current: Optional[str] = None
    cursor = 0
    for match in label.finditer(text):
        said = text[cursor:match.start()].strip()
        if said:
            out.append((said, current))
        current = cast[match.group(1)] or None
        cursor = match.end()
    said = text[cursor:].strip()
    if said:
        out.append((said, current))
    return out


def spoken_text(text: str, cast: Optional[Dict[str, str]] = None) -> str:
    """The narration as it is heard, with the speaker names taken out."""
    return " ".join(said for said, _ in parts(text, cast))


class Said:
    """A line as it is written and as it is spoken, with the way back from one to the other.

    ``say_as`` maps a name to how it sounds, such as ``{"Nguyen": "win"}``. The voice
    reads ``spoken``; captions and everything timed to the voice keep ``shown``. A name
    matches whole words in any case, except one written all in capitals, which matches
    only that way, so "US" leaves "us" alone.
    """

    def __init__(self, shown: str, say_as: Optional[Dict[str, str]] = None):
        self.shown = shown
        # Runs of the line as (shown start, shown end, spoken start, spoken end).
        self._runs: List[Tuple[int, int, int, int]] = []
        names = sorted((n for n in (say_as or {}) if n), key=len, reverse=True)
        spoken = ""
        cursor = 0
        if names:
            wanted = "|".join(re.escape(n) if n.isupper() else f"(?i:{re.escape(n)})" for n in names)
            for match in re.finditer(rf"(?<!\w)(?:{wanted})(?!\w)", shown):
                written = match.group(0)
                name = next(n for n in names if n == written or (not n.isupper() and n.lower() == written.lower()))
                spoken = self._run(cursor, match.start(), spoken, shown[cursor:match.start()])
                spoken = self._run(match.start(), match.end(), spoken, say_as[name])
                cursor = match.end()
        self.changed = cursor > 0
        self.spoken = self._run(cursor, len(shown), spoken, shown[cursor:])

    def _run(self, start: int, end: int, before: str, text: str) -> str:
        if end > start:
            self._runs.append((start, end, len(before), len(before) + len(text)))
        return before + text

    def _place(self, at: int, ending: bool) -> float:
        """Where a place in the written line falls in the spoken one."""
        for start, end, spoken_start, spoken_end in self._runs:
            if start < at <= end if ending else start <= at < end:
                return spoken_start + (at - start) / (end - start) * (spoken_end - spoken_start)
        return float(len(self.spoken))

    def shown_times(self, spoken_words: Sequence[Tuple[str, float, float]]) -> List[Tuple[str, float, float]]:
        """The written words, timed by when their spoken form is heard."""
        timed = []
        cursor = 0
        for match in re.finditer(r"\S+", self.spoken):
            # A lone dash or sign has no timing of its own.
            if cursor < len(spoken_words) and spoken_words[cursor][0] == match.group(0):
                timed.append((*match.span(), *spoken_words[cursor][1:]))
                cursor += 1

        def when(at: float, ending: bool) -> float:
            for a, b, start, end in timed:
                if at < b or (ending and at <= b):
                    return start + max(0.0, at - a) / (b - a) * (end - start)
            return timed[-1][3]

        return [(m.group(0), when(self._place(m.start(), False), False), when(self._place(m.end(), True), True))
                for m in re.finditer(r"\S+", self.shown)] if timed else []


def _foundry_url() -> str:
    return os.environ.get("GUAARDVARK_AUDIO_FOUNDRY_URL", "http://127.0.0.1:8206").rstrip("/")


def _word_key(word: str) -> str:
    return "".join(c for c in word.lower() if c.isalnum())


def match_words(text: str, tokens: Sequence[Dict]) -> Optional[List[Tuple[str, float, float]]]:
    """The sentence's own words with the engine's timings; tokens split punctuation off.

    None when they cannot be lined up, so a caller falls back to estimating.
    """
    out: List[Tuple[str, float, float]] = []
    timed = [t for t in tokens if _word_key(str(t.get("text", "")))]
    cursor = 0
    for word in text.split():
        key = _word_key(word)
        if not key:
            continue
        built, start, end = "", None, None
        while cursor < len(timed) and len(built) < len(key):
            token = timed[cursor]
            built += _word_key(str(token["text"]))
            start = token["start"] if start is None else start
            end = token["end"]
            cursor += 1
        if built != key or start is None:
            return None
        out.append((word, float(start), float(end)))
    return out or None


def is_saved_voice(voice: Optional[str]) -> bool:
    """Whether ``voice`` is a saved cloned voice id (``clone:<clip>``)."""
    try:
        from backend.services.audio_foundry_models import is_saved_voice_id
        return is_saved_voice_id(voice)
    except Exception:  # noqa: BLE001 - the shape alone still keeps the id away from Kokoro and Piper
        return isinstance(voice, str) and voice.startswith("clone:")


def _saved_voice_name(voice: str) -> str:
    try:
        from backend.services.audio_foundry_models import voice_label
        return voice_label(voice)
    except Exception:  # noqa: BLE001 - the id still says which voice it was
        return voice


def _refusal(response) -> str:
    """Why Audio Foundry refused a line, in its own words."""
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    return str(detail or response.text or f"HTTP {response.status_code}")[:300]


def foundry_voice(text: str, voice: Optional[str], output: Path) -> Optional[List[Dict]]:
    """A line through Audio Foundry: Kokoro's word timings, or None when the plugin is off or refuses.

    A saved voice is cloned by Chatterbox, which reports no word timings (an
    empty list). It raises ``VoiceUnavailable`` with the reason instead of
    returning None, so a caller never moves on to another voice.
    """
    saved = is_saved_voice(voice)
    # The run folder keeps the narration; a script is too many lines for Files.
    payload: Dict = {"text": text, "backend": "chatterbox" if saved else "kokoro", "output_format": "wav",
                     "register": False, "word_times": True}
    if voice:
        payload["voice_id"] = voice

    def failed(why: str) -> None:
        if saved:
            raise VoiceUnavailable(f"Your saved voice \"{_saved_voice_name(voice)}\" could not read the script: {why}")

    try:
        response = requests.post(f"{_foundry_url()}/generate/voice", json=payload, timeout=(2, 300))
    except requests.exceptions.RequestException:
        failed("Audio Foundry did not answer. Start it on the Plugins page, then render again.")
        return None
    if response.status_code != 200:
        logger.info("Audio Foundry refused a VarkVid line: %s", response.text[:200])
        failed(_refusal(response))
        return None
    try:
        body = response.json()
        source = body["path"]
    except (ValueError, KeyError):
        failed("Audio Foundry answered without a sound file.")
        return None
    if not os.path.exists(source):
        failed("Audio Foundry answered without a sound file.")
        return None
    # A plugin started before the register field existed still files the clip, so
    # the original has to stay where its library entry points.
    if body.get("document_id"):
        shutil.copy2(source, output)
    else:
        shutil.move(source, output)
    return (body.get("meta") or {}).get("words") or []


def piper_models() -> List[Path]:
    """Installed Piper voices, best first."""
    folder = Path(__file__).resolve().parents[2] / "tools" / "voice" / "piper-models"
    if not folder.is_dir():
        return []
    models = sorted(folder.glob("*.onnx"), key=lambda p: ("high" not in p.name, "ryan" not in p.name, p.name))
    return [m for m in models if m.with_suffix(".onnx.json").exists() and _licence_allows(m.name)]


def _licence_allows(filename: str) -> bool:
    """False for a Piper voice Commercial-safe models refuses (the voice table's license)."""
    from backend.api.voice_api import piper_file_block_reason
    return not piper_file_block_reason(filename)


def piper_voice(text: str, voice: Optional[str], output: Path) -> Optional[List[Dict]]:
    models = piper_models()
    if voice:
        chosen = [m for m in models if voice in m.name]
        models = chosen or models
    if not models:
        return None
    run = subprocess.run(
        [sys.executable, "-m", "piper", "--model", str(models[0]), "--output_file", str(output)],
        input=text, text=True, capture_output=True, timeout=300,
        env={**os.environ, "CUDA_VISIBLE_DEVICES": ""})
    if run.returncode != 0 or not output.exists():
        logger.warning("Piper failed on a VarkVid line: %s", run.stderr[-300:])
        return None
    return []


def engines() -> Dict[str, bool]:
    """What can speak right now, for the page to report."""
    try:
        foundry = requests.get(f"{_foundry_url()}/health", timeout=1).status_code == 200
    except requests.exceptions.RequestException:
        foundry = False
    return {"kokoro": foundry, "piper": bool(piper_models())}


def _resample(path: Path) -> None:
    """Rewrite as 48 kHz mono so every line mixes without a rate change in melt."""
    temp = path.with_suffix(".tmp.wav")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-ar", str(SAMPLE_RATE), "-ac", "1", str(temp)],
                   check=True, timeout=120)
    os.replace(temp, path)


def _trim(audio: np.ndarray, floor_db: float = -48.0) -> Tuple[np.ndarray, float]:
    """Cut silence off both ends, as the timeline sets the pauses; also how much came off the front."""
    floor = 10 ** (floor_db / 20)
    loud = np.nonzero(np.abs(audio) > floor)[0]
    if loud.size == 0:
        return audio, 0.0
    pad = int(0.02 * SAMPLE_RATE)
    first = max(0, loud[0] - pad)
    return audio[first:min(audio.size, loud[-1] + pad)], first / SAMPLE_RATE


def level_lines(paths: Sequence[Path], voices: Optional[Sequence[Optional[str]]] = None) -> List[float]:
    """One gain for each voice, so its sentences keep their relative loudness.

    Two voices are levelled apart because they do not come out equally loud.
    Returns the seconds trimmed off the front of each line.
    """
    trimmed = [_trim(soundfile.read(str(p), dtype="float32")[0]) for p in paths]
    clips = [c for c, _ in trimmed]
    voices = list(voices) if voices else [None] * len(clips)
    gains: Dict[Optional[str], float] = {}
    for name in set(voices):
        joined = np.concatenate([c for c, v in zip(clips, voices) if v == name])
        rms = float(np.sqrt(np.mean(joined ** 2))) or 1e-6
        gain = 10 ** (TARGET_RMS_DB / 20) / rms
        peak = float(np.abs(joined).max()) * gain
        if peak > PEAK_LIMIT:
            gain *= PEAK_LIMIT / peak
        gains[name] = gain
    for path, clip, name in zip(paths, clips, voices):
        gain = gains[name]
        fade = min(clip.size // 2, int(0.008 * SAMPLE_RATE))
        out = clip * gain
        if fade:
            ramp = np.linspace(0, 1, fade, dtype=np.float32)
            out[:fade] *= ramp
            out[-fade:] *= ramp[::-1]
        soundfile.write(str(path), np.stack([out, out], axis=1), SAMPLE_RATE, subtype="PCM_16")
    return [head for _, head in trimmed]


def _kokoro_ids() -> Optional[set]:
    """Voice ids Kokoro accepts, or None when the catalog cannot be read here."""
    try:
        from backend.services.audio_foundry_models import kokoro_voice_ids
        return set(kokoro_voice_ids())
    except Exception:  # noqa: BLE001 - the plugin decides then
        return None


def speak(lines: Sequence[str], folder: Path, *, voice: Optional[str] = None, engine: str = "auto",
          progress=None, cast: Optional[Dict[str, str]] = None, say_as: Optional[Dict[str, str]] = None,
          stopped=None) -> List[List[Spoken]]:
    """Speak each shot's narration; returns the sentences of each shot with their files.

    ``cast`` maps the speaker names a narration may carry to their voices; see ``parts``.
    A speaker's voice that the engine reading the line does not have gives way to
    ``voice``, so a Kokoro id never reaches Piper as its first installed model.
    A saved voice, the render's or a speaker's, is never replaced and is read by
    Audio Foundry whatever ``engine`` says; ``VoiceUnavailable`` carries the
    reason when it cannot be.
    ``say_as`` maps names to how they sound; see ``Said``. The lines returned keep the
    names as written, timed to the spoken form.
    ``stopped`` is checked before each sentence and raises ``SpeakingStopped``.
    """
    folder.mkdir(parents=True, exist_ok=True)
    speakers = {"kokoro": foundry_voice, "piper": piper_voice}
    order = {"auto": ("kokoro", "piper"), "kokoro": ("kokoro",), "piper": ("piper",)}[engine]
    script = [[(sentence, who) for said, who in parts(line, cast) for sentence in sentences(said)]
              for line in lines]
    kokoro = _kokoro_ids() if any(who for row in script for _, who in row) else None
    piper_names = [m.name for m in piper_models()]

    def voice_for(name: str, who: Optional[str]) -> Optional[str]:
        if not who:
            return voice
        if is_saved_voice(who):
            return who
        if name == "piper":
            return who if any(who in model for model in piper_names) else voice
        return who if kokoro is None or who in kokoro else voice

    done: List[List[Spoken]] = []
    written: List[Path] = []
    tokens: List[List[Dict]] = []
    lines_said: List[Said] = []
    total = sum(len(row) for row in script) or 1
    count = 0
    for shot, sentences_of_shot in enumerate(script):
        row: List[Spoken] = []
        for i, (sentence, who) in enumerate(sentences_of_shot):
            if stopped and stopped():
                raise SpeakingStopped("Stopped")
            path = folder / f"line_{shot:02d}_{i:02d}.wav"
            line_said = Said(sentence, say_as)
            for name in order:
                chosen = voice_for(name, who)
                # Only Audio Foundry speaks a saved voice, and it raises rather
                # than leave the line to the next engine.
                said = speakers["kokoro" if is_saved_voice(chosen) else name](line_said.spoken, chosen, path)
                if said is not None:
                    tokens.append(said)
                    break
            else:
                raise VoiceUnavailable(
                    "No voice is available. Start Audio Foundry on the Plugins page, or install a Piper voice in Settings.")
            _resample(path)
            written.append(path)
            lines_said.append(line_said)
            row.append(Spoken(sentence, str(path), 0.0, voice=chosen))
            count += 1
            if progress:
                progress(count, total)
        done.append(row)
    heads = level_lines(written, [spoken.voice for row in done for spoken in row]) if written else []
    line = 0
    for row in done:
        for spoken in row:
            info = soundfile.info(spoken.path)
            spoken.duration = info.frames / info.samplerate
            line_said = lines_said[line]
            words = match_words(line_said.spoken, tokens[line])
            if words:
                words = [(w, max(0.0, a - heads[line]), max(0.0, b - heads[line])) for w, a, b in words]
            if line_said.changed:
                # Without the engine's timings, the spoken form still says how long each word takes.
                words = line_said.shown_times(words or word_times(line_said.spoken, 0.0, spoken.duration))
            if words:
                spoken.words = words
            line += 1
    return done
