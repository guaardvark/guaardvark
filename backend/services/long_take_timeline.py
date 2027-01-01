"""Independent take drafts and camera timing before frame interpolation."""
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


def _copy_as(source, settings, mode):
    """A copy of ``source`` made the other way: "smooth" renders a clip-by-clip
    take's pictures and notes in one pass, "clips" makes any take clip by clip.
    The pictures are copied, nothing renders and the source is not changed."""
    import shutil
    from backend.services import long_shot as shot

    plan = source["plan"]
    keys, segs = plan["keyframes"], plan["segments"]
    if any(k.get("status") != "done" or not k.get("path") or not Path(k["path"]).is_file() for k in keys):
        raise shot.LongShotError("Make the pictures first")
    name = source.get("title") or source.get("brief", "")[:48] or "Untitled take"
    notes = [(seg.get("motion") or "").strip() for seg in segs]
    if mode == "clips":
        if not shot.is_clips(source):
            # A smooth take never showed the switch, so what it holds is not a choice; the copy gets the default.
            settings = {k: v for k, v in settings.items() if k != "post_rife"}
        copy = shot.create(title=f"{name} · clip by clip", pictures=[k["path"] for k in keys],
                           style=plan.get("look"), settings={**settings, "engine": "clips"})
        copy["brief"] = source.get("brief") or ""
        copy["plan"]["camera"] = plan.get("camera") or ""
        for new, old in zip(copy["plan"]["keyframes"], keys):
            new["frame"] = old.get("frame") or ""
        for new, note in zip(copy["plan"]["segments"], notes):
            new["motion"] = note
        return shot.save(copy)
    if not shot.is_clips(source):
        raise shot.LongShotError("This take is already rendered in one pass")
    if len(keys) < 2:
        raise shot.LongShotError("A smooth render needs at least two pictures")
    layout = shot.layout_for_segments(len(keys) - 1, settings["segment_model"])
    copy = shot.create(source.get("brief") or name, layout["segments"] * layout["segment_s"],
                       style=plan.get("look"), settings={**settings, "engine": "single_pass"})
    base = shot.project_dir(copy["id"])
    try:
        rows = []
        for i, key in enumerate(keys):
            dst = base / "keyframes" / f"copy_{i}{Path(key['path']).suffix}"
            shutil.copyfile(key["path"], dst)
            rows.append({"index": i, "t": round(i * layout["segment_s"], 2), "frame": key.get("frame") or "",
                         "source": "file", "path": str(dst), "status": "done", "error": None})
        title = f"{name} · smooth"
        copy.update(title=title, status="keyframes_ready", plan={
            "title": title, "move": plan.get("move") or "other", "camera": plan.get("camera") or "",
            "look": plan.get("look") or "", "notes": [], "motion": "", "motion_whole": False, "keyframes": rows,
            # The ending's note has no stretch in a single pass: it ends on the last picture.
            "segments": [{"index": i, "motion": notes[i], "path": None, "status": "pending", "error": None,
                          "seed": None, "render_s": None, "by_hand": bool(segs[i].get("by_hand"))}
                         for i in range(len(keys) - 1)]})
        return shot.save(copy)
    except Exception:
        shutil.rmtree(base, ignore_errors=True)
        raise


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


# 64 visible frames plus 8 warm-up frames at 16 fps fit one singer pass
# (81 frames). Five seconds with the same warm-up would need two passes.
SONG_PREVIEW_S = 4


