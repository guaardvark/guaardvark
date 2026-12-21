"""Local projects and synthetic pictures. No model or worker is needed."""
from pathlib import Path

import pytest
from PIL import Image

from backend.services import long_shot as shot, long_take_history as history, long_take_timeline as timeline


@pytest.fixture()
def take(monkeypatch, tmp_path):
    monkeypatch.setattr(shot, "root_dir", lambda: tmp_path)
    p = shot.create("a room", 10, settings={"seed": 42, "engine": "single_pass"})
    keys = []
    for i in range(3):
        path = shot.project_dir(p["id"]) / "keyframes" / f"k{i}.png"
        Image.new("RGB", (128, 72), (20 * i, 10, 40)).save(path)
        keys.append(dict(index=i, t=i * 5, frame=str(i), path=str(path), status="done",
                         source="nest" if i else "render"))
    p.update(status="planned", plan=dict(move="pan_right", motion="pan", look="", camera="", keyframes=keys,
             segments=[dict(index=i, motion="pan", status="done", path=None) for i in range(2)]))
    return shot.save(p)


def test_undo_survives_picture_removal(take):
    pid = take["id"]
    key = Path(take["plan"]["keyframes"][1]["path"])
    before = key.read_bytes()
    shot.edit_keyframes(pid, delete=1)
    assert not key.exists()
    restored = history.change(pid, "undo")
    assert Path(restored["plan"]["keyframes"][1]["path"]).read_bytes() == before
    assert len(history.change(pid, "redo")["plan"]["keyframes"]) == 2
    history.change(pid, "undo")
    assert not shot.update_plan(pid, {"motion": "stop"})["redo"]


def test_versions_restore_delete_and_stop(take):
    pid = take["id"]
    for n in (1, 2):
        p = shot.current(pid)
        shot._begin(p, "segments")
        file = shot.project_dir(pid) / f"clip{n}.mp4"
        file.touch()
        p.update(final_path=str(file), raw_path=str(file), render={"seconds": n}, seams={"frames": n})
        p["settings"]["seed"] = n
        assert shot._end(p, status="done")
    first, second = p["versions"]
    assert history.change(pid, "restore", first["id"])["settings"]["seed"] == 1
    with pytest.raises(shot.LongShotError):
        history.change(pid, "delete", first["id"])
    history.change(pid, "delete", second["id"])
    assert not file.exists()
    p = shot.mark_running(pid, "segments")
    with pytest.raises(shot.LongShotError, match="running"):
        history.change(pid, "undo")
    shot.release(pid, "interrupted")
    assert not shot._end(p, status="done")
    assert len(shot.load(pid)["versions"]) == 1


def test_camera_pins_and_duration(take, tmp_path, monkeypatch):
    p = shot.update_plan(take["id"], {"segments": [{"index": 0, "frames": 60, "ease": "in"},
                                                    {"index": 1, "direction": "crane_up"}]})
    assert p["layout"]["total_frames"] == 141
    assert p["duration_s"] == 8.75
    assert p["plan"]["keyframes"][1]["t"] == 3.75
    assert p["plan"]["keyframes"][2]["status"] == "stale"
    paths, prompts, frames = timeline.prepare(p, ["pan", "pan"], tmp_path / "pins")
    assert frames[0] == 0 and 60 in frames and frames[-1] == 140
    assert all(v % 4 == 0 for v in frames)
    assert max(b - a for a, b in zip(frames, frames[1:])) <= 40
    calls = []
    monkeypatch.setattr(shot, "_render_clip", lambda **kw: calls.append(kw) or "out.mp4")
    result = shot.render_take(keyframes=paths, prompts=prompts, settings=p["settings"], out_dir=tmp_path,
                              owner=p["id"], frames_per_segment=81, pin_frames=frames)
    assert calls[0]["frames"] == 141
    assert [pin["frame"] for pin in calls[0]["pinned"]] == frames
    assert result["seams"] == [v * 2 for v in frames[1:-1]]


@pytest.mark.parametrize("change", [{"frames": 43}, {"frames": 84}, {"frames": 4}, {"direction": "push_in"},
                                    {"ease": "invalid"}, {"frames": 40, "turn": {"start_s": 1, "length_s": 2}}])
def test_invalid_edit_is_atomic(take, change):
    with pytest.raises(shot.LongShotError):
        shot.update_plan(take["id"], {"segments": [{"index": 0, **change}]})
    assert shot.load(take["id"]) == take


def test_turn_follows_shortened_stretch(take):
    p = shot.update_plan(take["id"], {"segments": [{"index": 0, "frames": 40}, {"index": 1, "turn": True}]})
    assert [r["frame"] for r in shot.turn_pins(p["plan"], p["layout"])] == [64, 84]


def test_range_has_independent_media_and_rebased_times(take):
    draft = timeline.fork(take["id"], {"mode": "range", "start": 1, "end": 2})
    assert draft["status"] == "keyframes_ready" and draft["duration_s"] == 5
    assert draft["settings"]["seed"] == take["settings"]["seed"]
    keys = draft["plan"]["keyframes"]
    assert [key["t"] for key in keys] == [0, 5]
    assert keys[0]["source"] == "file"
    assert shot.load(take["id"]) == take
    shot.delete(take["id"])
    assert all(Path(key["path"]).exists() for key in keys)


def test_continuation_draft_starts_at_last_frame(take, monkeypatch):
    options = {"mode": "continue", "duration_s": 5, "brief": "Into the street"}
    with pytest.raises(shot.LongShotError):
        timeline.fork(take["id"], options)
    src = take["plan"]["keyframes"][-1]["path"]
    video = shot.project_dir(take["id"]) / "take.mp4"
    video.touch()
    take.update(final_path=str(video), status="done")
    shot.save(take)
    monkeypatch.setattr(shot, "_last_frames", lambda *args: [src])
    draft = timeline.fork(take["id"], options)
    assert draft["status"] == "new" and draft["brief"] == options["brief"]
    assert Path(draft["start_image"]).read_bytes() == Path(src).read_bytes()


def test_public_history_and_mcp_summary(take, monkeypatch):
    from flask import Flask
    from backend.api import long_shot_api
    from backend.tools import long_take_tools

    monkeypatch.setattr(long_shot_api, "_lightning_installed", lambda model: False)
    monkeypatch.setattr(shot, "render_estimate", lambda *args: None)
    app = Flask(__name__)
    app.register_blueprint(long_shot_api.bp)
    client = app.test_client()
    url = "/api/long-shot/" + take["id"]
    video = shot.project_dir(take["id"]) / "take.mp4"
    video.touch()
    take.update(final_path=str(video), status="done", seams={"extended": {"rows": [{"flags": ["speed"], "frame": 80}]}})
    shot.save(take)
    result = client.patch(url + "/plan", json={"segments": [{"index": 0, "frames": 64}]})
    assert result.status_code == 200
    data = result.get_json()
    assert data["can_undo"] and "undo" not in data and "state" not in data["versions"][0]
    assert data["versions"][0]["url"] == data["final_url"]
    summary = long_take_tools.describe(long_take_tools.LongTakeStepTool(), shot.load(take["id"]))
    assert "Saved render versions: 1" in summary and "Review frame 80: speed" in summary
    assert "Stretch 1: 4 s" in summary
    assert client.post(url + "/history", json={"action": "undo"}).get_json()["can_redo"]
    assert client.post(url + "/fork", json={"mode": "range", "start": 1, "end": 2}).status_code == 201
