"""Direct render: a style plus an edit becomes an MP4, every frame drawn with skia.

Frames are drawn in worker processes (source crop and upscale, sharpening,
lettering, flashes) and piped in order to ffmpeg, which runs as its own
program. Audio is mixed in a separate ffmpeg pass (bed plus stings), brought to
the style's loudness and muxed. Each overlay can also be written on its own as
an alpha clip for the editable Shotcut project.
"""
from __future__ import annotations

import hashlib
import json
import math
import multiprocessing as mp
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import numpy as np
import skia

from . import hdr
from .moves import lettering, motion
from .style import ASSETS_DIR, load_catalog
from .timeline import Export, Timeline, shown_size

FFMPEG = os.environ.get("CANE_FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("CANE_FFPROBE", "ffprobe")

# Unsharp mask after upscaling small model clips. Measured on the car wash s04 clip at
# 4K (11-06 build, sheets/scale_test.jpg): sigma 2.0 / 35 % at a 2160 short side sharpens
# curls without halos, 2.8 / 40 % starts to crunch, resampling alone is soft.
SHARPEN = {"sigma_1080": 1.0, "amount": 0.35, "threshold": 2 / 255, "below_fill": 0.9}

PLACEMENT_KEYS = ("rotate", "scale", "spin_deg_s", "wobble_deg")

_UNSHARP_SKSL = """
uniform shader img; uniform shader blr; uniform float amount; uniform float thr;
half4 main(float2 p) {
  half4 a = img.eval(p); half4 b = blr.eval(p); half3 d = a.rgb - b.rgb;
  half3 m = step(half3(thr), abs(d));
  return half4(clamp(a.rgb + amount * d * m, 0.0, 1.0), a.a);
}"""


def run(cmd: List[str], **kw) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode:
        raise RuntimeError(f"{Path(cmd[0]).name} failed: {r.stderr[-1500:]}")
    return r


def probe_size(path: str) -> Tuple[int, int]:
    """The picture's size as ffmpeg hands it out: a phone video stored on its side comes turned upright."""
    js = json.loads(run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                         "stream=width,height:stream_side_data=rotation", "-of", "json", str(path)]).stdout)
    return shown_size(js["streams"][0])


def probe_duration(path) -> float:
    return float(run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                      str(path)]).stdout.strip())


# --------------------------------------------------------------------------- plan

