"""One shot on screen: its layers and when each one arrives.

A layer is a frame-sized picture, so a template places things by drawing them
where they belong and melt only ever moves whole layers. Slow movement goes on
soft things and on scale: a qtblend move that is pure translation snaps to whole
pixels (measured: 1 px steps every third frame at 20 px/s), which reads as
shaking on text. Text arrives quickly and then holds still.
"""

from __future__ import annotations

import difflib
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image

from backend.services.varkvid import design

# Entrances that scale a layer about the middle of what it shows.
_SCALED = {"pop", "slam", "punch", "bloom"}

# Frames per second of every VarkVid.
FPS = 30

# Fade between one shot's background and the next, in seconds.
CROSSFADE_S = 0.5


@dataclass
class Layer:
    path: str
    start: float
    end: float
    enter: str = "fade"
    enter_s: float = 0.4
    exit: str = "fade"
    exit_s: float = 0.16
    # Centre of what this layer shows, as fractions of the frame; pop and wipe work from it.
    anchor: Tuple[float, float] = (0.5, 0.5)
    # Slow scale across the layer's life, for soft backgrounds and photographs.
    drift: Optional[Tuple[float, float]] = None
    # Image sequence: frame count, played from the start of the layer, then held by the next layer.
    frames: int = 0
    role: str = "element"
    # Scene-relative track order; lower sits underneath.
    z: int = 0
    # Fraction of the frame the wipe grows from (wipe_x: left edge; wipe_y: bottom edge).
    wipe_from: float = 0.0
    # A box of the frame revealed left to right between two scene-relative times.
    reveal_box: Optional[Tuple[float, float, float, float]] = None
    reveal_span: Optional[Tuple[float, float]] = None
    # Placed in this box of the frame rather than filling it, turning from one angle to another.
    box: Optional[Tuple[float, float, float, float]] = None
    spin: Optional[Tuple[float, float]] = None
    # Keyframes written directly, for a move no enter style describes.
    rect: Optional[str] = None
    # A video file rather than a picture.
    video: bool = False
    # A box of the frame the layer shows through and nowhere else, so it can rise into view from behind an edge.
    mask: Optional[Tuple[float, float, float, float]] = None
    # ``reveal_box`` opened in steps: (scene-relative time, share of the box's width shown from then on).
    reveal_points: Optional[List[Tuple[float, float]]] = None


@dataclass
class Scene:
    index: int
    template: str
    start: float
    duration: float
    layers: List[Layer] = field(default_factory=list)


@dataclass
class Frame:
    """The frame a template lays out in: size, margins, and the space left for captions."""
    width: int
    height: int
    # Pixels a banner takes at the head and the foot of the frame; words keep out of them.
    clear_top: float = 0.0
    clear_bottom: float = 0.0

    @property
    def portrait(self) -> bool:
        return self.height > self.width

    @property
    def u(self) -> float:
        """One design unit; layouts are written for a 1080 px short side."""
        return min(self.width, self.height) / 1080

    @property
    def left(self) -> float:
        return (76 if self.portrait else 130) * self.u

    @property
    def right(self) -> float:
        return self.width - self.left

    @property
    def top(self) -> float:
        # Shorts and Reels draw their own title row over the top of a tall video.
        return max((190 if self.portrait else 96) * self.u, self.clear_top + 32 * self.u if self.clear_top else 0.0)

    @property
    def lift(self) -> float:
        """How far captions and content move up for a banner at the foot."""
        # A tall video's captions already sit this far above the foot, clear of the platform's buttons.
        spare = 300 * self.u if self.portrait else 0.0
        return max(0.0, self.clear_bottom - spare)

    @property
    def bottom(self) -> float:
        """Where content stops: captions and a tall video's platform buttons live below."""
        return self.height - (560 if self.portrait else 214) * self.u - self.lift

    @property
    def box_w(self) -> float:
        return self.right - self.left

    @property
    def box_h(self) -> float:
        return self.bottom - self.top


_SEQ_NAME = "%04d.png"

MIN_REVEAL_GAP_S = 0.4
STOP_WORDS = {
    "the", "and", "for", "with", "that", "this", "from", "your", "you", "are", "was", "were", "have",
    "has", "not", "but", "they", "them", "then", "than", "into", "over", "about", "what", "when", "will",
}


def word_key(word: str) -> str:
    return "".join(c for c in word.lower() if c.isalnum())


