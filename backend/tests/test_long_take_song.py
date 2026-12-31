"""A long take whose one picture sings a song: one clip per stretch of the
song, each carried on from the clip before. Local takes with a real audio
file; nothing renders (the singer render is replaced)."""
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from backend.services import long_shot


@pytest.fixture()
def takes(tmp_path, monkeypatch):
    root = tmp_path / "takes"
    root.mkdir()
    monkeypatch.setattr(long_shot, "root_dir", lambda: root)
    # No model looks at the pictures and no face is read here (test_long_take_clips.py covers both).
    monkeypatch.setattr(long_shot, "describe_character", lambda path: None)
    monkeypatch.setattr(long_shot, "face_check_problem", lambda settings=None: "off in this test")
    from backend.services import video_model_registry
    monkeypatch.setattr(video_model_registry, "is_plan_installed", lambda model: True)
    # A finish of a take with a song would read its face; no face model is started here.
    from backend.services import lip_sync_score
    monkeypatch.setattr(lip_sync_score, "unavailable_reason", lambda: "Faces are not read in this test.")
    return root


def png(folder, name):
    path = Path(folder) / f"{name}.png"
    Image.new("RGB", (64, 64), (40, 90, 160)).save(path)
    return str(path)


def wav(folder, seconds):
    path = Path(folder) / "song.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=220:duration={seconds}",
                    str(path)], check=True)
    return str(path)


@pytest.fixture()
def song_take(takes, tmp_path):
    return long_shot.create(title="Carol", pictures=[png(tmp_path, "singer")], song=wav(tmp_path, 50))


class Renders(list):
    def __call__(self, p, seg, inputs, *, on_phase, should_stop):
        self.append(inputs)
        out = long_shot.project_dir(p["id"]) / "segments" / f"clip_{seg['id']}_{len(self)}.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"clip %d" % len(self))
        return str(out)


@pytest.fixture()
def renders(monkeypatch):
    r = Renders()
    monkeypatch.setattr(long_shot, "_render_song_clip", r)
    monkeypatch.setattr(long_shot, "_ensure_song_vocals", lambda pid, held: None)
    monkeypatch.setattr(long_shot, "finish_clips", lambda pid, **kw: None)
    return r


def test_cuts_split_evenly_on_the_frame_grid():
    cuts = long_shot.song_cuts(156.4)
    assert cuts[0] == 0.0 and cuts[-1] == 156.5 and len(cuts) == 9
    assert all(abs(c / long_shot.SONG_GRID_S - round(c / long_shot.SONG_GRID_S)) < 1e-9 for c in cuts)


def test_cuts_move_into_the_breath_between_lines():
    sung = [[0.0, 19.0], [21.5, 40.0]]
    cuts = long_shot.song_cuts(40.0, sung)
    assert len(cuts) == 3 and 19.0 < cuts[1] < 21.5


def test_every_clip_fits_the_singer_model():
    for seconds in (12.0, 21.0, 22.0, 63.3, 156.4, 300.0):
        cuts = long_shot.song_cuts(seconds, [[0.0, seconds]])
        frames = [long_shot.song_frames(cuts[i:i + 2], 16) + 2 for i in range(len(cuts) - 1)]
        assert max(frames) <= 5 * 80 - 2


def test_song_take_has_one_clip_per_stretch(song_take):
    p = song_take
    segs, keys = p["plan"]["segments"], p["plan"]["keyframes"]
    assert long_shot.is_song(p) and p["settings"]["segment_model"] == long_shot.SONG_MODEL
    assert [p["settings"]["width"], p["settings"]["height"]] == list(long_shot.SONG_CANVAS)
    assert len(segs) == 3 and [s["voice"] for s in segs] == [p["song"]["cuts"][i:i + 2] for i in range(3)]
    assert len({k["path"] for k in keys}) == 1  # every clip opens on the singer's picture
    assert p["duration_s"] == p["song"]["cuts"][-1] == 50.0
    assert Path(p["song"]["path"]).is_file() and str(long_shot.project_dir(p["id"])) in p["song"]["path"]


def test_a_song_needs_a_picture(takes, tmp_path):
    with pytest.raises(long_shot.LongShotError, match="pictures of the person who sings"):
        long_shot.create(title="None", song=wav(tmp_path, 30), settings={"engine": "clips"}, brief="a singer")