class Plan:
    """A style and an edit resolved to output pixels, element specs and per-frame draws."""

    def __init__(self, style: Dict[str, Any], edit: Dict[str, Any], *, export: Export = None,
                 catalog: Optional[Dict[str, Any]] = None):
        self.style, self.edit = style, edit
        self.gx = gx = style["gx_style"]
        self.catalog = catalog if catalog is not None else load_catalog()
        self.timeline = tl = Timeline(style, edit, export=export)
        self.export_name, self.enc = tl.export_name, tl.enc
        self.W, self.H, self.fps, self.k, self.S = tl.W, tl.H, tl.fps, tl.k, tl.S
        self.elements: Dict[str, Tuple[str, Optional[str], Dict[str, Any]]] = {}
        self.overlays = [self._overlay(o) for o in edit.get("overlays") or []]
        levels = (gx.get("transitions") or {}).get("flash_levels") or \
            self.catalog["white-flash"].get("params", {}).get("levels", [0.85, 0.5, 0.2])
        self.flash_levels = levels
        self.ff_key = self._element_key("ff", None, {}) if "ff" in gx["graphics"].get("presets", {}) else None

    def _merged(self, preset: str, params: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
        pr = self.gx["graphics"]["presets"][preset]
        move = pr["move"]
        merged = {**self.catalog[move].get("params", {}), **pr.get("params", {}), **params}
        return move, merged

    def _element_key(self, preset: str, text: Optional[str], params: Dict[str, Any]) -> str:
        move, merged = self._merged(preset, params)
        if text is None:
            text = merged.get("text")
        build = {k: v for k, v in merged.items() if k not in PLACEMENT_KEYS and k != "text"}
        key = json.dumps([move, text, build, self.S], sort_keys=True)
        self.elements.setdefault(key, (move, text, build))
        return key

    def _overlay(self, ov: Dict[str, Any]) -> Dict[str, Any]:
        pr = self.gx["graphics"]["presets"][ov["preset"]]
        move, merged = self._merged(ov["preset"], ov.get("params") or {})
        enter = ov.get("enter", pr.get("enter", "none"))
        if enter not in motion.ENTER:
            raise ValueError(f"enter move '{enter}' is not implemented")
        return {
            "key": self._element_key(ov["preset"], ov.get("text"), ov.get("params") or {}),
            "enter": enter,
            "enter_params": self.catalog.get(enter, {}).get("params", {}) if enter != "none" else {},
            "rotate": ov.get("rotate", merged.get("rotate", 0.0)),
            "scale": ov.get("scale", merged.get("scale", 1.0)),
            "spin": merged.get("spin_deg_s", 0.0),
            "wobble": merged.get("wobble_deg", 0.0),
            "x": (ov["x"] if ov.get("x") is not None else self.W / self.k / 2) * self.k,
            "y": (ov["y"] if ov.get("y") is not None else self.H / self.k / 2) * self.k,
            "at": ov["at"], "until": ov["until"],
        }

    def overlay_draws(self, t: float, only: Optional[int] = None) -> List[Tuple[str, float, float, float, float]]:
        out = []
        for i, o in enumerate(self.overlays):
            if only is not None and i != only:
                continue
            if not (o["at"] <= t < o["until"]):
                continue
            dt = t - o["at"]
            s = motion.ENTER[o["enter"]](dt, **o["enter_params"]) * o["scale"]
            rot = o["rotate"] + motion.spin(dt, deg_per_s=o["spin"]) + motion.wobble(dt, amp_deg=o["wobble"])
            if s > 0:
                out.append((o["key"], o["x"], o["y"], s, rot))
        return out

    def flash(self, t: float) -> float:
        level = 0.0
        for f0 in self.edit.get("flashes") or []:
            level = max(level, motion.white_flash(t - f0, levels=self.flash_levels))
        return level

    def frames(self) -> Iterator[Tuple[Any, ...]]:
        """Yield one task per output frame, in order, decoding each shot's source once.
        A task is (layer, overlay draws, flash level, dim level)."""
        tl, fps = self.timeline, self.fps
        self.log = []
        for shot in tl.shots:
            spec, n = shot.spec, shot.frames
            dim = spec.get("dim", 0.0)
            span = {"out_start": round(shot.start / fps, 3), "out_end": round(shot.end / fps, 3)}
            if shot.panels:
                decoded = [_held(decode_shot({**p, "dur": spec["dur"]}, n, fps)[0], n) for p in spec["panels"]]
                cys = [p.get("cy", 0.45) if shot.kind == "triptych" else 0.5 for p in spec["panels"]]
                push = spec.get("push", 0.04)
                for i, srcs in enumerate(zip(*decoded)):
                    t = tl.time(shot, i)
                    z = 1.0 + push * shot.progress(i)
                    yield ((shot.kind, list(srcs), cys, z), self.overlay_draws(t), self.flash(t), dim)
                self.log.append({"src": shot.kind, **span})
                continue
            src, sw, sh = decode_shot(spec, n, fps)
            ff_draw = self.ff_draw(spec)
            for i, picture in enumerate(_held(src, n)):
                t = tl.time(shot, i)
                box = tl.box(shot, i, sw, sh)
                draws = [ff_draw] if ff_draw and tl.fast_forward(shot, i) else []
                draws += self.overlay_draws(t)
                if shot.whole:
                    yield (("single", [picture], [0.5], 1.0), draws, self.flash(t), dim)
                    continue
                sharpen = (box[2] - box[0]) < self.W * SHARPEN["below_fill"]
                yield (("crop", picture, box, sharpen), draws, self.flash(t), dim)
            self.log.append({"src": Path(spec["src"]).name, **span, "from": shot.src_from, "speed": shot.speed})
        self.total = tl.total_s

    def ff_draw(self, spec: Dict[str, Any]) -> Optional[Tuple[str, float, float, float, float]]:
        """Where a shot's fast-forward badge is drawn (top right), if the style has one and the shot uses it."""
        if not self.ff_key or not spec.get("ff"):
            return None
        w = self.element_size(self.ff_key)[0]
        return (self.ff_key, self.W - w / 2 - 36 * self.S, spec.get("badge_y", 300) * self.k, 1.0, 0.0)

    def element_size(self, key: str) -> Tuple[int, int]:
        self._sizes = getattr(self, "_sizes", {})
        if key not in self._sizes:
            el = _element(key, self.elements)
            self._sizes[key] = (el.width, el.height)
        return self._sizes[key]


def _as_shown(path: str, h: int) -> Tuple[str, Optional[Path]]:
    """The filter that turns a source into RGB as a player does, and the folder it reads from: by its
    own color tags, HDR brought to standard range, and where it has no tags as HD (BT.709) from
    720 lines up. ffmpeg alone reads an untagged HD file as SD, and HDR as if it were not."""
    js = json.loads(run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=color_space,color_transfer,pix_fmt",
                         "-of", "json", str(path)]).stdout)["streams"][0]
    untagged = js.get("color_space") in (None, "", "unknown") and str(js.get("pix_fmt", "")).startswith("yuv")
    if js.get("color_transfer") in hdr.TRANSFERS:
        # Named without its folder: a path inside a filter would need escaping.
        table = hdr.table(js["color_transfer"])
        matrix = "scale=in_color_matrix=bt2020," if untagged else ""
        return f",{matrix}format=gbrp16le,lut3d=file={table.name}:interp=tetrahedral", table.parent
    return ",scale=in_color_matrix=bt709" if untagged and h >= 720 else "", None


