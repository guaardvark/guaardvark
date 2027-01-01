"""Long take keyframes edited from the keyframe before them: which moves edit,
the instruction sent to the editor, the changes the chat model writes, and how
a change of move or setting sends keyframes back. Nothing renders."""
import json

import pytest

from backend.services import long_shot


@pytest.fixture()
def editor(monkeypatch):
    """MOSS-Image Edit counted as installed unless a test says otherwise."""
    state = {"installed": True}
    monkeypatch.setattr(long_shot, "_edit_installed", lambda: state["installed"])
    return state


@pytest.fixture()
def takes(tmp_path, monkeypatch):
    monkeypatch.setattr(long_shot, "root_dir", lambda: tmp_path)
    return tmp_path


def test_auto_edits_a_follow_only(editor):
    assert long_shot.resolve_chain("auto", "follow") == "edit"
    assert long_shot.resolve_chain("auto", "other") == "draw"
    assert long_shot.resolve_chain("auto", "static") == "draw"
    assert long_shot.resolve_chain(None, "follow") == "edit"
    assert long_shot.resolve_chain("edit", "other") == "edit"
    assert long_shot.resolve_chain("draw", "follow") == "draw"
    # A move with a builder makes its keyframes its own way.
    assert long_shot.resolve_chain("edit", "push_in") == "draw"


def test_auto_edits_a_take_that_has_a_character(editor):
    assert long_shot.resolve_chain("auto", "other", character=True) == "edit"
    assert long_shot.resolve_chain("draw", "other", character=True) == "draw"
    assert long_shot.resolve_chain("auto", "push_in", character=True) == "draw"
    keys = {"keyframes": [{"source": "file"}, {"source": "render"}]}
    assert long_shot.keeps_character({"plan": keys, "settings": {}})
    assert long_shot.keeps_character({"start_image": "/a.png", "settings": {}})
    assert long_shot.keeps_character({"settings": {"subject_ids": [3]}})
    assert not long_shot.keeps_character({"plan": {"keyframes": [{"source": "render"}]}, "settings": {}})


def _directed(monkeypatch, **plan):
    """The Director answers every plan with this one; what it was asked is kept."""
    from backend.services import director_service as director
    asked = []
    person = {"id": "P1", "called": "the woman", "looks": "a tall woman in her thirties", "wears": "a green coat"}
    picture = {"who": ["P1"], "framing": "medium shot", "action": "P1 stands.", "around": "a hallway", "detail": "a key"}
    answer = {"title": "t", "people": [person], "look": "l", "path": "down the hallway", "move": "follow", "camera": "c",
              "shots": [picture, {**picture, "action": "P1 stops."}], "segments": [{"motion": "P1 walks on.", "turn": False}],
              **plan}

    def ask(messages, schema, **kw):
        asked.append(messages[-1]["content"])
        return json.loads(json.dumps(answer)), {"seconds": 1.0}

    monkeypatch.setattr(director, "ask", ask)
    monkeypatch.setattr(director, "scene_model", lambda preferred=None: "m")
    return asked


LAYOUT = {"keyframes": 2, "segments": 1, "segment_s": 5.0, "total_s": 5.0}


def test_a_push_in_from_a_supplied_picture_is_planned_again(editor, monkeypatch):
    asked = _directed(monkeypatch, move="push_in")
    plan = long_shot.choreograph("closer", LAYOUT, start_caption="a woman", chain="auto", character=True)
    assert "move cannot be push_in" in asked[1]
    assert plan["move"] == "other" and [k["source"] for k in plan["keyframes"]] == ["render", "edit"]
    # With a closing picture supplied too, the push-in has its destination.
    plan = long_shot.choreograph("closer", LAYOUT, start_caption="a", end_caption="b", chain="auto", character=True)
    assert plan["move"] == "push_in"


