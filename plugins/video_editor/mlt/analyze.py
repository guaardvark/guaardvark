"""Auto-editor wrapper exposing multi-modal (audio + motion) analysis.

auto-editor 29.x supports a Lisp-ish expression for `--edit`:

  --edit audio:threshold=0.04
  --edit motion:threshold=0.02
  --edit "(or audio:0.04 motion:0.02)"     # keep if EITHER passes
  --edit "(and audio:0.04 motion:0.02)"    # keep only if BOTH pass

We export to `--export kdenlive` (MLT XML, parsable with lxml) because the
JSON export this README implied was dropped in 29.x.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .kdenlive import parse_kept_ranges
from .proc import run_logged

logger = logging.getLogger(__name__)


# Mode literal values must match what the frontend sends.
SCAN_MODE_AUDIO = "audio"
SCAN_MODE_MOTION = "motion"
SCAN_MODE_BOTH_OR = "both-or"     # (or audio motion)
SCAN_MODE_BOTH_AND = "both-and"   # (and audio motion)


@dataclass
class KeptRange:
    """One non-cut segment in source-relative seconds."""

    start: float
    end: float

    @property
    def duration(self) -> float:
        return self.end - self.start


@dataclass
class AnalysisResult:
    source_path: Path
    mode: str
    audio_threshold: float
    motion_threshold: float
    kept_ranges: list[KeptRange]
    kdenlive_path: Path
    # The mode asked for, when the clip was scanned in another one (see analyze_clip).
    asked_mode: str = ""


def analyze_clip(
    input_path: str | Path,
    *,
    output_dir: str | Path,
    mode: str = SCAN_MODE_BOTH_AND,
    audio_threshold: float = 0.04,
    motion_threshold: float = 0.02,
    margin: str = "0.2sec",
    auto_editor_path: str = "auto-editor",
    timeout_s: float = 600.0,
) -> AnalysisResult:
    """Run auto-editor over `input_path` and parse the kept segments.

    A clip with no sound is scanned on motion alone when the mode asks for
    sound together with motion: sound can pass nothing there, so "both" would
    cut every frame of every silent clip. `mode` in the result is the one used.
    A scan that keeps nothing answers an empty `kept_ranges`.
    """
    source = Path(input_path).resolve()
    if not source.exists():
        raise FileNotFoundError(f"input not found: {source}")

    asked_mode = mode
    if mode != SCAN_MODE_MOTION and not has_audio(source):
        if mode == SCAN_MODE_AUDIO:
            raise RuntimeError("it has no sound, and the scan was asked to go by sound")
        mode = SCAN_MODE_MOTION

    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    kdenlive_path = out_dir / f"{source.stem}.{mode}.kdenlive"

    edit_expr = _build_edit_expr(mode, audio_threshold, motion_threshold)
    bin_path = shutil.which(auto_editor_path) or auto_editor_path

    cmd = [
        bin_path,
        str(source),
        "--edit",
        edit_expr,
        "--margin",
        margin,
        "--export",
        "kdenlive",
        "--output",
        str(kdenlive_path),
    ]

    logger.info("analyze: %s", " ".join(cmd))
    proc = run_logged(cmd, timeout_s=timeout_s)

    said = _last_words(proc.output)
    if proc.returncode != 0 and "timeline is empty" in said.lower():
        kept_ranges: list[KeptRange] = []
    elif proc.returncode != 0 or not kdenlive_path.exists():
        raise RuntimeError(f"auto-editor failed (rc={proc.returncode}): {said}")
    else:
        kept_ranges = _parse_kept_ranges(kdenlive_path)
    return AnalysisResult(
        source_path=source,
        mode=mode,
        audio_threshold=audio_threshold,
        motion_threshold=motion_threshold,
        kept_ranges=kept_ranges,
        kdenlive_path=kdenlive_path,
        asked_mode=asked_mode if asked_mode != mode else "",
    )


def has_audio(path: str | Path) -> bool:
    """Whether the file carries a sound stream. True when ffprobe cannot say, so the scan runs as asked."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return True
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=20, check=True,
        )
    except (subprocess.SubprocessError, OSError):
        return True
    return bool(out.stdout.strip())


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _last_words(output: str) -> str:
    """What auto-editor said last, without its progress bars and colours."""
    lines = [_ANSI.sub("", line).strip() for line in re.split(r"[\r\n]+", output or "")]
    lines = [line for line in lines if line and "Analyzing" not in line and "\u23f3" not in line]
    return (lines[-1] if lines else "it said nothing")[:300]


def _build_edit_expr(mode: str, audio_t: float, motion_t: float) -> str:
    if mode == SCAN_MODE_AUDIO:
        return f"audio:threshold={audio_t}"
    if mode == SCAN_MODE_MOTION:
        return f"motion:threshold={motion_t}"
    if mode == SCAN_MODE_BOTH_OR:
        return f"(or audio:{audio_t} motion:{motion_t})"
    if mode == SCAN_MODE_BOTH_AND:
        return f"(and audio:{audio_t} motion:{motion_t})"
    raise ValueError(
        f"unknown mode {mode!r}; expected one of "
        f"{SCAN_MODE_AUDIO!r}/{SCAN_MODE_MOTION!r}/"
        f"{SCAN_MODE_BOTH_OR!r}/{SCAN_MODE_BOTH_AND!r}"
    )


def _parse_kept_ranges(kdenlive_path: Path) -> list[KeptRange]:
    """Deduped, chronological kept segments (delegates to mlt.kdenlive)."""
    return [KeptRange(start=s, end=e) for s, e in parse_kept_ranges(kdenlive_path)]