def _song_preview(source, body):
    """Keep one singing picture and the matching music and vocal excerpt."""
    import shutil
    from tempfile import TemporaryDirectory
    from backend.services import long_shot as shot

    index, start = body.get("index"), body.get("start_s")
    if not shot.is_clips(source) or not shot.is_song(source):
        raise shot.LongShotError("Select a take with a song")
    line = shot.song_timeline(source)
    if type(index) is not int or not 0 <= index < len(line) or not line[index]["sing"]:
        raise shot.LongShotError("Select a singing clip")
    song = source["song"]
    lo, hi = line[index]["voice"]
    if type(start) not in (int, float) or not lo <= start <= min(hi, song["duration_s"]) - SONG_PREVIEW_S:
        raise shot.LongShotError("Keep all four seconds inside one singing clip and the song")
    plan = source["plan"]
    key, seg = plan["keyframes"][index], plan["segments"][index]
    if key.get("status") != "done" or not Path(key.get("path") or "").is_file():
        raise shot.LongShotError("Make the singing picture first")
    if not Path(song["path"]).is_file():
        raise shot.LongShotError("The song is missing")
    settings = dict(source["settings"], size="quick", lip_sync_check=True, lip_sync_max_tries=1,
                    sing_travel=False, post_rife=False)
    title = f"Preview · {start:g}–{start + SONG_PREVIEW_S:g} s · {source.get('title') or 'Song'}"

    def excerpt(path, dest):
        shot._ffmpeg(["-ss", f"{start:.6f}", "-i", str(path), "-t", str(SONG_PREVIEW_S),
                      "-map", "0:a:0", "-c:a", "pcm_s16le", str(dest)], "cutting the preview audio")
        if abs(shot._audio_seconds(str(dest)) - SONG_PREVIEW_S) > 0.001:
            raise shot.LongShotError("The preview audio ends before the selection")

    with TemporaryDirectory() as folder:
        mix, vocal = Path(folder) / "preview.wav", Path(folder) / "vocals.wav"
        excerpt(song["path"], mix)
        if song.get("vocals") and Path(song["vocals"]).is_file():
            excerpt(song["vocals"], vocal)
        draft = shot.create(title=title, pictures=[key["path"]], song=str(mix),
                            style=plan.get("look"), settings=settings)
        root = shot.project_dir(draft["id"])
        try:
            # The preview owns all its inputs, even when the source is later removed.
            if vocal.exists():
                dest = root / "song" / vocal.name
                shutil.copyfile(vocal, dest)
                draft["song"].update(vocals=str(dest), separator=song.get("separator"))
            draft["plan"]["camera"] = plan.get("camera") or ""
            draft["plan"]["keyframes"][0]["frame"] = key.get("frame") or ""
            draft["plan"]["segments"][0].update(motion=seg.get("motion") or "", seed=seg.get("seed"),
                                                by_hand=bool(seg.get("by_hand")))
            return shot.save(draft)
        except Exception:
            shutil.rmtree(root, ignore_errors=True)
            raise


def fork(pid, body):
    """Make an independent draft. Never dispatch a render."""
    from copy import deepcopy
    from tempfile import TemporaryDirectory
    import shutil
    from backend.services import long_shot as shot

    source = shot.current(pid)
    if source["status"] == "running" or not source.get("plan"):
        raise shot.LongShotError("Wait for the current plan to finish")
    # A take from before the method was recorded is a single pass.
    settings = {**source["settings"], "engine": source["settings"].get("engine") or "single_pass"}
    if body.get("mode") == "song_preview":
        return _song_preview(source, body)
    if body.get("mode") in ("smooth", "clips"):
        return _copy_as(source, settings, body["mode"])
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


# The settings a template never carries: who is cast, the seed of one render,
# and models picked for a song or a context window on the machine it was made on.
TEMPLATE_SETTINGS_LEFT_OUT = ("subject_ids", "seed", "window", "singer_model")
# Settings sized for one video model; they go when another model stands in.
TEMPLATE_MODEL_SIZED = ("width", "height", "keyframe_width", "keyframe_height", "speed_profile")


def _template_setting_keys(shot):
    return [k for k in shot.default_settings() if k not in TEMPLATE_SETTINGS_LEFT_OUT]