def test_the_clip_after_the_last_picture_has_a_note(editor, monkeypatch):
    asked = _directed(monkeypatch, ending="P1 keeps walking on")
    plan = long_shot.choreograph("a walk", LAYOUT, start_caption="a woman mid-stride", character=True, ending=True)
    assert plan["ending"] == "The woman keeps walking on" and 'Add "ending"' in asked[0]
    # The opening keeps what the supplied picture shows.
    assert plan["keyframes"][0]["frame"] == "a woman mid-stride"
    assert "ending" not in long_shot.choreograph("a walk", LAYOUT)
    # A model that writes no ending at all: the last stretch's action carries on.
    _directed(monkeypatch)
    plan = long_shot.choreograph("a walk", LAYOUT, ending=True)
    assert plan["ending"] == "The woman walks on."
    assert plan["keyframes"][1]["frame"] == ("Medium shot. The woman, a tall woman in her thirties, wearing a green coat, "
                                             "stops. A hallway. A key.")


def test_code_mends_what_a_small_model_gets_wrong_about_a_take(editor, monkeypatch):
    shot = {"who": ["P1"], "framing": "close-up", "action": "P1 walks toward the camera.", "around": "a hall", "detail": "a key"}
    _directed(monkeypatch, shots=[shot, {**shot, "framing": "wide shot"}], move="track_left",
              segments=[{"motion": "The camera slides left.", "turn": False}])
    plan = long_shot.choreograph("a woman walks home", LAYOUT)
    assert "walks toward us." in plan["keyframes"][0]["frame"]
    assert plan["segments"][0]["motion"] == ("The camera slides left. The woman keeps moving forward, one step after the "
                                             "other, at the same pace.")
    _directed(monkeypatch, shots=[{**shot, "framing": "medium shot"}, {**shot, "framing": "wide shot"}], move="push_in")
    assert long_shot.choreograph("push in", LAYOUT)["keyframes"][1]["frame"].startswith("Medium shot.")


@pytest.mark.parametrize("camera, motion, behind", [
    ("The camera follows closely behind P1.", "P1 walks on.", True),
    ("A slow follow.", "The camera stays two steps behind P1. P1 walks on.", True),
    ("The camera leads P1 down the hall.", "P1 steps out from behind a pillar.", False),
])
def test_a_camera_behind_someone_sees_their_back_in_every_picture(editor, monkeypatch, camera, motion, behind):
    shot = {"who": [{"id": "P1", "seen": "face"}], "framing": "full shot", "action": "P1 walks toward us.", "around": "a hall",
            "detail": "a key"}
    _directed(monkeypatch, shots=[shot, {**shot, "action": "P1 passes a door."}], camera=camera,
              segments=[{"motion": motion, "turn": False}])
    plan = long_shot.choreograph("a woman walks home", LAYOUT)
    assert [k["frame"].startswith("Full shot from behind, the woman's back to us.") for k in plan["keyframes"]] == [behind] * 2
    assert ("walks away from us" in plan["keyframes"][0]["frame"]) is behind
    assert "P1" not in str(plan)


@pytest.mark.parametrize("move, turn, kept", [("push_in", False, [True, True, True]), ("other", False, [False] * 3),
                                              ("static", True, [True, False, False])])
def test_two_people_keep_their_sides_until_the_camera_goes_round_or_turns(editor, monkeypatch, move, turn, kept):
    people = [{"id": x, "called": c, "looks": "tall", "face": "a scar", "wears": "a coat", "at": at}
              for x, c, at in (("P1", "the woman", "left"), ("P2", "the man", "right"))]
    shot = {"who": [{"id": "P1", "seen": "side"}, {"id": "P2", "seen": "side"}], "framing": "medium shot",
            "action": "P1 talks to P2.", "around": "a hall", "detail": "a key"}
    _directed(monkeypatch, people=people, shots=[shot] * 3, move=move,
              segments=[{"motion": "They talk.", "turn": turn}, {"motion": "They talk.", "turn": False}])
    frames = long_shot._take_draft("two people talk", {**LAYOUT, "keyframes": 3, "segments": 2}, style=None, facts=[],
                                   ending=False, model=None)["keyframes"]
    assert ["on the left of the picture" in k["frame"] for k in frames] == kept


