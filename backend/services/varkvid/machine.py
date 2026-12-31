"""The inside of a PC in 3D, drawn as neon outlines, with parts that light up and energy that travels.

The machine is a set of boxes in centimeters: x runs from the back of the case to
its front, y up, z from the motherboard tray toward the open side. Sizes and places
follow a mid-tower with an ATX board, so what the picture teaches is true: memory sits beside
the processor, the graphics card's fans face down, and the SSD's data reaches memory
through the processor.

Everything is drawn with Pillow on the processor. A frame is painted back to front;
``_back_to_front`` finds that order exactly for boxes a plane can separate.
"""

from __future__ import annotations

import math
import os
import pickle
import subprocess
import sys
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

Vec = Tuple[float, float, float]
Color = Tuple[int, int, int]

FOV = 30.0
# Drawn this many times larger and reduced, which is what keeps moving hairlines from crawling.
OVERSAMPLE = 2

VIOLET, AMBER, BLUE, GREEN = (150, 104, 255), (255, 176, 46), (64, 160, 255), (64, 255, 140)
MAGENTA, STEEL, GOLD, CYAN = (255, 84, 200), (104, 184, 240), (255, 214, 64), (60, 230, 255)
KINDS: Dict[str, Color] = {"data": CYAN, "power": GOLD, "heat": (255, 96, 48), "picture": (255, 255, 255)}


@dataclass
class Part:
    """What a plan can name: its label, color, the words the narration may use, and where the camera looks."""
    label: str
    color: Color
    words: Tuple[str, ...]
    at: Vec
    # Camera for a close look: yaw and pitch in degrees, distance in centimeters.
    view: Tuple[float, float, float]
    # Where the part goes when the machine is drawn apart.
    apart: Vec = (0.0, 0.0, 0.0)
    # Where its name points, when the middle of the part is not on it.
    tag: Optional[Vec] = None


PARTS: Dict[str, Part] = {
    "case": Part("Case", (132, 146, 190), ("case", "tower"), (22, 23, 9), (-24, 9, 118), (0, 0, 0), (45, 34, 21)),
    "board": Part("Motherboard", VIOLET, ("motherboard", "board"), (15, 30, 2.4), (-22, 8, 78), (0, 0, 0)),
    "cpu": Part("Processor", AMBER, ("processor", "cpu", "chip"), (12, 37, 3), (-17, 15, 33), (0, 0, 9)),
    "cooler": Part("Cooler", STEEL, ("cooler",), (12.5, 37, 10), (-34, 12, 62), (0, 0, 26)),
    "ram": Part("Memory", BLUE, ("memory", "ram", "workbench"), (22.5, 37, 4), (-30, 10, 50), (11, 2, 12)),
    "ssd": Part("SSD", GREEN, ("ssd", "shelf", "drive"), (13, 27.6, 3), (-20, 16, 46), (0, 0, 13)),
    "gpu": Part("Graphics card", MAGENTA, ("graphics", "card", "gpu"), (13.5, 22.3, 8), (-24, 4, 66), (0, -2, 24)),
    "vram": Part("Card memory", CYAN, ("memory", "own", "vram"), (12, 22.8, 8), (-16, -42, 46), (0, -2, 24), (16, 23.6, 7.8)),
    "chip": Part("Graphics chip", MAGENTA, ("cores", "chip", "graphics"), (12, 22.8, 8), (-10, -48, 34), (0, -2, 24), (11.8, 23.4, 8.2)),
    "psu": Part("Power supply", GOLD, ("power", "supply"), (8.5, 5.3, 9.5), (-26, 12, 62), (0, -3, 22)),
    "fans": Part("Fans", BLUE, ("fans", "fan", "air"), (22, 23, 11), (-30, 8, 112), (0, 0, 0), (41.8, 22.3, 9.7)),
    "wide_plug": Part("Wide plug", GOLD, ("wide",), (27, 33.5, 3.5), (-34, 8, 42)),
    "small_plug": Part("Small plug", GOLD, ("small", "processor"), (7.4, 43.6, 3), (18, 10, 40)),
    "front_panel": Part("Power button pins", GOLD, ("pins", "front", "panel"), (25.2, 15, 3), (-30, 20, 46)),
    "button": Part("Power button", GOLD, ("button", "wires"), (32, 28, 8), (34, 12, 84), (0, 0, 0), (45.4, 41, 10.5)),
    "card_ports": Part("Card outputs", GREEN, ("card", "graphics"), (0.4, 27.5, 7), (-72, 5, 76), (0, 0, 0), (0.2, 22.3, 9)),
    "board_ports": Part("Board outputs", (255, 84, 84), ("motherboard", "sockets"), (0.4, 36, 4.2), (-74, 6, 62)),
    "monitor": Part("Monitor", (235, 240, 255), ("screen", "monitor"), (-34, 26, 6), (-6, 6, 150), (0, 0, 0), (-14, 41, 3.4)),
    "keyboard": Part("Enter", (235, 240, 255), ("enter", "keyboard", "type"), (-24, 1.5, 34), (-14, 30, 78), (0, 0, 0), (-16.4, 2.5, 34.4)),
}
OUTSIDE = ("monitor", "keyboard")

# Which wires join which parts. Each is a run of points; a flow between parts that are
# not joined directly follows the wires through whatever lies between, as the real one does.
_WIRES: Dict[Tuple[str, str], Tuple[str, List[Vec]]] = {
    ("ssd", "cpu"): ("data", [(16.4, 27.6, 3), (17.6, 28.4, 2.5), (17.6, 32.5, 2.5), (14, 35.4, 2.6), (12, 37, 3.1)]),
    ("cpu", "ram"): ("data", [(12, 37, 3.1), (14.4, 37.4, 2.5), (19.4, 37.4, 2.5), (21.7, 37.4, 3), (21.7, 42.6, 4.4), (23.7, 42.6, 4.4), (23.7, 32, 4.4)]),
    ("cpu", "gpu"): ("data", [(12, 37, 3.1), (10, 34.4, 2.5), (7.4, 31.6, 2.5), (7.4, 25.6, 2.5), (9, 24.2, 3), (12, 24.2, 8)]),
    # The cable's end sits on one of the card's own sockets, outside the case.
    ("gpu", "monitor"): ("picture", [(0.1, 23.1, 7.1), (-3, 23, 7.1), (-6, 21, 7), (-10, 13, 6), (-20, 9, 4), (-31, 11, 1), (-34, 14, 1)]),
    ("button", "front_panel"): ("power", [(44.6, 41, 10.5), (43.6, 38, 6), (39, 24, 2.4), (36, 12.6, 2.2), (29, 12.4, 2.2), (25.4, 14.2, 3.2)]),
    ("keyboard", "cpu"): ("data", [(-21.4, 2.4, 34), (-18, 2, 26), (-12, 4, 14), (-6, 20, 6), (-3, 33, 4.4), (1, 34, 4.4), (6, 35.4, 2.5), (12, 37, 3.1)]),
    ("psu", "board"): ("power", [(16, 7, 9), (24, 7.6, 9), (31, 12, 8), (32, 26, 7), (30, 33.5, 5.4), (27, 33.5, 3.6)]),
    ("psu", "cpu"): ("power", [(8, 9.6, 2.5), (3.4, 14, 1.4), (3.4, 40, 1.4), (6, 45, 1.8), (7.4, 43.6, 3), (9.4, 40.4, 2.5), (12, 37, 3.1)]),
    ("psu", "gpu"): ("power", [(16, 5.4, 12), (22, 6, 14), (25, 12, 16), (23, 20, 16), (20, 23.4, 13.6), (12, 24.2, 8)]),
    ("chip", "vram"): ("data", [(12, 23.4, 8.2), (15.2, 23.5, 7.8), (16.2, 23.5, 7.8)]),
    ("gpu", "chip"): ("data", [(12, 24.2, 8), (12, 23.4, 8.2)]),
    ("cpu", "cooler"): ("heat", [(12, 37, 3.1), (12, 37, 6), (12, 37, 14)]),
    ("cooler", "fans"): ("heat", [(12, 37, 10), (7, 37, 12), (2, 36.6, 12.6), (-8, 38, 13)]),
}
# Views beside a close look at one part. "apart" and "together" draw the machine coming apart or going together.
VIEWS = ("whole", "apart", "together")