def test_each_clip_waits_for_the_one_before(song_take):
    p = long_shot.load(song_take["id"])
    assert [long_shot.clip_state(p, i) for i in range(3)] == ["not_made", "waiting_clip", "waiting_clip"]
    assert long_shot.clip_inputs(p, 0)["end"] is None and long_shot.clip_inputs(p, 0)["after"] is None


def test_clips_carry_on_from_the_clip_before(song_take, renders):
    p = long_shot.run_clips(song_take["id"])
    segs = p["plan"]["segments"]
    assert [long_shot.clip_state(p, i) for i in range(3)] == ["ready"] * 3
    assert [r["after"] for r in renders] == [None, segs[0]["path"], segs[1]["path"]]
    assert [r["voice"] for r in renders] == [s["voice"] for s in segs]
    assert all("sings the song" in r["prompt"] for r in renders)


def test_a_new_first_clip_sends_the_later_ones_back(song_take, renders):
    long_shot.run_clips(song_take["id"])
    p = long_shot.run_clips(song_take["id"], redo=0)
    assert [long_shot.clip_state(p, i) for i in range(3)] == ["ready", "out_of_date", "waiting_clip"]
    p = long_shot.run_clips(song_take["id"])
    assert len(renders) == 6 and [long_shot.clip_state(p, i) for i in range(3)] == ["ready"] * 3


def test_song_pictures_can_be_removed(song_take):
    p = long_shot.edit_keyframes(song_take["id"], delete=1)
    assert len(p["plan"]["segments"]) == 2 and Path(p["plan"]["keyframes"][0]["path"]).is_file()


def test_singer_graph_carries_on_from_footage():
    from backend.services.comfyui_video_generator import ComfyUIVideoGenerator
    gen = ComfyUIVideoGenerator.__new__(ComfyUIVideoGenerator)
    args = dict(prompt="p", negative_prompt="n", image_filename="a.png", audio_filename="v.wav", num_frames=77,
                chunks=4, interpolation_multiplier=1)
    plain = gen._create_wan22_s2v_workflow(**args)
    assert not any(n["class_type"] == "VHS_LoadVideo" for n in plain.values())
    chained = gen._create_wan22_s2v_workflow(**args, motion_filename="before.mp4")
    loaders = [k for k, n in chained.items() if n["class_type"] == "VHS_LoadVideo"]
    assert len(loaders) == 1 and chained[loaders[0]]["inputs"]["video"] == "before.mp4"
    assert chained["11"]["inputs"]["ref_motion"] == [loaders[0], 0]
    assert chained["11"]["inputs"]["ref_image"] == ["10", 0]  # the face still comes from the picture


def test_tone_smoothing_evens_a_one_frame_dip(tmp_path):
    import cv2
    import numpy as np
    src, dst = tmp_path / "dip.mp4", tmp_path / "even.mp4"
    frames = [np.full((64, 96, 3), 120 if i != 20 else 90, np.uint8) for i in range(40)]
    for f in frames:
        f[:, :48] //= 2  # some contrast, as a real frame has
    w = cv2.VideoWriter(str(src), cv2.VideoWriter_fourcc(*"mp4v"), 16, (96, 64))
    for f in frames:
        w.write(f)
    w.release()
    long_shot.stabilise_tone(str(src), str(dst), 16)
    cap, means = cv2.VideoCapture(str(dst)), []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        means.append(f.mean())
    assert len(means) == 40
    assert max(abs(a - b) for a, b in zip(means, means[1:])) < 3


def test_singing_clips_render_on_the_chosen_singer_build(takes, tmp_path, renders):
    p = long_shot.create(title="Small", pictures=[png(tmp_path, "singer")], song=wav(tmp_path, 30),
                         settings={"singer_model": "wan22-s2v-14b-q4"})
    long_shot.run_clips(p["id"])
    assert renders and all(r["model"] == "wan22-s2v-14b-q4" for r in renders)


def test_an_unknown_singer_build_falls_back_to_the_default():
    assert long_shot.singer_model({"singer_model": "wan22-14b-i2v"}) == long_shot.SONG_MODEL
    assert long_shot.singer_model({}) == long_shot.SONG_MODEL


def test_a_singer_take_switches_between_quick_draft_and_full(song_take):
    # A new singer take is 16:9 at draft size, among the sizes its ordinary clips render at.
    assert long_shot._canvas_names(song_take["settings"]) == ("16:9", "draft")
    quick = long_shot.update_plan(song_take["id"], {"settings": {"size": "quick"}})
    assert (quick["settings"]["width"], quick["settings"]["height"]) == (640, 352)
    assert long_shot._sing_canvas(quick["settings"]) == [640, 352]
    full = long_shot.update_plan(song_take["id"], {"settings": {"size": "full"}})
    assert long_shot._canvas_names(full["settings"]) == ("16:9", "full")
    # Larger than the singer model takes: its clips render at its own size and are scaled at the join.
    assert long_shot._sing_canvas(full["settings"]) == list(long_shot.SONG_CANVAS)


