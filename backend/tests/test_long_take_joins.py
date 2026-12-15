"""Long take join settings: off by default, and what each does to the pins
and to the finished take. The video model is stood in for; nothing renders."""
import shutil
import time
from pathlib import Path

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")

from backend.services import long_shot, long_take_seams as lts  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is needed to write the clips")
W, H = 256, 144
OFF = {"pin_strength": 1.0, "pin_strength_low": None, "pin_lead_frames": 0, "pin_soften": 0.0, "pin_grain": 0.0,
       "pin_crf": 0, "detail_sigma": 0, "join_repair_frames": 0, "seam_report": "basic"}


def _picture(path, seed, size=(W, H)):
    rng = np.random.default_rng(seed)
    small = rng.integers(0, 255, (size[1] // 8, size[0] // 8, 3), dtype=np.uint8)
    cv2.imwrite(str(path), cv2.resize(small, size, interpolation=cv2.INTER_CUBIC))
    return str(path)


@pytest.fixture()
def keyframes(tmp_path):
    return [_picture(tmp_path / f"k{i}.png", i) for i in range(4)]


@pytest.fixture()
def rendered(monkeypatch):
    """render_take's one call to the video model, captured."""
    calls = []

    def fake(**kwargs):
        calls.append(kwargs)
        return "take.mp4"

    monkeypatch.setattr(long_shot, "_render_clip", fake)
    return calls


def _take(keyframes, tmp_path, geometry=None, **settings):
    return long_shot.render_take(
        keyframes=keyframes, prompts=["a slow pan"] * (len(keyframes) - 1),
        settings={**long_shot.default_settings(), "width": W, "height": H, "seed": 7, **settings},
        out_dir=tmp_path / "segments", owner="ls_test", frames_per_segment=41, geometry=geometry)


# ── off by default ───────────────────────────────────────────────────────

def test_every_join_setting_is_off_by_default():
    defaults = long_shot.default_settings()
    assert {k: defaults[k] for k in OFF} == OFF
    assert set(long_shot.JOIN_SETTINGS) | {"seam_report"} == set(OFF)
    assert not long_shot.join_pins_on(defaults)
    # A take made before these settings existed carries none of them.
    assert not long_shot.join_pins_on({"width": W, "height": H})


def test_default_take_pins_its_keyframes_as_before(keyframes, rendered, tmp_path):
    take = _take(keyframes, tmp_path)
    assert rendered[0]["pinned"] == [{"path": k, "frame": i * 40} for i, k in enumerate(keyframes)]
    assert set(take) == {"engine", "path", "segments", "interpolated", "seams", "prompt"}
    assert not (tmp_path / "segments" / "pins").exists()


# ── pins ─────────────────────────────────────────────────────────────────

def test_pin_strength_softens_only_the_keyframes_between_the_ends(keyframes, rendered, tmp_path):
    take = _take(keyframes, tmp_path, pin_strength=0.6, pin_strength_low=0.0)
    assert rendered[0]["pinned"] == [
        {"path": keyframes[0], "frame": 0},
        {"path": keyframes[1], "frame": 40, "strength": 0.6, "strength_low": 0.0},
        {"path": keyframes[2], "frame": 80, "strength": 0.6, "strength_low": 0.0},
        {"path": keyframes[3], "frame": 120},
    ]
    assert take["pins"]["pin_strength"] == 0.6 and take["pins"]["pin_strength_low"] == 0.0


def test_low_noise_strength_alone_keeps_the_high_noise_pins_hard(keyframes, rendered, tmp_path):
    _take(keyframes, tmp_path, pin_strength_low=0.2)
    assert rendered[0]["pinned"][1] == {"path": keyframes[1], "frame": 40, "strength_low": 0.2}


def test_prepared_pins_are_written_at_the_video_size(keyframes, rendered, tmp_path):
    big = [_picture(tmp_path / f"big{i}.png", i, (W * 2, H * 2)) for i in range(3)]
    take = _take(big, tmp_path, pin_soften=0.8)
    pins = rendered[0]["pinned"]
    assert [p["frame"] for p in pins] == [0, 40, 80] and all("strength" not in p for p in pins)
    for pin, src in zip(pins, big):
        assert pin["path"] != src and Image.open(pin["path"]).size == (W, H)
    assert take["pins"]["pin_soften"] == 0.8 and take["pins"]["lead_frames_added"] == 0


def test_lead_frames_come_before_each_later_keyframe_at_falling_strength(keyframes, rendered, tmp_path):
    take = _take(keyframes[:3], tmp_path, pin_lead_frames=3, pin_strength=0.8,
                 geometry={"kind": "shift", "slide": [0.25, 0.0]})
    pins = rendered[0]["pinned"]
    assert [p["frame"] for p in pins] == [0, 37, 38, 39, 40, 77, 78, 79, 80]
    fall = long_shot.PIN_LEAD_FALLOFF
    assert [p.get("strength") for p in pins[1:5]] == [round(0.8 * fall ** 3, 4), round(0.8 * fall ** 2, 4),
                                                      round(0.8 * fall, 4), 0.8]
    # The last keyframe stays exact; its lead frames fall away from full strength.
    assert [p.get("strength") for p in pins[5:]] == [round(fall ** 3, 4), round(fall ** 2, 4), round(fall, 4), None]
    assert take["pins"]["lead_frames_added"] == 6 and not take["pins"]["lead_frames_skipped"]
    # One frame before the keyframe the view is one fortieth of the slide short of it.
    lead, before, after = (np.asarray(Image.open(p).convert("RGB")).astype(int)
                           for p in (pins[3]["path"], keyframes[0], keyframes[1]))
    gone = round(39 / 40 * 0.25 * W)
    assert np.array_equal(lead[:, :W - gone], before[:, gone:])
    assert np.array_equal(lead[:, W - gone:], after[:, W - round(0.25 * W):W - round(0.25 * W) + gone])


def test_lead_frames_are_skipped_without_geometry(keyframes, rendered, tmp_path):
    take = _take(keyframes, tmp_path, pin_lead_frames=2)
    assert [p["frame"] for p in rendered[0]["pinned"]] == [0, 40, 80, 120]
    assert take["pins"]["lead_frames_added"] == 0 and take["pins"]["lead_frames_skipped"]


def test_between_views_match_the_halfway_views(keyframes, tmp_path):
    a, b = keyframes[:2]
    M = np.float64([[1.25, 0, -0.125 * W], [0, 1.25, -0.125 * H]])
    half = cv2.imread(long_shot.halfway_keyframe(a, b, M, str(tmp_path / "half.png")))
    mine = cv2.imread(long_shot.between_nested(a, b, M, 0.5, str(tmp_path / "mine.png")))
    assert np.array_equal(half, mine)
    # At the end of the leg the view is the next keyframe.
    there = cv2.imread(long_shot.between_nested(a, b, M, 1.0, str(tmp_path / "there.png"))).astype(int)
    assert np.abs(there - cv2.imread(b).astype(int))[40:-40, 40:-40].mean() < 2.0
    dense = long_shot.densify_shifted([a, b], ["p"], 81, 40, (1, 0), 0.5, tmp_path / "dense")
    slid = long_shot.between_shifted(a, b, [0.5, 0.0], 0.5, str(tmp_path / "slid.png"))
    assert np.array_equal(np.asarray(Image.open(dense["keyframes"][1])), np.asarray(Image.open(slid)))


def test_take_geometry_follows_how_the_keyframes_were_built(keyframes):
    rows = [{"source": "render"}] + [{"source": "nest"}] * 3
    pan = long_shot.take_geometry({"move": "pan_left", "keyframes": rows}, {"shift_step": 0.4}, keyframes, 40, 80)
    assert pan == {"kind": "shift", "slide": [-0.2, 0.0]}
    crane = long_shot.take_geometry({"move": "crane_up", "keyframes": rows}, {}, keyframes, 80, 80)
    assert crane == {"kind": "shift", "slide": [0.0, -0.3]}
    push = {"move": "push_in", "keyframes": [{"source": "nest"}] * 3 + [{"source": "render"}]}
    zoom = long_shot.take_geometry(push, {"nest_zoom": 1.6}, keyframes, 80, 80)
    assert zoom["kind"] == "nest" and len(zoom["transforms"]) == 3
    known = [np.eye(2, 3)] * 3
    assert long_shot.take_geometry(push, {}, keyframes, 40, 80, known)["transforms"] == known
    # Halfway pins change the legs; without their transforms there is nothing to go on.
    assert long_shot.take_geometry(push, {}, keyframes, 40, 80) is None
    assert long_shot.take_geometry({"move": "static", "keyframes": rows}, {}, keyframes, 80, 80) is None
    supplied = {"move": "pan_left", "keyframes": [{"source": "render"}, {"source": "file"}, {"source": "nest"}]}
    assert long_shot.take_geometry(supplied, {}, keyframes[:3], 80, 80) is None


# ── settings ─────────────────────────────────────────────────────────────

def test_join_settings_are_checked_and_stored():
    s = dict(long_shot.default_settings())
    assert long_shot._store_join_settings(s, {"pin_strength": "0.7", "detail_sigma": 12, "seam_report": "extended"})
    assert s["pin_strength"] == 0.7 and s["detail_sigma"] == 12.0 and s["seam_report"] == "extended"
    assert not long_shot._store_join_settings(s, {"pin_strength": 0.7})
    assert long_shot._store_join_settings(s, {"pin_strength": None, "pin_strength_low": 0})
    assert s["pin_strength"] == 1.0 and s["pin_strength_low"] == 0.0
    for bad in ({"pin_strength": 0}, {"pin_strength": 1.2}, {"pin_lead_frames": 4}, {"pin_soften": -1},
                {"join_repair_frames": 9}, {"detail_sigma": "wide"}, {"seam_report": "everything"}):
        with pytest.raises(long_shot.LongShotError):
            long_shot._store_join_settings(dict(s), bad)


@pytest.fixture()
def project(monkeypatch, tmp_path, keyframes):
    """A planned take with its keyframes made, in a scratch output folder."""
    root = tmp_path / "long_shots"
    root.mkdir()
    monkeypatch.setattr(long_shot, "root_dir", lambda: root)
    pid = "ls_0123456789ab"
    (root / pid).mkdir()
    layout = {"segments": 3, "keyframes": 4, "frames_per_segment": 17, "fps": 16, "segment_s": 1.0,
              "total_frames": 49, "total_s": 3.06}
    plan = {"move": "other", "camera": "a slow pan", "look": "", "motion": "the camera pans",
            "keyframes": [{"index": i, "t": float(i), "frame": "a view", "source": "file", "path": k,
                           "status": "done", "error": None} for i, k in enumerate(keyframes)],
            "segments": [{"index": i, "motion": "the camera pans", "path": None, "status": "done", "error": None,
                          "seed": None, "render_s": None} for i in range(3)]}
    long_shot.save({"id": pid, "brief": "a pan", "status": "keyframes_ready", "stage": None, "stage_started_at": None,
                    "layout": layout, "plan": plan, "final_path": None,
                    "settings": {**long_shot.default_settings(), "width": W, "height": H, "seed": 7,
                                 "even_push": False, "tone_sigma": 0}})
    return pid


def test_patching_a_join_setting_sends_the_take_back_to_render(project):
    p = long_shot.update_plan(project, {"settings": {"join_repair_frames": 2}})
    assert p["settings"]["join_repair_frames"] == 2
    assert {seg["status"] for seg in p["plan"]["segments"]} == {"stale"}
    with pytest.raises(long_shot.LongShotError, match="pin_strength runs from"):
        long_shot.update_plan(project, {"settings": {"pin_strength": 3}})
    assert long_shot.load(project)["settings"]["pin_strength"] == 1.0


def test_window_override_is_checked_and_sends_the_take_back(project):
    p = long_shot.update_plan(project, {"settings": {"window": {"overlap": 40, "fuse": "overlap-linear"}}})
    assert p["settings"]["window"] == {"overlap": 40, "fuse": "overlap-linear"}
    assert {seg["status"] for seg in p["plan"]["segments"]} == {"stale"}
    assert long_shot.update_plan(project, {"settings": {"window": None}})["settings"]["window"] is None
    for bad in ({"overlap": 42}, {"overlap": 80}, {"length": 80}, {"length": 161}, {"fuse": "average"},
                {"schedule": "looped_uniform"}, {"stride": 2}, "wide"):
        with pytest.raises(long_shot.LongShotError):
            long_shot.update_plan(project, {"settings": {"window": bad}})
    assert long_shot._window({}) is None and long_shot._window({"freenoise": 0}) == {"freenoise": False}


# ── the finished take ────────────────────────────────────────────────────

def _fake_render(clip):
    def render_take(**kwargs):
        out = Path(kwargs["out_dir"])
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"take_{time.time_ns()}.mp4"
        shutil.copyfile(clip, path)
        take = {"engine": "single_pass", "path": str(path), "segments": None, "interpolated": False,
                "seams": [16, 32], "prompt": "p"}
        if long_shot.join_pins_on(kwargs["settings"]):
            take["pins"] = {"pin_strength": kwargs["settings"]["pin_strength"]}
        return take
    return render_take


@pytest.fixture()
def clip(tmp_path, keyframes):
    world = cv2.resize(cv2.imread(keyframes[0]), (W * 3, H), interpolation=cv2.INTER_CUBIC)
    out = lts._Writer(str(tmp_path / "clip.mp4"), W, H, 16)
    for i in range(49):
        out.write(world[:, 4 * i:4 * i + W])
    out.close("the test clip")
    return str(tmp_path / "clip.mp4")


@needs_ffmpeg
def test_default_take_is_finished_as_before(project, clip, monkeypatch):
    monkeypatch.setattr(long_shot, "render_take", _fake_render(clip))
    p = long_shot.run_segments(project)
    assert p["status"] == "done", p.get("error")
    assert p["final_path"] == p["raw_path"]                      # nothing ran on it (tone is off in this take)
    assert "joins" not in p["render"] and "extended" not in p["seams"]
    assert set(p["seams"]) == {"blend_frames", "flag_ratio", "frames", "rows", "hardest_jumps"}


@needs_ffmpeg
def test_join_settings_run_after_the_render_and_are_recorded(project, clip, monkeypatch):
    monkeypatch.setattr(long_shot, "render_take", _fake_render(clip))
    long_shot.update_plan(project, {"settings": {"detail_sigma": 6, "join_repair_frames": 2, "pin_strength": 0.7,
                                                 "seam_report": "extended"}})
    p = long_shot.run_segments(project)
    assert p["status"] == "done", p.get("error")
    assert p["final_path"].endswith("_joins.mp4") and Path(p["final_path"]).is_file()
    assert Path(p["raw_path"]).with_name(Path(p["raw_path"]).stem + "_detail.mp4").is_file()
    joins = p["render"]["joins"]
    assert joins["pins"] == {"pin_strength": 0.7}
    assert joins["detail"]["frames"] == 49 and joins["repair"]["repaired"] == [16, 32]
    assert "path" not in joins["detail"] and "path" not in joins["repair"]
    assert p["seams"]["extended"]["summary"]["joins"] == 2
