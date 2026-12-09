"""Bridge clip: the footage between the end of one video and the start of another.

The last frames of clip A are pinned at the start of one new clip and the
first frames of clip B at its end; the video model fills the frames between,
so the motion A ends with carries into the bridge and arrives at B's. The
result is the bridge on its own and A + bridge + B as one video.

A bridge is a folder under the output directory (clip_bridges/<id>/bridge.json).
It uses the long take's video model, renderer and jump measurement
(backend/services/long_shot.py); what a bridge is offered at, and what each
size was measured at, is recorded on that model's ``long_take.bridge`` entry.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.services import long_shot

logger = logging.getLogger(__name__)

MODEL = long_shot.SEGMENT_MODEL
SIZES = long_shot.SIZES
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".m4v"}
HEARTBEAT_S = long_shot.HEARTBEAT_S
HEARTBEAT_DEAD_S = long_shot.HEARTBEAT_DEAD_S
# A queued bridge waits behind whatever the worker is rendering; it is given
# up on only after the longest render the worker can be busy with.
QUEUE_TTL_S = 12 * 3600
DEFAULT_SEED = 1234


class BridgeError(RuntimeError):
    """A bridge that cannot be made as asked; the message is shown as is."""


class BridgeStopped(BridgeError):
    pass


def spec() -> Dict[str, Any]:
    """The model's bridge record: clip length, pinned frames, offered sizes."""
    from backend.services.video_model_registry import model_capabilities
    found = (model_capabilities(MODEL).get("long_take") or {}).get("bridge")
    if not found:
        raise BridgeError("this video model has no bridge settings recorded")
    return found


def canvases() -> Dict[str, Dict[str, List[int]]]:
    """{ratio: {size: [w, h]}} for every size a bridge is offered at."""
    return {ratio: {size: list(wh) for size, wh in sizes.items()} for ratio, sizes in spec()["canvases"].items()}


def root_dir() -> Path:
    from backend.config import OUTPUT_DIR
    root = Path(OUTPUT_DIR) / "clip_bridges"
    root.mkdir(parents=True, exist_ok=True)
    return root


def bridge_dir(bridge_id: str) -> Path:
    if not (bridge_id.startswith("br_") and bridge_id[3:].isalnum()):
        raise BridgeError("unknown bridge")
    return root_dir() / bridge_id


def load(bridge_id: str) -> Dict[str, Any]:
    try:
        return json.loads((bridge_dir(bridge_id) / "bridge.json").read_text())
    except (OSError, ValueError):
        raise BridgeError("unknown bridge") from None


def save(b: Dict[str, Any]) -> Dict[str, Any]:
    path = bridge_dir(b["id"]) / "bridge.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(b, indent=2))
    os.replace(tmp, path)
    return b


def list_bridges(limit: int = 30) -> List[Dict[str, Any]]:
    found = []
    for d in root_dir().iterdir():
        try:
            found.append(current(d.name))
        except BridgeError:
            continue
    return sorted(found, key=lambda b: b.get("created_at") or 0, reverse=True)[:limit]


def probe(path: str) -> Dict[str, Any]:
    """Size, length and frame rate of a video's picture."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height,avg_frame_rate:stream_side_data=rotation:format=duration", "-of", "json", path],
            capture_output=True, text=True, timeout=30)
        info = json.loads(out.stdout or "{}")
        stream = info["streams"][0]
        width, height = int(stream["width"]), int(stream["height"])
        rotation = next((int(float(s["rotation"])) for s in stream.get("side_data_list") or [] if "rotation" in s), 0)
        if abs(rotation) in (90, 270):
            width, height = height, width
        num, den = (stream.get("avg_frame_rate") or "0/1").split("/")
        return {"width": width, "height": height, "duration_s": round(float(info["format"]["duration"]), 3),
                "fps": round(float(num) / float(den), 3) if float(den) else 0.0}
    except (OSError, subprocess.SubprocessError, KeyError, IndexError, ValueError, ZeroDivisionError):
        raise BridgeError(f"{Path(path).name} could not be read as a video") from None


def shape_of(width: int, height: int) -> str:
    """The offered shape nearest a picture's own."""
    def ratio(name: str) -> float:
        w, h = name.split(":")
        return float(w) / float(h)
    return min(canvases(), key=lambda name: abs(ratio(name) - width / height))