def test_a_singer_take_can_be_made_at_a_size(takes, tmp_path):
    take = long_shot.create(pictures=[png(tmp_path, "singer")], song=wav(tmp_path, 30), settings={"size": "quick"})
    assert long_shot._canvas_names(take["settings"]) == ("16:9", "quick")


def test_a_singing_clip_whose_note_travels_gets_a_moving_start_on_lightning(song_take):
    pid = song_take["id"]
    assert song_take["settings"]["speed_profile"] == "lightx2v-4"
    assert "lead_in" not in long_shot.clip_inputs(song_take, 0)  # no note, nothing to move
    p = long_shot.update_plan(pid, {"segments": [{"index": 0, "motion": "She stands and looks up at the moon."}]})
    assert "lead_in" not in long_shot.clip_inputs(p, 0)
    p = long_shot.update_plan(pid, {"segments": [
        {"index": 0, "motion": "She walks slowly toward the camera."},
        {"index": 1, "motion": "The camera tracks backward ahead of her."}]})
    assert "walks slowly" in long_shot.clip_inputs(p, 0)["lead_in"]
    # Clip 2 opens on the same picture and carries on from clip 1: it needs no start of its own.
    assert "lead_in" not in long_shot.clip_inputs(p, 1)
    # The standard profile moves the body from the note alone.
    p = long_shot.update_plan(pid, {"settings": {"speed_profile": "standard"}})
    assert "lead_in" not in long_shot.clip_inputs(p, 0)


def test_the_moving_start_is_rendered_first_and_carried_on_from(song_take, monkeypatch, tmp_path):
    from backend.services import lip_sync_score
    monkeypatch.setattr(lip_sync_score, "singing_verdict", lambda *a, **k: None)
    pid = song_take["id"]
    p = long_shot.update_plan(pid, {"segments": [{"index": 0, "motion": "She walks toward the camera."}]})
    vocals = wav(tmp_path, 50)
    p["song"]["vocals"] = vocals
    calls = []

    def render(**kw):
        calls.append(kw)
        out = tmp_path / f"{kw['label']}.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=64x64:r=16",
                        "-frames:v", str(kw["frames"]), "-pix_fmt", "yuv420p", str(out)], check=True)
        return str(out)
    monkeypatch.setattr(long_shot, "_render_clip", render)
    # As on an install that has the Lightning files; without them the take renders at standard steps.
    monkeypatch.setattr(long_shot, "_speed_profile", lambda model, wanted: wanted)
    seg = p["plan"]["segments"][0]
    long_shot._render_song_clip(p, seg, long_shot.clip_inputs(p, 0), on_phase=None, should_stop=None)
    lead, sung = calls
    assert lead["model"] == long_shot.SEGMENT_MODEL and lead["pinned"][0]["frame"] == 0 and "walks" in lead["prompt"]
    assert [g["kind"] for g in sung["guides"]] == ["audio", "motion"]


# ── a finished video brought in as a clip, and cuts moved by hand ──────────

def mp4(folder, seconds, name="intro", size="96x54", rate=24):
    path = Path(folder) / f"{name}.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate={rate}:duration={seconds}",
                    "-pix_fmt", "yuv420p", str(path)], check=True)
    return str(path)


def test_a_video_is_brought_in_as_a_clip_that_is_always_ready(takes, tmp_path):
    p = long_shot.create(title="Walk", pictures=[png(tmp_path, "a"), png(tmp_path, "b")])
    p = long_shot.edit_keyframes(p["id"], insert={"at": 0, "video": mp4(tmp_path, 2), "then_last_frame": True})
    segs, keys = p["plan"]["segments"], p["plan"]["keyframes"]
    fps = long_shot._take_fps(p)
    assert len(segs) == 4 and segs[0]["own"]["name"] == "intro.mp4" and segs[0]["own"]["frames"] == 2 * fps
    assert long_shot.clip_state(p, 0) == "ready" and long_shot.clip_counts(p)["ready"] == 1
    assert Path(keys[0]["path"]).is_file() and keys[1]["path"] == segs[0]["own"]["last"]
    probe = long_shot._probe(segs[0]["path"])
    assert (probe["width"], probe["height"]) == (p["settings"]["width"], p["settings"]["height"])
    line = long_shot.song_timeline(p)
    # The clip after the video shares no frame with it and starts where the video ends.
    assert line[0]["free"] and line[1]["drop"] == 0 and line[1]["start_s"] == 2.0 and keys[1]["t"] == 2.0
    ordinary = long_shot.clip_layout(1)["frames_per_segment"]
    assert p["layout"]["total_frames"] == 2 * fps + 3 * ordinary - 2
    # No size, speed or seed sends it back, and nothing renders it.
    p = long_shot.update_plan(p["id"], {"speed_profile": "standard", "seed": 7})
    assert long_shot.clip_state(p, 0) == "ready"
    with pytest.raises(long_shot.LongShotError, match="brought in"):
        long_shot.update_plan(p["id"], {"segments": [{"index": 0, "sing": True}]})


