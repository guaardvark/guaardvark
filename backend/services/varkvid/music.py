"""The music bed: fit a track to the video and lower it under the voice.

Tracks are described by a manifest, one JSON row per track::

    {"id": "calm-01", "file": "calm-01.mp3", "title": "...", "mood": "calm",
     "energy": 2, "bpm": 92, "key": "D minor", "length_s": 148.2,
     "loop_start": 13.04, "loop_end": 117.4, "sha256": "..."}

``loop_start`` and ``loop_end`` sit on bar lines: before ``loop_start`` is the
intro, after ``loop_end`` the ending. A track with no manifest row still works
as a person's own file: it is cut to length and faded out.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import soundfile

from backend.services.varkvid.mlt import frames
from backend.services.varkvid.voice import SAMPLE_RATE

# The bed's level alone and under speech, in dB, on a bed set to BED_RMS_DB. Under
# speech that is about 17 dB below the voice: every word stays clear and the music
# is still there.
BED_RMS_DB = -16.0
BED_OPEN_DB = -8.0
BED_UNDER_VOICE_DB = -19.0
# How quickly the bed dips before a sentence and comes back after one.
DUCK_DOWN_S = 0.25
DUCK_UP_S = 0.6
# A gap shorter than this keeps the bed down; pumping up between sentences is distracting.
HOLD_GAP_S = 1.4
SPLICE_S = 0.09
SWOOSH_PEAK = 0.12
AUDIO_SUFFIXES = (".mp3", ".wav", ".flac", ".ogg", ".m4a")


@dataclass
class Track:
    path: str
    id: str = ""
    title: str = ""
    mood: str = ""
    energy: int = 3
    bpm: float = 0.0
    length_s: float = 0.0
    loop_start: Optional[float] = None
    loop_end: Optional[float] = None


def load_manifest(path: Path) -> List[Track]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    folder = path.parent
    return [Track(path=str(folder / row["file"]), id=row.get("id", ""), title=row.get("title", ""),
                  mood=row.get("mood", ""), energy=int(row.get("energy", 3)), bpm=float(row.get("bpm", 0)),
                  length_s=float(row.get("length_s", 0)), loop_start=row.get("loop_start"),
                  loop_end=row.get("loop_end")) for row in rows]


def choose(tracks: Sequence[Track], mood: str) -> Optional[Track]:
    for track in tracks:
        if track.mood == mood:
            return track
    return tracks[0] if tracks else None


def _decode(path: str) -> np.ndarray:
    run = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "f32le", "-ar", str(SAMPLE_RATE),
                          "-ac", "2", "-"], capture_output=True, check=True, timeout=300)
    return np.frombuffer(run.stdout, dtype=np.float32).reshape(-1, 2).copy()


def _without_trailing_silence(audio: np.ndarray) -> np.ndarray:
    """Generated tracks can end in seconds of silence, which would leave the last shot mute."""
    level = np.abs(audio).max(axis=1)
    audible = np.nonzero(level > 10 ** (-48 / 20))[0]
    return audio[:audible[-1] + 1] if audible.size else audio


def _splice(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Join two pieces with an equal-power crossfade."""
    n = min(int(SPLICE_S * SAMPLE_RATE), a.shape[0], b.shape[0])
    if n < 2:
        return np.concatenate([a, b])
    t = np.linspace(0, np.pi / 2, n, dtype=np.float32)[:, None]
    middle = a[-n:] * np.cos(t) + b[:n] * np.sin(t)
    return np.concatenate([a[:-n], middle, b[n:]])


def _bars(track: Track) -> float:
    return 240.0 / track.bpm if track.bpm else 0.0


