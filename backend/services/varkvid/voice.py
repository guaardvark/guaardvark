"""The narrator: one sound file per sentence, so the picture can follow the voice.

Kokoro through the Audio Foundry plugin when it is running, otherwise Piper in
the backend's own environment. Both run on a CPU. Kokoro falls back to CPU by
itself on a machine with no GPU.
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


@dataclass
class Spoken:
    text: str
    path: str
    duration: float
    # Each word of ``text`` with its start and end in this file, when the engine reports them.
    words: Optional[List[Tuple[str, float, float]]] = None


def sentences(text: str) -> List[str]:
    return [s.strip() for s in _SENTENCE.split((text or "").strip()) if s.strip()]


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


def foundry_voice(text: str, voice: Optional[str], output: Path) -> Optional[List[Dict]]:
    """Kokoro through Audio Foundry: its word timings, or None when the plugin is off or refuses."""
    # The run folder keeps the narration; a script is too many lines for Files.
    payload: Dict = {"text": text, "backend": "kokoro", "output_format": "wav", "register": False,
                     "word_times": True}
    if voice:
        payload["voice_id"] = voice
    try:
        response = requests.post(f"{_foundry_url()}/generate/voice", json=payload, timeout=(2, 300))
    except requests.exceptions.RequestException:
        return None
    if response.status_code != 200:
        logger.info("Audio Foundry refused a VarkVid line: %s", response.text[:200])
        return None
    try:
        body = response.json()
        source = body["path"]
    except (ValueError, KeyError):
        return None
    if not os.path.exists(source):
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
    return [m for m in models if m.with_suffix(".onnx.json").exists()]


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


def level_lines(paths: Sequence[Path]) -> List[float]:
    """One gain for the whole narration, so sentences keep their relative loudness.

    Returns the seconds trimmed off the front of each line.
    """
    trimmed = [_trim(soundfile.read(str(p), dtype="float32")[0]) for p in paths]
    clips = [c for c, _ in trimmed]
    joined = np.concatenate(clips)
    rms = float(np.sqrt(np.mean(joined ** 2))) or 1e-6
    gain = 10 ** (TARGET_RMS_DB / 20) / rms
    peak = float(np.abs(joined).max()) * gain
    if peak > PEAK_LIMIT:
        gain *= PEAK_LIMIT / peak
    for path, clip in zip(paths, clips):
        fade = min(clip.size // 2, int(0.008 * SAMPLE_RATE))
        out = clip * gain
        if fade:
            ramp = np.linspace(0, 1, fade, dtype=np.float32)
            out[:fade] *= ramp
            out[-fade:] *= ramp[::-1]
        soundfile.write(str(path), np.stack([out, out], axis=1), SAMPLE_RATE, subtype="PCM_16")
    return [head for _, head in trimmed]


def speak(lines: Sequence[str], folder: Path, *, voice: Optional[str] = None, engine: str = "auto",
          progress=None) -> List[List[Spoken]]:
    """Speak each shot's narration; returns the sentences of each shot with their files."""
    folder.mkdir(parents=True, exist_ok=True)
    order = {"auto": (foundry_voice, piper_voice), "kokoro": (foundry_voice,), "piper": (piper_voice,)}[engine]
    done: List[List[Spoken]] = []
    written: List[Path] = []
    tokens: List[List[Dict]] = []
    total = sum(len(sentences(line)) for line in lines) or 1
    count = 0
    for shot, line in enumerate(lines):
        row: List[Spoken] = []
        for i, sentence in enumerate(sentences(line)):
            path = folder / f"line_{shot:02d}_{i:02d}.wav"
            for attempt in order:
                said = attempt(sentence, voice, path)
                if said is not None:
                    tokens.append(said)
                    break
            else:
                raise VoiceUnavailable(
                    "No voice is available. Start Audio Foundry on the Plugins page, or install a Piper voice in Settings.")
            _resample(path)
            written.append(path)
            row.append(Spoken(sentence, str(path), 0.0))
            count += 1
            if progress:
                progress(count, total)
        done.append(row)
    heads = level_lines(written) if written else []
    line = 0
    for row in done:
        for spoken in row:
            info = soundfile.info(spoken.path)
            spoken.duration = info.frames / info.samplerate
            words = match_words(spoken.text, tokens[line])
            if words:
                spoken.words = [(w, max(0.0, a - heads[line]), max(0.0, b - heads[line])) for w, a, b in words]
            line += 1
    return done