def test_a_brought_in_video_is_stitched_as_it_is(takes, tmp_path):
    p = long_shot.create(title="Intro", pictures=[png(tmp_path, "a")])
    p = long_shot.edit_keyframes(p["id"], insert={"at": 0, "video": mp4(tmp_path, 1.5)})
    p = long_shot.finish_clips(p["id"])
    assert p["finish"]["clips"] == 1 and p["finish"]["of"] == 2
    assert long_shot._probe(p["final_path"])["frames"] == p["plan"]["segments"][0]["own"]["frames"]


def test_a_video_travels_with_its_row_and_is_never_rendered(takes, tmp_path, renders, monkeypatch):
    made = []
    monkeypatch.setattr(long_shot, "_render_clip", lambda **kw: made.append(kw) or mp4(tmp_path, 1, name=f"r{len(made)}"))
    p = long_shot.create(title="Walk", pictures=[png(tmp_path, "a")])
    p = long_shot.edit_keyframes(p["id"], insert={"at": 1, "video": mp4(tmp_path, 1)})
    p = long_shot.edit_keyframes(p["id"], order=[1, 0])
    assert [bool(s.get("own")) for s in p["plan"]["segments"]] == [True, False]
    long_shot.mark_running(p["id"], "segments")
    p = long_shot.run_clips(p["id"])
    assert len(made) == 1 and long_shot.clip_state(p, 0) == "ready"
    long_shot.mark_running(p["id"], "segments")
    assert "brought in" in long_shot.run_clips(p["id"], redo=0)["error"] and len(made) == 1


def test_a_song_starts_after_a_video_and_the_singer_carries_on_from_it(song_take, tmp_path):
    p = long_shot.edit_keyframes(song_take["id"], insert={"at": 0, "video": mp4(tmp_path, 2), "then_last_frame": True})
    segs = p["plan"]["segments"]
    line = long_shot.song_timeline(p)
    assert [e["own"] for e in line] == [True, False, False, False, False]
    assert not line[0]["sing"] and line[1]["sing"] and line[1]["carries"] and line[1]["voice"][0] == 2.0
    assert long_shot.clip_inputs(p, 1)["after"] == segs[0]["path"]
    assert long_shot.clip_state(p, 1) in ("not_made", "out_of_date")  # the video is ready, so it does not wait
    # The singing clips are cut again over what is left of the song, so the take still ends with it.
    assert line[-1]["voice"][1] == 50.0 and p["duration_s"] == 50.0
    assert [s.get("span_s") for s in segs[1:]] == [12.0, 12.0, 12.0, 12.0]


def test_cuts_set_by_hand_are_kept_when_a_video_is_brought_in(song_take, tmp_path):
    pid = song_take["id"]
    long_shot.update_plan(pid, {"segments": [{"index": 0, "span_s": 10}]})
    before = [s.get("span_s") for s in long_shot.load(pid)["plan"]["segments"]]
    p = long_shot.edit_keyframes(pid, insert={"at": 0, "video": mp4(tmp_path, 2)})
    assert [s.get("span_s") for s in p["plan"]["segments"][1:]] == before


def test_a_singing_clips_length_is_set_by_hand_within_the_models_reach(song_take):
    pid = song_take["id"]
    low, high = long_shot.span_limits(song_take)
    assert (low, high) == (1.0, 24.75)
    p = long_shot.update_plan(pid, {"segments": [{"index": 0, "span_s": 10.1}]})
    segs = p["plan"]["segments"]
    assert segs[0]["voice"] == [0.0, 10.0] and segs[1]["voice"][0] == 10.0 and p["song"]["cuts_by_hand"]
    with pytest.raises(long_shot.LongShotError, match="from 1 to 24.75"):
        long_shot.update_plan(pid, {"segments": [{"index": 0, "span_s": 30}]})


