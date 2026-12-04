"""Singing cuts for the Music Video Director ("Singer on camera").

The song's lead vocal is separated once, the spans where someone sings are
found on that stem, and a share of the cuts that sit inside those spans are
marked ``kind: "performance"``. Those cuts render with Wan 2.2 S2V from the
cut's keyframe plus the vocal stem's slice for that cut; the rest render as
image-to-video as before. The assembled video keeps the full mix as its only
soundtrack. Everything here except ``ensure_vocal_stem`` is pure.
"""
from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path
from typing import Callable, Optional

PERFORMANCE_MODEL = "wan22-s2v-14b"
PERFORMANCE_KIND = "performance"
VISUAL_KIND = "visual"
SAMPLE_RATE = 16000

# Share of all cuts that become singing cuts. "some" is the default; the music
# video this feature was proven on (2026-11-18) sang 21 of its 54 cuts (~0.39).
PERFORMANCE_SHARES = {"few": 0.2, "some": 0.35, "most": 0.7}

# The settings this feature reads, with their defaults. They are not render
# keys for every clip (music_video_service.CLIP_RENDER_SETTING_KEYS): a singing
# cut folds them into its own hash, so visual cuts never go stale over them.
PERFORMANCE_DEFAULTS = {
    "performance_enabled": False,
    "performance_model": PERFORMANCE_MODEL,
    "performance_share": "some",
    "performance_steps": 20,
    "performance_width": 832,
    "performance_height": 480,
    "performance_preroll_s": 0.5,
    "performance_postroll_s": 0.3,
}
PERFORMANCE_RENDER_KEYS = tuple(k for k in PERFORMANCE_DEFAULTS if k != "performance_share")

# The negative prompt the 21 proven singing cuts rendered with.
PERFORMANCE_NEGATIVE = (
    "static, frozen, still image, closed mouth, mouth not moving, blurry, distorted face, deformed mouth, "
    "deformed teeth, extra fingers, second person, duplicate face, watermark, text, subtitles, low quality, "
    "jpeg artifacts"
)

SINGER_FRAMING = (
    "one person, the cast character, medium close-up, face to the camera or three-quarter, mouth slightly open, "
    "no sunglasses over the eyes, no profile, nothing in front of the mouth"
)


def with_defaults(settings: dict) -> dict:
    """``settings`` with every performance key filled in (a copy)."""
    out = dict(settings or {})
    for k, v in PERFORMANCE_DEFAULTS.items():
        out.setdefault(k, v)
    return out


def share_fraction(share) -> float:
    """A share name ("few", "some", "most") or a number in 0..1."""
    if isinstance(share, (int, float)) and not isinstance(share, bool):
        return min(max(float(share), 0.0), 1.0)
    return PERFORMANCE_SHARES.get(str(share or "some").lower(), PERFORMANCE_SHARES["some"])


def stem_dir(mv_id: int) -> Path:
    from backend.config import OUTPUT_DIR
    return Path(OUTPUT_DIR) / "videos" / f"music_video_{mv_id}" / "stems"


def _file_signature(path) -> Optional[list]:
    from backend.services.music_video_service import _file_signature as sig
    return sig(path)


def ensure_vocal_stem(mv_id: int, song_path: str, settings: dict,
                      separate: Optional[Callable[[str, str], dict]] = None) -> dict:
    """The vocal stem record for this song, separating only when the song file
    changed since the last separation. Returns
    {"path", "band_path", "separator", "song_signature", "seconds"}."""
    signature = _file_signature(song_path)
    cached = (settings or {}).get("vocal_stem") or {}
    if (cached.get("song_signature") == signature and cached.get("path")
            and Path(cached["path"]).exists()):
        return cached
    if separate is None:
        from backend.services.vocal_separation.runner import separate_vocals as separate
    result = separate(song_path, str(stem_dir(mv_id)))
    return {
        "path": result["vocals_path"],
        "band_path": result.get("band_path"),
        "separator": result.get("separator"),
        "song_signature": signature,
        "seconds": result.get("seconds"),
    }


def read_mono(path: str, sample_rate: int = SAMPLE_RATE):
    """The file as mono float32 samples at ``sample_rate`` (ffmpeg decode)."""
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(sample_rate),
                          "-f", "f32le", "-"], capture_output=True, check=True, timeout=300).stdout
    return np.frombuffer(raw, np.float32)


def vocal_activity(samples, sample_rate: int = SAMPLE_RATE, *, frame_s: float = 0.02, on_db: float = -42.0,
                   off_db: float = -50.0, min_span_s: float = 0.4, bridge_gap_s: float = 0.25) -> list:
    """[(start_s, end_s)] where the vocal stem carries a voice.

    RMS per ``frame_s`` in dBFS with hysteresis: a span opens above ``on_db``
    and closes below ``off_db``, so reverb tails and bleed do not chatter. Gaps
    shorter than ``bridge_gap_s`` are joined and spans shorter than
    ``min_span_s`` dropped."""
    import numpy as np
    x = np.asarray(samples, dtype=np.float32)
    hop = max(1, int(round(frame_s * sample_rate)))
    n = len(x) // hop
    if n == 0:
        return []
    rms = np.sqrt(np.mean(x[: n * hop].reshape(n, hop) ** 2, axis=1))
    db = 20.0 * np.log10(rms + 1e-9)
    spans, start, on = [], 0, False
    for i, v in enumerate(db):
        if not on and v >= on_db:
            on, start = True, i
        elif on and v < off_db:
            on = False
            spans.append([start * frame_s, i * frame_s])
    if on:
        spans.append([start * frame_s, n * frame_s])
    joined = []
    for s, e in spans:
        if joined and s - joined[-1][1] < bridge_gap_s:
            joined[-1][1] = e
        else:
            joined.append([s, e])
    return [(round(s, 3), round(e, 3)) for s, e in joined if e - s >= min_span_s]