def template_of(take):
    """A take's reusable text and settings, as the fields of a template file:
    brief, look, length, settings, the move and camera, a line per picture and
    a note per clip. Pictures, clips, the song and the cast are left out."""
    from backend.services import long_shot as shot

    plan = take.get("plan") or {}
    keys, segs = plan.get("keyframes") or [], plan.get("segments") or []
    settings = take.get("settings") or {}
    kept = {k: settings[k] for k in _template_setting_keys(shot) if settings.get(k) is not None}
    if shot.is_song(take):
        # A singer take's model and size belong to its song.
        for key in ("segment_model", *TEMPLATE_MODEL_SIZED):
            kept.pop(key, None)
    notes = [(seg.get("motion") or "").strip() for seg in segs]
    lines = [(k.get("frame") or "").strip() or shot._known_picture_text(k) for k in keys]
    if not (take.get("brief") or "").strip() and not any(notes) and not any(lines):
        raise shot.LongShotError("This take has no text to save yet. Write a note for a clip or a line for a "
                                 "picture, then save it as a template.")
    name = take.get("title") or plan.get("title") or (take.get("brief") or "")[:48] or "Untitled take"
    who = plan.get("who")
    return {
        "name": name,
        "brief": (take.get("brief") or "").strip() or " ".join(n for n in notes if n) or name,
        "style": (plan.get("look") or take.get("style") or "").strip(),
        "duration_s": float(take.get("duration_s") or 0.0),
        "settings": kept,
        "plan": {
            "move": plan.get("move") or "other",
            "camera": plan.get("camera") or "",
            "look": plan.get("look") or "",
            "keyframes": lines,
            "motion_notes": notes,
            "carried": [i for i, k in enumerate(keys) if k.get("source") == "carry"],
            "who": who.strip() if isinstance(who, str) else "",
        },
    }


def template_settings_problem(settings):
    """Why a template's settings cannot be used, in a sentence, or None: a
    number, a switch or a text setting that holds something else, or a value
    outside what a take accepts. Asked when the file is loaded, so Create is
    not the first to say so."""
    from backend.services import long_shot as shot

    defaults = shot.default_settings()
    # Settings with no default value, and the kind each one holds.
    numbers = ("shift_step", "pin_strength_low")
    given = {k: v for k, v in (settings or {}).items() if k in _template_setting_keys(shot) and v is not None}
    wrong = []
    for key, value in given.items():
        default = defaults[key]
        if isinstance(default, bool):
            ok, want = isinstance(value, bool), "true or false"
        elif isinstance(default, (int, float)) or key in numbers:
            ok, want = isinstance(value, (int, float)) and not isinstance(value, bool), "a number"
        elif isinstance(default, str):
            ok, want = isinstance(value, str), "text"
        elif isinstance(default, list):
            ok = isinstance(value, list) and all(
                isinstance(x, (int, float)) and not isinstance(x, bool) for x in value)
            want = "a list of numbers"
        else:
            continue
        if not ok:
            wrong.append(f"settings.{key} should be {want}")
    if wrong:
        return "This Long Take template cannot be used: " + "; ".join(wrong[:6]) + "."
    try:
        for key, check in (("nest_zoom", shot._nest_zoom), ("nest_anchor", shot._nest_anchor),
                           ("shift_step", shot._shift_step), ("lip_sync_max_tries", shot._lip_sync_limit),
                           ("lead_in_pace", shot._lead_in_pace)):
            if key in given:
                check(given[key])
        for key, allowed in (("prompt_schedule", shot.PROMPT_SCHEDULES), ("keyframe_chain", shot.KEYFRAME_CHAINS)):
            if key in given and given[key] not in allowed:
                raise shot.LongShotError(f"{key} is one of {', '.join(allowed)}")
        for key in ("width", "height", "keyframe_width", "keyframe_height", "interpolation_multiplier"):
            if key in given and given[key] <= 0:
                raise shot.LongShotError(f"{key} must be above zero")
        shot._store_join_settings({}, {k: given[k] for k in shot.JOIN_SETTINGS if k in given})
    except shot.LongShotError as e:
        return f"This Long Take template cannot be used: {e}."
    return None