def estimate(width: int, height: int, speed: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Wall-clock estimate for one bridge at this size, from the bridges the
    model records as rendered: the nearest one, in proportion to the pixels."""
    wanted = long_shot._speed_profile(MODEL, speed or long_shot.default_settings()["speed_profile"]) or "standard"
    timed = [m for m in spec().get("measured") or [] if m.get("speed_profile") == wanted]
    if not timed:
        return None
    near = min(timed, key=lambda m: ((m["width"], m["height"]) != (width, height), abs(m["width"] * m["height"] - width * height)))
    return {"seconds": int(round(near["seconds"] * width * height / (near["width"] * near["height"]))),
            "measured": (near["width"], near["height"]) == (width, height), "speed_profile": wanted}


def choices() -> Dict[str, Any]:
    """What the form offers: sizes by shape with an estimate each, and how
    much of each clip the bridge holds on to."""
    s = spec()
    sizes = {ratio: {size: {"width": wh[0], "height": wh[1], "estimate": estimate(wh[0], wh[1])}
                     for size, wh in by_size.items()} for ratio, by_size in canvases().items()}
    fps = int(s.get("fps") or 16)
    return {"sizes": sizes, "fps": fps, "frames": s["frames"], "seconds": round(s["frames"] / fps, 1),
            "lead_frames": s["lead_frames"], "tail_frames": s["tail_frames"],
            "min_clip_s": round(max(s["lead_frames"], s["tail_frames"]) / fps, 2)}


def _clip(path: str, name: Optional[str], document_id: Optional[int], cut: Optional[float], which: str) -> Dict[str, Any]:
    if Path(path).suffix.lower() not in VIDEO_EXT:
        raise BridgeError(f"{Path(path).name} is not a video")
    facts = probe(path)
    if cut is not None:
        cut = float(cut)
        if not 0 <= cut <= facts["duration_s"]:
            raise BridgeError(f"clip {which.upper()} is {facts['duration_s']} seconds long; {cut} is outside it")
    return {"path": str(path), "name": name or Path(path).name, "document_id": document_id, "cut_s": cut, **facts}


def create(clip_a: str, clip_b: str, *, prompt: Optional[str] = None, size: Optional[str] = None,
           a_end: Optional[float] = None, b_start: Optional[float] = None, seed: Optional[int] = None,
           names: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Record a bridge from the end of ``clip_a`` (or ``a_end`` seconds into
    it) to the start of ``clip_b`` (or ``b_start`` seconds into it). The
    bridge takes clip A's shape; ``size`` is one the shape is offered at."""
    names = names or {}
    a = _clip(clip_a, names.get("a_name"), names.get("a_document_id"), a_end, "a")
    b = _clip(clip_b, names.get("b_name"), names.get("b_document_id"), b_start, "b")
    ratio = shape_of(a["width"], a["height"])
    offered = canvases()[ratio]
    if size is None:
        size = next(name for name in reversed(SIZES) if name in offered)
    if size not in offered:
        raise BridgeError(f"a {ratio} bridge is offered at {', '.join(offered)} size; {size} was asked for")
    width, height = offered[size]
    s = spec()
    bridge = {
        "id": f"br_{uuid.uuid4().hex[:12]}", "created_at": time.time(), "status": "queued", "run": None,
        "task_id": None, "error": None, "a": a, "b": b, "prompt": (prompt or "").strip(), "ratio": ratio,
        "size": size, "width": width, "height": height, "fps": int(s.get("fps") or 16), "frames": s["frames"],
        "lead_frames": s["lead_frames"], "tail_frames": s["tail_frames"],
        "speed_profile": long_shot.default_settings()["speed_profile"],
        "seed": int(seed) if seed is not None else DEFAULT_SEED,
        "estimate": estimate(width, height), "bridge_path": None, "joined_path": None, "report": None,
    }
    return save(bridge)


# One run holds a bridge at a time, named by ``run``. The worker writes a
# heartbeat beside the record while it works; Stop and a silent heartbeat both
# clear ``run``, after which that worker writes nothing more.

_phases: Dict[str, str] = {}


def _beat_path(bridge_id: str) -> Path:
    return bridge_dir(bridge_id) / "run.json"


def heartbeat(b: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if b.get("status") != "running":
        return None
    try:
        beat = json.loads(_beat_path(b["id"]).read_text())
    except (OSError, ValueError):
        return None
    return beat if beat.get("run") == b.get("run") else None


def _owns(b: Dict[str, Any]) -> bool:
    try:
        disk = load(b["id"])
    except BridgeError:
        return False
    return disk.get("status") == "running" and disk.get("run") == b.get("run")


def _stop_render(bridge_id: str) -> None:
    try:
        from backend.services.comfyui_prompt_owner import job_owner
        from backend.services.comfyui_video_generator import get_video_generator
        get_video_generator().interrupt(owner=job_owner("long_shot", bridge_id))
    except Exception as e:  # noqa: BLE001 — the bridge is released either way
        logger.warning("bridge %s: could not stop its render: %s", bridge_id, e)


def current(bridge_id: str) -> Dict[str, Any]:
    """The bridge, with a run whose worker is gone marked failed."""
    b = load(bridge_id)
    if b.get("status") not in ("queued", "running"):
        return b
    beat = heartbeat(b)
    if beat:
        lost = time.time() - float(beat.get("at") or 0) > HEARTBEAT_DEAD_S
    else:
        lost = time.time() - float(b.get("run") or b.get("created_at") or 0) > QUEUE_TTL_S
    if lost:
        _stop_render(bridge_id)
        b.update(status="failed", run=None, error="The render stopped without finishing: the worker running it went away. Start it again.")
        save(b)
    return b


def start(bridge_id: str) -> Dict[str, Any]:
    """Queue the bridge's render; a bridge that is already running is refused."""
    from backend.celery_app import celery
    b = current(bridge_id)
    if b.get("status") == "running":
        raise BridgeError("this bridge is already rendering")
    task_id = uuid.uuid4().hex
    b.update(status="running", run=time.time(), task_id=task_id, error=None)
    save(b)
    try:
        celery.send_task("long_shot.bridge", args=[bridge_id], task_id=task_id)
    except Exception as e:  # noqa: BLE001 — the claim must not outlive a failed dispatch
        b.update(status="failed", run=None, error=f"could not start the render: {e}")
        save(b)
        raise BridgeError(b["error"]) from e
    return b


def stop(bridge_id: str) -> Dict[str, Any]:
    b = load(bridge_id)
    if b.get("status") != "running":
        return b
    if b.get("task_id"):
        try:
            from backend.celery_app import celery
            celery.control.revoke(b["task_id"])
        except Exception as e:  # noqa: BLE001 — the claim is cleared either way
            logger.warning("bridge %s: could not revoke task %s: %s", bridge_id, b["task_id"], e)
    b.update(status="stopped", run=None, error=None)
    save(b)
    _stop_render(bridge_id)
    return b


def delete(bridge_id: str) -> None:
    """Delete the bridge's folder. Videos already filed in the library stay."""
    b = current(bridge_id)
    if b.get("status") == "running":
        raise BridgeError("this bridge is rendering; stop it first")
    shutil.rmtree(bridge_dir(bridge_id))


def _ffmpeg(args: List[str]) -> None:
    done = subprocess.run(["ffmpeg", "-v", "error", "-y", *args], capture_output=True, text=True)
    if done.returncode != 0:
        raise BridgeError(f"ffmpeg failed: {(done.stderr or '').strip()[-300:]}")


def _frame_count(path: str) -> int:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
                          "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", path],
                         capture_output=True, text=True, timeout=120)
    try:
        return int(out.stdout.strip().split(",")[0])
    except ValueError:
        raise BridgeError(f"{Path(path).name} could not be read as a video") from None