def decode_shot(shot: Dict[str, Any], n: int, fps: int) -> Tuple[Iterator[np.ndarray], int, int]:
    """Up to n frames of a shot's source at the output rate, speed applied, as RGBA arrays, with
    its width and height. A still (kind "still") decodes to one frame.

    Frames are read as they are asked for: a minute of 1080p is 15 GB once decoded."""
    w, h = probe_size(shot["src"])
    folder = None
    if shot.get("kind") == "still":
        cmd = [FFMPEG, "-v", "error", "-i", str(shot["src"]), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgba", "-"]
    else:
        speed = shot.get("speed", 1.0)
        shown, folder = _as_shown(shot["src"], h)
        vf = (f"setpts=PTS/{speed},fps={fps}" if speed != 1.0 else f"fps={fps}") + shown
        # Six decimals: a join at frame 3 of a 32 fps take is 0.09375 s, and four would round the seek
        # past that frame and start the shot one frame late.
        cmd = [FFMPEG, "-v", "error", "-ss", f"{shot.get('from', 0):.6f}", "-i", os.path.abspath(shot["src"]), "-vf", vf,
               "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "rgba", "-"]
    return _read_frames(cmd, w, h, f"no frames from {shot['src']} at {shot.get('from', 0)}", folder), w, h


def _read_frames(cmd: List[str], w: int, h: int, none: str, cwd: Optional[Path] = None) -> Iterator[np.ndarray]:
    size, got = w * h * 4, 0
    with tempfile.TemporaryFile() as said:
        source = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=said, cwd=cwd)
        try:
            while len(raw := source.stdout.read(size)) == size:
                got += 1
                yield np.frombuffer(raw, np.uint8).reshape(h, w, 4)
            if source.wait():
                said.seek(0)
                raise RuntimeError(f"{Path(cmd[0]).name} failed: {said.read()[-1500:].decode(errors='replace')}")
        finally:
            source.stdout.close()
            if source.poll() is None:
                source.kill()
                source.wait()
    if not got:
        raise RuntimeError(none)


def _held(pictures: Iterator[np.ndarray], n: int) -> Iterator[np.ndarray]:
    """Exactly n pictures: the last one holds if the source runs short."""
    last = None
    for _ in range(n):
        last = next(pictures, last)
        yield last


# --------------------------------------------------------------------------- frame drawing (worker side)

_W = {}


def _element(key: str, specs: Dict[str, Any]) -> lettering.Element:
    cache = _W.setdefault("elements", {})
    if key not in cache:
        move, text, build = specs[key]
        scale = json.loads(key)[3]
        cache[key] = lettering.build(move, text, build, scale)
    return cache[key]


def _init_worker(W: int, H: int, S: float, specs: Dict[str, Any], transparent: bool = False) -> None:
    _W.update(W=W, H=H, S=S, specs=specs, transparent=transparent, elements={})
    info = skia.ImageInfo.Make(W, H, skia.kRGBA_8888_ColorType, skia.kPremul_AlphaType)
    _W["info"] = info
    _W["read_info"] = skia.ImageInfo.Make(W, H, skia.kRGBA_8888_ColorType,
                                          skia.kUnpremul_AlphaType if transparent else skia.kPremul_AlphaType)
    _W["surf"] = skia.Surface.MakeRaster(info)
    _W["blur_surf"] = skia.Surface.MakeRaster(info)
    _W["unsharp"] = skia.RuntimeEffect.MakeForShader(_UNSHARP_SKSL)


_CUBIC = skia.SamplingOptions(skia.CubicResampler.CatmullRom())
_MIP = skia.SamplingOptions(skia.FilterMode.kLinear, skia.MipmapMode.kLinear)
_UP = skia.SamplingOptions(skia.CubicResampler.Mitchell())


def _sharpen(surf: skia.Surface) -> None:
    sigma = SHARPEN["sigma_1080"] * _W["S"]
    snap = surf.makeImageSnapshot()
    bs = _W["blur_surf"]
    bs.getCanvas().clear(skia.ColorBLACK)
    bs.getCanvas().drawImage(snap, 0, 0, skia.SamplingOptions(),
                             skia.Paint(ImageFilter=skia.ImageFilters.Blur(sigma, sigma, skia.TileMode.kClamp)))
    b = skia.RuntimeShaderBuilder(_W["unsharp"])
    b.setChild("img", snap.makeShader(skia.SamplingOptions()))
    b.setChild("blr", bs.makeImageSnapshot().makeShader(skia.SamplingOptions()))
    b.setUniform("amount", SHARPEN["amount"])
    b.setUniform("thr", SHARPEN["threshold"])
    surf.getCanvas().drawPaint(skia.Paint(Shader=b.makeShader(), BlendMode=skia.BlendMode.kSrc))


def draw_overlays(c: skia.Canvas, draws) -> None:
    for key, cx, cy, s, rot in draws:
        el = _element(key, _W["specs"])
        img = el.image if s >= 1 else el.image.withDefaultMipmaps()
        c.save()
        c.translate(cx, cy)
        c.rotate(-(rot + el.tilt))
        c.scale(s, s)
        c.drawImage(img, -el.width / 2, -el.height / 2, _UP if s > 1.001 else _MIP)
        c.restore()


def cover_box(iw: int, ih: int, w: float, h: float, cy: float = 0.5, zoom: float = 1.0) -> skia.Rect:
    """Source rect that fills w x h: centered across, `cy` = vertical center as a fraction."""
    k = max(w / iw, h / ih) * zoom
    bw, bh = w / k, h / k
    x0 = (iw - bw) / 2
    y0 = max(0.0, min(ih - bh, cy * ih - bh / 2))
    return skia.Rect.MakeXYWH(x0, y0, bw, bh)


def _image(a: np.ndarray) -> skia.Image:
    return skia.Image.fromarray(np.ascontiguousarray(a), colorType=skia.kRGBA_8888_ColorType)


def _draw_panels(c: skia.Canvas, kind: str, srcs, cys, z: float) -> None:
    """Triptych: three 9:16 clips side by side with thin black gaps. Single: one clip centered
    over a blurred, darkened fill of itself, as large as fits."""
    W, H, S = _W["W"], _W["H"], _W["S"]
    c.clear(skia.ColorBLACK)
    strict = skia.Canvas.kStrict_SrcRectConstraint
    if kind == "triptych":
        gap = int(round(6 * S))
        pw = (W - 2 * gap) // 3
        for k, (a, cy) in enumerate(zip(srcs, cys)):
            ih, iw = a.shape[:2]
            c.drawImageRect(_image(a), cover_box(iw, ih, pw, H, cy, z),
                            skia.Rect.MakeXYWH(k * (pw + gap), 0, pw, H), _CUBIC, None, strict)
        return
    a = srcs[0]
    ih, iw = a.shape[:2]
    img = _image(a)
    sw, sh = W // 8, H // 8
    small = skia.Surface(sw, sh)
    small.getCanvas().drawImageRect(img, cover_box(iw, ih, sw, sh), skia.Rect.MakeWH(sw, sh), _CUBIC, None, strict)
    blurred = skia.Surface(sw, sh)
    blurred.getCanvas().drawImage(small.makeImageSnapshot(), 0, 0, skia.SamplingOptions(),
                                  skia.Paint(ImageFilter=skia.ImageFilters.Blur(3 * S, 3 * S, skia.TileMode.kClamp)))
    c.drawImageRect(blurred.makeImageSnapshot(), skia.Rect.MakeWH(W, H),
                    skia.SamplingOptions(skia.FilterMode.kLinear))
    c.drawColor(skia.Color4f(0, 0, 0, 0.45))
    pw1, ph1 = (int(H * iw / ih), H) if iw * H <= W * ih else (W, int(W * ih / iw))
    c.drawImageRect(img, cover_box(iw, ih, pw1, ph1, 0.5, z), skia.Rect.MakeXYWH((W - pw1) // 2, (H - ph1) // 2, pw1, ph1),
                    _CUBIC, None, strict)


def render_frame(task) -> bytes:
    layer, draws, flash, dim = task
    surf, W, H = _W["surf"], _W["W"], _W["H"]
    c = surf.getCanvas()
    if layer is None:
        c.clear(skia.ColorTRANSPARENT)
    elif layer[0] == "crop":
        _, src, box, sharpen = layer
        # Resampling can leave a pixel just short of opaque; over an uncleared surface the frame
        # this worker drew before would show through it, and renders would differ run to run.
        c.clear(skia.ColorBLACK)
        c.drawImageRect(_image(src), skia.Rect(*box), skia.Rect.MakeWH(W, H), _CUBIC, None,
                        skia.Canvas.kStrict_SrcRectConstraint)
        if sharpen:
            _sharpen(surf)
    else:
        _draw_panels(c, *layer)
    draw_overlays(c, draws)
    if flash > 0:
        c.drawColor(skia.Color4f(1, 1, 1, flash), skia.BlendMode.kSrcOver)
    if dim > 0:  # after the lettering, as the 11-06 how-to Short did
        c.drawColor(skia.Color4f(0, 0, 0, dim), skia.BlendMode.kSrcOver)
    out = np.empty((H, W, 4), np.uint8)
    surf.readPixels(_W["read_info"], out)
    return out.tobytes()


def _pipe(tasks, enc: subprocess.Popen, init_args, workers: int, batch: int = 32, progress=None) -> int:
    ctx = mp.get_context("fork")
    n = 0
    with ctx.Pool(workers, initializer=_init_worker, initargs=init_args) as pool:
        pending = None
        buf: List[Any] = []

        def flush(res):
            nonlocal n
            for fr in res.get():
                enc.stdin.write(fr)
                n += 1
            if progress:
                progress(n)

        for task in tasks:
            buf.append(task)
            if len(buf) == batch:
                res = pool.map_async(render_frame, buf)
                if pending is not None:
                    flush(pending)
                pending, buf = res, []
        if buf:
            res = pool.map_async(render_frame, buf)
            if pending is not None:
                flush(pending)
            pending = res
        if pending is not None:
            flush(pending)
    return n


class _HashSink:
    """Stands in for the encoder: keeps a short sha256 of each frame instead of encoding it."""

    def __init__(self):
        self.hashes: List[str] = []
        self.stdin = self

    def write(self, frame: bytes) -> None:
        self.hashes.append(hashlib.sha256(frame).hexdigest()[:16])


def frame_hashes(plan: Plan, *, workers: Optional[int] = None) -> List[str]:
    """One hash per output frame, exactly as the frames would reach the encoder."""
    sink = _HashSink()
    _pipe(plan.frames(), sink, (plan.W, plan.H, plan.S, plan.elements), workers or max(2, (os.cpu_count() or 4) // 2))
    return sink.hashes


# --------------------------------------------------------------------------- video, audio, mux

def render_video(plan: Plan, out_mp4: Path, *, workers: Optional[int] = None, progress=None) -> float:
    e = plan.enc
    enc = subprocess.Popen(
        [FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{plan.W}x{plan.H}",
         "-r", str(plan.fps), "-i", "-", "-vf", "scale=out_color_matrix=bt709:out_range=tv",
         # Said in the file, so every player shows the colors that were drawn.
         "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
         "-c:v", e.get("codec", "libx264"), "-preset", e.get("preset", "slow"),
         "-crf", str(e.get("crf", 16)), "-pix_fmt", e.get("pix_fmt", "yuv420p"), "-profile:v", "high",
         "-movflags", "+faststart", str(out_mp4)], stdin=subprocess.PIPE)
    workers = workers or max(2, (os.cpu_count() or 4) // 2)
    _pipe(plan.frames(), enc, (plan.W, plan.H, plan.S, plan.elements), workers, progress=progress)
    enc.stdin.close()
    if enc.wait():
        raise RuntimeError("encoder failed")
    return plan.total


def render_audio(plan: Plan, total: float, out_wav: Path, work: Path) -> Dict[str, float]:
    a = plan.gx["audio"]
    ea = plan.edit.get("audio") or {}
    stings = a.get("stings") or {}
    events = []
    if ea.get("bed"):
        b = ea["bed"]
        events.append({"path": b["path"], "from": b.get("from"), "bed": True, "gain_db": a.get("music_gain_db", 0),
                       "fade_out_at": b.get("fade_out_at"), "fade_out": b.get("fade_out", a.get("fade_out_ms", 500) / 1000)})
    for ev in ea.get("stings") or []:
        events.append({"path": str(ASSETS_DIR / "stings" / stings["set"][ev["cue"]]), "at": ev["at"],
                       "gain_db": ev.get("gain_db", stings.get("gain_db", 0))})
    if not events:  # nothing to mix: silence of the video's length, so the mux still has its track
        run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{total:.4f}",
             "-c:a", "pcm_s16le", str(out_wav)])
        return {"input_lufs": None, "gain_db": 0.0}
    inputs, chains, labels = [], [], []
    for k, ev in enumerate(events):
        args = []
        if ev.get("from") is not None:
            args += ["-ss", f"{ev['from']:.4f}"]
        if ev.get("bed"):
            args += ["-t", f"{total + 0.5:.3f}"]
        inputs += args + ["-i", str(ev["path"])]
        f = ["aresample=48000", "aformat=channel_layouts=stereo", f"volume={ev.get('gain_db', 0)}dB"]
        if ev.get("fade_out_at") is not None:
            f.append(f"afade=t=out:st={ev['fade_out_at']:.3f}:d={ev['fade_out']}")
        ms = int(round(ev.get("at", 0) * 1000))
        if ms:
            f.append(f"adelay={ms}|{ms}")
        chains.append(f"[{k}:a]" + ",".join(f) + f"[e{k}]")
        labels.append(f"[e{k}]")
    fade_in = a.get("fade_in_ms", 20) / 1000
    mix = (";".join(chains) + ";" + "".join(labels) +
           f"amix=inputs={len(labels)}:duration=longest:normalize=0,"
           f"atrim=0:{total:.4f},afade=t=in:st=0:d={fade_in},afade=t=out:st={total - 0.1:.3f}:d=0.1[m]")
    raw = work / f"{plan.edit['name']}_mix_raw.wav"
    run([FFMPEG, "-v", "error", "-y", *inputs, "-filter_complex", mix, "-map", "[m]",
         "-ar", "48000", "-ac", "2", "-c:a", "pcm_s24le", str(raw)])
    meas = run([FFMPEG, "-nostats", "-i", str(raw), "-af", "loudnorm=print_format=json", "-f", "null", "-"]).stderr
    js = json.loads(meas[meas.rindex("{"):meas.rindex("}") + 1])
    measured = float(js["input_i"])
    # Under 0.4 s of audio, or digital silence, measures as -inf; the mix then keeps its level.
    quiet = not math.isfinite(measured)
    # A bed somebody turned down stays down: the make-up gain aims that far under the style's loudness.
    gain = 0.0 if quiet else a["lufs"] + (ea.get("bed") or {}).get("level_db", 0.0) - measured
    limit = 10 ** (a.get("peak_db", -1.0) / 20)
    run([FFMPEG, "-v", "error", "-y", "-i", str(raw), "-af",
         f"volume={gain:.2f}dB,alimiter=limit={limit:.4f}:level=disabled:attack=2:release=60",
         "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(out_wav)])
    return {"input_lufs": None if quiet else measured, "gain_db": round(gain, 2)}


def mux(video: Path, audio: Path, out: Path, total: float) -> None:
    run([FFMPEG, "-v", "error", "-y", "-i", str(video), "-i", str(audio), "-map", "0:v", "-map", "1:a",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
         "-t", f"{total:.4f}", "-movflags", "+faststart", str(out)])


def render(style: Dict[str, Any], edit: Dict[str, Any], out_dir: Path, *, export: Export = None,
           workers: Optional[int] = None, progress=None) -> Dict[str, Any]:
    """progress(frames_done) is called as frames reach the encoder."""
    out_dir = Path(out_dir)
    work = out_dir / "work"
    work.mkdir(parents=True, exist_ok=True)
    plan = Plan(style, edit, export=export)
    name = edit["name"]
    vid = work / f"{name}_video.mp4"
    total = render_video(plan, vid, workers=workers, progress=progress)
    wav = work / f"{name}_mix.wav"
    loud = render_audio(plan, total, wav, work)
    out = out_dir / f"{name}.mp4"
    mux(vid, wav, out, total)
    log = {"out": str(out), "total": total, "frames": plan.timeline.total_frames, "export": plan.export_name,
           "size": [plan.W, plan.H], "fps": plan.fps, "shots": plan.log, "audio": loud}
    (work / f"{name}_log.json").write_text(json.dumps(log, indent=1))
    return log


# --------------------------------------------------------------------------- alpha clips

def _encode_alpha(plan: Plan, tasks, path: Path, workers: Optional[int]) -> None:
    enc = subprocess.Popen(
        [FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{plan.W}x{plan.H}",
         "-r", str(plan.fps), "-i", "-", "-c:v", "png", "-pix_fmt", "rgba", str(path)], stdin=subprocess.PIPE)
    _pipe(tasks, enc, (plan.W, plan.H, plan.S, plan.elements, True), workers or max(2, (os.cpu_count() or 4) // 2))
    enc.stdin.close()
    if enc.wait():
        raise RuntimeError("alpha encoder failed")


def render_alpha_clips(style: Dict[str, Any], edit: Dict[str, Any], out_dir: Path, *, export: Export = None,
                       workers: Optional[int] = None, only: Optional[List[int]] = None,
                       ff: bool = True, plan: Optional[Plan] = None) -> List[Dict[str, Any]]:
    """Each overlay alone, full frame on transparency, as MOV (PNG codec, RGBA); with ff, one clip per
    shot that carries a fast-forward badge. Rows give each clip's first frame and frame count on the
    timeline; a sidecar JSON keeps them."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    plan = plan or Plan(style, edit, export=export)
    tl, fps = plan.timeline, plan.fps
    rows = []
    for i, o in enumerate(plan.overlays):
        if only is not None and i not in only:
            continue
        f0 = max(0, math.floor(o["at"] * fps))
        f1 = min(tl.total_frames, math.ceil(o["until"] * fps))
        if f1 <= f0:
            continue
        path = out_dir / f"{edit['name']}_ov{i:02d}_{edit['overlays'][i]['preset']}.mov"
        _encode_alpha(plan, ((None, plan.overlay_draws(f / fps, only=i), 0.0, 0.0) for f in range(f0, f1)), path,
                      workers)
        rows.append({"kind": "overlay", "overlay": i, "preset": edit["overlays"][i]["preset"], "path": str(path),
                     "in_f": f0, "frames": f1 - f0})
    if ff and only is None:
        for shot in tl.shots:
            draw = plan.ff_draw(shot.spec)
            if draw is None:
                continue
            draws = [[draw] if tl.fast_forward(shot, i) else [] for i in range(shot.frames)]
            path = out_dir / f"{edit['name']}_shot{shot.index:02d}_ff.mov"
            _encode_alpha(plan, ((None, d, 0.0, 0.0) for d in draws), path, workers)
            rows.append({"kind": "ff", "shot": shot.index, "preset": "ff", "path": str(path), "in_f": shot.start,
                         "frames": shot.frames})
    (out_dir / f"{edit['name']}_alpha.json").write_text(json.dumps({"fps": fps, "size": [plan.W, plan.H],
                                                                    "clips": rows}, indent=1))
    return rows
