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

# Render speed for a whole music video. "fast" renders singing cuts with the
# S2V Lightning profile and the visual cuts with the i2v model's Lightning
# profile where it declares one; "standard" is the 20/25-step path the feature
# shipped with. New videos start fast (music_video_service.create); a video
# whose settings carry no render_speed was made before it existed and stays
# standard, so its finished cuts are not rendered again.
RENDER_SPEEDS = ("fast", "standard")
NEW_VIDEO_RENDER_SPEED = "fast"
FAST_PROFILE = "lightx2v-4"


def render_speed(settings: dict) -> str:
    return "fast" if (settings or {}).get("render_speed") == "fast" else "standard"


# Fast singing cuts run at CFG 1, where the negative prompt ("closed mouth,
# mouth not moving") does nothing. Measured 2026-12-04 on three seeds: this
# sentence raised the mean mouth opening and its fit to the voice on each,
# and a mid-note start still brought the widest openings up to the standard
# profile's; without them Lightning stays half-open on held notes.
FAST_SINGER_DIRECTION = ("{pronoun} belts the song with full voice, {possessive} mouth opens wide on the long notes, "
                         "jaw dropping, teeth and tongue visible.")
FAST_KEYFRAME_MOUTH = "singing a long note, mouth wide open"


def keyframe_prompt(prompt: str, cut: dict, settings: dict) -> str:
    """The keyframe prompt for ``cut``: a fast singing cut starts from a
    mid-note still; every other cut keeps ``prompt``."""
    if (cut or {}).get("kind") != PERFORMANCE_KIND or render_speed(settings) != "fast":
        return prompt
    return f"{(prompt or '').rstrip().rstrip('.')}, {FAST_KEYFRAME_MOUTH}"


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
    # A saved version may still sing from the stem of the song it was made with.
    out_dir = stem_dir(mv_id)
    if signature and (out_dir / "vocals.wav").exists():
        out_dir = out_dir / "-".join(str(n) for n in signature)
    result = separate(song_path, str(out_dir))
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


MIN_COVERAGE = 0.6   # share of a cut that must be sung for it to sing


def _split_points(start: float, end: float, bars: list, beats: list, max_slot: float, min_cut_s: float) -> list:
    """Times inside [start, end] that cut it into parts of at most ``max_slot``
    and at least ``min_cut_s``: each part runs to the latest bar start that keeps
    it within ``max_slot`` and leaves at least ``min_cut_s`` after it, else the
    latest beat, else an even share of what is left."""
    points, cur = [], start
    while end - cur > max_slot + 1e-6:
        lo, hi = cur + min_cut_s, min(cur + max_slot, end - min_cut_s)
        pick = None
        for grid in (bars, beats):
            inside = [t for t in grid if lo - 1e-6 <= t <= hi + 1e-6]
            if inside:
                pick = inside[-1]
                break
        if pick is None:
            left = end - cur
            pick = cur + left / math.ceil(left / max_slot)
        points.append(pick)
        cur = pick
    return points


def split_sung_cuts(plan: list, spans: list, *, downbeat_times=None, beat_times=None,
                    max_slot: Optional[float] = None, min_cut_s: float = 1.5,
                    min_coverage: float = MIN_COVERAGE, skip=()) -> tuple:
    """Split cuts too long to sing whole so their sung parts can sing.

    A cut longer than ``max_slot`` is cut on the song's bar starts (beats where
    no bar start fits) into parts of at most ``max_slot`` and at least
    ``min_cut_s``. The split is kept only when one of the parts is at least
    ``min_coverage`` sung; otherwise the cut stays whole. Every part keeps the
    cut's other fields (energy, section). Indices in ``skip`` are never split.

    Returns ``(new_plan, parents)``: the plan re-indexed from 0, and for each
    new cut the index it had (or was cut from) in ``plan``. Nothing is split
    when ``max_slot`` is shorter than two minimum cuts, and the plan comes back
    unchanged (same dicts) when no cut is split."""
    max_slot = max_slot_s() if max_slot is None else max_slot
    bars = sorted(float(t) for t in (downbeat_times or []))
    beats = sorted(float(t) for t in (beat_times or []))
    parents = [c.get("index", i) for i, c in enumerate(plan)]
    if max_slot < 2 * min_cut_s:
        return plan, parents
    out, parents, split_any = [], [], False
    for i, c in enumerate(plan):
        idx = c.get("index", i)
        start, end = float(c["start_s"]), float(c["end_s"])
        points = [] if idx in skip or end - start <= max_slot + 1e-6 else \
            _split_points(start, end, bars, beats, max_slot, min_cut_s)
        bounds = [start, *points, end]
        parts = list(zip(bounds, bounds[1:]))
        if len(parts) > 1 and any(coverage(a, b, spans) >= min_coverage for a, b in parts):
            split_any = True
            for a, b in parts:
                out.append({**c, "start_s": a, "end_s": b})
                parents.append(idx)
        else:
            out.append(c)
            parents.append(idx)
    if not split_any:
        return plan, [c.get("index", i) for i, c in enumerate(plan)]
    out = [{**c, "index": n} for n, c in enumerate(out)]
    return out, parents


