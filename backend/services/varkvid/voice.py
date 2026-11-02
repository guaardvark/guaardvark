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
from typing import Dict, List, Optional, Sequence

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


def sentences(text: str) -> List[str]:
    return [s.strip() for s in _SENTENCE.split((text or "").strip()) if s.strip()]


def _foundry_url() -> str:
    return os.environ.get("GUAARDVARK_AUDIO_FOUNDRY_URL", "http://127.0.0.1:8206").rstrip("/")


def foundry_voice(text: str, voice: Optional[str], output: Path) -> bool:
    """Kokoro through Audio Foundry. False when the plugin is off or refuses."""
    # The run folder keeps the narration; a script is too many lines for Files.
    payload: Dict = {"text": text, "backend": "kokoro", "output_format": "wav", "register": False}
    if voice:
        payload["voice_id"] = voice
    try:
        response = requests.post(f"{_foundry_url()}/generate/voice", json=payload, timeout=(2, 300))
    except requests.exceptions.RequestException:
        return False
    if response.status_code != 200:
        logger.info("Audio Foundry refused a VarkVid line: %s", response.text[:200])
        return False
    try:
        body = response.json()
        source = body["path"]
    except (ValueError, KeyError):
        return False
    if not os.path.exists(source):
        return False
    # A plugin started before the register field existed still files the clip, so
    # the original has to stay where its library entry points.
    if body.get("document_id"):
        shutil.copy2(source, output)
    else:
        shutil.move(source, output)
    return True


def piper_models() -> List[Path]:
    """Installed Piper voices, best first."""
    folder = Path(__file__).resolve().parents[2] / "tools" / "voice" / "piper-models"
    if not folder.is_dir():
        return []
    models = sorted(folder.glob("*.onnx"), key=lambda p: ("high" not in p.name, "ryan" not in p.name, p.name))
    return [m for m in models if m.with_suffix(".onnx.json").exists()]


def piper_voice(text: str, voice: Optional[str], output: Path) -> bool:
    models = piper_models()
    if voice:
        chosen = [m for m in models if voice in m.name]
        models = chosen or models
    if not models:
        return False
    run = subprocess.run(
        [sys.executable, "-m", "piper", "--model", str(models[0]), "--output_file", str(output)],
        input=text, text=True, capture_output=True, timeout=300,
        env={**os.environ, "CUDA_VISIBLE_DEVICES": ""})
    if run.returncode != 0 or not output.exists():
        logger.warning("Piper failed on a VarkVid line: %s", run.stderr[-300:])
        return False
    return True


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


def _trim(audio: np.ndarray, floor_db: float = -48.0) -> np.ndarray:
    """Cut silence off both ends; the timeline sets the pauses."""
    floor = 10 ** (floor_db / 20)
    loud = np.nonzero(np.abs(audio) > floor)[0]
    if loud.size == 0:
        return audio
    pad = int(0.02 * SAMPLE_RATE)
    return audio[max(0, loud[0] - pad):min(audio.size, loud[-1] + pad)]


def level_lines(paths: Sequence[Path]) -> None:
    """One gain for the whole narration, so sentences keep their relative loudness."""
    clips = [soundfile.read(str(p), dtype="float32")[0] for p in paths]
    clips = [_trim(c) for c in clips]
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


def speak(lines: Sequence[str], folder: Path, *, voice: Optional[str] = None, engine: str = "auto",
          progress=None) -> List[List[Spoken]]:
    """Speak each shot's narration; returns the sentences of each shot with their files."""
    folder.mkdir(parents=True, exist_ok=True)
    order = {"auto": (foundry_voice, piper_voice), "kokoro": (foundry_voice,), "piper": (piper_voice,)}[engine]
    done: List[List[Spoken]] = []
    written: List[Path] = []
    total = sum(len(sentences(line)) for line in lines) or 1
    count = 0
    for shot, line in enumerate(lines):
        row: List[Spoken] = []
        for i, sentence in enumerate(sentences(line)):
            path = folder / f"line_{shot:02d}_{i:02d}.wav"
            for attempt in order:
                if attempt(sentence, voice, path):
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
    if written:
        level_lines(written)
    for row in done:
        for spoken in row:
            info = soundfile.info(spoken.path)
            spoken.duration = info.frames / info.samplerate
    return done