# ── a singing clip that ends by travelling to the next picture ────────────

def two_singers(tmp_path):
    a, b = Path(png(tmp_path, "a")), Path(tmp_path) / "b.png"
    Image.new("RGB", (64, 64), (160, 90, 40)).save(b)
    return long_shot.create(title="Walk", pictures=[str(a), str(b)], song=wav(tmp_path, 40))


def test_a_singing_clip_cuts_by_default_and_travels_when_opted_in(takes, tmp_path):
    p = two_singers(tmp_path)
    keys = p["plan"]["keyframes"]
    assert keys[0]["path"] != keys[1]["path"]
    # By default sing_travel is off so a singing clip does not mute-morph across mismatched pictures.
    line = long_shot.song_timeline(p)
    assert not any(e["travel"] for e in line) and line[1]["drop"] == 0 and not line[1]["carries"]
    assert "travel" not in long_shot.clip_inputs(p, 0) and long_shot.clip_inputs(p, 0)["end"] is None
    # Opting in enables the travelling bridge to the next picture.
    p = long_shot.update_plan(p["id"], {"settings": {"sing_travel": True}})
    first, second = long_shot.song_timeline(p)
    assert first["travel"] == long_shot.SONG_TRAVEL_FRAMES and not first["free"]
    assert second["drop"] == 1 and second["carries"] and not second["travel"] and second["free"]
    inputs = long_shot.clip_inputs(p, 0)
    assert inputs["end"] == keys[1]["path"] and inputs["travel"] == long_shot.SONG_TRAVEL_FRAMES
    assert long_shot.clip_inputs(p, 1)["after"] is None and "travel" not in long_shot.clip_inputs(p, 1)
    assert long_shot.clip_state(p, 1) == "waiting_clip"


def test_one_picture_and_a_switched_off_take_do_not_travel(song_take, takes, tmp_path):
    assert not any(e["travel"] for e in long_shot.song_timeline(song_take))
    p = two_singers(tmp_path)
    p = long_shot.update_plan(p["id"], {"settings": {"sing_travel": False}})
    line = long_shot.song_timeline(p)
    assert not any(e["travel"] for e in line) and line[1]["drop"] == 0 and not line[1]["carries"]
    assert "travel" not in long_shot.clip_inputs(p, 0) and long_shot.clip_inputs(p, 0)["end"] is None


def test_the_travel_is_rendered_from_the_last_sung_frame_to_the_next_picture(takes, tmp_path, monkeypatch):
    p = two_singers(tmp_path)
    p = long_shot.update_plan(p["id"], {"settings": {"sing_travel": True}})
    p["song"]["vocals"] = wav(tmp_path, 40)
    calls = []

    def render(**kw):
        calls.append(kw)
        out = tmp_path / f"{kw['label']}.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=64x64:r=16",
                        "-frames:v", str(kw["frames"]), "-pix_fmt", "yuv420p", str(out)], check=True)
        return str(out)
    monkeypatch.setattr(long_shot, "_render_clip", render)
    from backend.services import lip_sync_score
    monkeypatch.setattr(lip_sync_score, "singing_verdict", lambda *a, **k: None)
    inputs = long_shot.clip_inputs(p, 0)
    out = long_shot._render_song_clip(p, p["plan"]["segments"][0], inputs, on_phase=None, should_stop=None)
    sung, travel = calls
    whole = long_shot.song_timeline(p)[0]["frames"]
    assert sung["guides"][0]["kind"] == "audio" and travel["model"] == long_shot.SEGMENT_MODEL
    assert travel["frames"] == long_shot.SONG_TRAVEL_FRAMES
    assert [x["frame"] for x in travel["pinned"]] == [0, long_shot.SONG_TRAVEL_FRAMES - 1]
    assert travel["pinned"][1]["path"] == p["plan"]["keyframes"][1]["path"]
    assert long_shot._probe(out)["frames"] == whole