def rejoin_unsung_parts(marked: list, parents: list, spans: list) -> tuple:
    """Undo the parts of a split that bought no singing.

    ``marked`` is a split plan after ``mark_performance_cuts``, ``parents``
    from ``split_sung_cuts``. A cut none of whose parts sings is put back
    whole; next to a singing part, neighbouring parts of the same cut that do
    not sing are joined into one visual cut, as the planner had them. Returns
    ``(plan, parents)`` re-indexed from 0; ``plan`` is ``marked`` itself when
    nothing is joined."""
    out, out_parents, joined = [], [], False
    for c, p in zip(marked, parents):
        prev_same = out and out_parents[-1] == p
        if prev_same and c.get("kind") != PERFORMANCE_KIND and out[-1].get("kind") != PERFORMANCE_KIND:
            a, b = float(out[-1]["start_s"]), float(c["end_s"])
            out[-1] = {**out[-1], "end_s": c["end_s"], "vocal_coverage": round(coverage(a, b, spans), 3)}
            joined = True
            continue
        out.append(dict(c))
        out_parents.append(p)
    if not joined:
        return marked, list(parents)
    return [{**c, "index": n} for n, c in enumerate(out)], out_parents


def mark_performance_cuts(plan: list, spans: list, *, share=0.35, min_coverage: float = MIN_COVERAGE,
                          min_slot_s: float = 1.0, max_slot: Optional[float] = None,
                          keep: Optional[dict] = None) -> list:
    """Copy of ``plan`` with ``vocal_coverage`` on every cut and
    ``kind: "performance"`` on the chosen ones.

    Eligible: a cut ``min_slot_s``..``max_slot`` long with at least
    ``min_coverage`` of it sung. The count is ``share`` of all cuts (never more
    than are eligible). The pick is spread over the song: the eligible cuts, in
    time order, are split into that many runs and each run gives its
    best-covered, loudest cut. Deterministic for the same input.

    ``keep`` ({position in plan: kind or None}) holds cuts as they are: they keep
    that kind, are not picked again, and the singing ones among them count
    towards the share. A re-plan uses it so rendered cuts do not change."""
    max_slot = max_slot_s() if max_slot is None else max_slot
    keep = keep or {}
    out = []
    for i, c in enumerate(plan):
        c = dict(c)
        start, end = float(c.get("start_s", c.get("start", 0.0))), float(c.get("end_s", c.get("end", 0.0)))
        c["vocal_coverage"] = round(coverage(start, end, spans), 3)
        c.pop("kind", None)
        if keep.get(i) == PERFORMANCE_KIND:
            c["kind"] = PERFORMANCE_KIND
        out.append(c)
    eligible = []
    for i, c in enumerate(out):
        start, end = float(c.get("start_s", c.get("start", 0.0))), float(c.get("end_s", c.get("end", 0.0)))
        if i not in keep and c["vocal_coverage"] >= min_coverage and min_slot_s <= end - start <= max_slot:
            eligible.append(i)
    held = sum(1 for i in keep if keep[i] == PERFORMANCE_KIND)
    want = min(len(eligible), int(round(share_fraction(share) * len(out))) - held)
    if want <= 0:
        return out
    for r in range(want):
        run = eligible[r * len(eligible) // want:(r + 1) * len(eligible) // want]
        best = max(run, key=lambda i: (out[i]["vocal_coverage"], float(out[i].get("energy") or 0.0), -i))
        out[best]["kind"] = PERFORMANCE_KIND
    return out


def performance_cut_indices(plan: list) -> list:
    return [c.get("index") for c in plan if c.get("kind") == PERFORMANCE_KIND]


def director_note(indices: list, voiced_visual: Optional[list] = None) -> Optional[str]:
    """What the Director is told about singing cuts, or None for none.

    ``voiced_visual``: cuts the voice plays over that do not sing. A face to
    camera with a closed mouth there reads as the singer not singing, so those
    are asked for framings where the mouth is not the subject."""
    if not indices:
        return None
    names = ", ".join(str(i) for i in indices)
    note = (f"Cuts {names} are SINGING shots: the cast character sings the lead vocal on camera. Write each as "
            f"{SINGER_FRAMING}.")
    if voiced_visual:
        others = ", ".join(str(i) for i in voiced_visual)
        note += (f" Cuts {others} play while the vocal is sung but are NOT singing shots: frame them so the "
                 f"character's mouth is not the subject ({VOICED_VISUAL_FRAMING}).")
    return note


# A cut at least this much sung that does not sing is framed away from the mouth.
VOICED_VISUAL_COVERAGE = 0.25
VOICED_VISUAL_FRAMING = ("a wide or distant shot, from behind, a silhouette, hands, the setting or an object; "
                         "never a face to camera")


def voiced_visual_indices(plan: list, min_coverage: float = VOICED_VISUAL_COVERAGE) -> list:
    """Cuts that carry the vocal but are not singing cuts."""
    return [c.get("index") for c in plan
            if c.get("kind") != PERFORMANCE_KIND and float(c.get("vocal_coverage") or 0.0) >= min_coverage]


# Words a shot prompt opens with that only say how it is framed.
_FRAMING_LEAD = re.compile(
    r"^\s*(?:(?:extreme|very|tight|wide|medium|close|closeup|close-up|long|full|establishing|aerial|overhead|"
    r"low|high|side|rear|front|top|dutch|handheld|tracking|static|slow|dolly|angle|shot|view|up|from|of|"
    r"the|a|an)(?:[\s,\-]+|$))+",
    re.I,
)

SINGER_SHOT = ("medium close-up, the singer sings to camera, face to the camera or three-quarter, mouth open, "
               "nothing in front of the mouth, one person")


def singing_prompt_from(shot_prompt: str) -> str:
    """A singing shot in the setting of ``shot_prompt``: its opening framing
    words are replaced by the singer's framing, the rest (setting, light,
    style) is kept. For a part of a long cut that becomes a singing cut without
    a new Director pass."""
    shot = (shot_prompt or "").strip()
    setting = _FRAMING_LEAD.sub("", shot).strip(" ,;")
    return f"{SINGER_SHOT}; setting: {setting or shot}" if (setting or shot) else SINGER_SHOT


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


SINGER_PRONOUNS = ("She", "He", "They")


def singer_pronoun(settings: dict) -> str:
    """The pronoun singing prompts use: the video's ``singer_pronoun`` when it
    is one of SINGER_PRONOUNS, else "She", which every video made before the
    setting rendered with."""
    chosen = (settings or {}).get("singer_pronoun")
    return chosen if chosen in SINGER_PRONOUNS else "She"


def performance_prompt(shot_prompt: str, words: str = "", *, pronoun: str = "She", fast: bool = False) -> str:
    """The singer prompt the proven cuts used, around the Director's shot;
    ``fast`` adds FAST_SINGER_DIRECTION for the Lightning profile."""
    shot = (shot_prompt or "").strip().rstrip(".")
    sung = f', singing "{words}"' if words else ""
    possessive = {"She": "her", "He": "his", "They": "their"}.get(pronoun, "their")
    verb = "sings" if pronoun in ("She", "He") else "sing"
    prompt = (f"Live-action, cinematic. {shot}. {pronoun} {verb} this song live with feeling; {possessive} lips, "
              f"jaw and throat form every sung word exactly in time with the voice{sung}. "
              f"{pronoun} {'is' if verb == 'sings' else 'are'} the only person in the picture.")
    if fast:
        direction = FAST_SINGER_DIRECTION.format(pronoun=pronoun, possessive=possessive)
        if pronoun not in ("She", "He"):
            direction = direction.replace("belts", "belt").replace("mouth opens", "mouths open")
        prompt = f"{prompt} {direction}"
    return prompt