def _conform(clip: Dict[str, Any], dst: Path, b: Dict[str, Any], which: str) -> int:
    """Write the part of a clip the bridge joins to, at the bridge's size and
    frame rate; returns its frame count."""
    w, h = b["width"], b["height"]
    cut = clip.get("cut_s")
    window = [] if cut is None else (["-to", str(cut)] if which == "a" else ["-ss", str(cut)])
    _ffmpeg([*window, "-i", clip["path"], "-an", "-vf",
             f"fps={b['fps']},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
             "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", str(dst)])
    return _frame_count(str(dst))


def _stills(video: Path, first: int, count: int, out: Path, prefix: str) -> List[str]:
    """``count`` frames of a video from frame ``first``, as pictures. The
    renderer files pinned pictures by file name alone, so ``prefix`` keeps
    the two clips' frames, and other bridges' frames, apart."""
    out.mkdir(parents=True, exist_ok=True)
    _ffmpeg(["-i", str(video), "-vf", f"select='between(n\\,{first}\\,{first + count - 1})'", "-vsync", "0",
             str(out / f"{prefix}_%03d.png")])
    found = sorted(str(p) for p in out.glob("*.png"))
    if len(found) != count:
        raise BridgeError(f"{video.name}: {len(found)} of {count} frames could be read")
    return found


