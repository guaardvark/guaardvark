"""Camera timing for the single-pass renderer. Frame numbers precede interpolation."""
from pathlib import Path

FORWARD = ("pull_back", "pan_left", "pan_right", "crane_up", "crane_down")


def apply_time(project):
    from backend.services import long_shot as shot
    layout, plan = project["layout"], project["plan"]
    step, fps = layout["frames_per_segment"] - 1, layout["fps"]
    positions = [0]
    for seg in plan["segments"]:
        gap = seg.get("frames", step)
        if type(gap) is not int or gap % 4 or not max(12, step // 2) <= gap <= step:
            raise shot.LongShotError("Stretch length must be half to one full segment, in groups of four frames")
        shot.check_turn(seg.get("turn"), gap / fps)
        positions.append(positions[-1] + gap)
    if positions[-1] / fps < shot.MIN_DURATION_S:
        raise shot.LongShotError(f"A take must last at least {shot.MIN_DURATION_S:g} seconds")
    for key, frame in zip(plan["keyframes"], positions):
        key["t"] = frame / fps
    layout["keyframe_times"] = [v / fps for v in positions]
    project["duration_s"] = positions[-1] / fps
    layout.update(total_frames=positions[-1] + 1, total_s=round((positions[-1] + 1) / fps, 2))


def edit(project, row, stale_kf, stale_seg):
    from backend.services import long_shot as shot
    plan, settings = project["plan"], project["settings"]
    i = int(row["index"])
    seg = plan["segments"][i]
    if settings.get("engine", "single_pass") != "single_pass" or not shot._one_prompt(settings):
        raise shot.LongShotError("Camera timing requires one prompt in a single pass")
    if "frames" in row:
        if type(row["frames"]) is int and row["frames"] == project["layout"]["frames_per_segment"] - 1:
            seg.pop("frames", None)
        else:
            seg["frames"] = row["frames"]
    move = plan["move"]
    target = i if move == "push_in" else i + 1
    key = plan["keyframes"][target]
    direction = row.get("direction", seg.get("direction", move))
    ease = row.get("ease", seg.get("ease", "linear"))
    if direction != move and (move not in FORWARD or direction not in FORWARD):
        raise shot.LongShotError("Incompatible camera direction")
    if ease not in ("linear", "in", "out"):
        raise shot.LongShotError("Unknown easing")
    if direction != move or ease != "linear":
        if key["source"] != "nest" or move not in (*FORWARD, "push_in") or seg.get("turn"):
            raise shot.LongShotError("Direction and easing need a generated camera move without a quick turn")
    if direction != seg.get("direction", move):
        stale_kf.add(target)
        key["status"] = "stale"
    for field, value, default in (("direction", direction, move), ("ease", ease, "linear")):
        if value == default:
            seg.pop(field, None)
        else:
            seg[field] = value
    stale_seg.update(range(len(plan["segments"])))


def custom(plan):
    return any(any(k in s for k in ("frames", "direction", "ease")) for s in plan["segments"])


def prepare(project, prompts, folder: Path):
    """Build aligned conditioning frames. Geometry comes from the same builder as the stills."""
    from backend.services import long_shot as shot
    from backend.services.video_model_registry import model_capabilities
    from PIL import Image
    import numpy as np

    plan, layout, settings = project["plan"], project["layout"], project["settings"]
    caps = model_capabilities(settings["segment_model"])["long_take"]
    limit = int(caps.get("max_pin_gap") or layout["frames_per_segment"] - 1)
    keys = plan["keyframes"]
    paths, texts, frames = [keys[0]["path"]], [], [0]
    folder.mkdir(parents=True, exist_ok=True)
    for i, seg in enumerate(plan["segments"]):
        a, b = keys[i:i + 2]
        move = seg.get("direction", plan["move"])
        gap = seg.get("frames", layout["frames_per_segment"] - 1)
        start = frames[-1]
        ease = seg.get("ease", "linear")
        built = (a if move == "push_in" else b)["source"] == "nest"
        if built and not seg.get("turn") and move in (*FORWARD, "push_in") and (gap > limit or ease != "linear"):
            pair = [a["path"], b["path"]]
            if move in shot.SHIFT_DIRECTIONS:
                with Image.open(pair[0]) as first, Image.open(pair[1]) as second:
                    if first.size != second.size:
                        raise shot.LongShotError("Camera keyframes must have matching dimensions")
                    w, h = first.size
                dx, dy = shot.SHIFT_DIRECTIONS[move]
                step = shot.shift_step(settings, move)
                matrix = np.float64([[1, 0, -dx * w * step], [0, 1, -dy * h * step]])
            else:
                matrices = shot.built_nest_transforms(pair, shot.KEYFRAME_BUILDERS[move],
                    settings.get("nest_zoom") or shot.DEFAULT_NEST_ZOOM, settings.get("nest_anchor") or (0.5, 0.5))
                if not matrices:
                    raise shot.LongShotError("Camera keyframes must have matching dimensions")
                matrix = matrices[0]
            stride = (limit // 4) * 4
            parts = max(2, (gap + stride - 1) // stride)
            for j in range(1, parts):
                at = round(gap * j / parts / 4) * 4
                fraction = at / gap
                if ease == "in":
                    fraction **= 2
                elif ease == "out":
                    fraction = 1 - (1 - fraction) ** 2
                paths.append(shot.halfway_keyframe(*pair, matrix, str(folder / f"leg{i}_{j}.png"), fraction=fraction))
                frames.append(start + at)
                texts.append(prompts[i])
        paths.append(b["path"])
        frames.append(start + gap)
        texts.append(prompts[i])
    return paths, texts, frames


def fork(pid, body):
    """Make an independent range or continuation draft. Never dispatch a render."""
    from copy import deepcopy
    from tempfile import TemporaryDirectory
    import shutil
    from backend.services import long_shot as shot

    source = shot.current(pid)
    if source["status"] == "running" or not source.get("plan"):
        raise shot.LongShotError("Wait for the current plan to finish")
    settings = source["settings"]
    if body.get("mode") == "continue":
        if source.get("final_stale") or not source.get("final_path") or not Path(source["final_path"]).is_file():
            raise shot.LongShotError("A current render is needed to continue")
        if not isinstance(body.get("brief"), str) or not isinstance(body.get("duration_s"), (int, float)):
            raise shot.LongShotError("Include a brief and duration")
        with TemporaryDirectory() as folder:
            still = shot._last_frames(source["final_path"], 1, Path(folder), "start")[0]
            return shot.create(body["brief"], body["duration_s"], style=source["plan"].get("look"),
                               start_image=still, settings=settings)
    if body.get("mode") != "range" or not shot._one_prompt(settings):
        raise shot.LongShotError("Select a range in a single-pass take")
    start, end = body.get("start"), body.get("end")
    plan = deepcopy(source["plan"])
    if type(start) is not int or type(end) is not int or not 0 <= start < end < len(plan["keyframes"]):
        raise shot.LongShotError("Select a start and a later end keyframe")
    plan["keyframes"] = plan["keyframes"][start:end + 1]
    plan["segments"] = plan["segments"][start:end]
    if any(k["status"] != "done" or not k["path"] or not Path(k["path"]).is_file() for k in plan["keyframes"]):
        raise shot.LongShotError("Make the pictures in this range first")
    for i, seg in enumerate(plan["segments"]):
        seg.update(index=i, status="pending", path=None, error=None, render_s=None)
    # A text written as a whole covers the source's every stretch; the range is told only its own notes.
    shot._set_motion_from_notes(plan)
    layout = shot.layout_for_segments(end - start, settings["segment_model"])
    apply_time({"plan": plan, "layout": layout})
    draft = shot.create(source["brief"], (end - start) * layout["segment_s"], style=source.get("style"), settings=settings)
    base = shot.project_dir(draft["id"])
    try:
        for i, key in enumerate(plan["keyframes"]):
            src = Path(key["path"])
            dst = base / "keyframes" / f"range_{i}{src.suffix}"
            shutil.copyfile(src, dst)
            key.update(index=i, path=str(dst))
            if key["source"] in shot.BUILT_SOURCES and shot._built_from(plan, i) is None:
                key["source"] = "file"
        title = f"{source.get('title') or source['brief'][:48]} · {start + 1}–{end + 1}"
        plan["title"] = title
        draft.update(title=title, plan=plan, layout=layout, duration_s=plan["keyframes"][-1]["t"],
                     status="keyframes_ready")
        return shot.save(draft)
    except Exception:
        shutil.rmtree(base, ignore_errors=True)
        raise
