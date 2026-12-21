"""Plan again keeps every picture the person put in the keyframe row.

A local take with real picture files; the choreographer (the chat model) and
the start/end captioner (the vision model) are replaced, and what they are
asked is read back.
"""
import pytest
from PIL import Image

from backend.services import long_shot as shot


@pytest.fixture()
def take(monkeypatch, tmp_path):
    monkeypatch.setattr(shot, "root_dir", lambda: tmp_path)
    p = shot.create("a snowy valley", 15, settings={"engine": "single_pass"})
    count = p["layout"]["keyframes"]
    assert count >= 4
    keys = []
    for i in range(count):
        path = shot.project_dir(p["id"]) / "keyframes" / f"k{i}.png"
        Image.new("RGB", (64, 36), (40 * i, 30, 60)).save(path)
        source = "file" if i in (0, 2) else "render"
        keys.append(dict(index=i, t=i * 5.0, frame=f"old text {i}", path=str(path), status="done", source=source,
                         **({"seen": {"path": str(path), "text": f"read {i}"}} if i == 2 else {})))
    p.update(status="keyframes_ready", plan=dict(
        move="other", look="Claymation.", camera="A sideways track.", keyframes=keys,
        segments=[dict(index=i, motion=f"note {i}", status="done", path=None) for i in range(count - 1)]))
    shot.save(p)
    asked = {}

    def choreograph(brief, layout, **kwargs):
        asked.update(kwargs)
        n = layout["keyframes"]
        return {"chat_model": "m", "continuity_reviewed": False, "title": "t", "move": "other", "camera": "c",
                "look": "l",
                "keyframes": [dict(index=i, t=i * 5.0, frame=f"new text {i}", source="render", path=None,
                                   status="pending", error=None) for i in range(n)],
                "segments": [dict(index=i, motion=f"new note {i}", path=None, status="pending", error=None,
                                  seed=None, render_s=None) for i in range(n - 1)]}

    monkeypatch.setattr(shot, "choreograph", choreograph)
    monkeypatch.setattr(shot, "_caption", lambda path: f"caption of {path.rsplit('/', 1)[-1]}")
    return {"id": p["id"], "asked": asked, "keys": keys}


def test_plan_again_keeps_every_supplied_picture_at_its_slot(take):
    before = len(shot.load(take["id"]).get("undo", []))
    p = shot.run_plan(take["id"])
    assert p["status"] == "planned", p.get("error")
    keys = p["plan"]["keyframes"]
    for i in (0, 2):
        old = take["keys"][i]
        assert keys[i]["source"] == "file" and keys[i]["path"] == old["path"] and keys[i]["status"] == "done"
    # "old text" was the planner's words for the pictures these replaced: the
    # opening keeps the new plan's text (written from its caption), the middle
    # one takes the wand's reading of it.
    assert keys[0]["frame"] == "new text 0"
    assert keys[2]["frame"] == "read 2" and keys[2]["frame_of"] == take["keys"][2]["path"]
    assert keys[2]["seen"] == {"path": take["keys"][2]["path"], "text": "read 2"}
    # Drawn keyframes are planned again.
    assert keys[1]["source"] == "render" and keys[1]["path"] is None and keys[1]["frame"] == "new text 1"
    assert keys[-1]["path"] is None
    # The choreographer is told about the picture kept between the ends, by the wand's reading of it.
    assert take["asked"]["kept"] == {2: "read 2"}
    assert take["asked"]["start_caption"] == "caption of k0.png" and take["asked"]["end_caption"] is None
    assert len(p["undo"]) == before + 1


def test_the_choreographer_is_told_which_pictures_stay():
    user = shot._choreographer_user("a valley", shot.segment_layout(15), None, None, None, {2: "a red barn"})
    assert "Keyframe 2 is an existing picture that stays in the shot (keyframe 2 describes it): a red barn" in user


def test_a_picture_put_over_a_planned_keyframe_is_described_from_itself(take):
    """Upload a picture over keyframe 1 (planned text "old text 1") and plan again."""
    pid = take["id"]
    src = take["keys"][1]["path"].replace("k1.png", "upload.png")
    Image.new("RGB", (64, 36), (200, 200, 20)).save(src)
    shot.update_plan(pid, {"keyframes": [{"index": 1, "path": src}]})
    p = shot.run_plan(pid)
    assert p["status"] == "planned", p.get("error")
    kept = p["plan"]["keyframes"][1]
    assert kept["source"] == "file" and kept["path"] != take["keys"][1]["path"]
    caption = f"caption of {kept['path'].rsplit('/', 1)[-1]}"
    assert take["asked"]["kept"][1] == caption
    assert "old text 1" not in take["asked"]["kept"].values()
    assert kept["frame"] == caption


def test_text_the_person_typed_for_a_kept_picture_stays(take):
    pid = take["id"]
    shot.update_plan(pid, {"keyframes": [{"index": 0, "frame": "the snowy gate at dawn"}]})
    p = shot.run_plan(pid)
    assert p["status"] == "planned", p.get("error")
    assert p["plan"]["keyframes"][0]["frame"] == "the snowy gate at dawn"
    # Typed first, then a new picture put over it: the text was the old picture's.
    src = take["keys"][0]["path"].replace("k0.png", "later.png")
    Image.new("RGB", (64, 36), (10, 200, 20)).save(src)
    shot.update_plan(pid, {"keyframes": [{"index": 0, "path": src}]})
    p = shot.run_plan(pid)
    assert p["plan"]["keyframes"][0]["frame"] == "new text 0"