class SceneContext:
    """What a template draws with: the frame, the look, the timing, and ``add``."""

    # True when a shot is only being measured: nothing a template reads from disk exists yet.
    dry = False

    def __init__(self, scene: Scene, frame: Frame, look: design.Look, assets: Path,
                 words: Sequence[Tuple[str, float, float]], voice_start: float, voice_end: float,
                 *, flood: bool = False):
        self.scene = scene
        self.flood = flood
        self.frame = frame
        self.look = look
        self.assets = assets
        self.words = list(words)
        self.voice_start = voice_start
        self.voice_end = voice_end
        self._z = 10
        self.seed = int(hashlib.sha1(f"{scene.index}:{scene.template}".encode()).hexdigest()[:8], 16)

    @property
    def duration(self) -> float:
        return self.scene.duration

    def canvas(self) -> Image.Image:
        return Image.new("RGBA", (self.frame.width, self.frame.height), (0, 0, 0, 0))

    def reveals(self, texts: Sequence[str]) -> List[float]:
        """When each of ``texts`` should appear, tied to where the voice says it."""
        n = len(texts)
        span = max(0.1, self.voice_end - self.voice_start)
        evenly = [self.voice_start + span * (i / max(1, n)) * 0.9 for i in range(n)]
        keys = [(word_key(w), start) for w, start, _ in self.words]
        times: List[float] = []
        cursor = 0
        for i, text in enumerate(texts):
            wanted = [k for k in (word_key(w) for w in str(text).split()) if len(k) > 2 and k not in STOP_WORDS]
            found = None
            for j in range(cursor, len(keys)):
                if keys[j][0] in wanted:
                    found, cursor = keys[j][1] - 0.12, j + 1
                    break
            times.append(found if found is not None else evenly[i])
        latest = max(self.voice_start, self.duration - 0.9)
        out: List[float] = []
        for t in times:
            t = max(0.25, min(t, latest))
            if out:
                t = max(t, out[-1] + MIN_REVEAL_GAP_S)
            out.append(min(t, self.duration - 0.5))
        return out

    def line_windows(self, lines: Sequence[str]) -> List[Tuple[float, float]]:
        """When the voice says each line of on-screen text, or an even share of the speech."""
        line_words = [[word_key(w) for w in line.split()] for line in lines]
        flat = [(i, k) for i, row in enumerate(line_words) for k in row]
        spoken = [word_key(w) for w, _, _ in self.words]
        matcher = difflib.SequenceMatcher(None, [k for _, k in flat], spoken, autojunk=False)
        hits: Dict[int, List[Tuple[float, float]]] = {}
        matched = 0
        for block in matcher.get_matching_blocks():
            for offset in range(block.size):
                line = flat[block.a + offset][0]
                _, start, end = self.words[block.b + offset]
                hits.setdefault(line, []).append((start, end))
                matched += 1
        if len(flat) == 0 or matched / len(flat) < 0.6 or len(hits) < len(lines):
            weights = [max(1, len(line)) for line in lines]
            total = sum(weights)
            span = self.voice_end - self.voice_start
            out, cursor = [], self.voice_start
            for weight in weights:
                length = span * weight / total
                out.append((cursor, cursor + length))
                cursor += length
            return out
        return [(min(a for a, _ in hits[i]), max(b for _, b in hits[i])) for i in range(len(lines))]

    def add(self, picture: Image.Image, name: str, start: float = 0.0, *, enter: str = "rise",
            enter_s: float = 0.45, exit: str = "fade", anchor: Optional[Tuple[float, float]] = None,
            end: Optional[float] = None, wipe_from: float = 0.0, **extra) -> Layer:
        path = self.assets / f"s{self.scene.index:02d}_{self._z:02d}_{name}.png"
        picture.save(path, compress_level=1)
        if enter == "glitch":
            enter = "flicker"
        if enter in ("type", "unveil"):
            box = layer_box(picture)
            if box is None:
                enter = "fade"
            else:
                pad = 12 * self.frame.u
                shown = (box[0] - pad, box[1] - pad, box[2] - box[0] + pad * 2, box[3] - box[1] + pad * 2)
                if enter == "unveil":
                    extra["mask"] = shown
                else:
                    steps = int(max(4, min(26, shown[2] / (44 * self.frame.u))))
                    extra["reveal_box"] = shown
                    extra["reveal_points"] = [(start + enter_s * (k + 1) / steps, (k + 1) / steps) for k in range(steps)]
                    enter = "none"
        if anchor is None:
            anchor = centre_of(picture) if enter in _SCALED else (0.5, 0.5)
        layer = Layer(str(path), start, self.duration if end is None else end, enter, enter_s, exit,
                      anchor=anchor, z=self._z, wipe_from=wipe_from, **extra)
        self._z += 1
        self.scene.layers.append(layer)
        return layer

    def arrive(self, pictures: Sequence[Image.Image], name: str, start: float, role: str = "heading",
               gap: Optional[float] = None) -> float:
        """Bring ``pictures`` on in order the way the style moves ``role``; returns when the next thing may follow."""
        enter, seconds = getattr(self.look.motion, role)
        gap = self.look.motion.stagger if gap is None else gap
        if enter == "glitch" and pictures:
            # The whole block breaks up as one, then each line takes over where it settled.
            count = int(round(seconds * FPS))
            if not self.dry:
                from backend.services.varkvid import style
                whole = self.canvas()
                for picture in pictures:
                    whole.alpha_composite(picture)
                self.add_sequence(style.glitch_frames(whole, self.look, self.seed, count), f"{name}_glitch", start)
            for i, picture in enumerate(pictures):
                self.add(picture, f"{name}{i}", start + count / FPS, enter="none", enter_s=0.0)
            return start + count / FPS + gap
        t = start
        for i, picture in enumerate(pictures):
            self.add(picture, f"{name}{i}", t, enter=enter, enter_s=seconds)
            t += gap
        return t

    def word_times(self, lines: Sequence[str]) -> List[List[float]]:
        """When the voice says each word of each on-screen line; words it never says share their line's time."""
        windows = self.line_windows(lines)
        spoken = [(word_key(w), start) for w, start, _ in self.words]
        out: List[List[float]] = []
        cursor = 0
        for line, (begin, finish) in zip(lines, windows):
            words = line.split()
            times: List[float] = []
            for i, word in enumerate(words):
                found = None
                key = word_key(word)
                for j in range(cursor, len(spoken)):
                    if spoken[j][0] == key and begin - 0.3 <= spoken[j][1] <= finish + 0.3:
                        found, cursor = spoken[j][1], j + 1
                        break
                even = begin + (finish - begin) * i / max(1, len(words))
                times.append(found if found is not None else even)
            for i in range(1, len(times)):
                times[i] = max(times[i], times[i - 1] + 0.04)
            out.append(times)
        return out

    def place(self, path: Path, *, drift: Optional[Tuple[float, float]] = None,
              anchor: Tuple[float, float] = (0.5, 0.5), video: bool = False) -> Layer:
        """A file already on disk filling the frame for the whole shot."""
        layer = Layer(str(path), 0.0, self.duration, "fade", 0.3, "none", anchor=anchor, z=self._z, drift=drift, video=video)
        self._z += 1
        self.scene.layers.append(layer)
        return layer

    def add_sequence(self, pictures: Sequence[Image.Image], name: str, start: float) -> Layer:
        """A short image sequence, for numbers that count up. Its last frame should be added after it."""
        folder = self.assets / f"s{self.scene.index:02d}_{self._z:02d}_{name}"
        folder.mkdir(parents=True, exist_ok=True)
        for i, picture in enumerate(pictures):
            picture.save(folder / f"{i:04d}.png", compress_level=1)
        layer = Layer(str(folder / _SEQ_NAME), start, start + len(pictures) / FPS, "none", 0.0, "none",
                      frames=len(pictures), z=self._z)
        self._z += 1
        self.scene.layers.append(layer)
        return layer


