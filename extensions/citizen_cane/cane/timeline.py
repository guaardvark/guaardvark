"""The timeline: a style and an edit resolved to whole frames.

Both outputs read this one object, so the direct render and the Shotcut project agree on where
every shot starts, how long it runs, which source moment each frame shows and how the camera
frames it. Nothing here draws or runs a program; source sizes are passed in by the caller.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Tuple, Union

from .moves import motion

Box = Tuple[float, float, float, float]
PANEL_KINDS = ("triptych", "single")
Export = Union[str, Dict[str, Any], None]


def resolve_export(gx: Dict[str, Any], export: Export = None) -> Tuple[str, Dict[str, Any]]:
    """(preset name, encoder settings) for an edit's `export`.

    A string names one of the style's presets; nothing means the style's default. An object
    {"like": preset, "w", "h", "fps"} is a frame of its own (footage kept at the size and rate it
    was shot at): the codec settings come from the preset it is like, the style's default when it
    names none. Raises ValueError with the reason when the preset does not exist.
    """
    presets = gx["export"]["presets"]
    custom = export if isinstance(export, dict) else None
    name = (custom.get("like") if custom else export) or gx["export"]["default"]
    if not isinstance(name, str) or name not in presets:
        raise ValueError(f"export '{name}' is not one of {sorted(presets)}")
    if custom is None:
        return name, presets[name]
    return name, {**presets[name], "w": custom["w"], "h": custom["h"], "fps": custom["fps"]}


def shown_size(stream: Dict[str, Any]) -> Tuple[int, int]:
    """Width and height of an ffprobe stream with its rotation applied."""
    turned = next((d["rotation"] for d in stream.get("side_data_list") or [] if "rotation" in d), 0)
    w, h = stream["width"], stream["height"]
    return (h, w) if round(float(turned)) % 180 else (w, h)


@dataclass(frozen=True)
class Shot:
    index: int
    spec: Dict[str, Any]
    kind: str
    start: int          # first frame on the output timeline
    frames: int
    speed: float
    src_from: float     # seconds into the source
    cam: Dict[str, Any]
    ease: str

    @property
    def end(self) -> int:
        return self.start + self.frames

    @property
    def whole(self) -> bool:
        """Shown whole, over a blurred copy of itself, where a shot otherwise fills the frame."""
        return self.spec.get("fit") == "whole"

    @property
    def panels(self) -> bool:
        return self.kind in PANEL_KINDS

    def progress(self, i: int) -> float:
        """0 on the shot's first frame, 1 on its last."""
        return i / max(1, self.frames - 1)


class Timeline:
    def __init__(self, style: Dict[str, Any], edit: Dict[str, Any], *, export: Export = None):
        self.style, self.edit = style, edit
        self.gx = gx = style["gx_style"]
        # export_name stays a preset name: for a frame of its own it is the preset the codec
        # settings came from, and W, H and fps say what the frame is.
        self.export_name, self.enc = resolve_export(gx, export or edit.get("export"))
        self.W, self.H, self.fps = self.enc["w"], self.enc["h"], self.enc["fps"]
        lw, _ = edit.get("layout", [1080, 1920])
        self.k = self.W / lw                     # edit layout -> output pixels
        self.S = min(self.W, self.H) / 1080      # style sizes are at a 1080 short side

        cam = gx.get("camera") or {}
        self.punch = motion.default_punch(cam)
        style_ease = (cam.get("punch_in") or {}).get("ease", "smoothstep")
        sh = cam.get("shake") or {}
        self.shake = {"amp_px": sh.get("amp_px", 0) * self.S, "dur_s": sh.get("dur_s", 0.1)} \
            if sh.get("on", "hits") != "never" else None
        self.shakes: List[float] = edit.get("shakes") or []

        self.shots: List[Shot] = []
        start = 0
        for i, spec in enumerate(edit["shots"]):
            n = self.frames_in(spec["dur"])
            shot_cam = spec.get("cam") or self.punch
            self.shots.append(Shot(index=i, spec=spec, kind=spec.get("kind", "video"), start=start, frames=n,
                                   speed=spec.get("speed", 1.0), src_from=spec.get("from", 0.0), cam=shot_cam,
                                   ease=shot_cam.get("ease", style_ease)))
            start += n
        self.total_frames = start

    @property
    def total_s(self) -> float:
        return self.total_frames / self.fps

    def frames_in(self, seconds: float) -> int:
        return int(round(seconds * self.fps))

    def time(self, shot: Shot, i: int) -> float:
        """Output time, in seconds, of the shot's frame i."""
        return (shot.start + i) / self.fps

    def source_time(self, shot: Shot, i: int) -> float:
        """The moment of the source that the shot's frame i shows."""
        if shot.kind == "still":
            return 0.0
        return shot.src_from + i / self.fps * shot.speed

    def shake_at(self, t: float) -> Tuple[int, int]:
        return motion.shake(t, self.shakes, **self.shake) if self.shake else (0, 0)

    def box(self, shot: Shot, i: int, src_w: int, src_h: int) -> Box:
        """Source crop for the shot's frame i: the shot's camera move plus any shake. A shot shown
        whole keeps still, and its crop reaches past the source on the sides the blur fills."""
        if shot.whole:
            k = min(self.W / src_w, self.H / src_h)
            w, h = self.W / k, self.H / k
            return (src_w - w) / 2, (src_h - h) / 2, (src_w + w) / 2, (src_h + h) / 2
        return motion.punch_in(src_w, src_h, self.W, self.H, shot.progress(i), frm=shot.cam["from"],
                               to=shot.cam.get("to"), ease_name=shot.ease,
                               shake_px=self.shake_at(self.time(shot, i)))

    def shaken(self, shot: Shot) -> bool:
        return any(self.shake_at(self.time(shot, i)) != (0, 0) for i in range(shot.frames))

    def fast_forward(self, shot: Shot, i: int) -> bool:
        """Whether frame i sits in one of the shot's sped-up spans (source seconds)."""
        t_src = self.source_time(shot, i)
        return any(a <= t_src <= b for a, b in shot.spec.get("ff") or [])
