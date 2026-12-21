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
OFF = {"pin_strength": 1.0, "pin_strength_low": None, "pin_soften": 0.0, "pin_grain": 0.0, "detail_sigma": 0}
DEFAULTS = {**OFF, "pin_strength": 0.7}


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


def _take(keyframes, tmp_path, **settings):
    return long_shot.render_take(
        keyframes=keyframes, prompts=["a slow pan"] * (len(keyframes) - 1),
        settings={**long_shot.default_settings(), "engine": "single_pass", "width": W, "height": H, "seed": 7, **settings},
        out_dir=tmp_path / "segments", owner="ls_test", frames_per_segment=41)


# ── defaults ─────────────────────────────────────────────────────────────

def test_a_new_take_softens_its_inner_keyframes_and_nothing_else():
    defaults = long_shot.default_settings()
    assert {k: defaults[k] for k in OFF} == DEFAULTS
    assert set(long_shot.JOIN_SETTINGS) == set(OFF)
    # Every render measures its joins in full; there is no setting for it.
    assert "seam_report" not in defaults
    assert long_shot.join_pins_on(defaults)
    assert not long_shot.join_pins_on({**defaults, "pin_strength": 1.0})
    # A take made before these settings existed carries none of them.
    assert not long_shot.join_pins_on({"width": W, "height": H})


def test_default_take_pins_its_inner_keyframes_at_the_default_strength(keyframes, rendered, tmp_path):
    take = _take(keyframes, tmp_path)
    assert rendered[0]["pinned"] == [{"path": k, "frame": i * 40, **({"strength": 0.7} if 0 < i < 3 else {})}
                                     for i, k in enumerate(keyframes)]
    assert take["pins"]["pin_strength"] == 0.7


def test_a_turns_hold_pins_stay_exact(keyframes, rendered, tmp_path):
    long_shot.render_take(
        keyframes=keyframes, prompts=["a slow pan"] * 3,
        settings={**long_shot.default_settings(), "engine": "single_pass", "width": W, "height": H, "seed": 7},
        out_dir=tmp_path / "segments", owner="ls_test", frames_per_segment=41,
        extra_pins=[{"path": keyframes[0], "frame": 20}])
    rows = {row["frame"]: row for row in rendered[0]["pinned"]}
    assert "strength" not in rows[20] and rows[40]["strength"] == 0.7


def test_exact_pins_render_as_before(keyframes, rendered, tmp_path):
    take = _take(keyframes, tmp_path, pin_strength=1.0)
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
    _take(keyframes, tmp_path, pin_strength=1.0, pin_strength_low=0.2)
    assert rendered[0]["pinned"][1] == {"path": keyframes[1], "frame": 40, "strength_low": 0.2}


def test_prepared_pins_are_written_at_the_video_size(keyframes, rendered, tmp_path):
    big = [_picture(tmp_path / f"big{i}.png", i, (W * 2, H * 2)) for i in range(3)]
    take = _take(big, tmp_path, pin_strength=1.0, pin_soften=0.8)
    pins = rendered[0]["pinned"]
    assert [p["frame"] for p in pins] == [0, 40, 80] and all("strength" not in p for p in pins)
    for pin, src in zip(pins, big):
        assert pin["path"] != src and Image.open(pin["path"]).size == (W, H)
    assert take["pins"]["pin_soften"] == 0.8


# ── settings ─────────────────────────────────────────────────────────────

def test_join_settings_are_checked_and_stored():
    s = dict(long_shot.default_settings())
    assert long_shot._store_join_settings(s, {"pin_strength": "0.7", "detail_sigma": 12})
    assert s["pin_strength"] == 0.7 and s["detail_sigma"] == 12.0
    assert not long_shot._store_join_settings(s, {"pin_strength": 0.7})
    assert long_shot._store_join_settings(s, {"pin_strength": None, "pin_strength_low": 0})
    assert s["pin_strength"] == 0.7 and s["pin_strength_low"] == 0.0
    for bad in ({"pin_strength": 0}, {"pin_strength": 1.2}, {"pin_soften": -1}, {"pin_grain": 9},
                {"detail_sigma": "wide"}):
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
                    "settings": {**long_shot.default_settings(), "engine": "single_pass", "width": W, "height": H, "seed": 7,
                                 "even_push": False, "tone_sigma": 0}})
    return pid


def test_patching_a_join_setting_sends_the_take_back_to_render(project):
    p = long_shot.update_plan(project, {"settings": {"detail_sigma": 2}})
    assert p["settings"]["detail_sigma"] == 2
    assert {seg["status"] for seg in p["plan"]["segments"]} == {"stale"}
    with pytest.raises(long_shot.LongShotError, match="pin_strength runs from"):
        long_shot.update_plan(project, {"settings": {"pin_strength": 3}})
    assert long_shot.load(project)["settings"]["pin_strength"] == 0.7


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
    assert p["render"]["joins"] == {"pins": {"pin_strength": 0.7}}
    # Detail and motion at the joins are always measured.
    assert set(p["seams"]) == {"blend_frames", "flag_ratio", "frames", "rows", "hardest_jumps", "extended"}
    assert p["seams"]["extended"]["summary"]["joins"] == 2


@needs_ffmpeg
def test_join_settings_run_after_the_render_and_are_recorded(project, clip, monkeypatch):
    monkeypatch.setattr(long_shot, "render_take", _fake_render(clip))
    long_shot.update_plan(project, {"settings": {"detail_sigma": 6, "pin_strength": 0.7}})
    p = long_shot.run_segments(project)
    assert p["status"] == "done", p.get("error")
    assert p["final_path"].endswith("_detail.mp4") and Path(p["final_path"]).is_file()
    joins = p["render"]["joins"]
    assert joins["pins"] == {"pin_strength": 0.7}
    assert joins["detail"]["frames"] == 49 and "path" not in joins["detail"]
    assert p["seams"]["extended"]["summary"]["joins"] == 2


@needs_ffmpeg
def test_a_failed_pass_keeps_the_finished_render(project, clip, monkeypatch):
    from backend.services import long_take_seams

    def broken(*_args, **_kwargs):
        raise RuntimeError("out of memory")

    monkeypatch.setattr(long_shot, "render_take", _fake_render(clip))
    monkeypatch.setattr(long_take_seams, "stabilize_detail", broken)
    long_shot.update_plan(project, {"settings": {"detail_sigma": 6}})
    p = long_shot.run_segments(project)
    assert p["status"] == "done", p.get("error")
    assert p["final_path"] == p["raw_path"] and Path(p["final_path"]).is_file()
    assert p["render"]["joins"]["failed"] == {"detail": "out of memory"}
    assert p["seams"]["rows"]


def test_a_client_that_still_sends_seam_report_is_not_refused(project):
    p = long_shot.update_plan(project, {"settings": {"seam_report": "extended"}})
    assert "seam_report" not in p["settings"]
    assert not long_shot._store_join_settings(dict(p["settings"]), {"seam_report": "everything"})