def test_shared_lip_sync_uses_lightning_direction_performance_negative_and_score_retry(takes, tmp_path, monkeypatch):
    from backend.services import film_talking_shots, lip_sync_score, music_video_performance
    p = long_shot.create(title="Scored", pictures=[png(tmp_path, "singer")], song=wav(tmp_path, 20),
                         settings={"speed_profile": "lightx2v-4", "lip_sync_check": True})
    p["song"]["vocals"] = p["song"]["path"]
    inputs = long_shot.clip_inputs(p, 0)
    # Lightning adds explicit mouth-opening direction via the shared prompt builder.
    assert "mouth opens wide" in inputs["prompt"]
    calls = []

    def render(**kw):
        calls.append(kw)
        out = tmp_path / f"{kw['label']}.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=64x64:r=16",
                        "-frames:v", str(kw["frames"]), "-pix_fmt", "yuv420p", str(out)], check=True)
        return str(out)
    monkeypatch.setattr(long_shot, "_render_clip", render)
    scores = iter([
        {"state": lip_sync_score.LOW, "r": 0.25, "best_r": 0.30, "shift_s": 0.0, "correction_s": 0.0},
        {"state": lip_sync_score.IN_SYNC, "r": 0.78, "best_r": 0.80, "shift_s": 0.0, "correction_s": 0.0},
    ])
    monkeypatch.setattr(lip_sync_score, "singing_verdict", lambda *a, **k: next(scores))
    seg = p["plan"]["segments"][0]
    out = long_shot._render_song_clip(p, seg, inputs, on_phase=None, should_stop=None)
    assert len(calls) == 2
    assert calls[0]["negative_prompt"] == music_video_performance.PERFORMANCE_NEGATIVE
    assert seg["lip_sync"]["state"] == lip_sync_score.IN_SYNC and seg["lip_sync"]["tries"] == 2
    assert long_shot._probe(out)["frames"] == long_shot.song_frames(inputs["voice"], 16)
    # Non-default singer build reports its own model name when not installed.
    from backend.services import video_model_registry
    monkeypatch.setattr(video_model_registry, "is_plan_installed", lambda m: False)
    msg = film_talking_shots.lip_sync_problem({"aspect_ratio": "16:9"}, model="wan22-s2v-14b-q4")
    assert "Q4" in (msg or "") or "q4" in (msg or "").lower()


def test_post_rife_toggles_final_stale_and_calls_interpolator(takes, tmp_path, monkeypatch):
    p = long_shot.create(title="Smooth", pictures=[png(tmp_path, "a"), png(tmp_path, "b")])
    for i in range(2):
        clip_path = long_shot.project_dir(p["id"]) / "segments" / f"c{i}.mp4"
        clip_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=16",
                        "-frames:v", "9", "-pix_fmt", "yuv420p", str(clip_path)], check=True)
        p["plan"]["segments"][i].update(path=str(clip_path), made_from=long_shot.clip_inputs(p, i), status="done")
    long_shot.save(p)
    # A new take asks for smoothing. A machine that cannot do it still gets the joined video, and is told why.
    monkeypatch.setattr(long_shot, "_cannot_smooth", lambda: "Install RIFE")
    p = long_shot.finish_clips(p["id"])
    assert p["render"]["interpolated"] is False and p["finish"]["status"] == "done"
    assert long_shot.finish_view(p)["unsmoothed"] == "Install RIFE" and Path(p["final_path"]).is_file()
    joined = p["raw_path"]
    assert long_shot.finish_clips(p["id"])["raw_path"] == joined      # nothing changed, nothing is made again
    # Once it can, the next join smooths it; beside a clip run it still waits.
    monkeypatch.setattr(long_shot, "_cannot_smooth", lambda: None)
    assert long_shot.finish_clips(p["id"], gpu=False)["raw_path"] == joined
    monkeypatch.setattr(long_shot, "_interpolate_stitched", lambda *a, **k: 1 / 0)
    p = long_shot.finish_clips(p["id"])
    assert p["raw_path"] != joined and "division" in p["finish"]["unsmoothed"]
    p = long_shot.update_plan(p["id"], {"settings": {"post_rife": False}})
    p = long_shot.finish_clips(p["id"])
    assert "unsmoothed" not in p["finish"]
    # Toggling post_rife marks the stitch stale without sending any ready clip back.
    p = long_shot.update_plan(p["id"], {"settings": {"post_rife": True}})
    assert p["final_stale"] is True
    assert [long_shot.clip_state(p, i) for i in range(2)] == ["ready", "ready"]
    called = []
    monkeypatch.setattr(long_shot, "_interpolate_stitched",
                        lambda src, fps, multiplier=2, owner="": (called.append((fps, multiplier)), src)[1])
    p = long_shot.finish_clips(p["id"])
    assert called == [(16, 2)] and p["render"]["interpolated"] is True and p["finish"]["post_rife"] is True