def layer_box(picture: Image.Image) -> Optional[Tuple[int, int, int, int]]:
    return picture.getchannel("A").getbbox()


def centre_of(picture: Image.Image) -> Tuple[float, float]:
    """The middle of what a picture shows, as fractions of the frame."""
    box = layer_box(picture)
    if box is None:
        return (0.5, 0.5)
    return ((box[0] + box[2]) / 2 / picture.width, (box[1] + box[3]) / 2 / picture.height)


NUMBER_RE = re.compile(r"^(?P<prefix>[^\d\-]*)(?P<number>-?\d[\d,]*(?:\.\d+)?)(?P<suffix>.*)$")


def parse_number(value: str) -> Optional[Dict]:
    """Split a value like '$2.4M' or '73%' so it can count up with its format kept."""
    match = NUMBER_RE.match((value or "").strip())
    if not match:
        return None
    raw = match.group("number")
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    return {"prefix": match.group("prefix"), "suffix": match.group("suffix"),
            "value": float(raw.replace(",", "")), "decimals": decimals, "commas": "," in raw}


def format_number(info: Dict, value: float) -> str:
    text = f"{value:,.{info['decimals']}f}" if info["commas"] else f"{value:.{info['decimals']}f}"
    return f"{info['prefix']}{text}{info['suffix']}"