def flows_of(shot: Dict) -> List[Tuple[str, str, Optional[str]]]:
    """A plan's flows, written ``ssd>ram`` or ``cpu>cooler:heat``; ones that join nothing are left out."""
    out = []
    for text in shot.get("flow") or []:
        ends, _, kind = str(text).strip().lower().partition(":")
        start, _, end = (p.strip() for p in ends.partition(">"))
        if start in PARTS and end in PARTS and wire(start, end):
            out.append((start, end, kind.strip() if kind.strip() in KINDS else None))
    return out


def wire(start: str, end: str) -> Optional[Tuple[str, List[np.ndarray]]]:
    """The points energy follows from one part to another, and what it carries by default; None when nothing joins them."""
    reached: Dict[str, List[Tuple[str, str, bool]]] = {start: []}
    queue = [start]
    while queue:
        here = queue.pop(0)
        if here == end:
            break
        for (a, b), _ in _WIRES.items():
            for near, far, ahead in ((a, b, True), (b, a, False)):
                if near == here and far not in reached:
                    reached[far] = reached[here] + [(a, b, ahead)]
                    queue.append(far)
    if end not in reached or start == end:
        return None
    points: List[np.ndarray] = []
    for a, b, ahead in reached[end]:
        run = [np.array(p, float) for p in _WIRES[(a, b)][1]]
        run = run if ahead else run[::-1]
        points += run[1:] if points and np.allclose(points[-1], run[0]) else run
    return _WIRES[reached[end][-1][:2]][0], points


# ---------------------------------------------------------------- geometry


@dataclass
class Solid:
    """A box, the lines drawn on its faces, and the part it belongs to."""
    part: str
    lo: np.ndarray
    hi: np.ndarray
    color: Color
    # (face, points): drawn only while that face can be seen. Faces: -x +x -y +y -z +z.
    marks: List[Tuple[int, np.ndarray]] = field(default_factory=list)
    # Outline only, so what it covers stays in view.
    ghost: bool = False
    fan: Optional[Tuple[int, float]] = None
    weight: float = 1.0
    # Fades and moves with the graphics card's cover, or with the cooler.
    cover: bool = False

    def moved(self, by: np.ndarray) -> "Solid":
        if not by.any():
            return self
        return replace(self, lo=self.lo + by, hi=self.hi + by, marks=[(f, p + by) for f, p in self.marks])


def _face_points(lo: np.ndarray, hi: np.ndarray, face: int) -> np.ndarray:
    axis, top = divmod(face, 2)
    u, v = [a for a in range(3) if a != axis]
    out = np.empty((4, 3))
    for i, (a, b) in enumerate(((0, 0), (1, 0), (1, 1), (0, 1))):
        out[i, axis] = hi[axis] if top else lo[axis]
        out[i, u] = hi[u] if a else lo[u]
        out[i, v] = hi[v] if b else lo[v]
    return out


def _on_face(solid: Solid, face: int, lines: Sequence[Sequence[Tuple[float, float]]]) -> None:
    """Add lines given in 0..1 across a face, along its two axes in x, y, z order."""
    axis, top = divmod(face, 2)
    u, v = [a for a in range(3) if a != axis]
    size = solid.hi - solid.lo
    for line in lines:
        points = np.empty((len(line), 3))
        points[:, axis] = solid.hi[axis] if top else solid.lo[axis]
        points[:, u] = [solid.lo[u] + size[u] * p for p, _ in line]
        points[:, v] = [solid.lo[v] + size[v] * q for _, q in line]
        solid.marks.append((face, points))


def _rows(n: int, along: bool, a: float = 0.0, b: float = 1.0, start: float = 0.0, stop: float = 1.0):
    """``n`` parallel lines across a face."""
    spots = [start + (stop - start) * (i + 0.5) / n for i in range(n)]
    return [[(s, a), (s, b)] if along else [(a, s), (b, s)] for s in spots]


def _rect(x0: float, y0: float, x1: float, y1: float):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]