ENCODE = ["-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p"]


def join(b: Dict[str, Any], a_mp4: Path, b_mp4: Path, bridge_path: Path, joined_path: Path, a_frames: int) -> List[int]:
    """Write clip A, the bridge, then clip B as one video; returns the frames
    where the bridge's own footage begins, where it reaches the frames pinned
    from clip B, and where clip B carries on alone. Over each pinned stretch
    the picture fades from one source to the other, since the model's copy of
    a pinned frame is close to the clip's frame but not the same picture: cut
    straight from the bridge's last frame to clip B, the change there was
    2.0-2.9x the motion around it; faded, 0.9-1.4x (five bridges, 480x832 to
    1280x736, 2026-12-09)."""
    lead, tail, frames, fps = b["lead_frames"], b["tail_frames"], b["frames"], b["fps"]

    def fade(length: int) -> str:
        return f"blend=all_expr='A*(1-(N+1)/{length + 1})+B*(N+1)/{length + 1}'"

    head = a_frames - lead
    _ffmpeg(["-i", str(a_mp4), "-i", str(bridge_path), "-i", str(b_mp4), "-filter_complex",
             f"[0:v]split[a0][a1];[1:v]split=3[m0][m1][m2];[2:v]split[b0][b1];"
             f"[a0]trim=end_frame={head},setpts=PTS-STARTPTS[a];"
             f"[a1]trim=start_frame={head},setpts=PTS-STARTPTS[ax];"
             f"[m0]trim=end_frame={lead},setpts=PTS-STARTPTS[mh];"
             f"[m1]trim=start_frame={lead}:end_frame={frames - tail},setpts=PTS-STARTPTS[m];"
             f"[m2]trim=start_frame={frames - tail},setpts=PTS-STARTPTS[mt];"
             f"[b0]trim=end_frame={tail},setpts=PTS-STARTPTS[bx];"
             f"[b1]trim=start_frame={tail},setpts=PTS-STARTPTS[bb];"
             f"[ax][mh]{fade(lead)}[x1];[mt][bx]{fade(tail)}[x2];"
             f"[a][x1][m][x2][bb]concat=n=5:v=1:a=0,fps={fps}[v]", "-map", "[v]", *ENCODE, str(joined_path)])
    return [head + lead, head + frames - tail, head + frames]


def default_prompt(first: str, last: str) -> str:
    """What to ask for when nothing was typed: the two pictures the bridge
    joins, described, as one continuous shot."""
    a, z = long_shot._caption(first), long_shot._caption(last)
    if a and z:
        return f"One continuous shot with smooth, steady motion. It begins on: {a} It arrives at: {z}"
    return "One continuous shot with smooth, steady motion from the first picture to the last."


def run(bridge_id: str) -> Dict[str, Any]:
    """Render the bridge and the joined video. Called by the worker that
    holds the run ``start`` recorded."""
    b = load(bridge_id)
    if b.get("status") != "running":
        return b
    folder, token = bridge_dir(bridge_id), b.get("run")
    done = threading.Event()
    _phases[bridge_id] = "preparing"

    def beat():
        while True:
            try:
                tmp = _beat_path(bridge_id).with_suffix(".json.tmp")
                tmp.write_text(json.dumps({"run": token, "at": time.time(), "phase": _phases.get(bridge_id)}))
                os.replace(tmp, _beat_path(bridge_id))
            except OSError as e:
                logger.debug("bridge %s: heartbeat not written: %s", bridge_id, e)
            if done.wait(HEARTBEAT_S):
                return

    thread = threading.Thread(target=beat, name=f"bridge-beat-{bridge_id}", daemon=True)
    thread.start()
    try:
        result = _render(b, folder)
        if _owns(b):
            b.update(result, status="done", run=None, error=None)
            save(b)
    except (BridgeStopped, long_shot.LongShotStopped):
        logger.info("bridge %s: stopped", bridge_id)
    except Exception as e:  # noqa: BLE001 — the failure is shown on the bridge
        logger.exception("bridge %s failed", bridge_id)
        if _owns(b):
            b.update(status="failed", run=None, error=str(e))
            save(b)
    finally:
        done.set()
        thread.join(timeout=2)
        _phases.pop(bridge_id, None)
    return load(bridge_id)


