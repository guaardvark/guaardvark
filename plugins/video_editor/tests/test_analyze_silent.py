"""The scan on clips with no sound, which is what generated clips are.

The clips are made here with ffmpeg, so nothing outside the checkout is needed.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from mlt import analyze

_AE = Path(__file__).resolve().parent.parent / "venv" / "bin" / "auto-editor"
_AE_PATH = str(_AE) if _AE.is_file() else (shutil.which("auto-editor") or "")

pytestmark = pytest.mark.skipif(
    not (_AE_PATH and shutil.which("ffmpeg") and shutil.which("ffprobe")),
    reason="needs auto-editor, ffmpeg and ffprobe",
)


def _clip(path: Path, *, moving: bool, sound: bool) -> Path:
    picture = "testsrc2=size=320x180:rate=24" if moving else "color=c=gray:size=320x180:rate=24"
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-t", "3", "-i", picture]
    if sound:
        cmd += ["-f", "lavfi", "-t", "3", "-i", "sine=frequency=440"]
    cmd += ["-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True, timeout=120)
    return path


def test_has_audio_tells_a_silent_clip_from_one_with_sound(tmp_path: Path):
    assert analyze.has_audio(_clip(tmp_path / "loud.mp4", moving=True, sound=True))
    assert not analyze.has_audio(_clip(tmp_path / "silent.mp4", moving=True, sound=False))


@pytest.mark.parametrize("mode", ["both-and", "both-or"])
def test_a_silent_clip_is_scanned_on_motion_when_sound_and_motion_are_asked(tmp_path: Path, mode: str):
    clip = _clip(tmp_path / "silent.mp4", moving=True, sound=False)
    result = analyze.analyze_clip(clip, output_dir=tmp_path / "out", mode=mode, auto_editor_path=_AE_PATH)
    assert result.mode == "motion"
    assert result.asked_mode == mode
    assert result.kept_ranges, "a moving clip keeps something on motion"


def test_a_silent_clip_scanned_by_sound_says_it_has_none(tmp_path: Path):
    clip = _clip(tmp_path / "silent.mp4", moving=True, sound=False)
    with pytest.raises(RuntimeError, match="no sound"):
        analyze.analyze_clip(clip, output_dir=tmp_path / "out", mode="audio", auto_editor_path=_AE_PATH)


def test_a_scan_that_keeps_nothing_answers_no_ranges(tmp_path: Path):
    clip = _clip(tmp_path / "still.mp4", moving=False, sound=False)
    result = analyze.analyze_clip(clip, output_dir=tmp_path / "out", mode="motion", auto_editor_path=_AE_PATH)
    assert result.kept_ranges == []


def test_last_words_drops_progress_bars_and_colours():
    said = "  \u23f3Analyzing motion |\u2588 | 4.9%  ETA 01:59 PM\r\x1b[31m\x1b[40mError! Timeline is empty, nothing to do.\x1b[0m\x1b[0m\n"
    assert analyze._last_words(said) == "Error! Timeline is empty, nothing to do."