@pytest.mark.parametrize("brief, plan, says", [
    ("a ranger walking slowly", {"move": "push_in"}, "the move is follow"),
    ("push in on a ranger walking", {"move": "push_in"}, None),
    ("the camera circles a welder", {"move": "track_right"}, 'the move "other"'),
    ("the camera suddenly turns to the door", {"move": "other"}, 'set "turn" to true'),
    ("a ranger walking", {"move": "follow", "shots": [{"action": "The camera rises."}]}, "picture 1 speaks of the camera"),
])
def test_a_take_goes_back_for_what_code_cannot_mend(brief, plan, says):
    problems = long_shot._take_problems({"people": [{"id": "P1"}], "segments": [{"motion": "m", "turn": False}], **plan}, brief)
    assert (says in problems[0]) if says else problems == []


def test_an_edited_picture_is_told_who_to_keep():
    plan = {"move": "other", "look": "", "subject": "the ranger", "who": "the woman in a green cloak with a brass clasp"}
    text = long_shot.keyframe_instruction(plan, {"frame": "f", "change": "Behind her is a lake.", "change_kind": "place"})
    assert text.startswith("Keep the woman in a green cloak with a brass clasp exactly as it is")
    assert text.endswith("the exposure and the style stay exactly as they are in the picture.")
    # A look that names no drawn style is not told that it is not a photograph.
    assert "not a photograph" not in long_shot.edit_instruction("the dog", "It sits.", "pose", "cinematic, moonlit")


def test_new_places_are_made_from_the_opening_picture():
    def plan(*rows, who="the ranger"):
        return {"who": who, "move": "other", "keyframes": [{"source": x, "change_kind": kind} for x, kind in rows]}

    place, pose = ("edit", "place"), ("edit", "pose")
    row = plan(("file", None), place, place, pose, place)
    # A pose is carried on by the picture after it.
    assert [long_shot._built_from(row, i) for i in range(5)] == [None, 0, 0, 2, 3]
    # A supplied picture starts a new reference.
    assert long_shot._built_from(plan(("file", None), place, ("file", None), place, place), 4) == 2
    # A take with nobody in it goes on from picture to picture.
    assert long_shot._built_from(plan(("file", None), place, place, who=""), 2) == 1


