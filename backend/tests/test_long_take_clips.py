"""Long takes made clip by clip: one stored clip per picture, each landing on
the next picture and the last running free. Local takes with real picture
files; nothing renders (the video call is replaced where a test needs one)."""
from pathlib import Path

import pytest
from PIL import Image

from backend.services import long_shot


@pytest.fixture()
def takes(tmp_path, monkeypatch):
    root = tmp_path / "takes"
    root.mkdir()
    monkeypatch.setattr(long_shot, "root_dir", lambda: root)
    return root


def png(folder, name, color=(40, 90, 160)):
    path = Path(folder) / f"{name}.png"
    Image.new("RGB", (64, 64), color).save(path)
    return str(path)


def pictures_take(folder, count, title="Hill"):
    return long_shot.create(title=title, pictures=[png(folder, f"p{i}", (20 * i % 255, 90, 160)) for i in range(count)])


def test_clip_layout_has_no_upper_limit():
    lay = long_shot.clip_layout(240)
    assert (lay["segments"], lay["keyframes"], lay["segment_s"]) == (240, 240, 5.0)
    assert lay["total_frames"] == 240 * 80 + 1


def test_new_takes_are_clip_by_clip():
    assert long_shot.default_settings()["engine"] == "clips"


def test_take_from_pictures_alone(takes, tmp_path):
    p = long_shot.create(title="Hill", pictures=[png(tmp_path, "a"), png(tmp_path, "b"), png(tmp_path, "c")])
    plan = p["plan"]
    assert p["status"] == "keyframes_ready" and p["duration_s"] == 15.0
    assert [k["source"] for k in plan["keyframes"]] == ["file"] * 3
    assert len(plan["segments"]) == 3 and all(s["status"] == "pending" for s in plan["segments"])
    assert len({r["id"] for r in plan["keyframes"] + plan["segments"]}) == 6
    assert all(str(takes) in k["path"] for k in plan["keyframes"])  # copied into the take
    assert long_shot.load(p["id"])["title"] == "Hill"


def test_one_picture_is_a_take(takes, tmp_path):
    p = long_shot.create(title="One", pictures=[png(tmp_path, "a")])
    assert p["duration_s"] == 5.0 and len(p["plan"]["segments"]) == 1


def test_needs_a_brief_or_a_picture(takes):
    with pytest.raises(long_shot.LongShotError, match="a brief or a picture"):
        long_shot.create(title="Empty")


def test_brief_take_counts_pictures_from_seconds(takes):
    p = long_shot.create("a walk", 25)
    assert p["layout"]["keyframes"] == 5 and p["layout"]["segments"] == 5


def test_brief_take_keeps_the_planner_limit(takes):
    with pytest.raises(long_shot.LongShotError, match="60"):
        long_shot.create("a walk", 65)


def test_prompt_leaves_out_an_empty_camera():
    assert "Camera:" not in long_shot._prompt({"camera": "", "look": "clay"}, "she waves")


def test_explicit_single_pass_is_unchanged(takes):
    p = long_shot.create("a walk", 20, settings={"engine": "single_pass"})
    assert p["layout"]["keyframes"] == 5 and p["layout"]["segments"] == 4


def _planner(monkeypatch):
    def choreograph(brief, layout, **kwargs):
        n = layout["keyframes"]
        assert layout["segments"] == n - 1
        return {"chat_model": "m", "continuity_reviewed": False, "title": "t", "move": "other", "camera": "c",
                "look": "l",
                "keyframes": [dict(index=i, t=i * 5.0, frame=f"planned k{i}", source="render", path=None,
                                   status="pending", error=None) for i in range(n)],
                "segments": [dict(index=i, motion=f"planned m{i}", path=None, status="pending", error=None,
                                  seed=None, render_s=None, by_hand=False) for i in range(n - 1)]}
    monkeypatch.setattr(long_shot, "choreograph", choreograph)
    monkeypatch.setattr(long_shot, "_caption", lambda path: "a caption")


def test_planned_take_has_a_clip_for_every_picture(takes, monkeypatch):
    _planner(monkeypatch)
    p = long_shot.run_plan(long_shot.create("a walk", 15)["id"])
    assert p["status"] == "planned", p.get("error")
    plan = p["plan"]
    assert len(plan["keyframes"]) == 3 and len(plan["segments"]) == 3
    assert [s["motion"] for s in plan["segments"]] == ["planned m0", "planned m1", ""]
    assert all(r.get("id") for r in plan["keyframes"] + plan["segments"])