def test_set_song_all_and_list_projects_clip_counts_and_reentrant_lock(takes, tmp_path):
    p = long_shot.create(title="Counts", pictures=[png(tmp_path, "a"), png(tmp_path, "b")])
    p = long_shot.set_song(p["id"], wav(tmp_path, 30), sing="all")
    assert [s["sing"] for s in p["plan"]["segments"]] == [True, True]
    rows = long_shot.list_projects()
    row = next(r for r in rows if r["id"] == p["id"])
    assert row["method"] == "clips" and row["clips_total"] == 2 and row["clips_ready"] == 0
    with long_shot._locked(p["id"]):
        with long_shot._locked(p["id"]):
            assert long_shot.load(p["id"])["id"] == p["id"]


def test_singing_score_excludes_handles_and_rechecks_shift(monkeypatch):
    import random
    from backend.services import lip_sync_score as score
    rng = random.Random(124)
    voice = [rng.random() for _ in range(96)]
    series = {"voice": voice, "pad_frames": 16,
              "openings": [0.8] * 8 + [v * 0.07 for v in voice[12:76]] + [0.8] * 8}
    monkeypatch.setattr(score, "_read_series", lambda *args: series)
    def verdict(correct):
        return score.singing_verdict("clip", "vocals", 4, preroll_s=0.5, duration_s=3, correct=correct)
    raw = verdict(False)
    assert raw["trim_start_s"] == 0.5 and raw["open_share"] == 0
    assert raw["frames"] == 48 and raw["state"] == score.OFFSET
    fixed = verdict(True)
    assert fixed["state"] == score.IN_SYNC and fixed["r"] == 1
    assert fixed["trim_start_s"] == 0.75 and fixed["original_r"] == raw["r"]
    assert fixed["open_share"] == 0 and fixed["frames"] == 48
    series["openings"][56:60] = [1] * 4
    assert verdict(True)["trim_start_s"] == 0.5


def test_song_retry_budget(song_take, monkeypatch, tmp_path):
    from backend.services import film_talking_shots as shots, lip_sync_score as score
    pid = song_take["id"]
    for invalid in (0, 4, True, 1.5, "2"):
        with pytest.raises(long_shot.LongShotError, match="lip_sync_max_tries"):
            long_shot.update_plan(pid, {"settings": {"lip_sync_max_tries": invalid}})
    p = long_shot.update_plan(pid, {"settings": {"lip_sync_max_tries": 1}})
    monkeypatch.setattr(shots, "prepare_sing_voice", lambda *a, **kw: 0)
    monkeypatch.setattr(score, "singing_verdict", lambda *a, **kw: {"state": score.LOW})
    attempts = []
    _, _, record = shots.render_scored_s2v_clip(
        vocals_path="voice", seek_s=0, target_frames=64, fps=16, model=long_shot.SONG_MODEL,
        speed_profile=None, seed=4, work_dir=tmp_path, label="test", preroll_s=0,
        check=True, max_tries=p["settings"]["lip_sync_max_tries"],
        render_attempt=lambda *args: attempts.append(args) or "clip")
    assert len(attempts) == record["tries"] == 1

    # Retries on a single-pass clip (e.g. 64 frames + 18 post-roll = 82 > 81) must stay
    # clamped to single_max (81) instead of overflowing into a second S2V pass.
    retry_asked = []
    shots.render_scored_s2v_clip(
        vocals_path="voice", seek_s=0, target_frames=64, fps=16, model=long_shot.SONG_MODEL,
        speed_profile=None, seed=4, work_dir=tmp_path, label="clamp", preroll_s=0,
        check=True, max_tries=3,
        render_attempt=lambda asked, *rest: retry_asked.append(asked) or "clip")
    assert retry_asked == [66, 81, 81]


def test_lip_measurements_follow_the_chosen_version(song_take, renders, monkeypatch):
    def scored(p, seg, inputs, **kwargs):
        seg["lip_sync"] = {"r": 0.7} if not renders else None
        return renders(p, seg, inputs, **kwargs)

    monkeypatch.setattr(long_shot, "_render_song_clip", scored)
    pid = song_take["id"]
    long_shot.run_clips(pid)
    seg = long_shot.run_clips(pid, redo=0)["plan"]["segments"][0]
    assert not seg.get("lip_sync")
    first = long_shot.pick_clip(pid, 0, seg["versions"][0]["id"])["plan"]["segments"][0]
    assert first["lip_sync"] == {"r": 0.7}
    again = long_shot.pick_clip(pid, 0, first["versions"][0]["id"])["plan"]["segments"][0]
    assert not again.get("lip_sync")


