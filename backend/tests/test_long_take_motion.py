"""The take's one motion text: made from the stretch notes unless written as a whole.

Local projects and synthetic pictures; no model or worker is needed. The case
behind it: a planned take froze its text at plan time, so note edits never
reached the render and a deleted stretch's sentence went to every render after.
"""
import pytest
from PIL import Image

from backend.services import long_shot as shot, long_take_timeline as timeline

NOTES = ["The camera tracks right past the snowman.", "The camera glides down the empty slope.",
         "The camera reaches the camp."]


@pytest.fixture()
def take(monkeypatch, tmp_path):
    monkeypatch.setattr(shot, "root_dir", lambda: tmp_path)
    p = shot.create("a valley", 15, settings={"seed": 7, "engine": "single_pass"})
    keys = []
    for i in range(4):
        path = shot.project_dir(p["id"]) / "keyframes" / f"k{i}.png"
        Image.new("RGB", (128, 72), (30 * i, 20, 50)).save(path)
        keys.append(dict(index=i, t=i * 5, frame=f"frame {i}", path=str(path), status="done", source="file"))
    plan = dict(move="other", look="Claymation.", camera="A sideways track.", keyframes=keys,
                segments=[dict(index=i, motion=NOTES[i], status="done", path=None) for i in range(3)])
    # As the planner stored it before the flag: the joined notes.
    plan["motion"] = " ".join(NOTES)
    p.update(status="planned", plan=plan)
    return shot.save(p)


def test_an_untouched_take_follows_its_notes(take):
    pid = take["id"]
    assert not shot.motion_whole(take["plan"])
    p = shot.update_plan(pid, {"segments": [{"index": 1, "motion": "The camera glides past the tracks."}]})
    assert "The camera glides past the tracks." in shot.take_prompt(p["plan"])
    assert "empty slope" not in shot.take_prompt(p["plan"])
    # One text for the whole take: every stretch renders again.
    assert all(seg["status"] == "stale" for seg in p["plan"]["segments"])


def test_a_text_written_whole_is_kept_until_the_notes_are_chosen(take):
    pid = take["id"]
    p = shot.update_plan(pid, {"motion": "Everything glides right, slowly."})
    assert shot.motion_whole(p["plan"])
    assert shot._take_motion(p["plan"]) == "Everything glides right, slowly."
    p = shot.update_plan(pid, {"motion_from_notes": True})
    assert not shot.motion_whole(p["plan"])
    assert shot._take_motion(p["plan"]) == " ".join(NOTES)


def test_typing_the_joined_notes_is_not_a_whole_text(take):
    p = shot.update_plan(take["id"], {"motion": " ".join(NOTES)})
    assert not shot.motion_whole(p["plan"])


def test_a_note_edit_takes_back_a_whole_text(take):
    pid = take["id"]
    shot.update_plan(pid, {"motion": "Everything glides right, slowly."})
    p = shot.update_plan(pid, {"segments": [{"index": 0, "motion": "The camera tracks right past the general."}]})
    assert not shot.motion_whole(p["plan"])
    assert shot._take_motion(p["plan"]).startswith("The camera tracks right past the general.")


def test_a_deleted_stretch_leaves_no_sentence_behind(take):
    pid = take["id"]
    p = shot.edit_keyframes(pid, delete=3)
    assert len(p["plan"]["segments"]) == 2
    assert "reaches the camp" not in shot._take_motion(p["plan"])


def test_a_whole_text_written_for_another_row_is_pointed_out(take):
    pid = take["id"]
    shot.update_plan(pid, {"motion": "Everything glides right, slowly."})
    p = shot.edit_keyframes(pid, delete=3)
    assert any("written as a whole for 3 stretches" in note for note in shot.plan_notes(p["plan"]))


def test_a_legacy_text_edited_by_hand_still_counts_as_whole(take):
    plan = dict(take["plan"], motion="Hand-written text for the take.")
    plan.pop("motion_whole", None)
    assert shot.motion_whole(plan)


def test_a_range_fork_is_told_only_its_own_notes(take):
    pid = take["id"]
    shot.update_plan(pid, {"motion": "Everything glides right, slowly."})
    draft = timeline.fork(pid, {"mode": "range", "start": 1, "end": 3})
    assert shot._take_motion(draft["plan"]) == " ".join(NOTES[1:])