def build() -> List[Solid]:
    solids: List[Solid] = []

    def box(part: str, x0, y0, z0, x1, y1, z1, color: Optional[Color] = None, **kw) -> Solid:
        solid = Solid(part, np.array([x0, y0, z0], float), np.array([x1, y1, z1], float),
                      color or PARTS[part].color, **kw)
        solids.append(solid)
        return solid

    # Motherboard, with traces fanning from the socket to the memory and the slots.
    board = box("board", 2.6, 14, 1.6, 27, 44.5, 2.0)
    face = 5

    def trace(*points):
        board.marks.append((face, np.array([(x, y, 2.0) for x, y in points], float)))

    for i in range(9):
        trace((14.6, 34.6 + i * 0.55), (16.4, 34.2 + i * 0.68), (20.4, 34.2 + i * 0.68))
    for i in range(7):
        trace((9.4 - i * 0.12, 34.4), (7.9 - i * 0.42, 32.4), (7.9 - i * 0.42, 25.8))
    for i in range(6):
        trace((17.2 + i * 0.4, 26.6), (17.2 + i * 0.4, 31.2 + i * 0.3), (15 + i * 0.2, 34.2))
    for i in range(6):
        trace((18 + i * 0.5, 23), (18 + i * 0.5, 21 - i * 0.4), (21, 19 - i * 0.4), (24.5, 19 - i * 0.4))
    for i in range(5):
        trace((4.4, 15.6 + i * 0.5), (12 + i, 15.6 + i * 0.5), (14 + i, 17 + i * 0.3), (20, 17 + i * 0.3))
    for x, y in ((3.4, 14.8), (26.2, 14.8), (3.4, 28.6), (26.2, 28.6), (3.4, 43.7), (26.2, 43.7), (18.6, 43.7)):
        a = np.linspace(0, 2 * math.pi, 13)
        trace(*[(x + 0.36 * math.cos(t), y + 0.36 * math.sin(t)) for t in a])

    # Heat spreaders and coils beside the socket, the ports at the back, the chipset below.
    for x0, y0, x1, y1 in ((5.4, 31.6, 7.6, 42.2), (8.6, 41.6, 16, 43.2)):
        sink = box("board", x0, y0, 2.0, x1, y1, 4.6)
        _on_face(sink, 5, _rows(7, y1 - y0 < x1 - x0))
    for i in range(7):
        box("board", 8.2, 32.4 + i * 1.25, 2.0, 9.0, 33.3 + i * 1.25, 2.7, weight=0.7)
    ports = box("board_ports", 0.4, 30.6, 2.0, 4.6, 42.4, 6.0, VIOLET)
    _on_face(ports, 0, [_rect(.05 + .16 * i, .15, .16 + .16 * i, .85) for i in range(6)])
    _on_face(ports, 5, _rows(5, False))
    chipset = box("board", 18, 15.4, 2.0, 22.4, 19.4, 2.9)
    _on_face(chipset, 5, [_rect(.12, .12, .88, .88), [(.12, .6), (.6, .12)], [(.4, .88), (.88, .4)]])
    for x, y in ((24.6, 21), (24.6, 22.4), (4, 21.8), (4, 20.4), (5.2, 21.1), (24.8, 28.4), (18.6, 40.4), (18.6, 41.6)):
        box("board", x, y, 2.0, x + 0.7, y + 0.7, 3.0, weight=0.7)

    # Processor: socket frame, then the chip with its lid.
    socket = box("cpu", 9.4, 34.4, 2.0, 14.6, 39.6, 2.5, VIOLET)
    _on_face(socket, 5, [_rect(.05, .05, .95, .95)])
    chip = box("cpu", 10, 35, 2.5, 14, 39, 3.0)
    _on_face(chip, 5, [_rect(.14, .14, .86, .86), [(.03, .10), (.10, .03)]])

    # Tower cooler: base, pipes, fins, and a fan blowing toward the back.
    box("cooler", 10.4, 35.4, 3.2, 13.6, 38.6, 4.0, ghost=True)
    for x in (10.9, 11.9, 12.9):
        box("cooler", x, 36.7, 4.0, x + 0.45, 37.2, 6.0, (255, 150, 90), ghost=True)
    fins = box("cooler", 9.2, 31.2, 6.2, 14.6, 42.8, 16.2, ghost=True)
    _on_face(fins, 5, [_rect(.2, .1, .8, .9)])
    for f in (0, 1, 2, 3):
        _on_face(fins, f, _rows(22, False))
    box("cooler", 14.8, 31.0, 5.2, 17.3, 43.0, 17.2, BLUE, ghost=True, fan=(0, 1.0))

    # Memory: four slots, sticks in the second and fourth, chips and gold edge on each stick.
    for i, x in enumerate((20.6, 21.6, 22.6, 23.6)):
        box("ram", x - 0.24, 30.4, 2.0, x + 0.24, 44.0, 2.6, VIOLET, weight=0.8)
        if i % 2:
            stick = box("ram", x - 0.2, 30.8, 2.6, x + 0.2, 43.6, 6.2)
            for side in (0, 1):
                _on_face(stick, side, [_rect(.04 + .12 * k, .34, .13 + .12 * k, .82) for k in range(8)])
                _on_face(stick, side, _rows(34, True, 0.03, 0.16, 0.02, 0.98))
            _on_face(stick, 5, [[(.5, .03), (.5, .97)]])

    # The slots' numbers on a strip under them, counted from the processor.
    strip = box("ram", 20.1, 27.6, 2.0, 24.1, 29.6, 2.1, weight=0.5)
    _on_face(strip, 5, [[(.03 + .25 * i + .19 * u, .14 + .72 * v) for u, v in run] for i in range(4) for run in _DIGITS[i]])

    # M.2 SSD between the processor and the card.
    ssd = box("ssd", 9, 26.5, 2.5, 17, 28.7, 2.8)
    _on_face(ssd, 5, [_rect(.08, .16, .30, .84), _rect(.36, .16, .58, .84), _rect(.64, .22, .80, .78),
                      *_rows(9, False, .95, 1.0, .06, .94)])
    box("ssd", 17, 26.3, 2.0, 18, 28.9, 3.1, VIOLET, weight=0.8)

    # Slots, then the graphics card: bracket, circuit board with its chip and memory, cooler with two fans facing down.
    for y in (23.9, 17.2):
        box("board", 7.4, y, 2.0, 16.4, y + 0.8, 3.0, weight=0.8)
    # The bracket's ports face the back.
    bracket = box("card_ports", 0.2, 20.0, 3.0, 0.6, 24.9, 14.2, MAGENTA)
    _on_face(bracket, 0, [_rect(.5, .10 + .2 * i, .78, .24 + .2 * i) for i in range(4)] + _rows(9, False, .12, .36))
    pcb = box("gpu", 0.9, 24.0, 3.1, 25.4, 24.3, 13.8)
    _on_face(pcb, 2, [_rect(.02, .04, .98, .96)])
    die = box("chip", 9.6, 23.4, 6, 14.0, 24.0, 10.4, MAGENTA)
    _on_face(die, 2, [_rect(.18, .18, .82, .82)])
    for x, z in ((7.0, 4.2), (7.0, 6.8), (7.0, 9.4), (15.2, 4.2), (15.2, 6.8), (15.2, 9.4), (9.6, 11.4), (12.4, 11.4)):
        memory = box("vram", x, 23.6, z, x + 1.7, 24.0, z + 1.9)
        _on_face(memory, 2, [_rect(.14, .14, .86, .86)])
    for i in range(6):
        box("gpu", 18.2 + (i % 3) * 1.5, 23.3, 4.6 + (i // 3) * 2.2, 19.2 + (i % 3) * 1.5, 24.0, 5.8 + (i // 3) * 2.2, weight=0.7)
    shroud = box("gpu", 0.9, 21.2, 3.1, 25.4, 23.2, 13.8, cover=True)
    _on_face(shroud, 5, [[(.03, .2), (.3, .2), (.36, .8), (.62, .8), (.68, .2), (.97, .2)], _rect(.02, .06, .98, .94),
                         *_rows(26, True, .84, .94, .04, .96)])
    _on_face(shroud, 1, _rows(6, False))
    for x in (1.4, 13.4):
        box("gpu", x, 20.0, 3.3, x + 11.4, 21.2, 13.6, cover=True, fan=(2, 1.7))
    box("gpu", 19.0, 23.3, 12.9, 22.2, 24.0, 13.8, GOLD, weight=0.8)

    # Plugs, power supply and case fans.
    wide = box("wide_plug", 26, 30.8, 2.0, 27, 36.2, 3.6)
    _on_face(wide, 5, [[(.5, 0), (.5, 1)], *_rows(12, False)])
    small = box("small_plug", 6.2, 43.3, 2.0, 8.4, 44.4, 3.5)
    _on_face(small, 5, [[(0, .5), (1, .5)], *_rows(4, True)])
    pins = box("front_panel", 23.8, 14.4, 2.0, 26.6, 15.3, 2.9)
    _on_face(pins, 5, [[(0, .5), (1, .5)], *_rows(5, True)])
    box("button", 45.0, 39.8, 9.3, 45.5, 42.2, 11.7)
    psu = box("psu", 0.8, 1.2, 1.6, 15.8, 9.6, 16.6)
    _on_face(psu, 5, [_rect(.06, .1, .94, .9), _rect(.12, .24, .52, .76), [(.62, .66), (.70, .30), (.72, .50), (.80, .50), (.70, .78)]])
    _on_face(psu, 3, [[(.5 + r * math.cos(t), .5 + r * math.sin(t)) for t in np.linspace(0, 2 * math.pi, 33)] for r in (.16, .28, .4)])
    _on_face(psu, 1, [_rect(.12 + .28 * i, .2, .32 + .28 * i, .5) for i in range(3)])
    box("fans", 0.6, 30.4, 6.8, 3.1, 42.6, 19.0, fan=(0, 1.0))
    for y in (3.4, 16.2, 29.0):
        box("fans", 40.6, y, 3.6, 43.1, y + 12.2, 15.8, fan=(0, 0.9), ghost=True)

    # Outside the case: a monitor and a keyboard, drawn only when a shot uses them.
    screen = box("monitor", -58, 13, 2, -10, 41, 3.4)
    _on_face(screen, 5, [_rect(.015, .025, .985, .975)])
    box("monitor", -36, 3.4, 1.4, -32, 13, 2.6)
    box("monitor", -43, 2.4, -3, -25, 3.4, 8)
    keys = box("keyboard", -52, 0.8, 27, -14, 2.0, 41)
    rows = 5
    for r in range(rows):
        for c in range(15):
            if r == 2 and c >= 13:
                continue
            _on_face(keys, 3, [_rect(.012 + c * .0655, .03 + r * .195, .064 + c * .0655, .195 + r * .195)])
    enter = box("enter", -52 + 38 * (.012 + 13 * .0655), 2.0, 27 + 14 * (.03 + 2 * .195), -14.6, 2.5, 27 + 14 * (.195 + 2 * .195), PARTS["keyboard"].color)
    _on_face(enter, 3, [[(.72, .25), (.72, .62), (.3, .62)], [(.42, .45), (.3, .62), (.42, .79)]])
    return solids


# One to four as strokes in a unit square, for the memory slots.
_DIGITS = (
    [[(.2, .75), (.55, 1), (.55, 0)]],
    [[(.05, .8), (.3, 1), (.75, 1), (.95, .75), (.9, .55), (0, 0), (1, 0)]],
    [[(.05, 1), (.95, 1), (.45, .6), (.9, .45), (.95, .15), (.65, 0), (.2, 0), (0, .18)]],
    [[(.75, 0), (.75, 1), (0, .3), (1, .3)]],
)
CASE = (np.array([0.0, 0.0, 0.0]), np.array([45.0, 46.5, 21.0]))
# Which part a plan names lights which solids beside its own.
_LIGHTS = {"gpu": ("gpu", "chip", "vram"), "keyboard": ("enter",)}
# Naming one of these lifts the graphics card's cover off.
_UNDER_COVER = ("vram", "chip")
_CABLES: List[Tuple[Tuple[str, str], float]] = [(("psu", "board"), 1.0), (("psu", "gpu"), 0.8)]


def _curve(points: Sequence[np.ndarray], step: float = 0.5) -> np.ndarray:
    """A smooth run through ``points`` with evenly spaced samples."""
    p = [np.asarray(q, float) for q in points]
    p = [2 * p[0] - p[1], *p, 2 * p[-1] - p[-2]]
    out = []
    for a, b, c, d in zip(p, p[1:], p[2:], p[3:]):
        n = max(2, int(np.linalg.norm(c - b) / step))
        t = np.linspace(0, 1, n, endpoint=False)[:, None]
        # Cardinal spline held tight, so a run hugs its corners instead of looping past them.
        m0, m1 = (c - a) * 0.28, (d - b) * 0.28
        out.append((2 * t**3 - 3 * t**2 + 1) * b + (t**3 - 2 * t**2 + t) * m0 + (3 * t**2 - 2 * t**3) * c + (t**3 - t**2) * m1)
    dense = np.vstack([*out, p[-2][None]])
    along = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(dense, axis=0), axis=1))])
    even = np.linspace(0, along[-1], max(2, int(along[-1] / step)))
    return np.stack([np.interp(even, along, dense[:, i]) for i in range(3)], axis=1)


