"""One shot on screen: its layers and when each one arrives.

A layer is a frame-sized picture, so a template places things by drawing them
where they belong and melt only ever moves whole layers. Slow movement goes on
soft things and on scale: a qtblend move that is pure translation snaps to whole
pixels (measured: 1 px steps every third frame at 20 px/s), which reads as
shaking on text. Text arrives quickly and then holds still.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image

from backend.services.varkvid import design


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
    exit_s: float = 0.22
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
        return (190 if self.portrait else 96) * self.u

    @property
    def bottom(self) -> float:
        """Where content stops: captions and a tall video's platform buttons live below."""
        return self.height - (560 if self.portrait else 214) * self.u

    @property
    def box_w(self) -> float:
        return self.right - self.left

    @property
    def box_h(self) -> float:
        return self.bottom - self.top


_SEQ_NAME = "%04d.png"


class SceneContext:
    """What a template draws with: the frame, the look, the timing, and ``add``."""

    def __init__(self, scene: Scene, frame: Frame, look: design.Look, assets: Path,
                 reveal_times: Callable[[Sequence[str]], List[float]], voice_start: float, voice_end: float):
        self.scene = scene
        self.frame = frame
        self.look = look
        self.assets = assets
        self._reveal_times = reveal_times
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
        return self._reveal_times(texts)

    def add(self, picture: Image.Image, name: str, start: float = 0.0, *, enter: str = "rise",
            enter_s: float = 0.45, exit: str = "fade", anchor: Tuple[float, float] = (0.5, 0.5),
            end: Optional[float] = None, wipe_from: float = 0.0) -> Layer:
        path = self.assets / f"s{self.scene.index:02d}_{self._z:02d}_{name}.png"
        picture.save(path, compress_level=1)
        layer = Layer(str(path), start, self.duration if end is None else end, enter, enter_s, exit,
                      anchor=anchor, z=self._z, wipe_from=wipe_from)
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
