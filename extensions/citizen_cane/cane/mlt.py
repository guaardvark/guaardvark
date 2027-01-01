"""Editable Shotcut project: a style plus an edit becomes MLT XML that Shotcut opens and melt renders.

Track layout, bottom to top:
- background: black, as Shotcut keeps it;
- V1: one producer per shot (timewarp for a speed change; in/out only on the playlist entry, since
  melt adds a producer's own in to the entry's), with a "Size, Position & Rotate" (affine)
  filter whose rect keyframes are the punch-in, eased "$=" (smooth tight, which on two keys is
  smoothstep), then an unsharp mask for the upscale;
- V2..: the lettering as full-frame RGBA clips (render_alpha_clips), packed onto as few tracks as fit;
- a flash track: white color clips at the flash levels;
- A1: the music bed; A2..: stings, each with its gain.

Shots with a camera shake carry one rect key per frame, so the shake lands exactly. Producers use
mlt_service avformat: under avformat-novalidate melt 7.41 drew neither the RGBA lettering clips nor
most shots, and with V1's blend disabled it dropped every track above V1 (both checked 2026-11-09).
melt and Shotcut run as their own programs; nothing here links them.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import render as R
from .moves import motion
from .style import ASSETS_DIR
from .timeline import Export

SHOTCUT_TITLE = "Shotcut version 26.09.27"
# Two eased keys stay editable in Shotcut; when they miss the exact crop by more than this
# (a crop held against the source edge, a pan and zoom together), every frame gets a key.
PAIR_TOLERANCE_PX = 1.0


def _prop(el: ET.Element, name: str, value: Any) -> None:
    ET.SubElement(el, "property", name=name).text = str(value)


def _rect(box, sw: int, sh: int, W: int) -> Tuple[float, float, float, float]:
    """Output rect that shows source box (x0, y0, x1, y1) full frame."""
    f = W / (box[2] - box[0])
    return (-box[0] * f, -box[1] * f, sw * f, sh * f)


def _fmt(r) -> str:
    return " ".join(f"{v:.3f}" for v in r) + " 1"


def _pack(clips: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """Greedy interval packing: as few tracks as hold every clip without overlap, in start order."""
    tracks: List[List[Dict[str, Any]]] = []
    for c in sorted(clips, key=lambda c: (c["in_f"], c.get("overlay", -1))):
        for t in tracks:
            if t[-1]["in_f"] + t[-1]["frames"] <= c["in_f"]:
                t.append(c)
                break
        else:
            tracks.append([c])
    return tracks


def _playlist(root: ET.Element, pid: str, name: str, video: bool, items: List[Tuple[Optional[str], int, int]]):
    """items: (producer id or None for a gap, in, frames)."""
    pl = ET.SubElement(root, "playlist", id=pid)
    _prop(pl, "shotcut:video" if video else "shotcut:audio", 1)
    _prop(pl, "shotcut:name", name)
    for prod, i, n in items:
        if prod is None:
            ET.SubElement(pl, "blank", length=str(n))
        else:
            ET.SubElement(pl, "entry", producer=prod, **{"in": str(i), "out": str(i + n - 1)})
    return pl


def _timeline(items: List[Tuple[str, int, int, int]]) -> List[Tuple[Optional[str], int, int]]:
    """(producer, timeline start, in, frames) sorted -> playlist items with gaps."""
    out, cur = [], 0
    for prod, start, i, n in sorted(items, key=lambda x: x[1]):
        if start > cur:
            out.append((None, 0, start - cur))
        out.append((prod, i, n))
        cur = start + n
    return out


def write_project(style: Dict[str, Any], edit: Dict[str, Any], out_path: Path, alpha_rows: List[Dict[str, Any]], *,
                  export: Export = None, master_gain_db: float = 0.0,
                  plan: Optional[R.Plan] = None) -> Dict[str, Any]:
    plan = plan or R.Plan(style, edit, export=export)
    tl = plan.timeline
    W, H, fps = plan.W, plan.H, plan.fps
    gx = plan.gx
    root = ET.Element("mlt", LC_NUMERIC="C", version="7.41.0", title=edit["name"], producer="main_bin")
    ET.SubElement(root, "profile", description=f"{W}x{H} {fps}p", width=str(W), height=str(H), progressive="1",
                  sample_aspect_num="1", sample_aspect_den="1", display_aspect_num=str(W),
                  display_aspect_den=str(H), frame_rate_num=str(fps), frame_rate_den="1", colorspace="709")
    bin_ = ET.SubElement(root, "playlist", id="main_bin", title=SHOTCUT_TITLE)
    _prop(bin_, "shotcut:projectAudioChannels", 2)
    _prop(bin_, "xml_retain", 1)

    total_f = tl.total_frames
    bg = ET.SubElement(root, "producer", id="black", **{"in": "0", "out": str(total_f - 1)})
    for k, v in (("length", total_f), ("eof", "pause"), ("resource", "0"), ("aspect_ratio", 1),
                 ("mlt_service", "color"), ("mlt_image_format", "rgba"), ("set.test_audio", 0)):
        _prop(bg, k, v)
    _playlist(root, "background", "background", True, [("black", 0, total_f)])

    # V1: the shots, punch-in as affine keyframes.
    v1, notes = [], []
    sharpen_sigma = R.SHARPEN["sigma_1080"] * plan.S
    for shot in tl.shots:
        if shot.panels:
            raise NotImplementedError("panel layouts are not in the Shotcut writer yet")
        k, n, src = shot.index, shot.frames, shot.spec["src"]
        sw, sh = R.probe_size(src)
        speed, frm, ease_name = shot.speed, shot.src_from, shot.ease
        boxes = [tl.box(shot, i, sw, sh) for i in range(n)]
        shaken = tl.shaken(shot)
        rects = [_rect(b, sw, sh, W) for b in boxes]
        dev = 0.0
        if not shaken and ease_name in ("smoothstep", "linear"):
            op = "$=" if ease_name == "smoothstep" else "="
            keys = f"0{op}{_fmt(rects[0])};{n - 1}={_fmt(rects[-1])}"
            for i, r in enumerate(rects):  # what two eased keys miss against the exact per-frame crop
                e = motion.ease(ease_name, shot.progress(i))
                lerp = [a + (b - a) * e for a, b in zip(rects[0], rects[-1])]
                dev = max(dev, max(abs(x - y) for x, y in zip(lerp[:2], r[:2])),
                          abs((lerp[0] + lerp[2]) - (r[0] + r[2])), abs((lerp[1] + lerp[3]) - (r[1] + r[3])))
        if shaken or dev > PAIR_TOLERANCE_PX or ease_name not in ("smoothstep", "linear"):
            keys = ";".join(f"{i}={_fmt(r)}" for i, r in enumerate(rects))
        pid = f"shot{k:02d}"
        if speed != 1.0:
            src_in = int(round(frm * fps / speed))
            p = ET.SubElement(root, "producer", id=pid)
            _prop(p, "resource", f"{speed!r}:{src}")
            _prop(p, "mlt_service", "timewarp")
            _prop(p, "warp_speed", repr(speed))
            _prop(p, "warp_resource", src)
            _prop(p, "warp_pitch", 0)
        else:
            src_in = tl.frames_in(frm)
            p = ET.SubElement(root, "producer", id=pid)
            _prop(p, "resource", src)
            _prop(p, "mlt_service", "avformat")
        _prop(p, "shotcut:caption", Path(src).name)
        _prop(p, "audio_index", -1)
        # Shotcut's convention: the filter spans the clip's source range and its keys count from
        # the filter's in. (Keys are evaluated at the producer's own position; outside the range they loop.)
        rng = {"in": str(src_in), "out": str(src_in + n - 1)}
        f = ET.SubElement(p, "filter", **rng)
        for kk, vv in (("mlt_service", "affine"), ("shotcut:filter", "affineSizePosition"),
                       ("shotcut:animIn", "00:00:00.000"), ("shotcut:animOut", "00:00:00.000"),
                       ("transition.rect", keys), ("transition.fill", 1), ("transition.distort", 0),
                       ("transition.valign", "middle"), ("transition.halign", "center"),
                       ("transition.threads", 0), ("background", "color:#00000000")):
            _prop(f, kk, vv)
        if (boxes[0][2] - boxes[0][0]) < W * R.SHARPEN["below_fill"]:
            u = ET.SubElement(p, "filter", **rng)
            msize = 2 * int(round(2 * sharpen_sigma)) + 1
            for kk, vv in (("mlt_service", "avfilter.unsharp"), ("av.luma_msize_x", msize),
                           ("av.luma_msize_y", msize), ("av.luma_amount", R.SHARPEN["amount"]),
                           ("av.chroma_msize_x", msize), ("av.chroma_msize_y", msize),
                           ("av.chroma_amount", R.SHARPEN["amount"])):
                _prop(u, kk, vv)
        v1.append((pid, src_in, n))
        notes.append({"shot": k, "keys": "per-frame" if keys.count(";") > 1 else "eased pair",
                      "max_dev_px": round(dev, 2)})
    _playlist(root, "v1", "V1", True, v1)

    # V2..: lettering clips; then the flash track.
    vtracks = ["v1"]
    for j, track in enumerate(_pack(alpha_rows)):
        items = []
        for c in track:
            cid = Path(c["path"]).stem
            p = ET.SubElement(root, "producer", id=cid)
            _prop(p, "resource", c["path"])
            _prop(p, "mlt_service", "avformat")
            _prop(p, "shotcut:caption", f"{c['preset']} ({c['kind']})")
            items.append((cid, c["in_f"], 0, c["frames"]))
        tid = f"v{j + 2}"
        _playlist(root, tid, f"V{j + 2} lettering", True, _timeline(items))
        vtracks.append(tid)
    flashes = edit.get("flashes") or []
    if flashes:
        items = []
        for m, f0 in enumerate(flashes):
            start = tl.frames_in(f0)
            for lv, level in enumerate(plan.flash_levels):
                fr = []
                for i in range(start, start + len(plan.flash_levels) * fps // 30 + 2):
                    if i < total_f and abs(motion.white_flash(i / fps - f0, levels=plan.flash_levels) - level) < 1e-9:
                        fr.append(i)
                if not fr:
                    continue
                cid = f"flash{m}_{lv}"
                p = ET.SubElement(root, "producer", id=cid, **{"in": "0", "out": str(len(fr) - 1)})
                for kk, vv in (("length", len(fr)), ("resource", f"#{int(round(level * 255)):02x}ffffff"),
                               ("mlt_service", "color"), ("mlt_image_format", "rgba"),
                               ("shotcut:caption", f"flash {level}")):
                    _prop(p, kk, vv)
                items.append((cid, fr[0], 0, len(fr)))
        _playlist(root, "flash", "flash", True, _timeline(items))
        vtracks.append("flash")

    # Audio: bed and stings.
    a = gx["audio"]
    atracks = []
    ea = edit.get("audio") or {}
    if ea.get("bed"):
        b = ea["bed"]
        p = ET.SubElement(root, "producer", id="bed")
        _prop(p, "resource", b["path"])
        _prop(p, "mlt_service", "avformat")
        _prop(p, "video_index", -1)
        g = a.get("music_gain_db", 0) + master_gain_db
        fo = b.get("fade_out", a.get("fade_out_ms", 500) / 1000)
        lvl = f"0={g:.2f}"
        if b.get("fade_out_at") is not None:
            f0 = tl.frames_in(b["fade_out_at"])
            lvl += f";{f0}={g:.2f};{f0 + tl.frames_in(fo)}=-60"
        start = tl.frames_in(b.get("from") or 0)
        # As on V1: the keys count from the filter's in, which is the bed's own in-point.
        fl = ET.SubElement(p, "filter", **{"in": str(start), "out": str(start + total_f - 1)})
        _prop(fl, "mlt_service", "volume")
        _prop(fl, "level", lvl)
        _playlist(root, "a1", "A1 music", False, [("bed", start, total_f)])
        atracks.append("a1")
    st = a.get("stings") or {}
    sting_clips = []
    for m, ev in enumerate(ea.get("stings") or []):
        if tl.frames_in(ev["at"]) >= total_f:
            continue  # never heard, and an entry past the end would lengthen melt's render
        path = ASSETS_DIR / "stings" / st["set"][ev["cue"]]
        dur = R.probe_duration(path)
        n = max(1, int(dur * fps))
        cid = f"sting{m:02d}_{ev['cue']}"
        p = ET.SubElement(root, "producer", id=cid)
        _prop(p, "resource", str(path))
        _prop(p, "mlt_service", "avformat")
        _prop(p, "video_index", -1)
        fl = ET.SubElement(p, "filter")
        _prop(fl, "mlt_service", "volume")
        _prop(fl, "level", f"{ev.get('gain_db', st.get('gain_db', 0)) + master_gain_db:.2f}")
        sting_clips.append({"path": cid, "in_f": tl.frames_in(ev["at"]), "frames": n, "id": cid})
    for j, track in enumerate(_pack(sting_clips)):
        tid = f"a{j + 2}"
        _playlist(root, tid, f"A{j + 2} stings", False,
                  _timeline([(c["id"], c["in_f"], 0, min(c["frames"], total_f - c["in_f"])) for c in track]))
        atracks.append(tid)

    tractor = ET.SubElement(root, "tractor", id="tractor0", title=SHOTCUT_TITLE,
                            **{"global_feed": "1", "in": "0", "out": str(total_f - 1)})
    for kk, vv in (("shotcut", 1), ("shotcut:projectAudioChannels", 2), ("shotcut:projectFolder", 0)):
        _prop(tractor, kk, vv)
    mt = ET.SubElement(tractor, "multitrack")
    if a.get("peak_db") is not None:  # the style's sample-peak ceiling on the master, as the direct render
        lim = ET.SubElement(tractor, "filter")
        for kk, vv in (("mlt_service", "avfilter.alimiter"), ("av.limit", f"{10 ** (a['peak_db'] / 20):.4f}"),
                       ("av.attack", 2), ("av.release", 60), ("av.level", 0)):
            _prop(lim, kk, vv)
    ET.SubElement(mt, "track", producer="background")
    for t in vtracks:
        ET.SubElement(mt, "track", producer=t)
    for t in atracks:
        ET.SubElement(mt, "track", producer=t, hide="video")
    for idx in range(1, 1 + len(vtracks) + len(atracks)):
        tr = ET.SubElement(tractor, "transition")
        for kk, vv in (("a_track", 0), ("b_track", idx), ("mlt_service", "mix"), ("always_active", 1),
                       ("sum", 1)):
            _prop(tr, kk, vv)
    for idx in range(1, 1 + len(vtracks)):
        tr = ET.SubElement(tractor, "transition")
        for kk, vv in (("a_track", 0), ("b_track", idx), ("version", "0.1"), ("mlt_service", "frei0r.cairoblend"),
                       ("threads", 0), ("disable", 0)):
            _prop(tr, kk, vv)

    ET.indent(root)
    Path(out_path).write_text('<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode"))
    return {"path": str(out_path), "frames": total_f, "video_tracks": len(vtracks), "audio_tracks": len(atracks),
            "shots": notes}