def test_planned_five_seconds_is_one_picture(takes, monkeypatch):
    _planner(monkeypatch)
    p = long_shot.run_plan(long_shot.create("a walk", 5)["id"])
    assert p["status"] == "planned", p.get("error")
    assert len(p["plan"]["keyframes"]) == 1
    assert [s["motion"] for s in p["plan"]["segments"]] == ["planned m0"]


# ── what a clip was made from decides its state ──────────────────────────

@pytest.fixture()
def take3(takes, tmp_path):
    return pictures_take(tmp_path, 3)


def made(take, i):
    """Store a clip for row ``i`` as a render would: a file, and what it was made from."""
    p = long_shot.load(take["id"])
    path = long_shot.project_dir(p["id"]) / "segments" / f"seg{i}_{len(list((long_shot.project_dir(p['id']) / 'segments').iterdir()))}.mp4"
    path.write_bytes(b"clip")
    p["plan"]["segments"][i].update(path=str(path), made_from=long_shot.clip_inputs(p, i), status="done")
    return long_shot.save(p)


def states(p):
    return [long_shot.clip_state(p, i) for i in range(len(p["plan"]["segments"]))]


def test_a_clip_not_rendered_is_not_made(take3):
    assert states(long_shot.load(take3["id"])) == ["not_made"] * 3


def test_last_clip_has_no_end_picture(take3):
    p = long_shot.load(take3["id"])
    assert long_shot.clip_inputs(p, 1)["end"] == p["plan"]["keyframes"][2]["path"]
    assert long_shot.clip_inputs(p, 2)["end"] is None


def test_untouched_clip_is_ready(take3):
    made(take3, 0)
    assert long_shot.clip_state(long_shot.load(take3["id"]), 0) == "ready"


def test_changed_note_only_touches_its_clip(take3):
    for i in range(3):
        made(take3, i)
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "motion": "she turns"}]})
    assert states(p) == ["ready", "out_of_date", "ready"]
    assert [s["status"] for s in p["plan"]["segments"]] == ["done", "stale", "done"]
    assert Path(p["plan"]["segments"][1]["path"]).is_file()


def test_note_typed_back_is_ready_again(take3):
    for i in range(3):
        made(take3, i)
    long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "motion": "she turns"}]})
    p = long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "motion": ""}]})
    assert long_shot.clip_state(p, 1) == "ready" and p["plan"]["segments"][1]["status"] == "done"


def test_replaced_picture_touches_the_clips_on_both_sides(take3, tmp_path):
    for i in range(3):
        made(take3, i)
    p = long_shot.update_plan(take3["id"], {"keyframes": [{"index": 1, "path": png(tmp_path, "new")}]})
    assert states(p) == ["out_of_date", "out_of_date", "ready"]


def test_missing_file_reads_as_not_made(take3):
    made(take3, 0)
    Path(long_shot.load(take3["id"])["plan"]["segments"][0]["path"]).unlink()
    assert long_shot.clip_state(long_shot.load(take3["id"]), 0) == "not_made"


def test_look_change_touches_every_clip(take3):
    for i in range(3):
        made(take3, i)
    p = long_shot.update_plan(take3["id"], {"look": "watercolor"})
    assert states(p) == ["out_of_date"] * 3


def test_size_change_touches_every_clip(take3):
    for i in range(3):
        made(take3, i)
    p = long_shot.update_plan(take3["id"], {"settings": {"size": "draft"}})
    assert states(p) == ["out_of_date"] * 3


def test_undo_brings_a_clip_back_without_a_render(take3):
    from backend.services import long_take_history
    for i in range(3):
        made(take3, i)
    long_shot.update_plan(take3["id"], {"segments": [{"index": 1, "motion": "she turns"}]})
    p = long_take_history.change(take3["id"], "undo")
    assert states(p) == ["ready"] * 3 and p["plan"]["segments"][1]["status"] == "done"
    assert p["status"] == "keyframes_ready"  # its pictures are there: clips can be made


def test_whole_take_text_is_refused_on_a_clip_take(take3):
    with pytest.raises(long_shot.LongShotError, match="clip by clip"):
        long_shot.update_plan(take3["id"], {"motion": "one long move"})
    with pytest.raises(long_shot.LongShotError, match="clip by clip"):
        long_shot.update_plan(take3["id"], {"segments": [{"index": 0, "frames": 44}]})