# ---------------------------------------------------------------- camera


@dataclass
class Camera:
    target: np.ndarray
    yaw: float
    pitch: float
    distance: float

    def toward(self, other: "Camera", share: float) -> "Camera":
        k = share * share * share * (share * (6 * share - 15) + 10)
        return Camera(self.target + (other.target - self.target) * k, self.yaw + (other.yaw - self.yaw) * k,
                      self.pitch + (other.pitch - self.pitch) * k,
                      math.exp(math.log(self.distance) + (math.log(other.distance) - math.log(self.distance)) * k))


class _Lens:
    """Projects points for one frame; ``center`` is where the camera's target lands, as fractions of the frame."""

    def __init__(self, camera: Camera, width: int, height: int, center: Tuple[float, float], room: float):
        yaw, pitch = math.radians(camera.yaw), math.radians(camera.pitch)
        ahead = -np.array([math.sin(yaw) * math.cos(pitch), math.sin(pitch), math.cos(yaw) * math.cos(pitch)])
        self.eye = camera.target - ahead * camera.distance
        right = np.cross(ahead, [0, 1, 0])
        right /= np.linalg.norm(right)
        self.axes = np.stack([right, np.cross(right, ahead), ahead])
        self.focal = room / 2 / math.tan(math.radians(FOV) / 2)
        self.cx, self.cy = width * center[0], height * center[1]

    def __call__(self, points: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        seen = (np.atleast_2d(points) - self.eye) @ self.axes.T
        depth = np.maximum(seen[:, 2], 1.0)
        return np.stack([self.cx + self.focal * seen[:, 0] / depth, self.cy - self.focal * seen[:, 1] / depth], axis=1), depth


def _back_to_front(lo: np.ndarray, hi: np.ndarray, eye: np.ndarray, which: np.ndarray, out: List[int]) -> None:
    """Order boxes for painting: split them by a plane none crosses, the side away from the eye first."""
    if len(which) <= 1:
        out.extend(which.tolist())
        return
    for axis in (2, 1, 0):
        order = which[np.argsort(lo[which, axis])]
        reach = np.maximum.accumulate(hi[order, axis])[:-1]
        gaps = np.nonzero(lo[order, axis][1:] >= reach - 1e-6)[0]
        if gaps.size:
            cut = gaps[gaps.size // 2] + 1
            plane = lo[order[cut], axis]
            below, above = order[:cut], order[cut:]
            first, second = (below, above) if eye[axis] >= plane else (above, below)
            _back_to_front(lo, hi, eye, first, out)
            _back_to_front(lo, hi, eye, second, out)
            return
    middle = (lo[which] + hi[which]) / 2
    out.extend(which[np.argsort(-np.linalg.norm(middle - eye, axis=1))].tolist())


# ---------------------------------------------------------------- one shot


@dataclass
class Shot:
    """A machine shot with its times worked out."""
    width: int
    height: int
    duration: float
    center: Tuple[float, float]
    room: float
    # (part, time it lights)
    lights: List[Tuple[str, float]]
    # (from, to, kind or None, time it starts)
    flows: List[Tuple[str, str, Optional[str], float]]
    # (time, camera): the move between two takes ``MOVE_S``.
    cameras: List[Tuple[float, Camera]]
    # Share the machine is drawn apart at the start and at the end.
    apart: Tuple[float, float] = (0.0, 0.0)
    labels: bool = True
    font: str = ""
    names: Dict[str, str] = field(default_factory=dict)
    picture: Optional[str] = None
    # Cores drawn on the processor, and how many are at work.
    cores: Tuple[int, int] = (0, 0)
    base: Color = (4, 8, 15)
    # Whether the monitor and keyboard stand beside the case.
    desk: bool = False


MOVE_S = 1.7
# A flow starts this long after the part it leaves lights up.
FLOW_AFTER_S = 0.35
# From this many named parts on, the names stand in a column instead of beside their parts.
COLUMN_FROM = 5


def unknown_names(shot: Dict) -> List[str]:
    """Names in a machine shot that are no part, view or route, so a plan can be corrected before it renders."""
    wrong = [str(p) for p in shot.get("parts") or [] if str(p).strip().lower() not in PARTS]
    wrong += [str(v) for v in shot.get("view") or [] if str(v).strip().lower() not in (*PARTS, *VIEWS)]
    if len(flows_of(shot)) < len(shot.get("flow") or []):
        wrong += [str(f) for f in shot["flow"] if not flows_of({"flow": [f]})]
    return wrong


def _said(words: Sequence[Tuple[str, float, float]], wanted: Sequence[str], after: float) -> Optional[float]:
    for word, start, _ in words:
        if start >= after and "".join(c for c in word.lower() if c.isalnum()) in wanted:
            return start
    return None


def direct(shot: Dict, *, width: int, height: int, duration: float, voice: Tuple[float, float],
           words: Sequence[Tuple[str, float, float]], font: str, base: Color) -> Shot:
    """Time a plan's machine shot: each part lights on the word that names it, and energy leaves once its source is lit."""
    portrait = height > width
    names = [n for n in (str(p).strip().lower() for p in shot.get("parts") or []) if n in PARTS]
    begin, end = voice
    lights: List[Tuple[str, float]] = []
    after = 0.0
    for i, name in enumerate(names):
        when = _said(words, PARTS[name].words, after)
        if when is None:
            when = begin + (end - begin) * 0.8 * i / len(names)
        when = max(0.25, min(when - 0.08, duration - 1.2))
        lights.append((name, when))
        after = when + 0.2
    lit = dict(lights)
    first = lights[0][1] if lights else 0.4
    flows = [(a, b, kind, lit.get(a, first) + FLOW_AFTER_S) for a, b, kind in flows_of(shot)]

    views = [v for v in (str(v).strip().lower() for v in shot.get("view") or []) if v in PARTS or v in VIEWS]
    if not views:
        views = ["whole", names[0]] if len(names) == 1 and names[0] not in ("case", "fans") else ["whole"]
    apart = (0.0, 1.0) if "apart" in views else (1.0, 0.0) if "together" in views else (0.0, 0.0)
    cameras: List[Tuple[float, Camera]] = []
    desk = any(n in OUTSIDE for n in (*names, *(end for a, b, *_ in flows for end in (a, b))))
    for i, view in enumerate(views):
        # A view of a named part arrives as the part lights; any other leaves the first lit part a moment to be seen.
        due = lit[view] - 0.7 if view in lit else first + 0.9 + (duration - first) * (i - 1) / len(views)
        at = 0.0 if i == 0 else max(cameras[-1][0] + 0.6, due)
        cameras.append((at, camera_for(None if view in VIEWS else view, desk)))
    if apart != (0.0, 0.0):
        for _, camera in cameras:
            camera.distance *= 1.16
            camera.target = camera.target + np.array([0.0, -1.0, 8.0])
    try:
        count, busy = (int(v) for v in str(shot.get("cores") or "0/0").split("/"))
    except ValueError:
        count, busy = 0, 0
    return Shot(width, height, duration, (0.5, 0.5) if portrait else (0.60 if len(lights) >= COLUMN_FROM else 0.655, 0.45), width * 1.12 if portrait else height,
                lights, flows, cameras, apart, True, font, dict(shot.get("names") or {}), shot.get("image"),
                (min(32, max(0, count)), max(0, busy)), base,
                desk and any(v == "whole" or v in OUTSIDE for v in views))


def camera_for(part: Optional[str], desk: bool = False) -> Camera:
    """The camera for a close look at ``part``, or for the whole machine, with the monitor and keyboard when ``desk``."""
    if part is None and desk:
        return Camera(np.array([-3.0, 21.0, 10.0]), -14, 11, 168)
    if part is None:
        return Camera(np.array([22.0, 23.0, 9.0]), -27, 9, 112)
    return Camera(np.array(PARTS[part].at, float), *PARTS[part].view)


def _ease(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


def _mix(color: Color, share: float, other: Color = (0, 0, 0)) -> Color:
    return tuple(int(o + (c - o) * share) for c, o in zip(color, other))


class Painter:
    """Draws the frames of one shot."""

    def __init__(self, shot: Shot):
        self.shot = shot
        self.solids = [s for s in build() if shot.desk or s.part not in (*OUTSIDE, "enter")]
        self.flows = []
        for start, end, kind, when in shot.flows:
            found = wire(start, end)
            if found:
                self.flows.append((KINDS.get(kind or found[0], CYAN), _curve(found[1], 0.35), when, kind or found[0]))
        self.cables = [_curve([np.array(p) for p in _WIRES[pair][1]]) for pair, _ in _CABLES]
        self.scale = shot.width * OVERSAMPLE / 1920 if shot.width > shot.height else shot.width * OVERSAMPLE / 1080
        # The left of a wide frame falls to the ground color, so the words there read over any close-up.
        ramp = np.clip((0.50 - np.linspace(0, 1, shot.width)) / 0.26, 0, 1)
        self.shade = Image.fromarray(np.tile((235 * ramp * ramp * (3 - 2 * ramp)).astype(np.uint8), (shot.height, 1)))
        self.screen = Image.open(shot.picture).convert("RGB") if shot.picture else None

    def camera(self, t: float) -> Camera:
        takes = self.shot.cameras
        camera = takes[0][1]
        for when, following in takes[1:]:
            camera = camera.toward(following, min(1.0, max(0.0, (t - when) / MOVE_S)))
        # Never quite still: a slow swing carries the depth.
        swing = (t / max(self.shot.duration, 0.1) - 0.5)
        return Camera(camera.target, camera.yaw + 11 * swing, camera.pitch - 2.5 * swing, camera.distance * (1 - 0.05 * (swing + 0.5)))

    def glow_of(self, part: str, t: float) -> float:
        """How lit a solid is: 0 at rest, 1 lit, a little over as it switches on."""
        level = 0.0
        for name, when in self.shot.lights:
            if part in _LIGHTS.get(name, (name,)) and t >= when:
                since = t - when
                flick = 0.35 if 0.07 < since < 0.12 else 1.0
                on = min(1.0, since / 0.12) * flick * (1 + 0.45 * math.exp(-since * 3.2))
                level = max(level, on * (1 - 0.85 * self.under_cover(t)) if name == "gpu" else on)
        return level

    def under_cover(self, t: float) -> float:
        """How far the graphics card's cover has come off, once something beneath it is lit; the card itself then dims."""
        return _ease(max((t - when for name, when in self.shot.lights if name in _UNDER_COVER), default=-1) / 1.2)

    def frame(self, t: float) -> Image.Image:
        shot = self.shot
        w, h = shot.width * OVERSAMPLE, shot.height * OVERSAMPLE
        image = Image.new("RGB", (w, h), shot.base)
        draw = ImageDraw.Draw(image, "RGBA")
        lens = _Lens(self.camera(t), w, h, shot.center, shot.room * OVERSAMPLE)
        apart = shot.apart[0] + (shot.apart[1] - shot.apart[0]) * _ease((t - 0.3) / max(1.2, min(4.5, shot.duration * 0.6)))
        focus = any(t >= when for _, when in shot.lights)
        shell = any(name == "case" and t >= when for name, when in shot.lights)
        open_card = self.under_cover(t)

        self._floor(draw, lens, t)
        self._case(draw, lens, near=False, dim=1.3 if shell else 0.55 if focus else 1.0)
        solids = []
        for s in self.solids:
            by = np.array(PARTS[s.part].apart if s.part in PARTS else (0, 0, 0), float) * apart
            if s.part == "card_ports":
                by = np.array(PARTS["gpu"].apart, float) * apart
            if s.cover:
                by = by + np.array([0, -9.0 * open_card, 0])
            solids.append(s.moved(by))
        lo, hi = np.array([s.lo for s in solids]), np.array([s.hi for s in solids])
        order: List[int] = []
        _back_to_front(lo, hi, lens.eye, np.arange(len(solids)), order)
        for i in order:
            s = solids[i]
            # With the cover off the camera looks up past the power supply, so that steps back too.
            fade = 1 - 0.75 * open_card if s.cover or s.part == "psu" else 1.0
            self._solid(draw, lens, s, self.glow_of(s.part, t), focus, t, fade)
        if apart < 0.02:
            for points in self.cables:
                self._cable(draw, lens, points, 0.5 if focus else 0.8)
        self._case(draw, lens, near=True, dim=1.2 if shell else 0.4 if focus else 0.8)
        if shot.desk and self.screen is not None:
            self._show_picture(image, lens, t)
            draw = ImageDraw.Draw(image, "RGBA")
        for color, points, when, kind in self.flows:
            if t >= when:
                self._flow(draw, lens, points, color, t - when, kind)

        small = image.reduce(OVERSAMPLE)
        small = self._bloom(small)
        if shot.width > shot.height:
            small.paste(Image.new("RGB", small.size, shot.base), (0, 0), self.shade)
        if shot.labels:
            self._tags(small, lens, t, apart)
        return small

    # -------------------------------------------------------- pieces

    def _line(self, draw, lens: _Lens, points: np.ndarray, color: Color, alpha: float, thick: float) -> None:
        flat, depth = lens(points)
        width = max(1, int(round(thick * self.scale * 95 / float(depth.mean()))))
        draw.line([tuple(p) for p in flat], fill=(*color, int(255 * min(1.0, alpha))), width=width, joint="curve" if width > 3 else None)

    def _solid(self, draw, lens: _Lens, s: Solid, lit: float, focus: bool, t: float, fade: float) -> None:
        rest = 0.5 if focus else 0.95
        strength = (rest + (1 - rest) * min(1.0, lit)) * s.weight * fade
        if lit and s.part in ("card_ports", "board_ports") and s.color != PARTS[s.part].color:
            # Lit, the outputs say which to use: green for the card's, red for the board's.
            s = replace(s, color=PARTS[s.part].color)
        edge = _mix(s.color, 1 - 0.45 * min(1.0, lit), (255, 255, 255)) if lit else s.color
        shades = (0.8, 0.95, 0.55, 1.15, 0.5, 1.0)
        see_through = s.ghost and lit < 0.05
        for face in range(6):
            axis, top = divmod(face, 2)
            if (lens.eye[axis] <= s.hi[axis]) if top else (lens.eye[axis] >= s.lo[axis]):
                continue
            corners = _face_points(s.lo, s.hi, face)
            flat, _ = lens(corners)
            if not see_through:
                tint = (0.07 + 0.17 * lit) * shades[face]
                fill = tuple(min(255, int(b * 0.7 + c * tint)) for b, c in zip(self.shot.base, s.color))
                opaque = 0.55 if s.ghost else 0.93
                draw.polygon([tuple(p) for p in flat], fill=(*fill, int(255 * opaque * fade)))
            for on, points in s.marks:
                if on == face:
                    self._line(draw, lens, points, edge, strength * (0.34 if see_through else 0.62 + 0.3 * min(1.0, lit)), 1.0 + 0.5 * min(1.0, lit))
            if s.fan and s.fan[0] // 2 == axis:
                self._fan(draw, lens, s, axis, corners, edge, strength * (0.5 if see_through else 0.9), t)
            self._line(draw, lens, np.vstack([corners, corners[:1]]), edge,
                       strength * (0.5 if see_through else 1.0), 1.9 + 1.3 * min(1.0, lit))
            if s.part == "chip" and face == 2 and lit:
                self._shader_cores(draw, lens, s, t, lit)
            if s.part == "cpu" and face == 5 and s.color == PARTS["cpu"].color and self.shot.cores[0]:
                self._cores(draw, lens, s, t)

    def _cores(self, draw, lens: _Lens, s: Solid, t: float) -> None:
        count, busy = self.shot.cores
        columns = 3 if count % 3 == 0 else 4
        rows = max(1, math.ceil(count / columns))
        size = s.hi - s.lo
        lid = np.array([(s.lo[0] + size[0] * x, s.lo[1] + size[1] * y, s.hi[2]) for x, y in ((.14, .14), (.86, .14), (.86, .86), (.14, .86))])
        draw.polygon([tuple(p) for p in lens(lid)[0]], fill=(*_mix(s.color, 0.08), 245))
        for i in range(count):
            c, r = i % columns, rows - 1 - i // columns
            x0, x1 = (.18 + .64 * (c + .08) / columns, .18 + .64 * (c + .92) / columns)
            y0, y1 = (.18 + .64 * (r + .08) / rows, .18 + .64 * (r + .92) / rows)
            corners = np.array([(s.lo[0] + size[0] * x, s.lo[1] + size[1] * y, s.hi[2]) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))])
            flat, _ = lens(corners)
            on = i < busy
            level = 0.80 + 0.20 * math.sin(t * 9 + i) if on else 0.07
            draw.polygon([tuple(p) for p in flat], fill=(*_mix(s.color, 0.55 if on else 1.0, (255, 255, 255)), int(255 * level)))
            self._line(draw, lens, np.vstack([corners, corners[:1]]), s.color, 0.8, 1.0)

    def _shader_cores(self, draw, lens: _Lens, s: Solid, t: float, lit: float) -> None:
        """The graphics chip's many small cores, all at work: a grid of dots flickering together."""
        n = 40
        size = s.hi - s.lo
        spots = .2 + .6 * (np.arange(n) + .5) / n
        x, z = (a.ravel() for a in np.meshgrid(s.lo[0] + size[0] * spots, s.lo[2] + size[2] * spots))
        flat, depth = lens(np.stack([x, np.full_like(x, s.lo[1]), z], axis=1))
        r = max(1.0, 0.30 * size[0] * .6 / n * lens.focal / float(depth.mean()))
        busy = 0.62 + 0.38 * np.sin(t * 7 + x * 1.9 + z * 2.6) * np.sin(t * 4.3 + x * 5.1)
        for (px, py), level in zip(flat, busy):
            draw.rectangle((px - r, py - r, px + r, py + r), fill=(*_mix(s.color, 1 - 0.75 * level, (255, 255, 255)), int(255 * level * min(1.0, lit))))

    def _fan(self, draw, lens: _Lens, s: Solid, axis: int, corners: np.ndarray, color: Color, alpha: float, t: float) -> None:
        u, v = [a for a in range(3) if a != axis]
        middle = corners.mean(axis=0)
        radius = min(s.hi[u] - s.lo[u], s.hi[v] - s.lo[v]) / 2 * 0.93
        turn = t * 2 * math.pi * 0.55 * s.fan[1]

        def around(r, angles):
            points = np.repeat(middle[None], len(angles), axis=0)
            points[:, u] += r * np.cos(angles)
            points[:, v] += r * np.sin(angles)
            return points

        circle = np.linspace(0, 2 * math.pi, 41)
        self._line(draw, lens, around(radius, circle), color, alpha, 1.4)
        self._line(draw, lens, around(radius * 0.3, circle), color, alpha, 1.4)
        reach = np.linspace(0.3, 0.95, 8)
        for k in range(9):
            a = turn + k * 2 * math.pi / 9
            front = around(radius * reach, a + (reach - 0.3) * 1.15)
            back = around(radius * reach, a + 0.42 + (reach - 0.3) * 0.95)
            flat, _ = lens(np.vstack([front, back[::-1]]))
            draw.polygon([tuple(p) for p in flat], fill=(*color, int(60 * alpha)))
            self._line(draw, lens, front, color, alpha * 0.85, 1.1)

    def _cable(self, draw, lens: _Lens, points: np.ndarray, alpha: float) -> None:
        for k in range(5):
            shift = np.array([(k - 2) * 0.26, (k - 2) * 0.10, (k % 2) * 0.24])
            self._line(draw, lens, points + shift, _mix(GOLD, 0.55, VIOLET), alpha * 0.5, 1.2)

    def _case(self, draw, lens: _Lens, *, near: bool, dim: float) -> None:
        lo, hi = CASE
        color = PARTS["case"].color
        for face in range(6):
            axis, top = divmod(face, 2)
            faces_eye = (lens.eye[axis] > hi[axis]) if top else (lens.eye[axis] < lo[axis])
            if faces_eye != near:
                continue
            corners = _face_points(lo, hi, face)
            if not near:
                flat, _ = lens(corners)
                draw.polygon([tuple(p) for p in flat], fill=(*_mix(color, 0.07), 90))
            self._line(draw, lens, np.vstack([corners, corners[:1]]), color, dim * (0.85 if near else 0.75), 2.6)
            if face == 1:
                for y in range(3, 44, 2):
                    self._line(draw, lens, np.array([(hi[0], y, 2.5), (hi[0], y, 18.5)], float), color, dim * 0.28, 1.0)
            inset = _face_points(lo + 1.0, hi - 1.0, face)
            inset[:, axis] = corners[0, axis]
            self._line(draw, lens, np.vstack([inset, inset[:1]]), color, dim * 0.25, 1.0)

    def _floor(self, draw, lens: _Lens, t: float) -> None:
        lines = [np.array([(x, 0, -60), (x, 0, 90)], float) for x in range(-80, 121, 10)]
        lines += [np.array([(-80, 0, z), (120, 0, z)], float) for z in range(-60, 91, 10)]
        for line in lines:
            # Fade with distance from the machine by drawing in short runs.
            points = np.linspace(line[0], line[1], 21)
            for a, b in zip(points, points[1:]):
                away = np.linalg.norm((a + b) / 2 - np.array([22, 0, 10]))
                if away < 75 and lens.eye[1] > 0.5:
                    self._line(draw, lens, np.stack([a, b]), VIOLET, 0.20 * (1 - away / 75), 1.0)

    def _flow(self, draw, lens: _Lens, points: np.ndarray, color: Color, since: float, kind: str) -> None:
        """Pulses running along a wire; the wire fills from its start as the first one passes."""
        step = 0.35
        speed = 11.0 if kind == "heat" else 26.0
        lead = since * speed / step
        reach = int(min(len(points) - 1, lead))
        if reach < 1:
            return
        spread = 0.5 if kind == "heat" else 0.26
        lanes = [np.zeros(3), np.array([spread, -spread, 0]), np.array([-spread, spread, 0])]
        flat, depth = lens(points[: reach + 1])
        for n, lane in enumerate(lanes):
            run = points[: reach + 1] + lane
            self._line(draw, lens, run, color, 0.5, 1.5)
            gap, tail = 26, 11
            offset = (n * 9) % gap
            head = lead - offset
            while head > 0:
                last = int(min(head, reach))
                first = int(max(0, head - tail))
                if last - first >= 1 and head - tail < reach:
                    piece = run[first:last + 1]
                    for k in range(len(piece) - 1):
                        share = (first + k + 1 - (head - tail)) / tail
                        self._line(draw, lens, piece[k:k + 2], _mix(color, 1 - 0.7 * share ** 2, (255, 255, 255)), share ** 1.3, 1.6 + 3.8 * share)
                head -= gap
        spark = lens(points[reach][None])[0][0]
        if reach < len(points) - 1:
            r = 7 * self.scale * 95 / float(depth[-1])
            draw.ellipse((spark[0] - r, spark[1] - r, spark[0] + r, spark[1] + r), fill=(255, 255, 255, 240))

    def _show_picture(self, image: Image.Image, lens: _Lens, t: float) -> None:
        """The finished picture on the monitor, coming up once the flow has reached it."""
        when = next((at for a, b, _, at in self.shot.flows if b == "monitor"), None)
        lit = next((at for name, at in self.shot.lights if name == "monitor"), None)
        if when is not None:
            length = next(len(points) for (_, points, start, _) in self.flows if start == when) * 0.35
            begin = when + length / 26.0
        else:
            begin = lit if lit is not None else 0.0
        level = _ease((t - begin) / 0.6)
        if level <= 0:
            return
        x0, y0, x1, y1 = -57.2, 13.7, -10.8, 40.3
        flat, _ = lens(np.array([(x0, y1, 3.42), (x1, y1, 3.42), (x1, y0, 3.42), (x0, y0, 3.42)], float))
        left, top = np.floor(flat.min(axis=0)).astype(int)
        right, low = np.ceil(flat.max(axis=0)).astype(int)
        left, top, right, low = max(0, left), max(0, top), min(image.width, right), min(image.height, low)
        if right <= left or low <= top:
            return
        source = ImageOps.fit(self.screen, (1600, int(1600 * (y1 - y0) / (x1 - x0))), Image.LANCZOS)
        sw, sh = source.size
        matrix, values = [], []
        for (x, y), (u, v) in zip(flat - (left, top), ((0, 0), (sw, 0), (sw, sh), (0, sh))):
            matrix += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -v * x, -v * y]]
            values += [u, v]
        warp = np.linalg.solve(np.array(matrix), np.array(values))
        size = (int(right - left), int(low - top))
        shown = source.transform(size, Image.PERSPECTIVE, warp.tolist(), Image.BICUBIC)
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).polygon([tuple(p) for p in flat - (left, top)], fill=int(255 * level))
        image.paste(shown, (int(left), int(top)), mask)

    @staticmethod
    def _bloom(image: Image.Image) -> Image.Image:
        """Light spilling from bright lines, at two sizes."""
        quarter = image.reduce(4)
        hot = quarter.point([int(255 * (v / 255) ** 1.35) for v in range(256)] * 3)
        near = hot.filter(ImageFilter.GaussianBlur(2.2)).point([min(255, int(v * 1.15)) for v in range(256)] * 3)
        far = hot.filter(ImageFilter.GaussianBlur(11)).point([min(255, int(v * 1.0)) for v in range(256)] * 3)
        spill = ImageChops.add(near, far).resize(image.size, Image.BICUBIC)
        return ImageChops.screen(image, spill)

    def _tags(self, image: Image.Image, lens: _Lens, t: float, apart: float) -> None:
        """A name beside each part as it lights, on a line that follows the part."""
        u = min(image.size) / 1080
        size = int(34 * u)
        font = ImageFont.truetype(self.shot.font, size) if self.shot.font else ImageFont.load_default(size)
        draw = ImageDraw.Draw(image, "RGBA")
        taken: List[Tuple[float, float, float, float]] = []
        # Many names stand in a column down the right side, in the order the parts sit from top to bottom.
        rows = sorted((name for name, _ in self.shot.lights), key=lambda n: -(PARTS[n].tag or PARTS[n].at)[1])
        column = len(rows) >= COLUMN_FROM
        for name, when in self.shot.lights:
            lifted = self.under_cover(t)
            shown = _ease((t - when) / 0.25)
            # The card's own name gives way as its cover lifts; what lies under it is named once it can be seen.
            shown *= 1 - lifted if name == "gpu" else _ease((lifted - 0.6) / 0.4) if name in _UNDER_COVER else 1
            if shown <= 0.01:
                continue
            part = PARTS[name]
            point = np.array(part.tag or part.at, float) + np.array(part.apart, float) * apart
            (x, y) = lens(point[None])[0][0] / OVERSAMPLE
            if not (0 <= x < image.width and 0 <= y < image.height):
                continue
            text = self.shot.names.get(name, part.label)
            wide = font.getlength(text) + 28 * u
            tall = size * 1.55
            bx, by = x + 90 * u, y - 130 * u
            bx = min(max(bx, 20 * u), image.width - wide - 30 * u)
            by = min(max(by, 40 * u), image.height * 0.74)
            if column:
                bx = image.width - wide - 40 * u
                by = image.height * (0.07 + 0.68 * rows.index(name) / (len(rows) - 1))
            for a, b, c, d in taken:
                if not column and bx < c and bx + wide > a and by < d and by + tall > b:
                    by = b - tall - 12 * u if b > image.height * 0.3 else d + 12 * u
            taken.append((bx, by, bx + wide, by + tall))
            alpha = int(255 * shown)
            r = 5 * u
            draw.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, alpha))
            draw.line([(x, y), (bx, by + (tall / 2 if column else tall))], fill=(*part.color, alpha), width=max(1, int(2.4 * u)))
            draw.rectangle((bx, by, bx + wide, by + tall), fill=(*self.shot.base, int(215 * shown)), outline=(*part.color, alpha), width=max(1, int(2.4 * u)))
            draw.text((bx + 14 * u, by + tall / 2), text, font=font, fill=(255, 255, 255, alpha), anchor="lm")


