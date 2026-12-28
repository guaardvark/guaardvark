"""The long take wand: keyframes measured as a sequence on the CPU, every note
written in one pass from the person's words and the pictures, saved as one edit.

The measurements run for real (OpenCV on synthetic pictures). The models are
replaced only where the request leaves the process: Ollama's /api/chat for the
vision model (requests.post) and ollama.chat for the text writer. What the
model is sent is what these tests read.
"""
import base64
import io
import json

import pytest
from PIL import Image

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

from backend.api import long_shot_api  # noqa: E402
from backend.services import long_shot as shot, long_take_wand as wand  # noqa: E402
from backend.utils import ollama_resource_manager as orm, vision_analyzer as va  # noqa: E402

W, H, STEP = 960, 540, 460  # each keyframe moves 460 px, about 48% of its width


def texture(width, height, seed):
    """A detailed picture with structure at several scales, as BGR."""
    rng = np.random.default_rng(seed)
    out = np.zeros((height, width, 3), np.float32)
    for s in (2, 6, 18, 50):
        n = rng.random((height // s + 2, width // s + 2, 3)).astype(np.float32)
        out += cv2.resize(n, (width + 2 * s, height + 2 * s), interpolation=cv2.INTER_CUBIC)[:height, :width] / 4
    return np.clip(out * 255, 0, 255).astype(np.uint8)


def slices(tmp_path, count=4, step=STEP, seed=1, name="k"):
    """One wide picture cut into overlapping keyframe windows, left to right."""
    wide = texture(W + step * (count - 1), H, seed)
    paths = []
    for i in range(count):
        path = tmp_path / f"{name}{i}.png"
        cv2.imwrite(str(path), wide[:, i * step:i * step + W])
        paths.append(str(path))
    return paths


# ── A1: the sequence measured on the CPU ─────────────────────────────────

def test_slices_of_one_wide_picture_read_as_one_move_to_the_right(tmp_path):
    out = wand.measure_sequence(slices(tmp_path))
    assert len(out["pairs"]) == 3
    for pair in out["pairs"]:
        assert pair["found"]
        assert pair["dx"] == pytest.approx(STEP / W, abs=0.02)
        assert abs(pair["dy"]) < 0.02 and pair["zoom"] == pytest.approx(1.0, abs=0.03)
        assert pair["shared"] == pytest.approx(1 - STEP / W, abs=0.03)
    assert out["facts"][0] == ("Keyframe 2 continues keyframe 1 to the right: the view moves about 48% of the "
                               "frame width; they share about half the picture.")
    assert out["facts"][-1].startswith("Measured across the take: every keyframe continues the one before it "
                                       "to the right")


def test_the_same_slices_backwards_read_as_a_move_to_the_left(tmp_path):
    out = wand.measure_sequence(list(reversed(slices(tmp_path, count=3))))
    assert all(p["found"] and p["dx"] == pytest.approx(-STEP / W, abs=0.02) for p in out["pairs"])
    assert out["facts"][0].startswith("Keyframe 2 continues keyframe 1 to the left:")


def test_a_closer_view_reads_as_a_zoom(tmp_path):
    a = texture(W, H, 3)
    b = cv2.resize(a[90:450, 160:800], (W, H), interpolation=cv2.INTER_CUBIC)  # the middle, 1.5 times closer
    pa, pb = str(tmp_path / "a.png"), str(tmp_path / "b.png")
    cv2.imwrite(pa, a)
    cv2.imwrite(pb, b)
    m = wand.measure_pair(pa, pb)
    assert m["found"] and m["zoom"] == pytest.approx(1.5, abs=0.05)
    assert abs(m["dx"]) < 0.02 and abs(m["dy"]) < 0.02
    assert wand.pair_sentence(1, 2, m).startswith("Keyframe 2 continues keyframe 1 closer in: the view comes "
                                                  "about 1.5 times closer")
    back = wand.measure_pair(pb, pa)
    assert back["found"] and back["zoom"] == pytest.approx(1 / 1.5, abs=0.03)
    assert "pulls back to about 1.5 times wider" in wand.pair_sentence(1, 2, back)


def test_unrelated_pictures_share_nothing(tmp_path):
    pa, pb = str(tmp_path / "a.png"), str(tmp_path / "b.png")
    cv2.imwrite(pa, texture(W, H, 4))
    cv2.imwrite(pb, texture(W, H, 5))
    m = wand.measure_pair(pa, pb)
    assert m["found"] is False
    assert wand.pair_sentence(3, 4, m).startswith("Keyframe 4 shares no picture with keyframe 3")


# ── A2-A5: one pass over the whole take ──────────────────────────────────

@pytest.fixture()
def take(monkeypatch, tmp_path):
    monkeypatch.setattr(shot, "root_dir", lambda: tmp_path)
    p = shot.create("a snowy valley with a snowman", 15, settings={"engine": "single_pass"})
    pictures = slices(tmp_path, count=4)
    keys = []
    for i, src in enumerate(pictures):
        path = shot.project_dir(p["id"]) / "keyframes" / f"k{i}.png"
        path.write_bytes(open(src, "rb").read())
        keys.append(dict(index=i, t=i * 5, frame=f"planner text of keyframe {i}", path=str(path), status="done",
                         source="file" if i == 2 else "render"))
    p.update(status="keyframes_ready", plan=dict(
        move="pan_right", look="Claymation, warm light.", camera="A slow sideways pan.",
        motion="The camera drifts right past the snowman and keeps going.", motion_whole=True,
        motion_stretches=3, keyframes=keys,
        segments=[dict(index=0, motion="the snowman waves", status="done", path=None, by_hand=True),
                  dict(index=1, motion="planner note one", status="done", path=None, by_hand=False),
                  dict(index=2, motion="", status="done", path=None, by_hand=False)]))
    shot.save(p)
    monkeypatch.setattr(wand, "_gpu_held", lambda: False)
    monkeypatch.setattr(va, "request_options", lambda model, **o: {**o, "num_ctx": 8192})
    monkeypatch.setattr(orm, "request_options", lambda model, **o: {**o, "num_ctx": 8192})
    monkeypatch.setattr(orm, "think_payload", lambda model: {})
    return {"id": p["id"], "monkeypatch": monkeypatch, "pictures": [k["path"] for k in keys]}


class Reply:
    def __init__(self, content, status=200):
        self.status_code, self._content, self.text = status, content, content

    def json(self):
        return {"message": {"content": self._content}}


def eye_at(monkeypatch, model, answers):
    """The vision model behind Ollama's /api/chat: each request is kept, each answer taken in turn."""
    sent = []

    def post(url, json=None, timeout=None):
        assert url == "http://ollama.test/api/chat"
        sent.append(json)
        return answers.pop(0) if answers else Reply("")

    monkeypatch.setattr(va.requests, "post", post)
    monkeypatch.setattr(wand, "_eye", lambda: va.VisionAnalyzer(ollama_url="http://ollama.test", default_model=model,
                                                                max_width=768))
    return sent


def writer_at(monkeypatch, answers):
    """The text writer behind ollama.chat."""
    import ollama
    sent = []

    def chat(**kwargs):
        sent.append(kwargs)
        return {"message": {"content": answers.pop(0)}}

    monkeypatch.setattr(ollama, "chat", chat)
    monkeypatch.setattr(wand, "_writer", lambda: {"model": "writer", "options": {}, "keep_alive": None, "status": None})
    return sent


def notes(*texts):
    return json.dumps({"notes": list(texts)})


def same_picture(b64, path):
    """Whether a sent picture is the keyframe at ``path`` (both at 192 px wide)."""
    sent = cv2.cvtColor(np.array(Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")), cv2.COLOR_RGB2BGR)
    mine = cv2.imread(path)
    small = lambda img: cv2.resize(img, (192, 108), interpolation=cv2.INTER_AREA).astype(np.float32)  # noqa: E731
    return float(np.abs(small(sent) - small(mine)).mean()) < 6


def test_every_note_comes_from_one_look_at_every_picture_in_order(take):
    sent = eye_at(take["monkeypatch"], "gemma4:12b",
                  [Reply(notes("The camera pans right as the snowman waves.", "The pan continues right.",
                               "The camera pans on to the right."))])
    before = len(shot.load(take["id"]).get("undo", []))
    p = shot.write_notes(take["id"])
    assert len(sent) == 1
    body = sent[0]
    assert body["format"] == "json" and body["options"]["temperature"] == pytest.approx(0.2)
    system, user = body["messages"][0]["content"], body["messages"][1]["content"]
    images = body["messages"][1]["images"]
    assert len(images) == 4
    assert all(same_picture(b64, path) for b64, path in zip(images, take["pictures"]))
    assert not same_picture(images[0], take["pictures"][1])
    assert "You are shown every keyframe picture, in order" in system and "exactly 3" in system
    # The person's words, labelled as theirs; the planner's note labelled as not theirs.
    assert "Stretch 1 (keyframe 1 to keyframe 2, 5 s): the person's note: the snowman waves" in user
    assert "Stretch 2 (keyframe 2 to keyframe 3, 5 s): the note it has now, written by the planner" in user
    assert "Stretch 3 (keyframe 3 to keyframe 4, 5 s): no note yet." in user
    assert "The camera drifts right past the snowman and keeps going." in user
    assert "The camera move: the camera pans right." in user and "A slow sideways pan." in user
    assert "Keyframe 2 continues keyframe 1 to the right: the view moves about 48% of the frame width" in user
    assert "Claymation" not in user and "warm light" not in user
    # Saved as one edit: one undo step, the take text made from the notes. The
    # person's note, corrected by the wand, stays theirs; the others stay the wand's.
    assert len(p["undo"]) == before + 1
    segs = p["plan"]["segments"]
    assert [s["motion"] for s in segs] == ["The camera pans right as the snowman waves.", "The pan continues right.",
                                           "The camera pans on to the right."]
    assert [s.get("by_hand") for s in segs] == [True, False, False]
    assert shot.motion_whole(p["plan"]) is False
    assert shot._take_motion(p["plan"]).startswith("The camera pans right as the snowman waves.")
    assert p["wand"] == {"pictures_read": True, "status": None, "method": "pictures"}


def test_a_model_that_takes_one_picture_gets_them_one_by_one_and_one_writer_writes_all(take):
    mp = take["monkeypatch"]
    sent = eye_at(mp, "moondream:latest", [Reply(f"description of picture {i}") for i in range(4)])
    wrote = writer_at(mp, [notes("one", "two", "three")])
    p = shot.write_notes(take["id"])
    assert len(sent) == 4 and all(len(b["messages"][-1]["images"]) == 1 for b in sent)
    assert len(wrote) == 1
    system, user = (m["content"] for m in wrote[0]["messages"])
    assert "You are not shown the pictures" in system
    assert [f"Keyframe {i + 1}, read from its picture: description of picture {i}" in user for i in range(4)] == [True] * 4
    assert "continues keyframe 1 to the right" in user
    assert [s["motion"] for s in p["plan"]["segments"]] == ["one", "two", "three"]
    # Each reading is kept on the keyframe it was read from.
    assert p["plan"]["keyframes"][3]["seen"] == {"path": take["pictures"][3], "text": "description of picture 3"}


def test_a_wrong_count_from_the_pictures_falls_back_to_the_descriptions(take):
    mp = take["monkeypatch"]
    sent = eye_at(mp, "gemma4:12b", [Reply(notes("only one")), Reply(notes("still one"))]
                  + [Reply(f"description {i}") for i in range(4)])
    writer_at(mp, [notes("a", "b", "c")])
    p = shot.write_notes(take["id"])
    assert len(sent) == 6 and "Answer again with exactly 3 notes" in sent[1]["messages"][-1]["content"]
    assert [s["motion"] for s in p["plan"]["segments"]] == ["a", "b", "c"]
    assert p["wand"]["method"] == "descriptions"


def test_while_a_job_holds_the_gpu_a_supplied_picture_is_not_described_by_the_planner(take):
    mp = take["monkeypatch"]
    mp.setattr(wand, "_gpu_held", lambda: True)
    mp.setattr(wand, "_eye", lambda: pytest.fail("a vision model was asked while the GPU was held"))
    mp.setattr(wand, "_see", lambda path: pytest.fail("a picture was read while the GPU was held"))
    wrote = writer_at(mp, [notes("a", "b", "c")])
    p = shot.write_notes(take["id"])
    user = wrote[0]["messages"][1]["content"]
    assert "Keyframe 3: its picture was not looked at." in user
    assert "planner text of keyframe 2" not in user
    assert "Keyframe 1: its picture was not looked at; it was drawn from this text: planner text of keyframe 0" in user
    assert "continues keyframe 1 to the right" in user  # measured on the CPU all the same
    assert p["wand"]["pictures_read"] is False and "not looked at (a job holds the GPU)" in p["wand"]["status"]


def test_pictures_no_model_could_read_are_not_blamed_on_a_gpu_job(take):
    mp = take["monkeypatch"]
    mp.setattr(wand, "_gpu_held", lambda: False)
    mp.setattr(wand, "takes_several_images", lambda model: False)
    mp.setattr(wand, "_see", lambda path: None)
    writer_at(mp, [notes("a", "b", "c")])
    status = shot.write_notes(take["id"])["wand"]["status"]
    assert "not looked at (no installed chat model that reads pictures answered)" in status
    assert "holds the GPU" not in status


def test_the_single_wand_counts_the_unsaved_draft_and_saves_nothing(take):
    sent = eye_at(take["monkeypatch"], "gemma4:12b", [Reply(notes("n1", "n2", "n3"))])
    out = shot.suggest_note(take["id"], 1, "slower", note="  the camera glides past   the snowman ")
    assert out == {"index": 1, "note": "n2", "pictures_read": True, "status": None}
    user = sent[0]["messages"][1]["content"]
    assert "Stretch 2 (keyframe 2 to keyframe 3, 5 s): the person's note: the camera glides past the snowman" in user
    assert "The person asks, for stretch 2: slower" in user
    plan = shot.load(take["id"])["plan"]
    assert [s["motion"] for s in plan["segments"]] == ["the snowman waves", "planner note one", ""]


def test_a_note_typed_by_hand_is_marked_as_the_persons(take):
    p = shot.update_plan(take["id"], {"segments": [{"index": 1, "motion": "the snowman tips its hat"}]})
    assert p["plan"]["segments"][1]["by_hand"] is True


def test_pressing_the_wand_again_still_reads_the_persons_note_as_theirs(take):
    mp = take["monkeypatch"]
    sent = eye_at(mp, "gemma4:12b", [Reply(notes("The snowman waves as the camera pans.", "b", "c")),
                                     Reply(notes("x", "y", "z"))])
    shot.write_notes(take["id"])
    shot.write_notes(take["id"])
    user = sent[1]["messages"][1]["content"]
    assert "Stretch 1 (keyframe 1 to keyframe 2, 5 s): the person's note: The snowman waves as the camera pans." in user
    assert "Stretch 2 (keyframe 2 to keyframe 3, 5 s): the note it has now, written by the planner" in user


def test_a_note_saved_before_the_mark_is_not_called_the_planners(take):
    p = shot.load(take["id"])
    p["plan"]["segments"][1].pop("by_hand")
    shot.save(p)
    sent = eye_at(take["monkeypatch"], "gemma4:12b", [Reply(notes("a", "b", "c"))])
    p = shot.write_notes(take["id"])
    user = sent[0]["messages"][1]["content"]
    assert "Stretch 2 (keyframe 2 to keyframe 3, 5 s): the note it has now; whether the person wrote it is not known" in user
    assert "by_hand" not in p["plan"]["segments"][1]  # still unknown after the wand's rewrite


def test_a_reorder_carries_whose_note_it_is(take):
    p = shot.edit_keyframes(take["id"], order=[0, 2, 1, 3])
    segs = p["plan"]["segments"]
    # Stretch 0 now runs keyframe 0 to old keyframe 2 and takes stretch 0's note.
    assert segs[0]["motion"] == "the snowman waves" and segs[0]["by_hand"] is True


def test_the_single_wand_works_before_every_keyframe_is_drawn(take):
    mp = take["monkeypatch"]
    p = shot.load(take["id"])
    p["plan"]["keyframes"][3].update(path=None, status="pending", frame="the valley floor")
    p["plan"]["keyframes"][1]["status"] = "stale"  # its text changed; the old picture waits to be redrawn
    shot.save(p)
    sent = eye_at(mp, "gemma4:12b", [Reply(f"description {i}") for i in range(4)])
    wrote = writer_at(mp, [notes("a", "b", "c")])
    out = shot.suggest_note(take["id"], 0)
    assert out["note"] == "a" and "not drawn yet" in out["status"]
    # Only the two current pictures are read, one by one; nothing old is sent.
    assert len(sent) == 2
    assert all(not same_picture(b["messages"][-1]["images"][0], take["pictures"][1]) for b in sent)
    user = wrote[0]["messages"][1]["content"]
    assert "Keyframe 4: its picture is not drawn yet; it will be drawn from this text: the valley floor" in user
    assert "Keyframe 2: its picture is not drawn yet; it will be drawn from this text: planner text of keyframe 1" in user
    assert "Keyframes 1 and 2 were not measured: keyframe 2 is not drawn yet." in user
    assert "Keyframes 3 and 4 were not measured: keyframe 4 is not drawn yet." in user


def test_writing_every_note_waits_for_keyframes_to_be_drawn_again(take, client):
    p = shot.load(take["id"])
    p["plan"]["keyframes"][2]["status"] = "pending"
    shot.save(p)
    r = client.post(f"/api/long-shot/{take['id']}/wand", json={})
    assert r.status_code == 400
    assert r.get_json()["error"] == "Keyframe 3 is waiting to be drawn again. Make the keyframe pictures first."


def test_the_wand_writes_for_a_take_that_goes_on_from_its_own_clips(monkeypatch, tmp_path):
    monkeypatch.setattr(shot, "root_dir", lambda: tmp_path)
    monkeypatch.setattr(shot, "describe_character", lambda path: None)
    monkeypatch.setattr(wand, "_gpu_held", lambda: True)
    p = shot.create(title="Walk", pictures=slices(tmp_path, count=2))
    # A described picture turned into the last frame of the clip before it: its old text says nothing any more.
    shot.update_plan(p["id"], {"keyframes": [{"index": 1, "frame": "a cafe", "source": "carry"}]})
    shot.edit_keyframes(p["id"], insert={"carry": True})
    wrote = writer_at(monkeypatch, [notes("a", "b", "c")])
    out = shot.write_notes(p["id"])
    assert [s["motion"] for s in out["plan"]["segments"]] == ["a", "b", "c"]
    user = wrote[0]["messages"][1]["content"]
    assert "Keyframe 2: the last frame of stretch 1, which is not rendered yet." in user and "cafe" not in user
    assert "it opens on keyframe 1 and runs on freely; keyframe 2 is its last frame" in user


def test_notes_as_objects_are_read_and_anything_else_is_refused():
    answer = json.dumps({"notes": [{"stretch": 1, "note": "the camera pans"}, {"text": "it keeps going"}]})
    assert wand._notes_from(answer, 2) == ["the camera pans", "it keeps going"]
    for bad in ([{"stretch": 1}, "fine"], [3, "fine"], [None, "fine"], [["a"], "fine"]):
        with pytest.raises(wand.WandError):
            wand._notes_from(json.dumps({"notes": bad}), 2)


def test_refusals(take):
    with pytest.raises(shot.LongShotError, match="instruction"):
        shot.suggest_note(take["id"], 0, "x" * 400)
    with pytest.raises(shot.LongShotError, match="no stretch"):
        shot.suggest_note(take["id"], 5)
    p = shot.load(take["id"])
    p["plan"]["keyframes"][1]["path"] = None
    shot.save(p)
    with pytest.raises(shot.LongShotError, match="Keyframe 2 has no picture"):
        shot.write_notes(take["id"])


@pytest.fixture()
def client():
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(long_shot_api.bp)
    return app.test_client()


def test_routes(take, client):
    eye_at(take["monkeypatch"], "gemma4:12b", [Reply(notes("n1", "n2", "n3")), Reply(notes("m1", "m2", "m3"))])
    r = client.post(f"/api/long-shot/{take['id']}/wand", json={})
    assert r.status_code == 200
    assert [s["motion"] for s in r.get_json()["plan"]["segments"]] == ["n1", "n2", "n3"]
    assert r.get_json()["can_undo"] is True
    r = client.post(f"/api/long-shot/{take['id']}/segments/0/wand", json={"note": "my draft"})
    assert r.status_code == 200 and r.get_json()["note"] == "m1"
    shot.mark_running(take["id"], "segments", "task")
    r = client.post(f"/api/long-shot/{take['id']}/wand", json={})
    assert r.status_code == 409 and "running" in r.get_json()["error"]


def test_route_refuses_a_keyframe_without_a_picture(take, client):
    p = shot.load(take["id"])
    p["plan"]["keyframes"][0]["path"] = None
    shot.save(p)
    r = client.post(f"/api/long-shot/{take['id']}/wand", json={})
    assert r.status_code == 400 and "has no picture" in r.get_json()["error"]
