"""The render queue: renders of a take as it stood, while the take stays editable.

Local projects and synthetic files; the Celery dispatch is replaced, and a
finished render is written to disk the way the segments stage leaves it.
"""
from pathlib import Path

import pytest
from PIL import Image

from backend.services import long_shot as shot


@pytest.fixture()
def take(monkeypatch, tmp_path):
    monkeypatch.setattr(shot, "root_dir", lambda: tmp_path)
    sent = []

    def fake_start(pid, stage, task, *args):
        shot.mark_running(pid, stage, f"task-{pid}")
        sent.append((pid, stage, task, args))
        return f"task-{pid}"

    monkeypatch.setattr(shot, "start_stage", fake_start)
    p = shot.create("a valley", 10, settings={"seed": 3, "engine": "single_pass"})
    keys = []
    for i in range(3):
        path = shot.project_dir(p["id"]) / "keyframes" / f"k{i}.png"
        Image.new("RGB", (128, 72), (40 * i, 30, 60)).save(path)
        keys.append(dict(index=i, t=i * 5, frame=f"frame {i}", path=str(path), status="done", source="file"))
    p.update(status="keyframes_ready", plan=dict(
        move="other", look="Claymation.", camera="A sideways track.", keyframes=keys,
        segments=[dict(index=i, motion=f"stretch {i}", status="done", path=None) for i in range(2)]))
    shot.save(p)
    return {"id": p["id"], "sent": sent}


def _finish(child_id: str, name: str = "take_1") -> None:
    """Leave a child the way a finished segments stage does."""
    c = shot.load(child_id)
    seg_dir = shot.project_dir(child_id) / "segments"
    seg_dir.mkdir(parents=True, exist_ok=True)
    raw, tone = seg_dir / f"{name}.mp4", seg_dir / f"{name}_tone.mp4"
    raw.write_bytes(b"raw")
    tone.write_bytes(b"tone")
    c.update(status="done", stage_started_at=None, raw_path=str(raw), final_path=str(tone),
             render={"seconds": 12.5, "prompt": "p"}, seams={"frames": 10})
    shot.save(c)


def test_queueing_leaves_the_take_editable(take):
    pid = take["id"]
    p = shot.queue_render(pid)
    assert p["status"] != "running"
    (child_id, stage, task, _), = take["sent"]
    assert (stage, task) == ("segments", "long_shot.segments")
    assert shot.load(child_id)["parent"] == pid
    # The take can be changed and queued again while the first render waits.
    shot.update_plan(pid, {"segments": [{"index": 0, "motion": "stretch 0, slower"}]})
    shot.queue_render(pid)
    assert [row["status"] for row in shot.queue_view(shot.current(pid))] == ["queued", "queued"]


def test_a_queued_render_freezes_the_take_as_it_was(take):
    pid = take["id"]
    shot.queue_render(pid)
    child_id = take["sent"][0][0]
    shot.update_plan(pid, {"segments": [{"index": 1, "motion": "changed after queueing"}]})
    assert shot.load(child_id)["plan"]["segments"][1]["motion"] == "stretch 1"


def test_a_finished_render_becomes_the_takes_newest_and_keeps_the_one_before(take):
    pid = take["id"]
    shot.queue_render(pid)
    first = take["sent"][0][0]
    _finish(first, "take_1")
    p = shot.current(pid)
    assert Path(p["final_path"]).parent == shot.project_dir(pid) / "segments"
    assert Path(p["final_path"]).read_bytes() == b"tone"
    assert not shot.project_dir(first).exists()
    assert shot.queue_view(p)[0]["status"] == "done"
    shot.queue_render(pid)
    _finish(take["sent"][1][0], "take_2")
    p = shot.current(pid)
    assert Path(p["final_path"]).name == "take_2_tone.mp4"
    assert [Path(v["state"]["final_path"]).name for v in p["versions"]] == ["take_1_tone.mp4", "take_2_tone.mp4"]


def test_a_render_of_an_older_plan_is_marked_out_of_date(take):
    pid = take["id"]
    shot.queue_render(pid)
    shot.update_plan(pid, {"segments": [{"index": 0, "motion": "changed while it rendered"}]})
    _finish(take["sent"][0][0])
    assert shot.current(pid)["final_stale"] is True


def test_a_failed_or_removed_render_leaves_the_take_alone(take):
    pid = take["id"]
    shot.queue_render(pid)
    shot.queue_render(pid)
    failed, other = take["sent"][0][0], take["sent"][1][0]
    c = shot.load(failed)
    c.update(status="failed", error="out of memory", stage_started_at=None)
    shot.save(c)
    rows = {row["id"]: row for row in shot.queue_view(shot.current(pid))}
    assert rows[failed]["status"] == "failed" and rows[failed]["error"] == "out of memory"
    p = shot.remove_queued(pid, other)
    assert not shot.project_dir(other).exists()
    assert [row["id"] for row in shot.queue_view(p)] == [failed]
    assert not p.get("final_path")


def test_queued_renders_stay_out_of_the_list_and_go_with_their_take(take):
    pid = take["id"]
    shot.queue_render(pid)
    child_id = take["sent"][0][0]
    assert [row["id"] for row in shot.list_projects()] == [pid]
    shot.stop(child_id)
    shot.delete(pid)
    assert not shot.project_dir(child_id).exists()


def test_the_take_needs_its_pictures_first(take):
    pid = take["id"]
    p = shot.load(pid)
    p["plan"]["keyframes"][1]["status"] = "pending"
    shot.save(p)
    with pytest.raises(shot.LongShotError, match="keyframe pictures"):
        shot.queue_render(pid)


def test_an_unchanged_take_keeps_its_render_current(take):
    pid = take["id"]
    shot.queue_render(pid)
    _finish(take["sent"][0][0])
    assert shot.current(pid)["final_stale"] is False


@pytest.mark.parametrize("patch", [{"camera": "A slow push in."}, {"look": "Watercolor."}])
def test_a_render_made_with_an_older_camera_or_look_is_out_of_date(take, patch):
    pid = take["id"]
    shot.queue_render(pid)
    shot.update_plan(pid, patch)
    _finish(take["sent"][0][0])
    assert shot.current(pid)["final_stale"] is True


def test_a_stretch_by_stretch_render_is_out_of_date_when_a_note_changes(take):
    pid = take["id"]
    shot.update_plan(pid, {"settings": {"prompt_schedule": "stretches"},
                           "motion": "The camera drifts right, written whole."})
    shot.queue_render(pid)
    # The take's one text stays the whole text; only a note changes.
    shot.update_plan(pid, {"segments": [{"index": 1, "motion": "changed while it rendered"}]})
    assert shot._take_motion(shot.load(pid)["plan"]) == "The camera drifts right, written whole."
    _finish(take["sent"][0][0])
    assert shot.current(pid)["final_stale"] is True