def coverage(start: float, end: float, spans: list) -> float:
    """Fraction of [start, end] inside the spans."""
    length = end - start
    if length <= 0:
        return 0.0
    inside = sum(max(0.0, min(end, e) - max(start, s)) for s, e in spans)
    return min(1.0, inside / length)


def max_slot_s(*, max_frames: int = 81, fps: int = 16, preroll_s: float = 0.5, tail_s: float = 0.1) -> float:
    """Longest cut one singer pass covers: the frames the model renders, less
    the pre-roll that is cut away and the tenth of a second the conform keeps."""
    return (max_frames - 1) / float(fps) - preroll_s - tail_s


def mark_performance_cuts(plan: list, spans: list, *, share=0.35, min_coverage: float = 0.6,
                          min_slot_s: float = 1.0, max_slot: Optional[float] = None) -> list:
    """Copy of ``plan`` with ``vocal_coverage`` on every cut and
    ``kind: "performance"`` on the chosen ones.

    Eligible: a cut ``min_slot_s``..``max_slot`` long with at least
    ``min_coverage`` of it sung. The count is ``share`` of all cuts (never more
    than are eligible). The pick is spread over the song: the eligible cuts, in
    time order, are split into that many runs and each run gives its
    best-covered, loudest cut. Deterministic for the same input."""
    max_slot = max_slot_s() if max_slot is None else max_slot
    out = []
    for c in plan:
        c = dict(c)
        start, end = float(c.get("start_s", c.get("start", 0.0))), float(c.get("end_s", c.get("end", 0.0)))
        c["vocal_coverage"] = round(coverage(start, end, spans), 3)
        c.pop("kind", None)
        out.append(c)
    eligible = []
    for i, c in enumerate(out):
        start, end = float(c.get("start_s", c.get("start", 0.0))), float(c.get("end_s", c.get("end", 0.0)))
        if c["vocal_coverage"] >= min_coverage and min_slot_s <= end - start <= max_slot:
            eligible.append(i)
    want = min(len(eligible), int(round(share_fraction(share) * len(out))))
    if want <= 0:
        return out
    for r in range(want):
        run = eligible[r * len(eligible) // want:(r + 1) * len(eligible) // want]
        best = max(run, key=lambda i: (out[i]["vocal_coverage"], float(out[i].get("energy") or 0.0), -i))
        out[best]["kind"] = PERFORMANCE_KIND
    return out


def performance_cut_indices(plan: list) -> list:
    return [c.get("index") for c in plan if c.get("kind") == PERFORMANCE_KIND]


def director_note(indices: list) -> Optional[str]:
    """The sentence the Director gets about singing cuts, or None for none."""
    if not indices:
        return None
    names = ", ".join(str(i) for i in indices)
    return (f"Cuts {names} are SINGING shots: the cast character sings the lead vocal on camera. Write each as "
            f"{SINGER_FRAMING}.")


def cut_audio_window(start: float, end: float, *, preroll_s: float = 0.5, postroll_s: float = 0.3,
                     fps: int = 16, max_frames: int = 81) -> tuple:
    """(a, b, frames, trim_s): the stem window [a, b] a singer pass reads, the
    4n+1 frame count that covers it (capped at ``max_frames``), and how much of
    the start the conform cuts away so frame 0 lands on the cut's start."""
    a = max(0.0, float(start) - preroll_s)
    b = float(end) + postroll_s
    frames = 1 + 4 * math.ceil(((b - a) * fps - 1) / 4)
    frames = min(frames, max_frames - (max_frames - 1) % 4)
    return round(a, 3), round(b, 3), frames, round(float(start) - a, 3)


_TAG = re.compile(r"\[[^\]]*\]|\([^)]*\)")


def lyric_lines(lyrics: Optional[str]) -> list:
    """Sung lines of stored lyrics: section tags ([Chorus]) and stage notes dropped."""
    lines = []
    for raw in (lyrics or "").splitlines():
        line = _TAG.sub("", raw).strip(" \t-*")
        if line:
            lines.append(line)
    return lines


def lyric_words_for(start: float, end: float, spans: list, lines: list) -> str:
    """The stored lyric lines a cut most likely carries, with no word timing:
    the lines are laid evenly over the sung time, in order, and the ones whose
    share overlaps the cut are returned. Empty when nothing is sung there."""
    if not lines or not spans:
        return ""
    total = sum(e - s for s, e in spans)
    if total <= 0:
        return ""

    def sung_before(t: float) -> float:
        return sum(max(0.0, min(t, e) - s) for s, e in spans if s < t)

    a, b = sung_before(start) / total, sung_before(end) / total
    if b - a <= 1e-6:
        return ""
    n = len(lines)
    first, last = int(a * n), min(n - 1, int(math.ceil(b * n)) - 1)
    return " / ".join(lines[first:last + 1])


def performance_prompt(shot_prompt: str, words: str = "", *, pronoun: str = "She") -> str:
    """The singer prompt the proven cuts used, around the Director's shot."""
    shot = (shot_prompt or "").strip().rstrip(".")
    sung = f', singing "{words}"' if words else ""
    possessive = {"She": "her", "He": "his", "They": "their"}.get(pronoun, "their")
    verb = "sings" if pronoun in ("She", "He") else "sing"
    return (f"Live-action, cinematic. {shot}. {pronoun} {verb} this song live with feeling; {possessive} lips, "
            f"jaw and throat form every sung word exactly in time with the voice{sung}. "
            f"{pronoun} {'is' if verb == 'sings' else 'are'} the only person in the picture.")