# ---------------------------------------------------------------- to video


def write(shot: Shot, path: Path, fps: int) -> None:
    """Every frame of ``shot`` as a clip, drawn by several processes.

    Each worker runs this file by itself and sends its share of the frames down a pipe. A process
    pool would start by importing the caller's main program, which in the app is the whole backend.
    """
    total = int(math.ceil(shot.duration * fps)) + 6
    workers = max(1, min(6, (os.cpu_count() or 2) - 1))
    env = {**os.environ, "CUDA_VISIBLE_DEVICES": "", "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
    size = shot.width * shot.height * 3
    drawing: List[subprocess.Popen] = []
    encode = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{shot.width}x{shot.height}",
         "-r", str(fps), "-i", "-", "-an", "-vf", "noise=alls=3:allf=t,format=yuv420p", "-c:v", "libx264",
         "-preset", "veryfast", "-crf", "15", str(path)],
        stdin=subprocess.PIPE, env=env)
    try:
        for first in range(workers):
            worker = subprocess.Popen([sys.executable, str(Path(__file__).resolve())],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
            drawing.append(worker)
            pickle.dump((_plain(shot), range(first, total, workers), fps), worker.stdin)
            worker.stdin.close()
        for number in range(total):
            data = drawing[number % workers].stdout.read(size)
            if len(data) != size:
                raise RuntimeError("a machine shot could not be drawn")
            encode.stdin.write(data)
        encode.stdin.close()
        if encode.wait(timeout=300) != 0:
            raise RuntimeError("ffmpeg could not write the machine shot")
    finally:
        for process in (*drawing, encode):
            if process.poll() is None:
                try:
                    process.wait(timeout=5 if process in drawing and encode.poll() == 0 else 0.1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            if process.stdout:
                process.stdout.close()


def _plain(shot: Shot) -> Dict:
    """The shot as plain values, so a worker started from this file alone can read it."""
    values = {f.name: getattr(shot, f.name) for f in fields(shot)}
    values["cameras"] = [(when, (c.target.tolist(), c.yaw, c.pitch, c.distance)) for when, c in shot.cameras]
    return values


def _work() -> None:
    values, numbers, fps = pickle.load(sys.stdin.buffer)
    values["cameras"] = [(when, Camera(np.array(target), yaw, pitch, distance))
                         for when, (target, yaw, pitch, distance) in values["cameras"]]
    painter = Painter(Shot(**values))
    for number in numbers:
        sys.stdout.buffer.write(painter.frame(number / fps).tobytes())
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    _work()
