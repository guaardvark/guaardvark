"""Footage plus a style becomes a checked cut, described in plain sentences.

build() is the one arranger behind the page, the command-line tools and the chat tools. It takes
a source, a style id and options, and always answers with a plan: the edit (gx.edit/1), what the
cut is in sentences a person can read, the cut list, what was left out, and every problem with
what to change. It writes edit.json and plan.json into out_dir. A source that cannot be used is
an answer too (ok false, the reason as a sentence), never an exception.

Sources:

    {"kind": "folder", "folder": DIR, "song": FILE}    the videos directly in DIR, cut on the song's bars
    {"kind": "files", "files": [...], "song": FILE}    the same for listed files
    with "files", "ranges": [[FROM, TO] | null, ...]   the part of each file to use, in seconds; TO null is its end
    either without "song"                             the clips play whole, in the order given
    with the option "song_use": "under"               the clips play in the order given and the song lies under them
    {"kind": "long_take", "id": "ls_...", "record": .../project.json}
    {"kind": "long_take", "id": "latest", "folder": DIR of takes}

A Long Take is read from its record (project.json), which is written by another program and
varies from take to take: every key is read with a default and a type check. The picture is the
take's silent join (`raw_path`), one shot per piece between joins; the sound is the take's song
from its offset, or the finished video's own sound when the take has no song.

Nothing here draws or imports the host. Beat times come from cane/beats.py, placement on the bar
lines from cane/bin.py, the final check from cane/edit.py.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import wave
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from . import beats as _beats
from . import bin as B
from . import config as _config
from .edit import EditError, prepare_edit
from .style import Problem, load_style, style_files
from .timeline import Timeline, resolve_export, shown_size

Progress = Optional[Callable[[str, int, int], None]]   # (stage, done, total)

PREVIEW_PREFIX = "Preview ·"          # Long Take titles its four-second song previews this way
RECORD_NAME = "project.json"
BARS_PER_CUT = (1, 2, 4)             # what the page offers
MAX_BARS_PER_CUT = 16                # the command line may ask for any whole number up to this
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
TAKE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class Refusal(Exception):
    """A source, style or option that cannot be used. `say` is the sentence a person reads: what
    is wrong and what to change."""

    def __init__(self, where: str, message: str, say: str):
        super().__init__(message)
        self.where, self.message, self.say = where, message, say

    def problem(self) -> Dict[str, str]:
        return {"where": self.where, "message": self.message, "severity": "error", "say": self.say}


@dataclass
class _Ctx:
    cfg: _config.Config
    out_dir: Path
    progress: Progress
    warnings: List[Dict[str, str]] = field(default_factory=list)

    def step(self, stage: str, done: int = 0, total: int = 0) -> None:
        if self.progress:
            self.progress(stage, done, total)

    def warn(self, where: str, message: str, say: str) -> None:
        self.warnings.append({"where": where, "message": message, "severity": "warning", "say": say})

    def guard(self, path: Path, where: str) -> Path:
        """Footage outside the folders the pack may read is refused before it is opened."""
        path = Path(path).expanduser()
        if not self.cfg.allows(path):
            raise Refusal(where, f"{path} is outside the folders footage may be read from",
                          f"{path.name} is outside the folders footage may be read from. Move it into Guaardvark's "
                          "folder, or make the request on the machine that holds it.")
        return path


# --------------------------------------------------------------------------- small helpers

def _clock(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 60}:{s % 60:02d}"


def _length(seconds: float) -> str:
    return f"{seconds:.1f} seconds" if seconds < 10 else _clock(seconds)


def _count(n: int, one: str, many: Optional[str] = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _slug(text: str, default: str = "cut") -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-._")[:60].strip("-._")
    return s if s and NAME.match(s) else default


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _get(d: Any, key: str, kinds, default: Any = None) -> Any:
    """d[key] when d is an object and the value has the expected type, else the default.
    A bool never passes for a number."""
    if not isinstance(d, dict):
        return default
    v = d.get(key)
    if isinstance(v, bool) and bool not in (kinds if isinstance(kinds, tuple) else (kinds,)):
        return default
    return v if isinstance(v, kinds) else default


def probe(path, ffprobe: str = "ffprobe", *, count: bool = False) -> Dict[str, Any]:
    """What ffprobe says about a video: {"w", "h", "rate" (a Fraction), "dur", "audio", "frames"}.
    `frames` is counted from the file's packets when `count` is set, else None."""
    cmd = [ffprobe, "-v", "error"] + (["-count_packets"] if count else []) + [
        "-show_entries", "stream=codec_type,width,height,avg_frame_rate,r_frame_rate,nb_read_packets,duration"
        ":stream_side_data=rotation:format=duration", "-of", "json", str(path)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
    except OSError as e:
        raise RuntimeError(f"ffprobe ({ffprobe}) could not be run: {e}")
    if r.returncode:
        raise ValueError(f"ffprobe cannot read {path}: {r.stderr.strip()[-300:]}")
    js = json.loads(r.stdout or "{}")
    streams = js.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video" and s.get("width")), None)
    if video is None:
        raise ValueError(f"{path} has no picture")

    def rate(text: Any) -> Optional[Fraction]:
        try:
            f = Fraction(str(text))
        except (ValueError, ZeroDivisionError):
            return None
        return f if 0 < f <= 1000 else None

    # avg_frame_rate is what the file plays at; r_frame_rate can be a timebase on phone footage.
    fps = rate(video.get("avg_frame_rate")) or rate(video.get("r_frame_rate"))
    if fps is None:
        raise ValueError(f"{path} does not say how many frames a second it has")
    shown = shown_size(video)
    frames = None
    if count:
        try:
            frames = int(video.get("nb_read_packets"))
        except (TypeError, ValueError):
            frames = None
    dur = None
    for raw in (video.get("duration"), (js.get("format") or {}).get("duration")):
        try:
            dur = float(raw)
            break
        except (TypeError, ValueError):
            continue
    if frames:
        dur = float(frames / fps)
    if not dur or dur <= 0:
        raise ValueError(f"{path} has no length")
    return {"w": shown[0], "h": shown[1], "rate": fps, "dur": dur, "frames": frames,
            "audio": any(s.get("codec_type") == "audio" for s in streams)}


_SAY = (
    (re.compile(r"^no take in the bin is as long as one bar$"),
     "None of the clips is as long as one bar of the song. Add longer clips, or leave the song out to play them whole."),
    (re.compile(r"^no free take is long enough"),
     "No clip without a pin is long enough to fill the gaps between the pinned ones. Add a longer clip or remove a pin."),
    (re.compile(r"^pinned takes not in the bin: (.+)$"),
     "A pin names footage that is not in the cut: {0}. Remove the pin or add the clip."),
    (re.compile(r"^two takes share a file name$"),
     "Two clips share a file name, so a pin could not tell them apart. Rename one of them."),
    (re.compile(r"^(.+) and (.+) are pinned to the same frame$"),
     "{0} and {1} are pinned to the same moment. Move one of the pins."),
    (re.compile(r"^(.+) is pinned at (.+) s, outside the song$"),
     "{0} is pinned at {1} seconds, which is outside the song. Move the pin inside the song."),
    (re.compile(r"^(.+) is shorter than one frame$"),
     "{0} is shorter than one frame, so it cannot be pinned. Remove its pin or the clip."),
    (re.compile(r"^(.+) does not exist$"),
     "A file the cut needs is missing: {0}. Put it back or pick other footage."),
    (re.compile(r"^(.+) is not a folder$"),
     "{0.name} is not a folder. Pick the folder that holds the clips."),
    (re.compile(r"^(.+) is not a video file \((.+)\)$"),
     "{0} is not a video file. Take it out of the footage, or save it as one of: {1}."),
    (re.compile(r"^ffprobe failed on (.+?): ", re.S),
     "{0.name} cannot be read as a video. Take it out of the footage."),
    (re.compile(r"^(.+) is outside the folders footage may be read from$"),
     "{0} is outside the folders footage may be read from. Move it into Guaardvark's folder, or make the request "
     "on the machine that holds it."),
    (re.compile(r"^'(.+)' is not one of the style's presets (.+)$"),
     "This style has no {what} '{0}'. Pick one of: {1}."),
    (re.compile(r"^'(.+)' is not one of the style's cues (.+)$"),
     "This style has no sound cue '{0}'. Pick one of: {1}."),
    (re.compile(r"^starts at (.+) s, after the video ends at (.+) s$"),
     "Something is set to start at {0} seconds, after the video ends at {1}. Move it earlier or take it out."),
    (re.compile(r"^ends at (.+), before it starts at (.+)$"),
     "A piece of lettering ends at {0} seconds, before it starts at {1}. Swap the two times."),
)


class _Piece(str):
    """A piece of a checker's message on its way into a sentence. A list the checker printed as
    ['a', 'b'] reads a, b; `{0.name}` in a template is the file name of a path."""

    def __new__(cls, text: str):
        if text.startswith("[") and text.endswith("]"):
            text = ", ".join(re.findall(r"'([^']*)'", text)) or "none"
        return super().__new__(cls, text)

    @property
    def name(self) -> str:
        return Path(self).name


def say(message: str, where: str = "") -> str:
    """A checker's message as a sentence that says what to change. `where` is the place in the
    edit the checker named; it tells a missing frame from missing lettering."""
    for pattern, template in _SAY:
        m = pattern.match(message)
        if m:
            what = "frame" if "export" in where else "lettering" if "overlays" in where else "preset"
            return template.format(*(_Piece(g) for g in m.groups()), what=what)
    text = message[:1].upper() + message[1:]
    if where and "/" in where:
        text = f"{where.split(':', 1)[-1]}: {text}"
    return text if text.endswith((".", "!", "?")) else text + "."


def _from_checker(p: Problem) -> Dict[str, str]:
    return {"where": p.where, "message": p.message, "severity": p.severity, "say": say(p.message, p.where)}


# --------------------------------------------------------------------------- style, options, frame

def _style(style_id: Any) -> Dict[str, Any]:
    if isinstance(style_id, str):
        for p in style_files():
            if p.stem == style_id:
                return load_style(p)
    known = sorted(p.stem for p in style_files())
    raise Refusal("style", f"there is no style '{style_id}'", f"There is no style '{style_id}'. Pick one of: {', '.join(known)}.")


def _options(options: Any) -> Dict[str, Any]:
    """The options with their defaults; a wrong type is refused by name, never guessed around."""
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise Refusal("options", "options must be an object", "The options must be an object of settings.")
    o = dict(options)

    def bad(key: str, want: str) -> Refusal:
        return Refusal(f"options/{key}", f"{key} must be {want}", f"The option '{key}' must be {want}.")

    frame = o.get("frame", "source")
    if not isinstance(frame, str) or not frame:
        raise bad("frame", "\"source\" or the name of one of the style's frames")
    song_use = o.get("song_use", "cut")
    if song_use not in ("cut", "under"):
        raise bad("song_use", "\"cut\" (cut on the song's bars) or \"under\" (keep the order given, the song under it)")
    levels = {}
    for key in ("clip_volume", "song_volume"):
        levels[key] = o.get(key, 1.0)
        if not _number(levels[key]) or not 0 <= levels[key] <= 2:
            raise bad(key, "a number from 0 to 2")
    bars_per_cut = o.get("bars_per_cut", 2)
    if isinstance(bars_per_cut, bool) or not isinstance(bars_per_cut, int) or not 1 <= bars_per_cut <= MAX_BARS_PER_CUT:
        raise bad("bars_per_cut", f"a whole number from 1 to {MAX_BARS_PER_CUT} (the page offers 1, 2 and 4)")
    beats_per_bar = o.get("beats_per_bar", 4)
    if isinstance(beats_per_bar, bool) or not isinstance(beats_per_bar, int) or not 2 <= beats_per_bar <= 12:
        raise bad("beats_per_bar", "a whole number from 2 to 12")
    seed = o.get("seed", 0)
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise bad("seed", "a whole number")
    pins = {} if o.get("pins") is None else o["pins"]
    if not isinstance(pins, dict) or not all(isinstance(k, str) and _number(v) and v >= 0 for k, v in pins.items()):
        raise bad("pins", "an object of file name to seconds into the song")
    overlays = [] if o.get("overlays") is None else o["overlays"]
    if not isinstance(overlays, list):
        raise bad("overlays", "a list of lettering")
    name = o.get("name")
    if name is not None and (not isinstance(name, str) or not NAME.match(name)):
        raise bad("name", "letters, digits, dot, dash and underscore only, at most 80")
    heard = o.get("beats")   # an earlier beats.json, so a song is not listened to twice
    if heard is not None and not (isinstance(heard, dict) and isinstance(heard.get("bars"), list)
                                  and all(_number(b) for b in heard["bars"]) and _number(heard.get("duration"))):
        raise bad("beats", "an object with the song's \"bars\" and \"duration\"")
    return {"frame": frame, "bars_per_cut": bars_per_cut, "beats_per_bar": beats_per_bar, "seed": seed,
            "pins": {k: float(v) for k, v in pins.items()}, "overlays": overlays, "name": name, "beats": heard,
            "song_use": song_use, **{k: float(v) for k, v in levels.items()}}


def _frame(style: Dict[str, Any], want: str, footage: Callable[[], Dict[str, Any]], ctx: _Ctx):
    """(export, facts) for the frame asked for. "source" keeps the footage's own size and rate,
    measured by ffprobe on the footage itself, encoded like the style's default preset."""
    gx = style["gx_style"]
    if want != "source":
        try:
            name, enc = resolve_export(gx, want)
        except ValueError:
            presets = sorted(gx["export"]["presets"])
            raise Refusal("options/frame", f"'{want}' is not one of the style's presets {presets}",
                          f"This style has no frame '{want}'. Pick \"source\" or one of: {', '.join(presets)}.")
        return name, {"w": enc["w"], "h": enc["h"], "fps": enc["fps"], "export": name, "from": "preset"}
    info = footage()
    fps = max(1, min(240, int(round(info["rate"]))))
    if abs(float(info["rate"]) - fps) > 0.005:
        ctx.warn("options/frame", f"the footage runs at {float(info['rate']):.3f} frames a second; the cut is at {fps}",
                 f"The footage runs at {float(info['rate']):.2f} frames a second, so the cut is made at {fps}. "
                 "Nothing to change unless a join must land on an exact frame.")
    w, h = info["w"] - info["w"] % 2, info["h"] - info["h"] % 2   # the encoder needs even sizes
    export = {"like": gx["export"]["default"], "w": w, "h": h, "fps": fps}
    return export, {"w": w, "h": h, "fps": fps, "export": export, "from": "source"}


# --------------------------------------------------------------------------- a bin: files or a folder

def _song(source: Dict[str, Any], ctx: _Ctx) -> Optional[Path]:
    song = source.get("song")
    if song in (None, ""):
        return None
    if not isinstance(song, str):
        raise Refusal("source/song", "song must be a file path", "The song must be the path of a sound file.")
    path = ctx.guard(Path(song), "source/song").resolve()
    if not path.is_file():
        raise Refusal("source/song", f"{path} does not exist", f"The song {path.name} does not exist. Pick another song.")
    return path


def _names(source: Dict[str, Any]) -> Dict[str, str]:
    """What the caller calls its files: {path: name}. A library keeps a file under a stored name
    and shows the person another; the plan's sentences use the one they know."""
    names = source.get("names")
    if names is None:
        return {}
    if not isinstance(names, dict) or not all(isinstance(k, str) and isinstance(v, str) and v for k, v in names.items()):
        raise Refusal("source/names", "names must map a file path to the name it is shown under",
                      "The names of the clips could not be read. Pick the clips again.")
    return {str(Path(k).expanduser().resolve()): v for k, v in names.items()}


def _ranges(source: Dict[str, Any], files: Sequence[Path]) -> List[Optional[Tuple[float, Optional[float]]]]:
    """The part of each listed file to use, by its place in the list: (from, to), `to` None for the
    file's end, or None for the whole file. A file listed twice may be used in two parts."""
    ranges = source.get("ranges")
    if ranges is None:
        return [None] * len(files)
    wrong = Refusal("source/ranges", "ranges must list, for every file, null or [from, to] in seconds with to after from",
                    "The trims of the clips could not be read. Set them again.")
    if not isinstance(ranges, list) or len(ranges) != len(files):
        raise wrong
    out: List[Optional[Tuple[float, Optional[float]]]] = []
    for r in ranges:
        if r is not None:
            if not isinstance(r, list) or len(r) != 2 or not _number(r[0]) or r[0] < 0 or not (r[1] is None or _number(r[1])):
                raise wrong
            if r[1] is not None and r[1] <= r[0]:
                raise wrong
            r = (float(r[0]), None if r[1] is None else float(r[1]))
        out.append(r)
    return out


# A clip that would lose more than this part of its picture to fill the frame is shown whole instead.
MOST_CROPPED = 0.06


def _fits(w: int, h: int, frame: Dict[str, Any]) -> bool:
    """Whether a w x h picture can fill the frame without losing more than MOST_CROPPED of itself."""
    a, b = w / h, frame["w"] / frame["h"]
    return 1 - min(a, b) / max(a, b) <= MOST_CROPPED


def _from_bin(source: Dict[str, Any], style: Dict[str, Any], opts: Dict[str, Any], ctx: _Ctx) -> Dict[str, Any]:
    kind = source["kind"]
    names = _names(source)

    def called(path: Any) -> str:
        return names.get(str(Path(path).resolve())) or Path(path).name

    if kind == "folder":
        folder = source.get("folder")
        if not isinstance(folder, str) or not folder:
            raise Refusal("source/folder", "folder must be a path", "Pick the folder that holds the clips.")
        where = ctx.guard(Path(folder), "source/folder").resolve()
        title, given = where.name, where
    else:
        files = source.get("files")
        if not isinstance(files, list) or not files or not all(isinstance(f, str) and f for f in files):
            raise Refusal("source/files", "files must be a list of paths", "Pick at least one clip.")
        given = [ctx.guard(Path(f), "source/files").resolve() for f in files]
        title = _count(len(given), "clip")
    ranges = _ranges(source, given) if kind == "files" else []
    song = _song(source, ctx)
    on_bars = song is not None and opts["song_use"] == "cut"
    if on_bars:
        # The bars place a file by its name, so there a file has one part.
        asked_of: Dict[str, Any] = {}
        for path, part in zip(given if kind == "files" else (), ranges):
            if asked_of.setdefault(str(path), part) != part:
                raise Refusal("source/ranges", f"{path.name} is listed more than once with different ranges",
                              "A clip is in the cut more than once with different trims, which cannot be cut on the song's bars. "
                              "Play the clips as arranged, with the song under them, or give the clip the same trim each time.")
    ctx.step("reading footage")
    try:
        takes = B.scan_takes(given, ctx.cfg.ffprobe)
    except (ValueError, RuntimeError) as e:
        told = say(str(e))
        # The scan names the file by its path or stored name; the sentence uses the caller's name.
        for path in given if isinstance(given, list) else []:
            if str(path) in str(e) or str(e).startswith(f"{path.name} "):
                told = told.replace(str(path) if str(path) in told else path.name, called(path), 1)
                break
        raise Refusal("source", str(e), told)
    if not takes:
        raise Refusal("source", f"no video files directly in {given}",
                      f"The folder {title} has no video files directly in it. Pick the folder that holds the clips.")

    # Every clip must have a picture, whatever frame was asked for: a sound file saved under a
    # video's name has a length, and would be placed as a cut that cannot be drawn.
    seen = []
    for t in takes:
        try:
            seen.append(probe(t.path, ctx.cfg.ffprobe))
        except ValueError as e:
            raise Refusal("source", str(e), f"{called(t.path)} cannot be read as a video. Take it out of the footage.")
    shown = {t.name: called(t.path) for t in takes}

    # A trimmed clip is, to everything below, a shorter clip that starts later in its file.
    starts: Dict[str, float] = {}   # by file, for a cut on the bars
    begins = [0.0] * len(takes)     # by place, for the order given
    trimmed = set()
    for i, t in enumerate(takes):
        if i >= len(ranges) or ranges[i] is None:
            continue
        start, end = ranges[i]
        end = t.dur if end is None else min(end, t.dur)
        if end - start <= 0:
            raise Refusal("source/ranges", f"the part kept of {t.name} starts at {start:g} s, at or after its end ({t.dur:g} s)",
                          f"The part kept of {called(t.path)} starts after the clip ends ({_length(t.dur)}). Set its trim again.")
        if start > 0 or end < t.dur:
            starts[t.path] = begins[i] = start
            trimmed.add(i)
            takes[i] = B.Take(t.name, t.path, end - start)

    def footage() -> Dict[str, Any]:
        """The size of the largest clip, the first of equals, at the highest rate among them: no clip
        loses detail or frames to another."""
        largest = max(seen, key=lambda i: i["w"] * i["h"])
        return {"w": largest["w"], "h": largest["h"], "rate": max(i["rate"] for i in seen)}

    export, frame = _frame(style, opts["frame"], footage, ctx)
    fps = frame["fps"]
    name = opts["name"] or _slug(title if kind == "folder" else "", "cut")
    facts: Dict[str, Any] = {"how": "song" if on_bars else "whole", "takes": len(takes),
                             "mixed": frame["from"] == "source" and len({(i["w"], i["h"], i["rate"]) for i in seen}) > 1}
    left_out: List[Dict[str, str]] = []
    provenance = {"from": "cane.arrange", "source": kind, "seed": opts["seed"], "bars_per_cut": opts["bars_per_cut"],
                  "pins": opts["pins"]}

    if kind == "folder":
        provenance["takes_dir"] = str(given)
    if on_bars:
        heard = opts["beats"]
        if heard is None:
            ctx.step("listening to the song")
            try:
                heard = _beats.beats_for(song, beats_per_bar=opts["beats_per_bar"])
            except Exception as e:   # the analysis is a sound library's own code: whatever it raises, the song was not heard
                message = str(e) or type(e).__name__
                if message.startswith("librosa is not installed"):
                    raise Refusal("source/song", message,
                                  "The song's beat cannot be read on this machine yet: the beat analysis runs under "
                                  "Guaardvark's Python. Set GUAARDVARK_ROOT to the Guaardvark folder, or "
                                  "CANE_BEATS_PYTHON to a Python that has librosa.")
                raise Refusal("source/song", message, f"The beat of {called(song)} could not be read. Check that it is "
                              "a sound file, or pick another song.")
            (ctx.out_dir / "beats.json").write_text(json.dumps(heard) + "\n", encoding="utf-8")
        ctx.step("placing cuts")
        try:
            placement = B.place(heard["bars"], heard["duration"], takes, fps=fps, bars_per_cut=opts["bars_per_cut"],
                                pins=opts["pins"], seed=opts["seed"], ordered=kind == "files")
            edit = B.build_edit(placement, song, style, name=name, export=export,
                                provenance={**provenance, "tempo": heard.get("tempo")})
            for shot in edit["shots"]:
                if starts.get(shot["src"]):
                    shot["from"] = round(starts[shot["src"]] + shot.get("from", 0.0), 6)
        except ValueError as e:
            if len(heard["bars"]) < 2 and "as long as one bar" in str(e):
                # With fewer than two bar lines the whole song counts as one bar, so no clip fits:
                # the song is what to change, not the clips.
                raise Refusal("source/song", f"fewer than two bars were heard in {song.name}",
                              f"No steady beat could be heard in {called(song)}, so there are no bar lines to cut on. "
                              "Pick a song with a beat, or leave the song out to play the clips whole.")
            raise Refusal("source", str(e), say(str(e)))
        used = {c.take.name for c in placement.cuts}
        # Cuts are asked for every N bars, and a clip that ends sooner is cut on the last bar line
        # it reaches. When no clip reaches N bars the cuts all fall sooner, and the plan says so.
        gaps = sorted(b - a for a, b in zip(heard["bars"], heard["bars"][1:]))
        asked = opts["bars_per_cut"] * gaps[len(gaps) // 2] if gaps else 0
        longest = max((c.frames for c in placement.cuts if not c.pinned), default=0) / fps
        if opts["bars_per_cut"] > 1 and asked and longest < asked - 1.5 / fps:
            ctx.warn("options/bars_per_cut", "no clip is as long as the bars asked for between cuts",
                     f"No clip is as long as {_count(opts['bars_per_cut'], 'bar')} of this song ({_length(asked)}), so each "
                     f"cut falls on the last bar line its clip reaches: the longest runs {_length(longest)}. "
                     "Use longer clips or fewer bars between cuts.")
        left_out += [{"file": shown.get(n, n), "why": "is shorter than one bar"} for n in placement.too_short]
        left_out += [{"file": shown[t.name], "why": "was not needed: the song ended before its turn"}
                     for t in takes if t.name not in used and t.name not in placement.too_short]
        edit["provenance"]["cuts_off_bar"] = placement.off_bar
        facts.update(tempo=heard.get("tempo"), bars_per_cut=opts["bars_per_cut"], song=called(song),
                     pinned=sum(c.pinned for c in placement.cuts), off_bar=len(placement.off_bar),
                     slowed=sum(c.speed != 1.0 for c in placement.cuts),
                     slowest=min([c.speed for c in placement.cuts] or [1.0]), sound="song", bars=len(heard["bars"]))
        pinned = [c.pinned for c in placement.cuts]
    else:
        if opts["pins"]:
            ctx.warn("options/pins", "pins need a song", "Pins place a clip at a moment of the song, and no song was "
                     "given, so they were ignored. Add a song or remove the pins.")
        shots, heard_in = [], []
        # Each cut falls on the frame nearest its moment, so clips of other rates do not add up to a shorter video.
        asked_s, laid = 0.0, 0
        for i, (t, info) in enumerate(zip(takes, seen)):
            n = max(0, int(round((asked_s + t.dur) * fps)) - laid) if t.dur * fps >= 1 - 1e-6 else 0
            if n < 1:
                left_out.append({"file": shown[t.name], "why": "is shorter than one frame"})
                continue
            asked_s, laid = asked_s + t.dur, laid + n
            whole = frame["from"] == "source" and not _fits(info["w"], info["h"], frame)
            shots.append({"src": t.path, "dur": round(n / fps, 6), **({"from": begins[i]} if begins[i] else {}),
                          **({"fit": "whole"} if whole else {})})
            heard_in.append(bool(info["audio"]) and opts["clip_volume"] > 0)
        if not shots:
            raise Refusal("source", "no clip is as long as one frame", "None of the clips has a picture to show. Pick other footage.")
        enc = resolve_export(style["gx_style"], export)[1]
        edit = {"schema": "gx.edit/1", "name": name, "style": style["gx_style"]["id"], "layout": [enc["w"], enc["h"]],
                "export": export, "shots": shots, "provenance": provenance}
        song_heard = song is not None and opts["song_volume"] > 0
        if any(heard_in) or song_heard:
            ctx.step("gathering the sound")
            bed, level = _own_sound(shots, heard_in, ctx, volume=opts["clip_volume"], song=song if song_heard else None,
                                    song_volume=opts["song_volume"])
            edit["audio"] = {"bed": {"path": str(bed), **({"level_db": level} if level else {})}}
            facts.update(sound="clips" if not song_heard else "both" if any(heard_in) else "song",
                         quiet=heard_in.count(False), **({"song": called(song)} if song_heard else {}))
        else:
            facts.update(sound="none")
        pinned = [False] * len(shots)
    # Those left out are not counted.
    facts.update(trimmed=len({shot["src"] for shot in edit["shots"] if shot["src"] in starts}) if on_bars else len(trimmed),
                 shown_whole=sum(shot.get("fit") == "whole" for shot in edit["shots"]))
    return {"edit": edit, "pinned": pinned, "left_out": left_out, "facts": facts, "frame": frame,
            "source": {"kind": kind, "title": title, "files": [t.path for t in takes]}}


def _own_sound(shots: Sequence[Dict[str, Any]], heard_in: Sequence[bool], ctx: _Ctx, *, volume: float = 1.0,
               song: Optional[Path] = None, song_volume: float = 1.0) -> Tuple[Path, float]:
    """The clips' own sound as one file, each clip's sound exactly as long as its shot and
    silence where a clip has none, so it plays under the cut as a song would. A sound that starts
    after its picture, or has gaps, as phones record it, keeps its place. With a `song`,
    the song is mixed in from its start and ends with the last clip.

    Also how far under the style's loudness that sound belongs, in dB. The render brings every mix to
    one loudness, which would undo a volume turned down with nothing else heard beside it. Each
    sound's own volume counts by its share of the mix: a song at 20 % alone, or over clips that
    record silence, plays at 20 %, and under speech the speech sets the level."""
    out = ctx.out_dir / "own_sound.wav"
    stems = {"clips": (ctx.out_dir / "own_sound.clips.wav", volume), "song": (ctx.out_dir / "own_sound.song.wav", song_volume)}
    cmd, parts, n = [ctx.cfg.ffmpeg, "-v", "error", "-y"], [], 0
    for i, (shot, heard) in enumerate(zip(shots, heard_in)):
        dur = f"{shot['dur']:.6f}"
        if heard:
            start = float(shot.get("from", 0.0))
            cmd += ["-i", shot["src"]]
            parts.append(f"[{n}:a:0]aresample=48000:async=1:first_pts=0,aformat=sample_fmts=s16:channel_layouts=stereo,apad,"
                         f"atrim={start:.6f}:{start + shot['dur']:.6f},asetpts=N/SR/TB[a{i}]")
            n += 1
        else:
            parts.append(f"anullsrc=r=48000:cl=stereo,aformat=sample_fmts=s16,atrim=0:{dur},asetpts=N/SR/TB[a{i}]")
    joined = "".join(f"[a{i}]" for i in range(len(shots))) + f"concat=n={len(shots)}:v=0:a=1,volume={volume:.3f}"
    if song is None:
        del stems["song"]
        parts.append(f"{joined},asplit[out][clips_]")
    else:
        cmd += ["-i", str(song)]
        parts.append(f"{joined},asplit[clips][clips_]")
        parts.append(f"[{n}:a:0]aresample=48000,aformat=sample_fmts=s16:channel_layouts=stereo,volume={song_volume:.3f},"
                     f"atrim=0:{sum(s['dur'] for s in shots):.6f},asplit[song][song_]")
        parts.append("[clips][song]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.97:level=false[out]")
    cmd += ["-filter_complex", ";".join(parts), "-map", "[out]", "-c:a", "pcm_s16le", str(out)]
    for name, (path, _) in stems.items():
        cmd += ["-map", f"[{name}_]", "-c:a", "pcm_s16le", str(path)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not out.is_file():
        raise RuntimeError(f"the clips' sound could not be read: {(r.stderr or '').strip()[-300:]}")
    heard = [(_power(path), v) for path, v in stems.values()]
    for path, _ in stems.values():
        path.unlink()
    total = sum(power for power, _ in heard)
    level = sum(power / total * 20 * math.log10(v) for power, v in heard if power) if total else 0.0
    return out, round(min(level, 0.0), 2)


def _power(path: Path) -> float:
    """The mean square of a 16-bit WAV's samples, read a piece at a time."""
    total = count = 0
    with wave.open(str(path)) as f:
        while raw := f.readframes(1 << 20):
            samples = np.frombuffer(raw, "<i2").astype(np.float64)
            total, count = total + float(samples @ samples), count + len(samples)
    return total / count if count else 0.0


# --------------------------------------------------------------------------- a Long Take

@dataclass
class LongTake:
    """What the arranger needs from a Long Take's record, every value checked."""
    id: str
    title: str
    folder: Path
    video: Path                       # the silent join the shots are cut from
    final: Optional[Path]             # the finished video, which may carry sound
    seam_frames: Optional[List[int]]  # as recorded; None when the record has none usable
    doubled_after_join: bool          # the finished video was interpolated after the joins were recorded
    clips: List[Path]                 # the clip files in order, for when the joins are not recorded
    song: Optional[Path]
    song_name: str
    song_offset: float
    song_missing: bool                # the record names a song whose file is gone


def takes_dir(env: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """Where Long Take keeps its takes: CANE_LONG_TAKES, else long_shots/ under Guaardvark's
    output folder (GUAARDVARK_OUTPUT_DIR, else data/outputs under GUAARDVARK_ROOT)."""
    env = os.environ if env is None else env
    if env.get("CANE_LONG_TAKES"):
        return Path(env["CANE_LONG_TAKES"])
    root = env.get("GUAARDVARK_ROOT")
    out = env.get("GUAARDVARK_OUTPUT_DIR")
    if out and (Path(out).is_absolute() or root):
        return (Path(out) if Path(out).is_absolute() else Path(root) / out) / "long_shots"
    return Path(root) / "data" / "outputs" / "long_shots" if root else None


def _moved(raw: Any, folder: Path) -> Optional[Path]:
    """A file the record names. Records hold absolute paths, so a take copied from another
    machine or folder names files that are not there: the same file inside this take's folder
    is used instead."""
    if not isinstance(raw, str) or not raw:
        return None
    p = Path(raw)
    if p.is_file():
        return p
    parts = p.parts
    if folder.name in parts:
        here = folder.joinpath(*parts[len(parts) - parts[::-1].index(folder.name):])
        if here.is_file():
            return here
    here = folder / p.name
    return here if here.is_file() else None


def read_take(record: Path) -> LongTake:
    """A finished take from its record, or a Refusal that says why it cannot be cut."""
    record = Path(record)
    if record.is_dir():
        record = record / RECORD_NAME
    folder = record.parent
    try:
        d = json.loads(record.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Refusal("source", f"{record} does not exist", f"There is no Long Take '{folder.name}'. Pick one from the list.")
    except (OSError, ValueError) as e:
        raise Refusal("source", f"{record} cannot be read: {e}",
                      f"The record of Long Take '{folder.name}' cannot be read. Open the take in Long Take and save it again.")
    if not isinstance(d, dict):
        raise Refusal("source", f"{record} is not an object",
                      f"The record of Long Take '{folder.name}' is not in a form this can read. Open the take in Long Take and save it again.")
    take_id = _get(d, "id", str) or folder.name
    title = (_get(d, "title", str) or "").strip() or "Untitled take"
    named = f"'{title}'"
    if title.startswith(PREVIEW_PREFIX):
        raise Refusal("source", f"{take_id} is a preview", f"{named} is a short preview, not a finished take. "
                      "Pick the take it was made from.")

    finish = _get(d, "finish", dict, {})
    status = _get(d, "status", str, "")
    video = _moved(d.get("raw_path"), folder)
    final = _moved(d.get("final_path"), folder)
    if video is None and final is None:
        raise Refusal("source", f"{take_id} has no finished video (status '{status or 'unknown'}')",
                      f"{named} has no finished video yet. Finish it in Long Take, then come back.")
    clips_done, clips_of = _get(finish, "clips", int), _get(finish, "of", int)
    if clips_done is not None and clips_of is not None and clips_done < clips_of:
        raise Refusal("source", f"{take_id} is unfinished: {clips_done} of {clips_of} clips are joined",
                      f"{named} is not finished: only {clips_done} of its {clips_of} clips are in its video. "
                      "Finish it in Long Take, then come back.")
    if _get(d, "final_stale", bool, False):
        raise Refusal("source", f"{take_id} was changed after it was finished",
                      f"{named} was changed after its video was made, so the video no longer shows the take. "
                      "Finish it again in Long Take, then come back.")
    if status != "done" or _get(finish, "status", str, "done") != "done":
        raise Refusal("source", f"{take_id} is unfinished (status '{status or 'unknown'}')",
                      f"{named} is not finished. Finish it in Long Take, then come back.")

    render = _get(d, "render", dict, {})
    seams = _get(render, "seam_frames", list)
    if seams is not None and not all(isinstance(s, int) and not isinstance(s, bool) for s in seams):
        seams = None
    clips = [p for p in (_moved(raw, folder) for raw in _get(finish, "paths", list, [])) if p is not None]
    if len(clips) != len(_get(finish, "paths", list, [])):
        clips = []   # a clip is missing, so their frame counts cannot place the joins

    # The song is a top-level key; an older note about the record puts it under the plan.
    song = _get(d, "song", dict) or _get(_get(d, "plan", dict, {}), "song", dict)
    song_path = _moved(song.get("path"), folder) if song else None
    offset = _get(song, "offset_s", (int, float), 0.0)
    doubled = _get(render, "interpolated", bool, False) and _get(render, "engine", str) != "single_pass"
    return LongTake(id=take_id, title=title, folder=folder, video=video or final, final=final, seam_frames=seams,
                    doubled_after_join=bool(doubled and video is None),
                    clips=clips, song=song_path, song_name=_get(song, "name", str) or (song_path.name if song_path else ""),
                    song_offset=float(offset) if _number(offset) and offset > 0 else 0.0,
                    song_missing=bool(song and isinstance(song.get("path"), str) and song["path"] and song_path is None))


def latest_take(folder: Path) -> LongTake:
    """The finished take whose video was written last; previews and unfinished takes are passed over."""
    best: Optional[Tuple[float, LongTake]] = None
    for record in sorted(Path(folder).glob(f"*/{RECORD_NAME}")) if Path(folder).is_dir() else []:
        try:
            take = read_take(record)
            when = take.video.stat().st_mtime
        except (Refusal, OSError):
            continue
        if best is None or when > best[0]:
            best = (when, take)
    if best is None:
        raise Refusal("source", f"no finished Long Take in {folder}", "There is no finished Long Take yet. Finish one in Long Take, then come back.")
    return best[1]


def seams_from_clips(counts: Sequence[int], total: int) -> Optional[List[int]]:
    """Where each clip after the first starts in the joined video, from the clips' frame counts.

    Long Take butt-joins clips. A join on a shared picture drops the later clip's first frame and
    a join on a cut keeps it, and one take can hold both kinds, so the counts alone place the
    joins only when no clip lost a frame or every later clip lost one. None in between (a join
    would be a guess one frame either way) and when the counts do not add up at all.
    """
    k = len(counts)
    if k < 2 or min(counts) < 1:
        return [] if k == 1 and counts[0] == total else None
    extra = sum(counts) - total
    if extra not in (0, k - 1):
        return None
    drop = extra // (k - 1)
    if drop >= min(counts[1:]):
        return None
    seams, at = [], counts[0]
    for n in counts[1:]:
        seams.append(at)
        at += n - drop
    return seams


def _find_take(source: Dict[str, Any], ctx: _Ctx) -> LongTake:
    take_id, record, folder = source.get("id"), source.get("record"), source.get("folder")
    if isinstance(record, str) and record:
        return read_take(ctx.guard(Path(record), "source/record"))
    if not isinstance(take_id, str) or not TAKE_ID.match(take_id):
        raise Refusal("source/id", "a Long Take needs an id", "Pick a Long Take from the list.")
    where = Path(folder) if isinstance(folder, str) and folder else takes_dir()
    if where is None:
        raise Refusal("source", "the Long Take folder is not known: set CANE_LONG_TAKES or GUAARDVARK_ROOT",
                      "This does not know where Long Take keeps its takes. Set CANE_LONG_TAKES to that folder, "
                      "or GUAARDVARK_ROOT to the Guaardvark folder.")
    where = ctx.guard(where, "source/folder")
    return latest_take(where) if take_id == "latest" else read_take(where / take_id / RECORD_NAME)


def _from_long_take(source: Dict[str, Any], style: Dict[str, Any], opts: Dict[str, Any], ctx: _Ctx) -> Dict[str, Any]:
    ctx.step("reading the take")
    take = _find_take(source, ctx)
    named = f"'{take.title}'"
    video = ctx.guard(take.video, "source").resolve()
    try:
        info = probe(video, ctx.cfg.ffprobe, count=True)
    except ValueError as e:
        raise Refusal("source", str(e), f"The video of {named} cannot be read. Finish the take again in Long Take.")
    total, rate = info["frames"] or int(round(info["dur"] * info["rate"])), info["rate"]

    # render.seam_frames count frames of raw_path as ffprobe counts them, at raw_path's own rate;
    # whether those are source or interpolated frames depends on the engine. A clip-by-clip take
    # records them on the join of its clips (source frames: [212, 500] of 720 at 16 fps is the
    # clips' own 212 + 288 + 220, and frame 212 of the join is the second clip's first picture),
    # before the optional doubling that only final_path gets. A single-pass take's raw_path is
    # already interpolated and its seams count interpolated frames: [80, 160, 240] in a take of
    # 161 source frames that ffprobe counts as 321 at 32 fps, where 240 could not be a source
    # frame. So a seam is the first frame of the piece after it, its time is seam / (ffprobe's
    # rate of raw_path), never seam / layout.fps, and recorded seams are not used on a final_path
    # that was doubled after the join.
    seams, how = (None if take.doubled_after_join else take.seam_frames), "record"
    if seams is not None and not (all(a < b for a, b in zip(seams, seams[1:])) and all(0 < s < total for s in seams)):
        seams = None
    if seams is None:
        how = "clips"
        counts = []
        for clip in take.clips:
            try:
                counts.append(probe(ctx.guard(clip, "source"), ctx.cfg.ffprobe, count=True)["frames"] or 0)
            except (ValueError, Refusal):
                counts = []
                break
        seams = seams_from_clips(counts, total) if counts else None
    if seams is None:
        seams, how = [], "none"
        ctx.warn("source", f"{take.id} records no joins and its clips do not add up to its video",
                 f"The joins of {named} could not be read, so the take plays whole as one cut. "
                 "Finish the take again in Long Take to record them.")

    export, frame = _frame(style, opts["frame"], lambda: info, ctx)
    shots, bounds = [], [0] + list(seams) + [total]
    for a, b in zip(bounds, bounds[1:]):
        shot: Dict[str, Any] = {"src": str(video), "dur": round(float((b - a) / rate), 6)}
        if a:
            # Rounded down, so the seek never passes the first frame of the piece.
            shot["from"] = math.floor(float(a / rate) * 1e6) / 1e6
        shots.append(shot)

    facts: Dict[str, Any] = {"how": "long_take", "joins": how, "title": take.title}
    audio: Dict[str, Any] = {}
    # A song the record names but the cut cannot play (the file is gone, is not sound, or is set
    # to start past its own end) would leave the video with no sound while the plan says the song
    # plays. Each of those falls back to the finished video's sound, and the plan says which.
    song = ctx.guard(take.song, "source/song").resolve() if take.song is not None else None
    lost: Optional[Tuple[str, str, str]] = None   # (for the log, what is wrong, what to change)
    if song is None and take.song_missing:
        lost = (f"the song of {take.id} is missing", f"The song file of {named} is missing",
                "Put the song back to cut with the song itself.")
    elif song is not None:
        try:
            song_s = B.probe_duration(song, ctx.cfg.ffprobe)
        except RuntimeError:
            lost = (f"the song of {take.id} cannot be read", f"The song file of {named} cannot be read as sound",
                    "Replace the song file to cut with the song itself.")
        else:
            if take.song_offset >= song_s:
                lost = (f"the song of {take.id} starts at {take.song_offset} s, past its end at {song_s:.3f} s",
                        f"The record of {named} starts its song at {_clock(take.song_offset)}, past the song's end",
                        "Finish the take again in Long Take.")
    if song is not None and lost is None:
        audio["bed"] = {"path": str(song), **({"from": take.song_offset} if take.song_offset else {})}
        facts.update(sound="song", song=take.song_name or song.name, song_from=take.song_offset)
    else:
        sound = None
        if take.final is not None:
            try:
                final = ctx.guard(take.final, "source").resolve()
                sound = final if probe(final, ctx.cfg.ffprobe)["audio"] else None
            except ValueError:
                sound = None
        if sound is not None:
            audio["bed"] = {"path": str(sound)}
        facts.update(sound="take" if sound is not None else "none", song_lost=lost is not None)
        if lost:
            then = ("so the sound of its finished video is used instead" if sound is not None
                    else "and its finished video has no sound, so the video is silent")
            ctx.warn("source/song", lost[0], f"{lost[1]}, {then}. {lost[2]}")

    enc = resolve_export(style["gx_style"], export)[1]
    edit: Dict[str, Any] = {
        "schema": "gx.edit/1", "name": opts["name"] or _slug(take.title, _slug(take.id, "take")), "style": style["gx_style"]["id"],
        "layout": [enc["w"], enc["h"]], "export": export, "shots": shots, **({"audio": audio} if audio else {}),
        "provenance": {"from": "cane.arrange", "source": "long_take", "take": take.id, "title": take.title,
                       "seam_frames": list(seams), "seams_from": how, "take_frames": total,
                       "take_fps": float(rate)}}
    return {"edit": edit, "pinned": [False] * len(shots), "left_out": [], "facts": facts, "frame": frame,
            "source": {"kind": "long_take", "title": take.title, "files": [str(video)], "id": take.id}}


# --------------------------------------------------------------------------- the sentences

def explain(facts: Dict[str, Any], frame: Dict[str, Any], cuts: Sequence[Dict[str, Any]], seconds: float,
            left_out: Sequence[Dict[str, str]], problems: Sequence[Dict[str, str]]) -> List[str]:
    """The cut in sentences: what it is, its frame, its sound, what was left out, and for every
    problem what to change."""
    out: List[str] = []
    n, how = len(cuts), facts.get("how")
    if how == "long_take":
        if n > 1:
            out.append(f"{_count(n, 'cut')} over {_length(seconds)}, each on a join of the take.")
        else:
            out.append(f"1 cut over {_length(seconds)}: the take plays whole.")
    elif how == "song":
        tempo = f", at {facts['tempo']:.0f} beats a minute" if _number(facts.get("tempo")) else ""
        per = facts.get("bars_per_cut")
        every = {1: "every bar", 2: "every two bars", 4: "every four bars"}.get(per, f"every {per} bars")
        out.append(f"{_count(n, 'cut')} over {_length(seconds)}, on the song's bar lines, {every}{tempo}.")
        if facts.get("pinned"):
            out.append(f"{_count(facts['pinned'], 'clip starts', 'clips start')} exactly where pinned.")
        if facts.get("slowed"):
            pct = (1 - facts.get("slowest", 1.0)) * 100
            out.append(f"{_count(facts['slowed'], 'clip is', 'clips are')} slowed by up to {pct:.1f} % to reach the bar line.")
        if facts.get("off_bar"):
            out.append(f"{_count(facts['off_bar'], 'cut ends', 'cuts end')} off a bar line, where the clip ran out.")
    elif how == "whole":
        whole = "" if facts.get("trimmed") else " whole"
        out.append(f"{_count(n, 'clip plays', 'clips play')}{whole}, in the order given, over {_length(seconds)}.")
    if facts.get("trimmed"):
        out.append(f"{_count(facts['trimmed'], 'clip is', 'clips are')} trimmed to the part picked.")
    if frame:
        size = f"{frame['w']} x {frame['h']} at {frame['fps']} frames a second"
        own = "the size of the largest clip and the highest rate among them" if facts.get("mixed") else "the footage's own size and rate"
        out.append(f"The video is {size}, {own}." if frame.get("from") == "source"
                   else f"The video is {size}, the style's '{frame['export']}' frame.")
    if facts.get("shown_whole"):
        out.append(f"{_count(facts['shown_whole'], 'clip of another shape is', 'clips of another shape are')} shown whole, over a blurred copy of "
                   f"{'itself' if facts['shown_whole'] == 1 else 'themselves'}.")
    sound = facts.get("sound")
    if sound == "both":
        out.append(f"The clips play with their own sound, and the song {facts.get('song') or ''} under it.".replace("  ", " "))
    elif sound == "song":
        start = f" from {_clock(facts['song_from'])}" if facts.get("song_from") else ""
        out.append(f"The song {facts.get('song') or ''} plays under it{start}.".replace("  ", " "))
    elif facts.get("song_lost"):
        pass   # the problem below says what happened to the song and what plays instead
    elif sound == "take":
        out.append("The take has no song, so the sound of its finished video is used.")
    elif sound == "clips":
        quiet = facts.get("quiet") or 0
        out.append("No song was given, so each clip plays with its own sound."
                   + (f" {_count(quiet, 'clip has', 'clips have')} no sound and {'is' if quiet == 1 else 'are'} silent." if quiet else ""))
    elif sound == "none" and how:
        out.append("No song was given and the clips have no sound, so the video is silent."
                   if how != "long_take" else "The take has no song and no sound, so the video is silent.")
    out += [f"Left out: {x['file']} {x['why']}." for x in left_out]
    out += [p["say"] for p in problems]
    return out


# --------------------------------------------------------------------------- build

def build(source: Any, style_id: Any, options: Any = None, *, out_dir, cfg: Optional[_config.Config] = None,
          progress: Progress = None) -> Dict[str, Any]:
    """The plan for a source in a style; see the module text. Writes out_dir/edit.json (when a
    cut could be made) and out_dir/plan.json.

    Footage is read only from cfg.media_roots. A caller that has established the request comes
    from a person on this machine passes a cfg with no media roots, and their footage is then
    read where it is; nothing in `source` or `options` can widen what is read.
    """
    cfg = cfg or _config.load()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    kind = source.get("kind") if isinstance(source, dict) else None
    ctx = _Ctx(cfg=cfg, out_dir=out_dir, progress=progress)
    plan: Dict[str, Any] = {"ok": False, "edit": None, "summary": [], "cuts": [], "left_out": [], "problems": [],
                            "frame": None, "seconds": 0.0,
                            "source": {"kind": kind if isinstance(kind, str) else None, "title": "", "files": []},
                            "roots": []}
    draft: Optional[Dict[str, Any]] = None
    problems: List[Dict[str, str]] = []
    try:
        style = _style(style_id)
        opts = _options(options)
        if kind == "long_take":
            draft = _from_long_take(source, style, opts, ctx)
        elif kind in ("files", "folder"):
            draft = _from_bin(source, style, opts, ctx)
        elif kind == "library":
            raise Refusal("source", "a library source must be turned into files first",
                          "Clips from the library are turned into files by Guaardvark before they reach the arranger. "
                          "Send the request through Guaardvark.")
        else:
            raise Refusal("source", f"there is no source kind '{kind}'",
                          "Pick footage first: a finished Long Take, clips from the library, or a folder.")
        if opts["overlays"]:
            draft["edit"]["overlays"] = opts["overlays"]
        ctx.step("checking")
        edit, _, warnings = prepare_edit(draft["edit"], base=out_dir, style_id=style_id, allowed=cfg.allows)
        problems = [_from_checker(p) for p in warnings]
    except Refusal as r:
        problems, edit = [r.problem()], None
    except EditError as e:
        problems, edit = [_from_checker(p) for p in e.problems], None
    except (RuntimeError, OSError) as e:   # a program the arranger runs (ffprobe) is missing or failed
        problems, edit = [{"where": "arranger", "message": str(e), "severity": "error", "say": say(str(e))}], None
    problems = ctx.warnings + problems

    facts: Dict[str, Any] = {}
    if draft is not None:
        plan.update(left_out=draft["left_out"], frame={k: v for k, v in draft["frame"].items() if k != "from"},
                    source=draft["source"])
        facts = draft["facts"]
    if edit is not None:
        tl = Timeline(style, edit)
        plan["cuts"] = [{"n": s.index + 1, "at_s": round(s.start / tl.fps, 4), "dur_s": round(s.frames / tl.fps, 4),
                         "file": Path(s.spec["src"]).name, "from_s": round(s.src_from, 6), "pinned": draft["pinned"][s.index],
                         **({"speed": s.speed} if s.speed != 1.0 else {})} for s in tl.shots]
        plan["seconds"] = round(tl.total_s, 4)
        bed = (edit.get("audio") or {}).get("bed")
        read = [s["src"] for s in edit["shots"]] + ([bed["path"]] if bed else [])
        plan["roots"] = sorted({str(Path(p).parent) for p in read})
        plan["edit"] = edit
        plan["ok"] = True
        (out_dir / "edit.json").write_text(json.dumps(edit, indent=1) + "\n", encoding="utf-8")
    else:
        # An edit left by an earlier run in this folder is not this plan's cut.
        (out_dir / "edit.json").unlink(missing_ok=True)
    plan["problems"] = problems
    plan["summary"] = explain(facts if edit is not None else {}, draft["frame"] if draft and edit is not None else {},
                              plan["cuts"], plan["seconds"], plan["left_out"] if edit is not None else [], problems)
    (out_dir / "plan.json").write_text(json.dumps(plan, indent=1) + "\n", encoding="utf-8")
    return plan
