"""Which clips get the mouth pass: facts first, then one question. Where a test names the chat model,
nl_control_plane.decide is a stand-in for it; with the decision off (the default) the real decide runs."""
import pytest
from PIL import Image

from backend.services import long_shot, nl_control_plane
from backend.tests import mouth_fixtures as fx

LINE = [{"sing": False, "own": False}, {"sing": True, "own": False}, {"sing": False, "own": True}]
CUES = {"frames": (["REST"] * 4 + ["MBP"] * 2 + ["AH"] * 6 + ["REST"] * 4) * 3, "words": {"timing": "aligner"}}


def _facts(**change):
    track = fx.track([(416, 240)] * 48, 95, 832, 480, box_h=128.6)
    return long_shot.mouth_facts(LINE, [16, 32], 48, change.pop("track", track), change.pop("cues", CUES))


@pytest.fixture()
def take(tmp_path, monkeypatch):
    root = tmp_path / "takes"
    root.mkdir()
    monkeypatch.setattr(long_shot, "root_dir", lambda: root)
    picture = tmp_path / "p.png"
    Image.new("RGB", (64, 64), (40, 90, 160)).save(picture)
    p = long_shot.create(title="Walk", pictures=[str(picture)] * 3)
    p["plan"]["segments"][0]["motion"] = "A hiker walks through the pines toward the camera."
    return p


def test_facts_are_read_per_clip_from_the_joins_the_track_and_the_cues():
    facts = _facts()
    assert [f["frames"] for f in facts] == [[0, 16], [16, 32], [32, 48]] and [f["clip"] for f in facts] == [1, 2, 3]
    assert facts[0] == {**facts[0], "sings": False, "own": False, "face_share": 1.0, "sung_frames": 8, "timing": "aligner"}
    assert abs(facts[0]["face_px"] - 128.6) < 0.1


def test_the_rule_leaves_a_clip_that_sings_was_brought_in_or_has_no_face_or_words():
    facts = _facts()
    assert long_shot.mouth_rule(facts[0])[0] == "sing"
    assert long_shot.mouth_rule(facts[1]) == ("leave", "This clip already sings through the singer model.")
    assert long_shot.mouth_rule(facts[2])[1] == "This clip is a video that was brought in."
    gone = fx.track([(416, 240)] * 48, 95, 832, 480, box_h=128.6, missing=range(0, 12))
    assert long_shot.mouth_rule(_facts(track=gone)[0])[1] == "No face was found in most of this clip."
    small = fx.track([(416, 240)] * 48, 30, 832, 480, box_h=40)
    assert "too small" in long_shot.mouth_rule(_facts(track=small)[0])[1]
    assert long_shot.mouth_rule(_facts(cues=None)[0])[1] == "No words are sung under this clip."
    assert long_shot.mouth_rule(_facts(track=None)[0])[1] == "No face was found in most of this clip."


def test_loose_word_times_leave_the_clip_and_name_the_install():
    loose = {**CUES, "words": {"timing": "loose"}}
    choice, reason = long_shot.mouth_rule(_facts(cues=loose)[0])
    assert choice == "leave" and "wav2vec2-large-english" in reason and "Manage Video Models" in reason


def test_with_the_decision_off_the_rule_decides(take):
    rows = long_shot.decide_mouth(take, _facts())
    assert [(r["choice"], r["by"]) for r in rows] == [("sing", "rule"), ("leave", "facts"), ("leave", "facts")]
    assert rows[0]["asked"]["reason"] == "off" and rows[0]["asked"]["source"] == "fallback" and "asked" not in rows[1]


def test_the_model_may_leave_a_clip_the_facts_allow_and_the_person_overrides_both(take, monkeypatch):
    seen = []

    def decide(decision, state, *, fallback, **kw):
        seen.append((decision, state, fallback, kw.get("run")))
        return nl_control_plane.DecisionResult(decision, "leave", "llm", "ok", model="a-chat-model")

    monkeypatch.setattr(nl_control_plane, "decide", decide)
    rows = long_shot.decide_mouth(take, _facts(), run="unattended")
    assert (rows[0]["choice"], rows[0]["by"], rows[0]["asked"]["model"]) == ("leave", "model", "a-chat-model")
    assert seen == [("mouth_pass_clip", {"clip_text": seen[0][1]["clip_text"]}, "sing", "unattended")]
    assert 0 < len(seen[0][1]["clip_text"]) <= 600
    take["settings"]["mouth_pass"] = "on"
    assert [(r["choice"], r["by"]) for r in long_shot.decide_mouth(take, _facts())][:2] == [("sing", "person"), ("leave", "facts")]
    take["settings"]["mouth_pass"] = "off"
    assert {(r["choice"], r["by"]) for r in long_shot.decide_mouth(take, _facts())} == {("leave", "person")} and len(seen) == 1


def test_the_setting_is_internal_and_no_one_can_write_it_through_the_plan(take):
    assert "mouth_pass" not in long_shot.default_settings() and long_shot.mouth_setting(take) == "auto"
    saved = long_shot.update_plan(take["id"], {"settings": {"mouth_pass": "off"}})
    assert "mouth_pass" not in saved["settings"] and long_shot.mouth_setting(saved) == "auto"
    assert long_shot.mouth_setting({"settings": {"mouth_pass": "maybe"}}) == "auto"


def test_a_clip_with_no_description_is_not_put_to_the_model(take, monkeypatch):
    monkeypatch.setattr(nl_control_plane, "decide", lambda *a, **k: pytest.fail("nothing to read, nothing to ask"))
    take["plan"]["segments"][0]["motion"] = ""
    take["plan"]["camera"] = ""
    take["plan"]["look"] = ""
    row = long_shot.decide_mouth(take, _facts())[0]
    assert (row["choice"], row["by"]) == ("sing", "rule") and "asked" not in row
