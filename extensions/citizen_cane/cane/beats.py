"""Beat and bar times of a song.

librosa does the listening and is imported only inside analyse(), so this module imports
anywhere. The pack's own .venv has no librosa: beats_for() then runs this file under a Python
that has it (CANE_BEATS_PYTHON, else Guaardvark's backend Python).

    python cane/beats.py SONG [--beats-per-bar 4]      one JSON object on stdout
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


def downbeat_phase(low: List[float], change: List[float], beats_per_bar: int) -> int:
    """Which of the first `beats_per_bar` beats starts a bar.

    `low` is the bass-band onset strength at each beat and `change` how far the harmony moved
    since the beat before. Kicks and chord changes both favor the first beat of a bar, so the
    phase with the largest summed z-score of the two wins.
    """
    def z(xs: List[float]) -> List[float]:
        n = len(xs)
        mean = sum(xs) / n
        sd = (sum((x - mean) ** 2 for x in xs) / n) ** 0.5
        return [(x - mean) / sd if sd else 0.0 for x in xs]

    if len(low) < beats_per_bar:
        return 0
    score = [a + b for a, b in zip(z(low), z(change))]
    means = []
    for p in range(beats_per_bar):
        picked = score[p::beats_per_bar]
        means.append(sum(picked) / len(picked))
    return max(range(beats_per_bar), key=lambda p: means[p])


def analyse(path, *, beats_per_bar: int = 4) -> Dict[str, Any]:
    """{"duration", "tempo", "beats", "bars", "beats_per_bar", "downbeat"}; times in seconds.

    Bars count back from the chosen downbeat as well as forward, so a pickup before it still
    gets its bar line.
    """
    import librosa
    import numpy as np

    y, sr = librosa.load(str(path), sr=22050, mono=True)
    hop = 512
    onset = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    tempo, frames = librosa.beat.beat_track(onset_envelope=onset, sr=sr, hop_length=hop)
    frames = np.asarray(frames, dtype=int)
    beats = librosa.frames_to_time(frames, sr=sr, hop_length=hop)
    phase = 0
    if len(frames) >= beats_per_bar:
        mel = librosa.feature.melspectrogram(y=y, sr=sr, hop_length=hop, n_mels=64, fmax=4000)
        low_env = librosa.onset.onset_strength(S=librosa.power_to_db(mel[:6]), sr=sr, hop_length=hop)
        low = [float(low_env[max(0, f - 1):f + 2].max()) for f in frames]
        chroma = librosa.util.sync(librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=hop), frames, aggregate=np.median)
        # sync() returns one column per span between beats, starting with the span before the first.
        cols = chroma[:, 1:len(frames) + 1]
        prev = chroma[:, 0:len(frames)]
        change = [float(np.linalg.norm(cols[:, i] - prev[:, i])) if i < cols.shape[1] else 0.0
                  for i in range(len(frames))]
        phase = downbeat_phase(low, change, beats_per_bar)
    # beat_track's own tempo is a coarse bin (117.45 for a 120 BPM click); the mean beat spacing is not.
    bpm = 60.0 * (len(beats) - 1) / float(beats[-1] - beats[0]) if len(beats) > 1 else float(np.atleast_1d(tempo)[0])
    return {"duration": round(len(y) / sr, 4), "tempo": round(bpm, 2),
            "beats": [round(float(t), 4) for t in beats],
            "bars": [round(float(t), 4) for t in beats[phase::beats_per_bar]],
            "beats_per_bar": beats_per_bar, "downbeat": phase}


def _python() -> str:
    if os.environ.get("CANE_BEATS_PYTHON"):
        return os.environ["CANE_BEATS_PYTHON"]
    if not os.environ.get("GUAARDVARK_ROOT"):
        raise RuntimeError("librosa is not installed here: set CANE_BEATS_PYTHON to a Python that has it, "
                           "or GUAARDVARK_ROOT to the Guaardvark folder whose backend Python does")
    return str(Path(os.environ["GUAARDVARK_ROOT"]) / "backend" / "venv" / "bin" / "python")


def beats_for(path, *, beats_per_bar: int = 4, python: Optional[str] = None) -> Dict[str, Any]:
    """analyse(), here if librosa is installed, else under a Python that has it."""
    try:
        import librosa  # noqa: F401
    except ImportError:
        exe = python or _python()
        if not Path(exe).is_file():
            raise RuntimeError(f"librosa is not installed here and {exe} does not exist; set CANE_BEATS_PYTHON")
        r = subprocess.run([exe, str(Path(__file__).resolve()), str(path), "--beats-per-bar", str(beats_per_bar)],
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"beat analysis under {exe} failed: {r.stderr[-800:]}")
        return json.loads(r.stdout.strip().splitlines()[-1])
    return analyse(path, beats_per_bar=beats_per_bar)


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("--beats-per-bar", type=int, default=4)
    args = ap.parse_args()
    print(json.dumps(analyse(args.song, beats_per_bar=args.beats_per_bar)))
    sys.exit(0)