def template_for_this_machine(template):
    """A checked template with the settings this version knows and the models
    this machine lacks replaced, and a sentence for each replacement:
    ``(template, notices)``."""
    from backend.services import long_shot as shot
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, is_plan_installed

    given = template.get("settings") or {}
    settings = {k: given[k] for k in _template_setting_keys(shot) if given.get(k) is not None}
    notices = []

    def video_name(model):
        return (VIDEO_MODEL_REGISTRY.get(model) or {}).get("name") or model

    model = settings.get("segment_model")
    if model and model != shot.SEGMENT_MODEL and not (model in VIDEO_MODEL_REGISTRY and is_plan_installed(model)):
        for key in ("segment_model", *TEMPLATE_MODEL_SIZED):
            settings.pop(key, None)
        if model in VIDEO_MODEL_REGISTRY:
            notices.append(f"The template's video model, {video_name(model)}, is not installed here. "
                           f"{video_name(shot.SEGMENT_MODEL)} will be used instead; install {video_name(model)} in "
                           "Manage Video Models and load the template again to use it.")
        else:
            notices.append(f"The template's video model, {model}, is not one this Guaardvark has. "
                           f"{video_name(shot.SEGMENT_MODEL)} will be used instead.")
    if not is_plan_installed(settings.get("segment_model") or shot.SEGMENT_MODEL):
        notices.append(f"{video_name(shot.SEGMENT_MODEL)}, which renders the clips, is not installed here. "
                       "The take can be planned and its pictures made; Render will offer to install it.")
    if settings.get("engine") not in shot.ENGINES:
        settings.pop("engine", None)

    picture = settings.get("keyframe_model")
    if picture:
        try:
            ready = {m["id"]: m["label"] for m in shot.installed_picture_models()}
        except Exception:  # noqa: BLE001 - an unreadable catalog is not "missing"
            ready = None
        if ready is not None and picture not in ready:
            settings.pop("keyframe_model", None)
            stand_in = shot.default_keyframe_model()
            if stand_in in ready:
                notices.append(f"The template's picture model, {picture}, is not installed here. "
                               f"{ready[stand_in]} will draw the pictures instead.")
            else:
                notices.append(f"The template's picture model, {picture}, is not installed here and no other "
                               "picture model is. Making the pictures will offer the install.")
    editor = settings.get("picture_editor")
    if editor and editor != shot.PICTURE_EDITOR and (editor not in shot.PICTURE_EDITORS
                                                     or not shot._editor_installed(editor)):
        settings.pop("picture_editor", None)
        label = shot.PICTURE_EDITORS.get(editor, {}).get("label") or editor
        notices.append(f"The template's picture editor, {label}, is not installed here. "
                       f"{shot.PICTURE_EDITORS[shot.PICTURE_EDITOR]['label']} will be used instead.")

    plan = template["plan"]
    clips = (settings.get("engine") or shot.default_settings()["engine"]) == "clips"
    if not clips and _plan_is_whole(plan, clips):
        try:
            shot.layout_for_segments(len(plan["keyframes"]) - 1, settings.get("segment_model") or shot.SEGMENT_MODEL)
        except shot.LongShotError:
            settings["engine"], clips = "clips", True
            notices.append(f"The template is one pass over {len(plan['keyframes'])} pictures, more than the video "
                           "model here renders in one pass. The take will be made clip by clip instead, which "
                           "has no length limit.")
    if not _plan_is_whole(plan, clips):
        notices.append("The template does not describe every picture, so the take will be planned from its brief.")
    else:
        from_notes = sum(1 for i, line in enumerate(plan["keyframes"])
                         if not line.strip() and i not in _carried(plan, clips))
        if from_notes:
            notices.append(f"{from_notes} of the template's {len(plan['keyframes'])} pictures have no description: "
                           "they were pictures its maker brought in. Each will be drawn from its clip's note; "
                           "put your own picture in its place to use that instead.")
    return {**template, "settings": settings}, notices