def _render(b: Dict[str, Any], folder: Path) -> Dict[str, Any]:
    bid, lead, tail, frames = b["id"], b["lead_frames"], b["tail_frames"], b["frames"]

    def phase(name: str) -> None:
        _phases[bid] = name

    def stopped() -> bool:
        return not _owns(b)

    work = folder / "work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    a_mp4, b_mp4 = work / "a.mp4", work / "b.mp4"
    a_frames, b_frames = _conform(b["a"], a_mp4, b, "a"), _conform(b["b"], b_mp4, b, "b")
    fps = b["fps"]
    if a_frames < lead:
        raise BridgeError(f"clip A needs at least {lead / fps:.1f} seconds before the bridge; it has {a_frames / fps:.1f}")
    if b_frames < tail:
        raise BridgeError(f"clip B needs at least {tail / fps:.1f} seconds after the bridge; it has {b_frames / fps:.1f}")
    stamp = f"{bid}_{int(time.time())}"
    a_pins = _stills(a_mp4, a_frames - lead, lead, work / "a_pins", f"{stamp}_a")
    b_pins = _stills(b_mp4, 0, tail, work / "b_pins", f"{stamp}_b")
    pinned = [{"path": p, "frame": i} for i, p in enumerate(a_pins)]
    pinned += [{"path": p, "frame": frames - tail + i} for i, p in enumerate(b_pins)]

    prompt = b.get("prompt")
    if not prompt:
        phase("describing")
        prompt = default_prompt(a_pins[-1], b_pins[0])
    if stopped():
        raise BridgeStopped("stopped")

    started = time.time()
    clip = long_shot._render_clip(
        model=MODEL, prompt=prompt, frames=frames, pinned=pinned,
        settings={"width": b["width"], "height": b["height"], "fps": fps, "speed_profile": b.get("speed_profile")},
        seed=int(b.get("seed") or DEFAULT_SEED), out_dir=folder / "render", owner=bid, label="bridge",
        interpolation=1, on_phase=phase, should_stop=stopped)
    render_s = round(time.time() - started, 1)

    phase("joining")
    bridge_path, joined_path = folder / f"bridge_{bid[3:]}.mp4", folder / f"bridged_{bid[3:]}.mp4"
    _ffmpeg(["-i", clip, "-an", "-vf", f"fps={fps},scale={b['width']}:{b['height']}", *ENCODE, str(bridge_path)])
    marks = join(b, a_mp4, b_mp4, bridge_path, joined_path, a_frames)

    phase("measuring")
    report = long_shot.continuity_report(str(joined_path), marks)
    shutil.rmtree(work, ignore_errors=True)
    if stopped():
        raise BridgeStopped("stopped")
    result = {"prompt_used": prompt, "render_s": render_s, "bridge_path": str(bridge_path),
              "joined_path": str(joined_path), "report": report, "marks": marks,
              "bridge_starts_s": round(a_frames / fps, 2), "documents": {}}
    for key, path, label in (("joined", joined_path, "joined"), ("bridge", bridge_path, "bridge")):
        try:
            from backend.services.output_registration import register_file
            doc = register_file(physical_path=str(path), folder_name="Videos", subfolder_name="Bridges",
                                filename=path.name, file_type=".mp4",
                                file_metadata={"tool": "clip_bridge", "bridge_id": bid, "part": label,
                                               "clip_a": b["a"]["name"], "clip_b": b["b"]["name"], "prompt": prompt})
            if doc is not None:
                result["documents"][key] = doc.id
        except Exception as e:  # noqa: BLE001 — the files exist either way
            logger.warning("bridge %s: %s video not filed in the library: %s", bid, label, e)
    return result