def test_lead_in_cache_reuses_across_takes_and_invalidates(takes, monkeypatch, tmp_path):
    from backend.services import lip_sync_score
    monkeypatch.setattr(lip_sync_score, "singing_verdict", lambda *a, **k: None)
    monkeypatch.setattr(long_shot, "_speed_profile", lambda model, wanted: wanted)
    pic = png(tmp_path, "singer")
    song = wav(tmp_path, 20)
    vocals = song
    calls = []

    def render(**kw):
        calls.append(kw)
        out = tmp_path / f"{len(calls)}_{kw['label']}.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=64x64:r=16",
                        "-frames:v", str(kw["frames"]), "-pix_fmt", "yuv420p", str(out)], check=True)
        return str(out)
    monkeypatch.setattr(long_shot, "_render_clip", render)

    def make_take(motion, seed=42, size="quick"):
        p = long_shot.create(pictures=[pic], song=song, settings={"size": size, "seed": seed})
        p = long_shot.update_plan(p["id"], {"segments": [{"index": 0, "motion": motion}]})
        p["song"]["vocals"] = vocals
        return p

    # First take renders both lead-in and singer, and caches the lead-in.
    first = make_take("She walks slowly toward the camera.")
    long_shot._render_song_clip(first, first["plan"]["segments"][0], long_shot.clip_inputs(first, 0),
                                on_phase=None, should_stop=None)
    assert [c["model"] for c in calls] == [long_shot.SEGMENT_MODEL, long_shot.SONG_MODEL]
    cached_files = list((long_shot.root_dir() / long_shot.LEAD_IN_CACHE_DIR).glob("*.mp4"))
    assert len(cached_files) == 1
    assert all(row["id"] != long_shot.LEAD_IN_CACHE_DIR for row in long_shot.list_projects())

    # Second take copies the picture to a new path, but matching bytes/prompt/size/seed hit the cache.
    calls.clear()
    second = make_take("She walks slowly toward the camera.")
    assert second["plan"]["keyframes"][0]["path"] != first["plan"]["keyframes"][0]["path"]
    long_shot._render_song_clip(second, second["plan"]["segments"][0], long_shot.clip_inputs(second, 0),
                                on_phase=None, should_stop=None)
    assert [c["model"] for c in calls] == [long_shot.SONG_MODEL]
    assert [g["kind"] for g in calls[0]["guides"]] == ["audio", "motion"]

    # A different seed misses the cache and renders a fresh lead-in.
    calls.clear()
    reseeded = make_take("She walks slowly toward the camera.", seed=43)
    long_shot._render_song_clip(reseeded, reseeded["plan"]["segments"][0], long_shot.clip_inputs(reseeded, 0),
                                on_phase=None, should_stop=None)
    assert [c["model"] for c in calls] == [long_shot.SEGMENT_MODEL, long_shot.SONG_MODEL]

    # A corrupt cache file is ignored and replaced by a fresh render.
    calls.clear()
    cached_files[0].write_bytes(b"not a video")
    long_shot._render_song_clip(second, second["plan"]["segments"][0], long_shot.clip_inputs(second, 0),
                                on_phase=None, should_stop=None)
    assert [c["model"] for c in calls] == [long_shot.SEGMENT_MODEL, long_shot.SONG_MODEL]
    assert long_shot._probe(str(cached_files[0]))["frames"] > 0

    # Slowing lead_in_pace reuses the same 1x cached lead-in and builds a 73-frame slowed motion guide.
    for bad in (0, 0.1, 1.5, True, "0.5"):
        with pytest.raises(long_shot.LongShotError, match="lead_in_pace"):
            long_shot.update_plan(second["id"], {"settings": {"lead_in_pace": bad}})
    slow = long_shot.update_plan(second["id"], {"settings": {"lead_in_pace": 0.5}})
    slow["song"]["vocals"] = vocals
    slow_inputs = long_shot.clip_inputs(slow, 0)
    assert slow_inputs["lead_in_pace"] == 0.5
    calls.clear()
    long_shot._render_song_clip(slow, slow["plan"]["segments"][0], slow_inputs, on_phase=None, should_stop=None)
    assert [c["model"] for c in calls] == [long_shot.SONG_MODEL]
    motion_path = [g["path"] for g in calls[0]["guides"] if g["kind"] == "motion"][0]
    assert long_shot._probe(motion_path)["frames"] == 73