def _carried(plan, clips):
    """The pictures a template takes from the end of the clip before them."""
    if not clips:
        return set()
    return {i for i in plan.get("carried") or [] if type(i) is int and 0 < i < len(plan["keyframes"])}


def _picture_line(plan, i):
    """What picture ``i`` of a template is drawn from: its own line, else the
    note of the clip that opens on it."""
    notes = plan["motion_notes"]
    return plan["keyframes"][i].strip() or (notes[i].strip() if i < len(notes) else "")


def _plan_is_whole(plan, clips):
    """Whether a template's plan can stand as a take's plan without a planner:
    every picture has words to be drawn from (or carries on from the clip
    before, clip by clip) and every clip has a slot for its note."""
    lines, notes = plan["keyframes"], plan["motion_notes"]
    if len(lines) < (1 if clips else 2) or len(notes) < (len(lines) if clips else len(lines) - 1):
        return False
    carried = _carried(plan, clips)
    return all(i in carried or _picture_line(plan, i) for i in range(len(lines)))


def from_template(template, title=None):
    """A new take from a checked template (template_for_this_machine). With a
    line for every picture the take comes planned, as the template has it, and
    nothing is drawn or rendered; otherwise it is a new take that waits to be
    planned from the template's brief."""
    import shutil
    from backend.services import long_shot as shot

    settings = dict(template["settings"])
    told = template["plan"]
    name = (title or template["name"] or "").strip() or None
    look = (told["look"] or template["style"] or "").strip()
    model = settings.get("segment_model") or shot.SEGMENT_MODEL
    clips = (settings.get("engine") or shot.default_settings()["engine"]) == "clips"
    longest = shot.max_duration_s(model)
    if not _plan_is_whole(told, clips):
        length = min(max(float(template["duration_s"]), shot.MIN_DURATION_S), longest)
        return shot.create(template["brief"], length, style=look or None, settings=settings, title=name)

    lines = [_picture_line(told, i) for i in range(len(told["keyframes"]))]
    n = len(lines)
    notes = [note.strip() for note in told["motion_notes"]]
    if clips:
        layout = shot.clip_layout(n, model)
        length = min(max(n * layout["segment_s"], shot.MIN_DURATION_S), longest)
    else:
        layout = shot.layout_for_segments(n - 1, model)
        length = layout["segments"] * layout["segment_s"]
    take = shot.create(template["brief"], length, style=look or None, settings=settings, title=name)
    try:
        move = told["move"] if told["move"] in shot.MOVES else "other"
        sources = shot.keyframe_sources(move, n, shot.resolve_chain(take["settings"].get("keyframe_chain"), move))
        carried = _carried(told, clips)
        keyframes = []
        for i, line in enumerate(lines):
            row = {"id": shot._row_id(), "index": i, "t": round(i * layout["segment_s"], 2), "frame": line,
                   "source": "carry" if i in carried else sources[i], "path": None, "status": "pending", "error": None}
            if i in carried:
                row["frame"] = told["keyframes"][i].strip()
            if row["source"] == "edit":
                row["change"] = line
            keyframes.append(row)
        if clips:
            segments = [shot._clip_row(i, notes[i]) for i in range(n)]
        else:
            segments = [{"index": i, "motion": notes[i], "path": None, "status": "pending", "error": None,
                         "seed": None, "render_s": None, "by_hand": False} for i in range(n - 1)]
        who = told.get("who")
        take["plan"] = {
            "title": take.get("title") or template["name"], "move": move, "camera": told["camera"].strip(),
            "look": look, "keyframes": keyframes, "segments": segments, "notes": [], "motion": "",
            "motion_whole": False, "who": who.strip() if isinstance(who, str) and who.strip() else None,
        }
        take["title"] = take["plan"]["title"]
        if clips:
            take.update(layout=layout, duration_s=round(layout["segments"] * layout["segment_s"], 3))
            shot._settle_clips(take)
        take["status"] = "planned"
        return shot.save(take)
    except Exception:
        shutil.rmtree(shot.project_dir(take["id"]), ignore_errors=True)
        raise
