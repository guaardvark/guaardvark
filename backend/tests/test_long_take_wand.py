"""The wand between keyframes, with the vision and writing models replaced."""
import pytest
from PIL import Image

from backend.services import long_shot as shot, long_take_wand as wand


@pytest.fixture()
def take(monkeypatch, tmp_path):
    monkeypatch.setattr(shot, "root_dir", lambda: tmp_path)
    p = shot.create("a valley", 10)
    keys = []
    for i in range(3):
        path = shot.project_dir(p["id"]) / "keyframes" / f"k{i}.png"
        Image.new("RGB", (64, 36), (50 * i, 20, 40)).save(path)
        keys.append(dict(index=i, t=i * 5, frame=f"text of keyframe {i}", path=str(path), status="done", source="file"))
    p.update(status="keyframes_ready", plan=dict(move="other", look="Claymation.", camera="A sideways track.",
             keyframes=keys, segments=[dict(index=i, motion=f"old note {i}", status="done", path=None) for i in range(2)]))
    shot.save(p)
    asked = []
    monkeypatch.setattr(wand, "_see", lambda path: f"picture {path.rsplit('/', 1)[-1]}")
    monkeypatch.setattr(wand, "_writer", lambda: {"model": "m", "options": {}, "keep_alive": None, "status": None})
    monkeypatch.setattr(wand, "_ask", lambda writer, user: asked.append(user) or "The camera glides right past the snowman.")
    return {"id": p["id"], "asked": asked, "monkeypatch": monkeypatch}


def test_the_wand_reads_both_pictures_and_suggests_without_saving(take):
    monkeypatch = take["monkeypatch"]
    monkeypatch.setattr(wand, "_gpu_held", lambda: False)
    out = shot.suggest_note(take["id"], 1)
    assert out == {"index": 1, "note": "The camera glides right past the snowman.", "pictures_read": True, "status": None}
    user = take["asked"][0]
    assert "Picture A (start of the stretch): picture k1.png" in user and "Picture B (end of the stretch): picture k2.png" in user
    assert "old note 1" in user and "old note 0" in user
    p = shot.load(take["id"])
    assert p["plan"]["segments"][1]["motion"] == "old note 1"
    # Each picture is read once and kept on its keyframe.
    assert p["plan"]["keyframes"][2]["seen"] == {"path": p["plan"]["keyframes"][2]["path"], "text": "picture k2.png"}


def test_while_a_job_holds_the_gpu_no_picture_is_read(take):
    monkeypatch = take["monkeypatch"]
    monkeypatch.setattr(wand, "_gpu_held", lambda: True)
    monkeypatch.setattr(wand, "_see", lambda path: pytest.fail("a vision model was asked while the GPU was held"))
    out = shot.suggest_note(take["id"], 0)
    assert out["pictures_read"] is False and "were not read" in out["status"]
    assert "Picture A (start of the stretch): text of keyframe 0" in take["asked"][0]


def test_a_kept_description_is_used_while_the_gpu_is_held(take):
    monkeypatch = take["monkeypatch"]
    monkeypatch.setattr(wand, "_gpu_held", lambda: False)
    shot.suggest_note(take["id"], 0)
    monkeypatch.setattr(wand, "_gpu_held", lambda: True)
    out = shot.suggest_note(take["id"], 0)
    assert out["pictures_read"] is True
    assert "picture k0.png" in take["asked"][-1]


def test_a_long_instruction_and_an_unknown_stretch_are_refused(take):
    take["monkeypatch"].setattr(wand, "_gpu_held", lambda: False)
    with pytest.raises(shot.LongShotError, match="instruction"):
        shot.suggest_note(take["id"], 0, "x" * 400)
    with pytest.raises(shot.LongShotError, match="no stretch"):
        shot.suggest_note(take["id"], 5)
