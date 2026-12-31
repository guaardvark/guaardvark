"""Cast base sheet: the face from the reference photos through PuLID (#533).

On a FLUX base sheet with reference photos and PuLID installed, each shot keeps
the face of the most typical photo (each photo scored against the mean of the
others). The Generate request's ``face_from_photos: false`` turns it off. With
the fixed face, a shot that misses its angle twice is kept and marked.

No GPU, no ComfyUI, no InsightFace: renders, scoring and the vision check are
stand-ins; photos are tiny files in tmp_path.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import backend.services.cast_face_from_photos as face
import backend.tasks.character_generation_tasks as cg

FLUX = {"engine": "comfy", "family": "flux", "comfy_model": "flux-dev"}
ZIMAGE = {"engine": "offline", "family": "zimage", "model_key": "zimage-turbo"}


def _photos(tmp_path, n):
    paths = []
    for i in range(n):
        p = tmp_path / f"ref_{i}.jpg"
        p.write_bytes(b"photo %d" % i)
        paths.append(str(p))
    return paths


def _subject(photos, sid=7):
    return SimpleNamespace(id=sid, name="Sage Harlow", ref_image_paths=list(photos), lora_path=None)


@pytest.fixture(autouse=True)
def samples_root(tmp_path, monkeypatch):
    root = tmp_path / "character_samples"
    monkeypatch.setattr(face, "_samples_root", lambda: root)
    return root


@pytest.fixture
def pulid(monkeypatch):
    monkeypatch.setattr(face, "pulid_installed", lambda: True)


@pytest.fixture
def scores(monkeypatch):
    calls = []

    def set_scores(values):
        def score(photos):
            calls.append(list(photos))
            return values
        monkeypatch.setattr("backend.services.likeness_score.score_photos_against_others", score)
        return calls
    return set_scores


# ── when the face comes from the photos ────────────────────────────────────

def test_a_flux_base_sheet_with_photos_and_pulid_keeps_the_face(tmp_path, pulid, scores):
    scores([0.5, 0.7])
    s = _subject(_photos(tmp_path, 2))
    assert face.face_photo_for(s, FLUX, use_lora=False) == s.ref_image_paths[1]
    state = face.face_state(s, FLUX)
    assert state["available"] is True and state["pulid_missing"] is False


@pytest.mark.parametrize("route, use_lora, n_photos, switch", [
    (ZIMAGE, False, 2, True),   # not FLUX
    (FLUX, True, 2, True),      # a trained LoRA carries the face itself
    (FLUX, False, 0, True),     # no photos
    (FLUX, False, 2, False),    # switched off by Generate
])
def test_otherwise_the_face_comes_from_the_description(tmp_path, pulid, scores, route, use_lora,
                                                       n_photos, switch):
    scores([0.5, 0.7])
    s = _subject(_photos(tmp_path, n_photos))
    assert face.face_photo_for(s, route, use_lora, face_from_photos=switch) is None


def test_without_pulid_it_says_so_and_draws_from_the_description(tmp_path, monkeypatch):
    monkeypatch.setattr(face, "pulid_installed", lambda: False)
    s = _subject(_photos(tmp_path, 2))
    assert face.face_photo_for(s, FLUX, use_lora=False) is None
    state = face.face_state(s, FLUX)
    assert state == {"available": False, "pulid_missing": True, "install": "pulid-flux"}


def test_photos_that_are_gone_from_disk_do_not_count(tmp_path, pulid):
    s = _subject([str(tmp_path / "gone.jpg")])
    assert face.face_state(s, FLUX)["available"] is False


# ── which photo ─────────────────────────────────────────────────────────────

def test_the_photo_closest_to_the_others_is_chosen_and_kept_for_the_same_photos(tmp_path, scores):
    photos = _photos(tmp_path, 3)
    calls = scores([0.61, None, 0.74])
    cache = tmp_path / "cache"
    assert face.pick_face_photo(photos, cache) == photos[2]
    assert face.pick_face_photo(photos, cache) == photos[2]
    assert len(calls) == 1  # the second Generate does not score again
    Path(photos[0]).write_bytes(b"a new photo under the old name")
    scores([0.9, None, 0.74])
    assert face.pick_face_photo(photos, cache) == photos[0]


def test_one_photo_or_unreadable_photos_fall_back_to_the_first(tmp_path, scores):
    calls = scores(None)
    one = _photos(tmp_path, 1)
    assert face.pick_face_photo(one, tmp_path) == one[0]
    assert calls == []
    two = _photos(tmp_path, 2)
    assert face.pick_face_photo(two, tmp_path / "c") == two[0]
    scores([None, None])
    assert face.pick_face_photo(two, tmp_path / "d") == two[0]


def test_without_scores_the_largest_photo_is_chosen(tmp_path, scores):
    Image = pytest.importorskip("PIL.Image")
    photos = []
    for name, size in (("small.jpg", (211, 359)), ("big.jpg", (652, 888)), ("mid.jpg", (504, 700))):
        path = tmp_path / name
        Image.new("RGB", size, "white").save(path)
        photos.append(str(path))
    scores([None, None, None])
    assert face.pick_face_photo(photos, tmp_path / "c") == photos[1]


def test_the_worker_scores_each_photo_against_the_mean_of_the_others():
    np = pytest.importorskip("numpy")
    from backend.services.likeness_worker import leave_one_out
    a = np.array([1.0, 0.0])
    b = np.array([0.8, 0.6])
    odd = np.array([0.0, 1.0])
    out = leave_one_out([a, b, None, odd])
    assert out[2] is None
    assert out[1] == max(s for s in out if s is not None)  # b sits between a and odd
    assert leave_one_out([a, None]) == [None, None]


def test_the_time_line_uses_this_machines_shots_once_there_are_any():
    assert face.seconds_per_shot() == (float(face.FALLBACK_SECONDS_PER_SHOT), False)
    face.record_shot_seconds(100)
    face.record_shot_seconds(140)
    assert face.seconds_per_shot() == (120.0, True)


# ── the render and the angle check ─────────────────────────────────────────

def test_a_face_shot_renders_through_pulid_with_the_chosen_photo(tmp_path):
    comfy = MagicMock()
    comfy.generate_with_identity.return_value = str(tmp_path / "s.png")
    out = cg._render_cast_still(route=FLUX, prompt="sage_harlow, profile right", loras=[],
                                output_path=str(tmp_path / "s.png"), seed=5, width=832, height=1216,
                                comfy_gen=comfy, face_photo="/refs/ref_1.jpg")
    assert out == str(tmp_path / "s.png")
    kw = comfy.generate_with_identity.call_args.kwargs
    assert kw["image_path"] == "/refs/ref_1.jpg"
    assert (kw["width"], kw["height"], kw["seed"]) == (832, 1216, 5)
    assert kw["prompt"] == "sage_harlow, profile right"
    assert kw["start_at"] == face.FACE_START_AT == 0.2


def test_a_face_shot_is_described_as_a_photograph_not_as_a_character():
    subject = SimpleNamespace(name="Sage Harlow", training_settings_json={
        "class_token": "man",
        "bible_identity_marks": "short light brown beard, dark casual shirt"})
    row = SimpleNamespace(angle="three-quarter left", framing="close-up", expression="calm",
                          lighting="soft window light", scene="",
                          image_prompt="Sage Harlow This is a human male character defined by ...")
    text = face.photo_prompt(subject, row)
    assert text.startswith("three-quarter view from the left")  # the planned angle leads
    assert "A realistic photograph of a man with short light brown beard" in text
    assert "Close-up, calm expression, soft window light." in text
    assert "Fully clothed" in text  # a full-body shot without clothes came out in underwear
    assert "character" not in text and "Sage" not in text


def _reply(description):
    res = MagicMock(success=True, description=description, model_used="gemma4:e4b", error=None)
    return res


def _row():
    return SimpleNamespace(index=3, angle="profile right", framing="close-up",
                           image_prompt="sage_harlow in an alley", seed=1, angle_state=None)


def _verify(tmp_path, monkeypatch, replies, face_photo):
    from PIL import Image
    img = tmp_path / "v.png"
    Image.new("RGB", (8, 8)).save(img)
    render = MagicMock()
    monkeypatch.setattr(cg, "_render_cast_still", render)
    monkeypatch.setattr(cg, "_aspect_for_row", lambda row: (1024, 1024))
    az = MagicMock()
    az.analyze.side_effect = [_reply(r) for r in replies]
    row = _row()
    out = cg._verify_angle_relabel_regen(row=row, subject=SimpleNamespace(name="Sage"),
                                         output_path=str(img), route=FLUX, loras=[],
                                         use_lora=False, analyzer=az, face_photo=face_photo)
    return row, out, render


def test_with_the_face_two_misses_keep_the_shot_and_mark_it(tmp_path, monkeypatch):
    row, out, render = _verify(tmp_path, monkeypatch, ["full-body front", "full-body front"],
                               face_photo="/refs/ref_1.jpg")
    assert render.call_args.kwargs["face_photo"] == "/refs/ref_1.jpg"  # the regen keeps the face
    assert out["regenerated"] is True and out["match"] is False
    assert row.angle == "full-body front"
    assert row.angle_state == "mismatch_kept"


def test_with_the_face_the_regen_prompt_is_a_photograph(tmp_path, monkeypatch):
    _, _, render = _verify(tmp_path, monkeypatch, ["full-body front", "profile right"],
                           face_photo="/refs/ref_1.jpg")
    prompt = render.call_args.kwargs["prompt"]
    assert "A realistic photograph of a" in prompt and "sage_harlow" not in prompt
    assert prompt.lower().startswith("strict right profile")
    assert prompt.lower().count("strict right profile") == 1  # the lead is not stacked twice


def test_without_the_face_the_check_is_unchanged(tmp_path, monkeypatch):
    row, out, _ = _verify(tmp_path, monkeypatch, ["full-body front", "full-body front"],
                          face_photo=None)
    assert row.angle_state == "verified"


def test_with_the_face_a_regen_that_hits_the_angle_is_verified(tmp_path, monkeypatch):
    row, out, _ = _verify(tmp_path, monkeypatch, ["full-body front", "profile right"],
                          face_photo="/refs/ref_1.jpg")
    assert row.angle_state == "verified"


# ── the Generate request ───────────────────────────────────────────────────

@pytest.fixture
def client(tmp_path):
    try:
        from flask import Flask
        from backend.models import Subject, db
        from backend.api.cast_library_api import bp
    except Exception:
        pytest.skip("Backend modules not available")
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                       "STORAGE_DIR": str(tmp_path)})
    db.init_app(app)
    app.register_blueprint(bp)
    with app.app_context():
        db.create_all()
        s = Subject(name="Sage Harlow", kind="character", trigger_word="sage_harlow")
        db.session.add(s)
        db.session.commit()
        yield app.test_client(), s.id
        db.session.remove()
        db.drop_all()


@pytest.mark.parametrize("body, sent", [({}, True), ({"face_from_photos": False}, False)])
def test_generate_passes_the_switch_to_the_task(client, monkeypatch, body, sent):
    c, sid = client
    monkeypatch.setattr(cg, "sheet_model_problem", lambda subject, use_lora=False: None)
    progress = MagicMock()
    progress.create_process.return_value = "job-1"
    monkeypatch.setattr("backend.utils.unified_progress_system.get_unified_progress", lambda: progress)
    sent_tasks = []

    class _Celery:
        def send_task(self, name, args):
            sent_tasks.append((name, args))
            return SimpleNamespace(id="task-1")

    monkeypatch.setattr("backend.celery_app.celery", _Celery())
    resp = c.post(f"/api/cast-library/subjects/{sid}/generate", json=body)
    assert resp.status_code == 202
    assert sent_tasks == [("character.generate_samples", [sid, "job-1", False, True, sent])]
    assert resp.get_json()["face_from_photos"] is sent


@pytest.mark.parametrize("body, sent", [({}, True), ({"face_from_photos": False}, False)])
def test_redraw_passes_the_switch_to_the_task(client, monkeypatch, body, sent):
    from backend.models import SubjectSample, db
    c, sid = client
    row = SubjectSample(subject_id=sid, index=0, angle="face-forward", image_prompt="Sage", status="done")
    db.session.add(row)
    db.session.commit()
    progress = MagicMock()
    progress.create_process.return_value = "job-2"
    monkeypatch.setattr("backend.utils.unified_progress_system.get_unified_progress", lambda: progress)
    sent_tasks = []

    class _Celery:
        def send_task(self, name, args):
            sent_tasks.append((name, args))
            return SimpleNamespace(id="task-2")

    monkeypatch.setattr("backend.celery_app.celery", _Celery())
    resp = c.post(f"/api/cast-library/subjects/{sid}/samples/{row.id}/regenerate", json=body)
    assert resp.status_code == 202
    assert sent_tasks == [("character.regen_sample", [row.id, None, None, "job-2", sent])]
    assert resp.get_json()["face_from_photos"] is sent


@pytest.mark.parametrize("switch", [True, False])
def test_a_redraw_follows_the_switch(client, tmp_path, monkeypatch, pulid, scores, switch):
    """Switch off, then Redraw: the shot is drawn from the description, like its neighbours."""
    import contextlib
    from backend.models import Subject, SubjectSample, db
    _, sid = client
    photos = _photos(tmp_path, 2)
    scores([0.9, 0.5])
    s = db.session.get(Subject, sid)
    s.ref_image_paths = photos
    row = SubjectSample(subject_id=sid, index=0, angle="face-forward", framing="close-up",
                        image_prompt="Sage Harlow This is a character.", status="done")
    db.session.add(row)
    db.session.commit()

    monkeypatch.setattr(cg, "_resolve_cast_still_route", lambda subject, loras: dict(FLUX))
    monkeypatch.setattr("backend.services.plugin_bridge.ensure_plugins_for_stage", lambda *a, **k: None)
    monkeypatch.setattr("backend.services.gpu_resource_policy.gpu_session",
                        lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr("backend.services.comfyui_image_generator.ComfyUIImageGenerator", MagicMock())
    monkeypatch.setattr(cg, "_sample_image_path", lambda subject_id, index: str(tmp_path / "out.png"))
    monkeypatch.setattr(cg, "_verify_angle_relabel_regen", lambda **k: None)
    render = MagicMock()
    monkeypatch.setattr(cg, "_render_cast_still", render)

    out = cg.regen_sample(row.id, face_from_photos=switch)

    assert out.get("error") is None
    kwargs = render.call_args.kwargs
    assert db.session.get(SubjectSample, row.id).rendered_prompt == kwargs["prompt"]
    if switch:
        assert kwargs["face_photo"] == photos[0]
        assert "A realistic photograph" in kwargs["prompt"]
    else:
        assert kwargs["face_photo"] is None
        assert kwargs["prompt"] == "Sage Harlow This is a character."