def fit(track: Track, seconds: float) -> np.ndarray:
    """The track at exactly ``seconds``, ending on its own ending when the manifest marks one."""
    audio = _without_trailing_silence(_decode(track.path))
    rate = SAMPLE_RATE
    want = int(seconds * rate)
    length = audio.shape[0]
    if track.loop_start is None or track.loop_end is None:
        if length < want:
            parts = audio
            while parts.shape[0] < want:
                parts = _splice(parts, audio)
            audio = parts
        return _fade_out(audio[:want], 2.0)
    head = audio[:int(track.loop_start * rate)]
    body = audio[int(track.loop_start * rate):int(track.loop_end * rate)]
    tail = audio[int(track.loop_end * rate):]
    room = want - head.shape[0] - tail.shape[0]
    if room <= 0:
        # Shorter than intro plus ending: keep the ending and take what fits of the intro.
        keep = max(0, want - tail.shape[0])
        return _fade_out(_splice(head[:keep + int(SPLICE_S * rate)], tail)[:want], 0.4)
    bar = int(_bars(track) * rate) or body.shape[0]
    if room <= body.shape[0]:
        whole_bars = max(1, room // bar)
        middle = body[:whole_bars * bar]
    else:
        middle = body
        while middle.shape[0] + bar <= room:
            take = min(body.shape[0], ((room - middle.shape[0]) // bar) * bar)
            middle = _splice(middle, body[:take])
    out = _splice(_splice(head, middle), tail)
    if out.shape[0] < want:
        out = np.concatenate([out, np.zeros((want - out.shape[0], 2), dtype=np.float32)])
    return _fade_out(out[:want], 0.4)


def _fade_out(audio: np.ndarray, seconds: float) -> np.ndarray:
    n = min(audio.shape[0], int(seconds * SAMPLE_RATE))
    if n:
        audio = audio.copy()
        audio[-n:] *= np.linspace(1, 0, n, dtype=np.float32)[:, None] ** 2
    return audio


def write_bed(track: Track, seconds: float, output: Path) -> Path:
    audio = fit(track, seconds)
    rms = float(np.sqrt(np.mean(audio ** 2))) or 1e-3
    gain = 10 ** (BED_RMS_DB / 20) / rms
    peak = float(np.abs(audio).max()) * gain
    if peak > 0.95:
        gain *= 0.95 / peak
    soundfile.write(str(output), audio * gain, SAMPLE_RATE, subtype="PCM_16")
    return output


def write_swoosh(output: Path, seconds: float) -> Path:
    """A soft rush of filtered noise for a swipe, made here so nothing needs a sound library."""
    n = int(seconds * SAMPLE_RATE)
    rng = np.random.default_rng(11)
    noise = rng.normal(0.0, 1.0, n + 2048).astype(np.float32)
    spectrum = np.fft.rfft(noise)
    freqs = np.fft.rfftfreq(noise.size, 1 / SAMPLE_RATE)
    band = np.exp(-((np.log(np.maximum(freqs, 20)) - np.log(1800)) ** 2) / 1.2)
    rushed = np.fft.irfft(spectrum * band)[:n].astype(np.float32)
    t = np.linspace(0, 1, n, dtype=np.float32)
    envelope = np.sin(np.pi * t ** 1.3) ** 2
    mono = rushed * envelope
    mono = mono / (np.abs(mono).max() or 1.0) * SWOOSH_PEAK
    pan = np.linspace(0.25, 0.75, n, dtype=np.float32)
    stereo = np.stack([mono * np.cos(pan * np.pi / 2), mono * np.sin(pan * np.pi / 2)], axis=1)
    soundfile.write(str(output), stereo, SAMPLE_RATE, subtype="PCM_16")
    return output


def duck_level(voice_spans: Sequence[Tuple[float, float]], total: float) -> str:
    """Volume keyframes for the bed: up in the open, down under each stretch of speech."""
    merged: List[List[float]] = []
    for start, end in sorted(voice_spans):
        if merged and start - merged[-1][1] < HOLD_GAP_S:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    points: List[Tuple[int, float]] = [(0, BED_OPEN_DB)]
    for start, end in merged:
        down_at = max(0.0, start - DUCK_DOWN_S)
        points.append((frames(down_at), points[-1][1]))
        points.append((frames(start), BED_UNDER_VOICE_DB))
        points.append((frames(end), BED_UNDER_VOICE_DB))
        points.append((frames(min(total, end + DUCK_UP_S)), BED_OPEN_DB))
    points.append((frames(total), BED_OPEN_DB))
    clean: List[Tuple[int, float]] = []
    for frame, level in points:
        if clean and frame <= clean[-1][0]:
            clean[-1] = (clean[-1][0], level)
        else:
            clean.append((frame, level))
    return ";".join(f"{frame}={level:g}" for frame, level in clean)
