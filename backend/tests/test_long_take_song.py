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
    from backend.services import video_model_registry
    monkeypatch.setattr(video_model_registry, "is_plan_installed", lambda model: True)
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
    monkeypatch.setattr(long_shot, "finish_clips", lambda pid: None)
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
    seg = p["plan"]["segments"][0]
    long_shot._render_song_clip(p, seg, long_shot.clip_inputs(p, 0), on_phase=None, should_stop=None)
    lead, sung = calls
    assert lead["model"] == long_shot.SEGMENT_MODEL and lead["pinned"][0]["frame"] == 0 and "walks" in lead["prompt"]
    assert [g["kind"] for g in sung["guides"]] == ["audio", "motion"]
