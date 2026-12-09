"""Write a VarkVid timeline as a Shotcut project that melt renders.

Every picture sits on its own clip with qtblend keyframes, so a person can move,
retime or delete anything in Shotcut. Paths are relative to the project folder,
so the folder can be moved or zipped whole.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from lxml import etree

from backend.services.varkvid.scene import FPS, Frame, Layer

SHOTCUT_TITLE = "Shotcut version 24.04"


def frames(seconds: float) -> int:
    return int(round(seconds * FPS))


def smpte(count: int) -> str:
    total_ms = int(round(count * 1000 / FPS))
    h, rest = divmod(total_ms, 3600000)
    m, rest = divmod(rest, 60000)
    s, ms = divmod(rest, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def _prop(parent, name: str, value) -> None:
    node = etree.SubElement(parent, "property", attrib={"name": name})
    node.text = str(value)


def _rect(x: float, y: float, w: float, h: float, opacity: float) -> str:
    return f"{x:.3f} {y:.3f} {w:.3f} {h:.3f} {opacity:.3f}"


def _scaled(frame: Frame, scale_x: float, scale_y: float, ax: float, ay: float, opacity: float) -> str:
    """The full-frame layer scaled about a point given as fractions of the frame."""
    w, h = frame.width * scale_x, frame.height * scale_y
    return _rect(frame.width * ax * (1 - scale_x), frame.height * ay * (1 - scale_y), w, h, opacity)


def layer_rect(layer: Layer, frame: Frame, length: int) -> Tuple[Optional[str], bool]:
    """The keyframed rect for a layer, and whether it needs distortion (wipes).

    Returns None when the layer simply sits still for its whole life.
    """
    u = frame.u
    enter = max(1, frames(layer.enter_s))
    leave = max(1, frames(layer.exit_s))
    last = max(1, length - 1)
    rest = _rect(0, 0, frame.width, frame.height, 1)
    distort = False

    if layer.rect:
        return layer.rect, True

    if layer.box:
        x, y, w, h = layer.box
        points = [f"0={_rect(x, y, w, h, 0)}", f"{min(enter, last)}={_rect(x, y, w, h, 1)}"]
        if last - leave > enter:
            points += [f"{last - leave}={_rect(x, y, w, h, 1)}", f"{last}={_rect(x, y, w, h, 0)}"]
        return ";".join(points), False

    if layer.drift:
        s0, s1 = layer.drift
        at = lambda t: s0 + (s1 - s0) * t / last
        ax, ay = layer.anchor
        points = []
        if layer.enter != "none" and enter < last:
            points.append(f"0={_scaled(frame, s0, s0, ax, ay, 0)}")
            points.append(f"{enter}={_scaled(frame, at(enter), at(enter), ax, ay, 1)}")
        else:
            points.append(f"0={_scaled(frame, s0, s0, ax, ay, 1)}")
        if layer.exit != "none" and last - leave > enter:
            points.append(f"{last - leave}={_scaled(frame, at(last - leave), at(last - leave), ax, ay, 1)}")
            points.append(f"{last}={_scaled(frame, s1, s1, ax, ay, 0)}")
        else:
            points.append(f"{last}={_scaled(frame, s1, s1, ax, ay, 1)}")
        return ";".join(points), False

    points: List[str] = []
    if layer.enter == "fade":
        points.append(f"0={_rect(0, 0, frame.width, frame.height, 0)}")
    elif layer.enter == "rise":
        points.append(f"0q={_rect(0, 44 * u, frame.width, frame.height, 0)}")
    elif layer.enter == "slide_left":
        points.append(f"0q={_rect(-90 * u, 0, frame.width, frame.height, 0)}")
    elif layer.enter == "pop":
        points.append(f"0q={_scaled(frame, 0.86, 0.86, *layer.anchor, 0)}")
    elif layer.enter == "glide":
        points.append(f"0q={_rect(170 * u, 0, frame.width, frame.height, 0)}")
    elif layer.enter == "bloom":
        points.append(f"0h={_scaled(frame, 0.94, 0.94, *layer.anchor, 0)}")
    elif layer.enter == "punch":
        # Back-out easing carries the scale past its size and settles it.
        points.append(f"0w={_scaled(frame, 0.5, 0.5, *layer.anchor, 0)}")
    elif layer.enter == "unveil" and layer.mask:
        points.append(f"0q={_rect(0, layer.mask[3] * 1.05, frame.width, frame.height, 1)}")
    elif layer.enter == "slam":
        # Lands from oversize, then the hit knocks it about for a few frames.
        points.append(f"0p={_scaled(frame, 1.9, 1.9, *layer.anchor, 0)}")
        if enter + 9 < last - leave:
            points.append(f"{enter}={rest}")
            for step, (dx, dy) in enumerate(((10, -6), (-7, 4), (4, -2)), 1):
                points.append(f"{enter + step * 2}={_rect(dx * u, dy * u, frame.width, frame.height, 1)}")
            enter += 8
    elif layer.enter == "drop":
        # Falls, lands, and bounces twice, each lower.
        fall, up1, down1, up2 = (max(1, int(enter * share)) for share in (0.42, 0.6, 0.78, 0.89))
        if fall < up1 < down1 < up2 < enter < last:
            points += [f"0g={_rect(0, -160 * u, frame.width, frame.height, 0)}", f"{fall}e={rest}",
                       f"{up1}d={_rect(0, -36 * u, frame.width, frame.height, 1)}", f"{down1}e={rest}",
                       f"{up2}d={_rect(0, -10 * u, frame.width, frame.height, 1)}"]
        else:
            points.append(f"0q={_rect(0, -160 * u, frame.width, frame.height, 0)}")
    elif layer.enter == "flicker":
        hidden = _rect(0, 0, frame.width, frame.height, 0)
        dim = _rect(0, 0, frame.width, frame.height, 0.35)
        if enter >= 8:
            cuts = [max(1, int(enter * share)) for share in (0.2, 0.4, 0.55, 0.8)]
            points += [f"0|={hidden}", f"{cuts[0]}|={rest}", f"{cuts[1]}|={hidden}", f"{cuts[2]}|={rest}", f"{cuts[3]}|={dim}"]
        else:
            points.append(f"0|={hidden}")
    elif layer.enter == "wipe_x":
        distort = True
        points.append(f"0q={_scaled(frame, 0.001, 1, layer.wipe_from, 0.5, 1)}")
    elif layer.enter == "wipe_y":
        distort = True
        points.append(f"0q={_scaled(frame, 1, 0.001, 0.5, layer.wipe_from, 1)}")
    if points:
        points.append(f"{min(enter, last)}={rest}")
    if layer.exit == "fade" and last - leave > enter:
        if not points:
            points.append(f"0={rest}")
        points.append(f"{last - leave}={rest}")
        points.append(f"{last}={_rect(0, 0, frame.width, frame.height, 0)}")
    return (";".join(points), distort) if points else (None, False)


@dataclass
class Clip:
    layer: Layer
    start: int
    length: int
    role: str


@dataclass
class AudioClip:
    path: str
    start: int
    length: int
    # Volume in dB as an MLT keyframe string, relative to the clip's own start.
    level: Optional[str] = None


@dataclass
class Project:
    frame: Frame
    length: int
    video_tracks: List[Tuple[str, List[Clip]]] = field(default_factory=list)
    audio_tracks: List[Tuple[str, List[AudioClip]]] = field(default_factory=list)


class _Writer:
    def __init__(self, project: Project, folder: Path):
        self.project = project
        self.folder = folder
        self.root = etree.Element("mlt", attrib={
            "LC_NUMERIC": "C", "version": "7.24.0", "title": SHOTCUT_TITLE,
            "producer": "main_bin",
        })
        self._ids = 0

    def _rel(self, path: str) -> str:
        return os.path.relpath(path, self.folder)

    def _next_id(self, prefix: str) -> str:
        self._ids += 1
        return f"{prefix}{self._ids}"

    def profile(self) -> None:
        f = self.project.frame
        etree.SubElement(self.root, "profile", attrib={
            "description": f"VarkVid {f.width}x{f.height} {FPS} fps", "width": str(f.width), "height": str(f.height),
            "progressive": "1", "sample_aspect_num": "1", "sample_aspect_den": "1",
            "display_aspect_num": str(f.width), "display_aspect_den": str(f.height),
            "frame_rate_num": str(FPS), "frame_rate_den": "1", "colorspace": "709",
        })

    def bin(self) -> None:
        playlist = etree.SubElement(self.root, "playlist", attrib={"id": "main_bin", "title": SHOTCUT_TITLE})
        _prop(playlist, "shotcut:projectAudioChannels", 2)
        _prop(playlist, "shotcut:projectFolder", 1)
        _prop(playlist, "xml_retain", 1)

    def background(self) -> None:
        out = smpte(self.project.length - 1)
        producer = etree.SubElement(self.root, "producer", attrib={"id": "black", "in": smpte(0), "out": out})
        _prop(producer, "length", smpte(self.project.length))
        _prop(producer, "eof", "pause")
        _prop(producer, "resource", "0")
        _prop(producer, "aspect_ratio", 1)
        _prop(producer, "mlt_service", "color")
        _prop(producer, "mlt_image_format", "rgba")
        _prop(producer, "set.test_audio", 0)
        playlist = etree.SubElement(self.root, "playlist", attrib={"id": "background"})
        etree.SubElement(playlist, "entry", attrib={"producer": "black", "in": smpte(0), "out": out})

    def picture(self, clip: Clip) -> str:
        layer = clip.layer
        pid = self._next_id("producer")
        out = smpte(clip.length - 1)
        producer = etree.SubElement(self.root, "producer", attrib={"id": pid, "in": smpte(0), "out": out})
        _prop(producer, "length", smpte(clip.length))
        _prop(producer, "eof", "pause")
        _prop(producer, "aspect_ratio", 1)
        if layer.video:
            _prop(producer, "mlt_service", "avformat-novalidate")
            _prop(producer, "audio_index", -1)
            _prop(producer, "video_index", 0)
        else:
            _prop(producer, "mlt_service", "qimage")
            _prop(producer, "ttl", 1)
        if layer.frames:
            _prop(producer, "resource", self._rel(layer.path) + "?begin=0")
        else:
            _prop(producer, "resource", self._rel(layer.path))
        _prop(producer, "shotcut:caption", Path(layer.path).stem)
        if layer.reveal_box and (layer.reveal_span or layer.reveal_points):
            x, y, w, h = layer.reveal_box
            spots = [f"0|={x:.1f} {y:.1f} 0 {h:.1f} 1"]
            if layer.reveal_points:
                at = 0
                for when, share in layer.reveal_points:
                    at = min(clip.length - 1, max(at + 1, frames(when) - frames(layer.start)))
                    spots.append(f"{at}|={x:.1f} {y:.1f} {w * share:.1f} {h:.1f} 1")
            else:
                begin = max(0, frames(layer.reveal_span[0]) - frames(layer.start))
                end = min(clip.length - 1, max(begin + 1, frames(layer.reveal_span[1]) - frames(layer.start)))
                spots = [f"{begin}={x:.1f} {y:.1f} 0 {h:.1f} 1", f"{end}={x:.1f} {y:.1f} {w:.1f} {h:.1f} 1"]
                if begin > 0:
                    spots.insert(0, f"0={x:.1f} {y:.1f} 0 {h:.1f} 1")
            self._crop(producer, ";".join(spots))
        rect, distort = layer_rect(layer, self.project.frame, clip.length)
        if rect:
            flt = etree.SubElement(producer, "filter")
            _prop(flt, "mlt_service", "qtblend")
            _prop(flt, "rect", rect)
            _prop(flt, "distort", 1 if distort else 0)
            _prop(flt, "compositing", 0)
            if layer.spin:
                _prop(flt, "rotation", f"0={layer.spin[0]:.3f};{clip.length - 1}={layer.spin[1]:.3f}")
                _prop(flt, "rotate_center", 1)
        if layer.mask:
            # After the move, so the window stays put while the picture slides behind it.
            x, y, w, h = layer.mask
            self._crop(producer, f"{x:.1f} {y:.1f} {w:.1f} {h:.1f} 1")
        return pid

    @staticmethod
    def _crop(producer, rect: str) -> None:
        crop = etree.SubElement(producer, "filter")
        _prop(crop, "mlt_service", "qtcrop")
        _prop(crop, "rect", rect)
        _prop(crop, "color", "#00000000")
        _prop(crop, "radius", 0)
        _prop(crop, "circle", 0)

    def sound(self, clip: AudioClip) -> str:
        pid = self._next_id("producer")
        out = smpte(clip.length - 1)
        producer = etree.SubElement(self.root, "producer", attrib={"id": pid, "in": smpte(0), "out": out})
        _prop(producer, "length", smpte(clip.length))
        _prop(producer, "eof", "pause")
        _prop(producer, "resource", self._rel(clip.path))
        _prop(producer, "mlt_service", "avformat")
        _prop(producer, "video_index", -1)
        _prop(producer, "audio_index", 0)
        _prop(producer, "shotcut:caption", Path(clip.path).stem)
        if clip.level:
            flt = etree.SubElement(producer, "filter")
            _prop(flt, "mlt_service", "volume")
            _prop(flt, "level", clip.level)
            _prop(flt, "shotcut:filter", "audioGain")
        return pid

    def track(self, index: int, name: str, kind: str, placed: Sequence[Tuple[int, int, str]]) -> str:
        pid = f"playlist{index}"
        playlist = etree.SubElement(self.root, "playlist", attrib={"id": pid})
        _prop(playlist, f"shotcut:{kind}", 1)
        _prop(playlist, "shotcut:name", name)
        cursor = 0
        for start, length, producer in sorted(placed):
            if start > cursor:
                etree.SubElement(playlist, "blank", attrib={"length": smpte(start - cursor)})
            etree.SubElement(playlist, "entry", attrib={
                "producer": producer, "in": smpte(0), "out": smpte(length - 1)})
            cursor = max(cursor, start) + length
        return pid

    def write(self, path: Path) -> Path:
        self.profile()
        self.bin()
        self.background()
        ids: List[Tuple[str, str]] = []
        index = 0
        for name, clips in self.project.video_tracks:
            placed = [(c.start, c.length, self.picture(c)) for c in clips]
            ids.append((self.track(index, name, "video", placed), "video"))
            index += 1
        for name, clips in self.project.audio_tracks:
            placed = [(c.start, c.length, self.sound(c)) for c in clips]
            ids.append((self.track(index, name, "audio", placed), "audio"))
            index += 1
        length = self.project.length
        tractor = etree.SubElement(self.root, "tractor", attrib={
            "id": "tractor0", "title": SHOTCUT_TITLE, "global_feed": "1",
            "in": smpte(0), "out": smpte(length - 1)})
        _prop(tractor, "shotcut", 1)
        _prop(tractor, "shotcut:projectAudioChannels", 2)
        _prop(tractor, "shotcut:projectFolder", 1)
        _prop(tractor, "shotcut:scaleFactor", 1)
        _prop(tractor, "shotcut:trackHeight", 50)
        multi = etree.SubElement(tractor, "multitrack")
        etree.SubElement(multi, "track", attrib={"producer": "background"})
        for pid, kind in ids:
            attrib = {"producer": pid}
            if kind == "audio":
                attrib["hide"] = "video"
            etree.SubElement(multi, "track", attrib=attrib)
        for position, (pid, kind) in enumerate(ids, 1):
            mix = etree.SubElement(tractor, "transition")
            _prop(mix, "a_track", 0)
            _prop(mix, "b_track", position)
            _prop(mix, "mlt_service", "mix")
            _prop(mix, "always_active", 1)
            _prop(mix, "sum", 1)
            if kind == "video":
                blend = etree.SubElement(tractor, "transition")
                _prop(blend, "a_track", 0)
                _prop(blend, "b_track", position)
                _prop(blend, "mlt_service", "qtblend")
                _prop(blend, "compositing", 0)
                _prop(blend, "distort", 0)
                _prop(blend, "always_active", 1)
        etree.ElementTree(self.root).write(str(path), pretty_print=True, xml_declaration=True,
                                           encoding="UTF-8", standalone=False)
        return path


def write_project(project: Project, path: Path) -> Path:
    return _Writer(project, path.parent.resolve()).write(path)