def test_the_character_is_read_the_same_way_each_time(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from PIL import Image
    from backend.utils import vision_analyzer
    asked = []

    class Analyzer:
        def analyze(self, image, prompt, **options):
            asked.append(options)
            return SimpleNamespace(success=True, description="Keep the woman in a red coat.")

    monkeypatch.setattr(vision_analyzer, "VisionAnalyzer", Analyzer)
    Image.new("RGB", (8, 8)).save(tmp_path / "k.png")
    assert long_shot.describe_character(str(tmp_path / "k.png")) == "the woman in a red coat"
    assert asked[0]["temperature"] == 0.0


def test_faces_are_judged_only_where_they_can_be():
    face = lambda score, width=100, turn=0.1: {"score": score, "turn": turn, "box": [0, 0, width, 120]}
    assert long_shot.judge_faces([face(0.9)])["held"] is True
    assert long_shot.judge_faces([face(0.5)])["held"] is False
    assert long_shot.judge_faces([face(0.2, width=30), face(0.2, turn=0.8), {"frame": 3, "score": None}])["held"] is None
    # A clip whose face shows only as it opens is not known to keep it.
    assert long_shot.judge_faces([face(0.95), face(0.2, turn=0.8), {"frame": 80, "score": None}])["held"] is None
    # One low reading in a clip is a blink; two are another face.
    assert long_shot.judge_faces([face(0.3), face(0.9), face(0.9)])["held"] is True
    assert long_shot.judge_faces([face(0.3), face(0.4), face(0.9)])["held"] is False


def test_a_changed_face_is_painted_again_with_the_characters_lora(tmp_path, monkeypatch):
    picture = tmp_path / "k1.png"
    picture.write_bytes(b"edit")
    readings = {str(picture): 0.2}

    def likeness(p, paths, count=1):
        return [long_shot.judge_faces([{"score": readings[x], "turn": 0, "box": [0, 0, 100, 120]}]) for x in paths]

    def repaint(p, path, box, lora, out, seed):
        assert lora["path"] == "/ranger.safetensors"
        (tmp_path / out.rsplit("/", 1)[1]).write_bytes(b"her")
        readings[out] = 0.8
        return out

    monkeypatch.setattr(long_shot, "_likeness", likeness)
    monkeypatch.setattr(long_shot, "_face_lora", lambda p: {"path": "/ranger.safetensors", "strength": 1.0, "prompt": "x"})
    monkeypatch.setattr(long_shot, "_repaint_face", repaint)
    monkeypatch.setattr(long_shot, "_edit_still", lambda *a, **k: pytest.fail("the repaint already brought the face back"))
    p = {"id": "ls_x", "settings": {}, "plan": {"move": "other", "keyframes": [
        {"source": "file", "path": "/k0.png"}, {"source": "edit"}]}}
    assert long_shot._hold_face(p, 1, str(picture), 1) == str(picture)
    assert picture.read_bytes() == b"her" and [f.name for f in tmp_path.iterdir()] == ["k1.png"]
    assert p["plan"]["keyframes"][1]["likeness"] == {"path": str(picture), "score": 0.8, "held": True, "share": 1.143, "seen": 1, "frames": 1,
                                                          "lora": True}


def test_a_second_edit_that_ignored_the_new_place_is_not_kept(tmp_path, monkeypatch):
    """The unchanged picture holds the face best of all, and it is not the picture that was asked for."""
    picture = tmp_path / "k1.png"
    picture.write_bytes(b"a pier")

    def again(p, source, k, plan, out, seed):
        (tmp_path / out.rsplit("/", 1)[1]).write_bytes(b"the opening picture")
        return out, {"kind": "place", "ignored": True}

    monkeypatch.setattr(long_shot, "_likeness", lambda p, paths, count=1: [
        long_shot.judge_faces([{"score": 0.6 if x == str(picture) else 0.99, "turn": 0, "box": [0, 0, 100, 120]}])
        for x in paths])
    monkeypatch.setattr(long_shot, "_face_lora", lambda p: None)
    monkeypatch.setattr(long_shot, "_edit_still", again)
    key = {"source": "edit", "change_kind": "place", "edit_check": {"kind": "place", "ignored": False}}
    p = {"id": "ls_x", "settings": {}, "plan": {"move": "other", "keyframes": [{"source": "file", "path": "/k0.png"}, key]}}
    long_shot._hold_face(p, 1, str(picture), 1)
    assert picture.read_bytes() == b"a pier" and [f.name for f in tmp_path.iterdir()] == ["k1.png"]
    assert key["likeness"]["held"] is False and key["edit_check"]["ignored"] is False


def test_a_reference_face_too_small_or_turned_is_left_out(monkeypatch):
    np = pytest.importorskip("numpy")
    from types import SimpleNamespace
    from backend.services import likeness_worker

    def face(width, nose):
        return SimpleNamespace(bbox=np.array([0, 0, width, 100]), kps=[(0, 0), (10, 0), (nose, 5)],
                               normed_embedding=np.array([1.0, 0.0]))

    seen = {"far": [face(24, 5)], "profile": [face(200, 15)], "front": [face(200, 5)]}
    monkeypatch.setattr(likeness_worker, "_faces", lambda app, path: seen[path])
    job = {"references": ["far", "profile"], "items": [{"path": "x"}], "min_reference_px": 50, "max_reference_turn": 0.45}
    assert likeness_worker._over_items(None, job) == {"references": 0, "items": []}
    monkeypatch.setattr(likeness_worker, "_pictures", lambda path, count: [])
    assert likeness_worker._over_items(None, {**job, "references": ["far", "front"]})["references"] == 1


def test_likeness_worker_reads_frames_from_end_to_end():
    from backend.services.likeness_worker import face_turn, spread
    assert spread(81, 6) == [0, 16, 32, 48, 64, 80]
    assert spread(1, 6) == [0] and spread(3, 6) == [0, 1, 2]
    assert face_turn([(0, 0), (10, 0), (5, 5)]) == 0 and face_turn([(0, 0), (10, 0), (10, 5)]) == 0.5


def test_auto_draws_a_follow_without_the_editor(editor):
    editor["installed"] = False
    assert long_shot.resolve_chain("auto", "follow") == "draw"


def test_keyframe_sources_for_an_edited_chain():
    assert long_shot.keyframe_sources("follow", 3, "edit") == ["render", "edit", "edit"]
    assert long_shot.keyframe_sources("static", 3, "draw") == ["render", "render", "render"]
    assert long_shot.keyframe_sources("push_in", 3, "edit") == ["nest", "nest", "render"]


def test_edit_instruction_keeps_the_subject_and_the_style():
    text = long_shot.edit_instruction("the white duck with a red scarf", "The hallway is gone; behind it is a kitchen.",
                                      "place", "3D animated clay style")
    assert text.startswith("Keep the white duck with a red scarf exactly as it is: the same character in every "
                           "detail of face, hair and clothing, the same size, the same pose and the same place in the frame")
    assert "The hallway is gone; behind it is a kitchen." in text
    assert text.endswith("Everything stays in the same style as the picture: 3D animated clay style, lit by the same "
                         "light; not a photograph.")
    # A change of pose does not ask for the same pose.
    assert "the same pose" not in long_shot.edit_instruction("the duck", "It lifts one foot.", "pose", "")
    # A photographic look is not told it is not a photograph.
    assert long_shot.edit_instruction("the dog", "It sits.", "pose", "photorealistic, golden hour").endswith(
        "golden hour, lit by the same light.")
    assert long_shot.edit_instruction("", "Snow starts to fall.", "other", "").startswith(
        "Keep everything the change does not name exactly as it is")


def test_fill_edit_changes_writes_the_missing_ones(monkeypatch):
    answer = {"subject": "the white duck", "edits": [
        {"keyframe": 1, "kind": "place", "change": "The living room is gone; behind the duck is a hallway."},
        {"keyframe": 2, "kind": "teleport", "change": "It stands in a kitchen."}]}
    monkeypatch.setattr(long_shot, "_chat_json", lambda model, system, user: json.dumps(answer))
    monkeypatch.setattr("backend.services.music_video_director._director_candidates", lambda m: ["m"])
    plan = {"look": "", "camera": "", "keyframes": [
        {"index": 0, "frame": "living room", "source": "file"},
        {"index": 1, "frame": "hallway", "source": "edit"},
        {"index": 2, "frame": "kitchen", "source": "edit"},
        {"index": 3, "frame": "porch", "source": "edit", "change": "kept as written", "change_kind": "place"}]}
    long_shot.fill_edit_changes(plan)
    k = plan["keyframes"]
    assert plan["subject"] == "the white duck"
    assert (k[1]["change_kind"], k[1]["change"]) == ("place", "The living room is gone; behind the duck is a hallway.")
    assert k[2]["change_kind"] == "other"  # an unknown kind is not passed on
    assert k[3]["change"] == "kept as written"
    assert "change" not in k[0]


def test_picture_difference_tells_a_changed_picture(tmp_path):
    from PIL import Image
    a, b, c = tmp_path / "a.png", tmp_path / "b.png", tmp_path / "c.png"
    Image.new("RGB", (256, 144), (120, 120, 120)).save(a)
    Image.new("RGB", (256, 144), (124, 120, 118)).save(b)
    # Compared in gray, as the threshold was measured: c is much darker.
    Image.new("RGB", (256, 144), (20, 40, 30)).save(c)
    assert long_shot.picture_difference(str(a), str(b)) < long_shot.EDIT_PLACE_MIN_DIFFERENCE
    assert long_shot.picture_difference(str(a), str(c)) > long_shot.EDIT_PLACE_MIN_DIFFERENCE


def _planned(move, sources, statuses=None):
    p = long_shot.create("a duck walks through three rooms", 10.0, settings={"seed": 1, "engine": "single_pass"})
    n = len(sources)
    p["plan"] = {"move": move, "camera": "", "look": "", "motion": "x", "keyframes": [
        {"index": i, "t": i * 5.0, "frame": f"frame {i}", "source": s, "path": f"/k{i}.png",
         "status": (statuses or ["done"] * n)[i], "error": None} for i, s in enumerate(sources)],
        "segments": [{"index": i, "motion": "m", "path": None, "status": "done", "error": None, "seed": None,
                      "render_s": None} for i in range(n - 1)]}
    p["status"] = "planned"
    return long_shot.save(p)


def test_changing_the_move_to_follow_edits_its_keyframes(takes, editor):
    p = _planned("pull_back", ["render", "nest", "nest"])
    out = long_shot.update_plan(p["id"], {"move": "follow"})
    k = out["plan"]["keyframes"]
    assert out["plan"]["move"] == "follow"
    assert [x["source"] for x in k] == ["render", "edit", "edit"]
    assert [x["status"] for x in k] == ["done", "stale", "stale"]
    assert all(s["status"] == "stale" for s in out["plan"]["segments"])


def test_drawing_again_sends_edited_keyframes_back(takes, editor):
    p = _planned("follow", ["file", "edit", "edit"])
    out = long_shot.update_plan(p["id"], {"settings": {"keyframe_chain": "draw"}})
    assert [x["source"] for x in out["plan"]["keyframes"]] == ["file", "render", "render"]
    assert out["settings"]["keyframe_chain"] == "draw"


def test_a_new_change_sends_its_keyframe_and_the_ones_edited_from_it_back(takes, editor):
    p = _planned("follow", ["render", "edit", "edit"])
    out = long_shot.update_plan(p["id"], {"keyframes": [{"index": 1, "change": "It now stands in a doorway."}]})
    k = out["plan"]["keyframes"]
    assert k[1]["change"] == "It now stands in a doorway."
    assert [x["status"] for x in k] == ["done", "pending", "stale"]


def test_the_first_keyframe_is_never_an_edit(takes, editor):
    p = _planned("follow", ["render", "edit", "edit"])
    with pytest.raises(long_shot.LongShotError):
        long_shot.update_plan(p["id"], {"keyframes": [{"index": 0, "source": "edit"}]})
    moved = long_shot.edit_keyframes(p["id"], order=[1, 0, 2])
    k = moved["plan"]["keyframes"]
    assert k[0]["source"] == "render"  # its picture stands on its own in the first slot
    assert k[2]["status"] == "stale"  # the keyframe it was edited from changed


def test_a_quick_turn_pins_on_groups_of_four():
    # The lab's timing: 81 frames at 16 fps, the turn from 1.5 s for 1.25 s.
    assert long_shot.turn_frames({"start_s": 1.5, "length_s": 1.25}, 80, 16) == (24, 44)
    # Kept off both keyframes.
    assert long_shot.turn_frames({"start_s": 0.0, "length_s": 0.1}, 80, 16) == (4, 8)
    assert long_shot.turn_frames({"start_s": 4.9, "length_s": 0.05}, 80, 16) == (72, 76)


def test_a_turn_must_fit_its_stretch():
    assert long_shot.check_turn(True, 5.0) == long_shot.TURN_DEFAULT
    assert long_shot.check_turn(None, 5.0) is None
    assert long_shot.check_turn({"start_s": 2, "length_s": 1}, 5.0) == {"start_s": 2.0, "length_s": 1.0}
    with pytest.raises(long_shot.LongShotError):
        long_shot.check_turn({"start_s": 4, "length_s": 2}, 5.0)


def test_turn_pins_hold_both_keyframes():
    plan = {"keyframes": [{"path": "a.png"}, {"path": "b.png"}, {"path": "c.png"}],
            "segments": [{"index": 0}, {"index": 1, "turn": {"start_s": 1.5, "length_s": 1.25}}]}
    pins = long_shot.turn_pins(plan, {"frames_per_segment": 81, "fps": 16})
    assert pins == [{"path": "b.png", "frame": 104}, {"path": "c.png", "frame": 124}]


def test_a_track_is_built_from_its_first_keyframe():
    assert long_shot.keyframe_sources("track_right", 3, "edit") == ["render", "nest", "nest"]
    plan = {"move": "track_left", "keyframes": [{"source": "render"}, {"source": "nest"}, {"source": "nest"}]}
    assert long_shot._nest_neighbour(plan, 2) == 1
    assert long_shot.SHIFT_DIRECTIONS["track_right"] == (1, 0)


def test_track_canvas_keeps_the_character_and_paints_where_it_stood(tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    from PIL import Image, ImageDraw
    w, h = 320, 180
    src = tmp_path / "k0.png"
    img = Image.new("RGB", (w, h), (90, 60, 40))
    ImageDraw.Draw(img).ellipse((130, 50, 190, 150), fill=(250, 250, 250))  # the character
    img.save(src)
    cut = Image.new("L", (w, h), 0)
    ImageDraw.Draw(cut).ellipse((130, 50, 190, 150), fill=255)
    monkeypatch.setattr("backend.services.background_removal.predict_mask", lambda image, model_id=None: cut)
    canvas, strip, hole = long_shot.track_canvas(str(src), str(src), (w, h), (1, 0), 0.3)
    c, s, o = np.array(canvas), np.array(strip), np.array(hole)
    assert tuple(c[100, 160]) == (250, 250, 250)  # the character stays where it stood
    assert s[100, 315] > 200 and s[100, 160] == 0  # the strip that came into view is painted, the character is not
    assert o[100, 64] > 200  # where the slid copy stood (96 px to the left) is painted
    assert c[100, 64].mean() < 200  # and no longer holds the character's white


def test_follow_uses_current_sources_and_discards_legacy_advice(takes, editor):
    from backend.api.long_shot_api import _view
    p = _planned("follow", ["file", "edit", "edit"])
    p["plan"]["notes"] = ["A follow has no keyframe builder yet: each keyframe is rendered on its own.",
                          "Keep the opening wide."]
    editor["installed"] = False
    view = _view(p)
    assert view["keyframe_chain_effective"] == "edit"
    assert view["plan"]["notes"] == ["Keep the opening wide."]
    assert len(p["plan"]["notes"]) == 2
    assert long_shot.effective_chain(_planned("follow", ["file", "render", "render"])) == "draw"


def test_follow_subject_and_pose_controls(takes, editor):
    p = _planned("follow", ["file", "edit", "edit"])
    p["plan"]["keyframes"][1].update(change="A tiled kitchen replaces the hall.", change_kind="place")
    p["plan"]["keyframes"][2].update(change="Step up onto the counter.", change_kind="pose")
    long_shot.save(p)
    out = long_shot.update_plan(p["id"], {"follow_subject": "the duck with a red scarf"})
    plan = out["plan"]
    first, kitchen, step = plan["keyframes"]
    assert [first["status"], kitchen["status"], step["status"]] == ["done", "stale", "stale"]
    assert first["path"] == "/k0.png"
    assert "position in the frame" in long_shot.keyframe_instruction(plan, kitchen)
    instruction = long_shot.keyframe_instruction(plan, step)
    assert "red scarf" in instruction and "Step up onto the counter" in instruction
    assert "same place in" not in instruction and "same pose" not in instruction
    with pytest.raises(long_shot.LongShotError):
        long_shot.update_plan(p["id"], {"follow_subject": " "})


def test_follow_insertion_replans_only_generated_transitions(takes, editor):
    p = _planned("follow", ["file", "edit", "edit"])
    p["plan"]["keyframes"][1].update(change="Replace the old room.", change_kind="place")
    p["plan"]["keyframes"][2].update(change="Smile.", change_kind="expression", manual_change=True)
    long_shot.save(p)
    out = long_shot.edit_keyframes(p["id"], insert={"at": 1, "frame": "Doorway"})
    keys = out["plan"]["keyframes"]
    assert keys[1]["source"] == "edit" and "change" not in keys[2]
    out = long_shot.edit_keyframes(p["id"], insert={"at": 3, "frame": "Garden"})
    assert out["plan"]["keyframes"][-1]["change"] == "Smile."


def test_follow_planner_receives_actual_times_and_subject(monkeypatch, takes, editor):
    plan = _planned("follow", ["file", "edit", "edit"])["plan"]
    plan.update(subject="the duck")
    plan["keyframes"][1].update(t=3.75, change="Take a step.")
    def answer(model, system, user):
        data = json.loads(user)
        assert "follow shot" in system
        assert data["requested"] == [2] and data["subject"] == "the duck"
        assert data["keyframes"][1]["seconds"] == 3.75
        return json.dumps({"subject": "wrong", "edits": [{"keyframe": 2, "kind": "pose", "change": "Sit."}]})

    monkeypatch.setattr(long_shot, "_chat_json", answer)
    monkeypatch.setattr("backend.services.music_video_director._director_candidates", lambda m: ["m"])
    long_shot.fill_edit_changes(plan)
    assert plan["subject"] == "the duck" and plan["keyframes"][2]["change"] == "Sit."
