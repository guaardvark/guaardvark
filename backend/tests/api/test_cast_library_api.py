import pytest
import json

try:
    from flask import Flask
    from backend.models import db, Subject
    from backend.api.cast_library_api import bp as cast_library_bp
except Exception:
    pytest.skip("Backend modules not available", allow_module_level=True)


@pytest.fixture
def app(tmp_path):
    app = Flask(__name__)
    app.config.update({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        # Cast-ref upload endpoint resolves data/cast_refs/ under STORAGE_DIR (the
        # key the code actually reads — see cast_library_api._cast_ref_dir). Point
        # it at a tmp dir so uploads NEVER touch the repo's real data/cast_refs/.
        # (Was "DATA_DIR", which the code ignores → tests polluted ./data/cast_refs/1.)
        "STORAGE_DIR": str(tmp_path),
    })
    db.init_app(app)
    app.register_blueprint(cast_library_bp)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def test_list_empty_cast_library(client):
    resp = client.get("/api/cast-library")
    assert resp.status_code == 200
    assert resp.get_json() == {"subjects": []}


def test_create_subject_returns_201(client):
    resp = client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": "Alex", "description": "the protagonist",
    })
    assert resp.status_code == 201
    data = resp.get_json()
    assert data["name"] == "Alex"
    assert data["kind"] == "character"
    assert data["training_status"] == "untrained"


def test_create_subject_validates_kind(client):
    resp = client.post("/api/cast-library/subjects", json={
        "kind": "alien", "name": "X", "description": "y",
    })
    assert resp.status_code == 400


def test_list_after_create(client):
    client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": "A", "description": "x",
    })
    client.post("/api/cast-library/subjects", json={
        "kind": "environment", "name": "B", "description": "y",
    })
    resp = client.get("/api/cast-library")
    data = resp.get_json()
    assert len(data["subjects"]) == 2


def test_delete_subject(client, app):
    create = client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": "Alex", "description": "x",
    })
    subj_id = create.get_json()["id"]
    delete = client.delete(f"/api/cast-library/subjects/{subj_id}")
    assert delete.status_code == 204
    listing = client.get("/api/cast-library")
    assert listing.get_json()["subjects"] == []


def test_delete_unknown_subject_404(client):
    resp = client.delete("/api/cast-library/subjects/9999")
    assert resp.status_code == 404


# --- voice_id (Seam C) ----------------------------------------------------

def test_create_subject_accepts_and_serializes_voice_id(client):
    resp = client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": "Serenity", "voice_id": "af_bella",
    })
    assert resp.status_code == 201
    assert resp.get_json()["voice_id"] == "af_bella"


def test_voice_id_defaults_to_null(client):
    resp = client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": "NoVoice",
    })
    assert resp.get_json()["voice_id"] is None


def test_patch_updates_voice_id(client):
    subj = client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": "Alex",
    }).get_json()
    patch = client.patch(f"/api/cast-library/subjects/{subj['id']}", json={
        "voice_id": "am_adam", "trigger_word": "dean_xyz",
    })
    assert patch.status_code == 200
    data = patch.get_json()
    assert data["voice_id"] == "am_adam"
    assert data["trigger_word"] == "dean_xyz"


def test_patch_empty_string_clears_voice_id(client):
    subj = client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": "Alex", "voice_id": "af_heart",
    }).get_json()
    patch = client.patch(f"/api/cast-library/subjects/{subj['id']}", json={"voice_id": ""})
    assert patch.get_json()["voice_id"] is None


def test_patch_absent_key_leaves_voice_id_untouched(client):
    subj = client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": "Alex", "voice_id": "af_heart",
    }).get_json()
    patch = client.patch(f"/api/cast-library/subjects/{subj['id']}", json={"description": "updated"})
    data = patch.get_json()
    assert data["voice_id"] == "af_heart"
    assert data["description"] == "updated"


def test_patch_unknown_subject_404(client):
    resp = client.patch("/api/cast-library/subjects/9999", json={"voice_id": "x"})
    assert resp.status_code == 404


def test_patch_bible_clears_vision_grounded_sets_manual_override(client):
    from backend.models import db, Subject
    subj = client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": "Alex", "bible": "vision look",
    }).get_json()
    s = db.session.get(Subject, subj["id"])
    s.training_settings_json = {
        "bible_vision_grounded": True,
        "bible_identity_marks": "shaved head",
    }
    db.session.commit()

    patch = client.patch(f"/api/cast-library/subjects/{subj['id']}", json={
        "bible": "manual rewrite with different hair",
    })
    assert patch.status_code == 200
    data = patch.get_json()
    assert data["bible_vision_grounded"] is False
    assert data["bible_manual_override"] is True
    assert data["bible"] == "manual rewrite with different hair"
    assert data["bible_identity_marks"] == "manual rewrite with different hair"


def test_an_edited_bible_is_what_the_prompt_says(client):
    from backend.models import db, Subject
    from backend.services.cast_lock import subjects_to_lock
    sid = client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": "Alex", "trigger_word": "alxtok", "bible": "A woman with red hair.",
    }).get_json()["id"]
    s = db.session.get(Subject, sid)
    s.lora_path = "/x/Alex_v1.safetensors"
    s.training_settings_json = {
        "bible_vision_grounded": True, "class_token": "woman",
        "bible_identity_marks": "red hair, heavy freckles", "bible_vision_tags": ["red hair", "heavy freckles"],
    }
    db.session.commit()

    client.patch(f"/api/cast-library/subjects/{sid}", json={"bible": "A woman with honey-blonde hair. Light freckles."})
    _, lock = subjects_to_lock([db.session.get(Subject, sid)])
    assert "honey-blonde" in lock and "Light freckles" in lock
    assert "red hair" not in lock and "heavy freckles" not in lock

    client.patch(f"/api/cast-library/subjects/{sid}", json={"bible": ""})
    _, lock = subjects_to_lock([db.session.get(Subject, sid)])
    assert lock.strip(" ,.") == "a photo of alxtok, woman"


@pytest.mark.parametrize("bible, lora, scans", [
    ("A woman with honey-blonde hair.", None, 0), ("", "/x/Alex_v1.safetensors", 0), ("", None, 1),
], ids=["written", "emptied after training", "emptied before training"])
def test_train_and_generate_leave_a_written_description_alone(client, monkeypatch, bible, lora, scans):
    from backend.models import db, Subject
    from backend.services import cast_identity_manager as cim
    sid = client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": "Alex", "trigger_word": "alxtok", "bible": "A woman with red hair.",
    }).get_json()["id"]
    s = db.session.get(Subject, sid)
    s.bible, s.lora_path, s.ref_image_paths = "A woman with red hair.", lora, ["/x/a.png"]
    s.training_settings_json = {"bible_vision_grounded": True, "bible_identity_marks": "red hair"}
    db.session.commit()
    client.patch(f"/api/cast-library/subjects/{sid}", json={"bible": bible})

    called = []
    monkeypatch.setattr(cim, "sync_identity_from_refs", lambda i, **k: called.append(i) or {"ok": True})
    s = db.session.get(Subject, sid)
    assert cim.ensure_vision_identity(s)["ok"] and len(called) == scans
    assert (s.bible or "") == bible
    # Sync identity from photos stays the way back.
    cim.ensure_vision_identity(s, force=True)
    assert len(called) == scans + 1


def test_a_member_edited_before_the_marks_followed_uses_its_own_words(client):
    from types import SimpleNamespace
    from backend.services.cast_lock import subjects_to_lock
    member = SimpleNamespace(name="Alex", trigger_word="alxtok", lora_path="/x/a.safetensors",
                             bible="A woman. Honey-blonde hair. Light freckles.", description="", training_settings_json={
                                 "bible_manual_override": True, "class_token": "woman",
                                 "bible_identity_marks": "red hair", "bible_vision_tags": ["red hair"]})
    _, lock = subjects_to_lock([member])
    assert "red hair" not in lock and lock.count("Honey-blonde") == 1
    _, short = subjects_to_lock([member], include_bible=False)
    assert short == "a photo of alxtok, woman, A woman, Honey-blonde hair, Light freckles"


def test_an_edit_reaches_the_planned_sheet_and_the_training_captions(client):
    from backend.models import db, Subject, SubjectSample
    from backend.services.lora_pretrain_gate import caption_without_identity
    sid = client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": "Alex", "trigger_word": "alxtok"}).get_json()["id"]
    s = db.session.get(Subject, sid)
    s.bible = "A woman with red hair, gold hoop earrings."
    s.training_settings_json = {"bible_vision_grounded": True, "class_token": "woman",
                                "bible_identity_marks": "red hair", "bible_vision_tags": ["gold hoop earrings"]}
    db.session.add(SubjectSample(subject_id=sid, index=0, angle="front", framing="close-up", expression="", lighting="",
                                 scene="reading", image_prompt="a photo of alxtok, woman, red hair. front.", status="pending"))
    db.session.commit()

    client.patch(f"/api/cast-library/subjects/{sid}", json={"bible": "A woman with honey-blonde hair."})
    client.patch(f"/api/cast-library/subjects/{sid}", json={"bible": "A woman with honey-blonde hair, a scar."})
    prompt = SubjectSample.query.filter_by(subject_id=sid).one().image_prompt
    assert "honey-blonde" in prompt and "red hair" not in prompt and "reading" in prompt
    caption = "a photo of alxtok, woman, gold hoop earrings, close-up, reading"
    assert caption_without_identity(caption, db.session.get(Subject, sid)) == "a photo of alxtok, woman, close-up, reading"


def test_a_long_bible_is_kept_whole_and_the_limits_are_told(client):
    from backend.models import db, Subject
    from backend.services.cast_lock import bible_for_lock
    bible = " ".join(["freckles"] * 80)
    sid = client.post("/api/cast-library/subjects", json={"kind": "character", "name": "Alex"}).get_json()["id"]
    data = client.patch(f"/api/cast-library/subjects/{sid}", json={"bible": bible}).get_json()
    assert data["bible"] == bible
    assert data["bible_limits"] == {"picture": None, "shared": 480, "full_body": 280, "room": 4000, "model": "Z-Image Turbo"}
    s = db.session.get(Subject, sid)
    s.training_settings_json = {"base_model_id": "moss-image"}
    db.session.commit()
    limits = client.get(f"/api/cast-library/subjects/{sid}").get_json()["subject"]["bible_limits"]
    assert limits["picture"] == 480 and limits["room"] is None and "MOSS" in limits["model"]
    assert len(bible_for_lock(s)) <= 480 and len(bible_for_lock(s, full_body=True)) <= 280


def _written_before_photos(client, tmp_path):
    """A member described in words that name no class, with one captioned photo."""
    from backend.models import db, Subject, SubjectSample
    sid = client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": "Alex", "trigger_word": "alxtok"}).get_json()["id"]
    photo = tmp_path / "a.png"
    photo.write_bytes(b"x")
    photo.with_suffix(".txt").write_text("a photo of alxtok, person, close-up, a person at a desk\n")
    db.session.get(Subject, sid).ref_image_paths = [str(photo)]
    db.session.add(SubjectSample(subject_id=sid, index=0, angle="front", framing="close-up", expression="",
                                 lighting="", scene="reading", image_prompt="old", status="planned"))
    db.session.commit()
    data = client.patch(f"/api/cast-library/subjects/{sid}", json={"bible": "Red hair, green coat."}).get_json()
    return sid, photo, data


def test_the_class_is_told_and_set_before_training(client, tmp_path):
    from backend.models import db, Subject, SubjectSample
    from backend.services.cast_lock import subjects_to_lock
    from backend.services.lora_pretrain_gate import build_training_captions
    sid, photo, data = _written_before_photos(client, tmp_path)
    assert data["class_choice"] == {"value": "person", "source": "unknown"}

    # The page sends its whole form: an untouched class is not a choice.
    same = client.patch(f"/api/cast-library/subjects/{sid}", json={"training_settings": {"class_token": "person"}})
    assert same.get_json()["class_choice"]["source"] == "unknown"

    data = client.patch(f"/api/cast-library/subjects/{sid}", json={
        "training_settings": {"class_token": "A White Wolf "}}).get_json()
    assert data["class_choice"] == {"value": "white wolf", "source": "own"}
    s = db.session.get(Subject, sid)
    assert build_training_captions(s, [str(photo)]) == ["a photo of alxtok, white wolf, close-up, a person at a desk"]
    s.lora_path = "/x/a.safetensors"
    assert subjects_to_lock([s])[1].startswith("a photo of alxtok, white wolf")

    # Another save without the field keeps it; clearing it goes back.
    client.patch(f"/api/cast-library/subjects/{sid}", json={"training_settings": {"rank": 32}})
    assert db.session.get(Subject, sid).training_settings_json["class_token"] == "white wolf"
    data = client.patch(f"/api/cast-library/subjects/{sid}", json={"training_settings": {"class_token": ""}}).get_json()
    assert data["class_choice"] == {"value": "person", "source": "unknown"}
    assert photo.with_suffix(".txt").read_text().startswith("a photo of alxtok, person, close-up")


@pytest.mark.parametrize("typed", ["thing", "женщина", "a very tall old red haired woman"])
def test_a_class_that_would_not_reach_the_prompt_is_refused_with_the_reason(client, tmp_path, typed):
    sid, _, _ = _written_before_photos(client, tmp_path)
    resp = client.patch(f"/api/cast-library/subjects/{sid}", json={
        "training_settings": {"class_token": typed, "rank": 32}})
    assert resp.status_code == 400 and "woman, white wolf" in resp.get_json()["message"]
    after = client.get(f"/api/cast-library/subjects/{sid}").get_json()["subject"]
    assert after["class_choice"]["value"] == "person" and "rank" not in after["training_settings_json"]


def test_a_photo_scan_keeps_the_class_a_person_set(client, tmp_path):
    from backend.models import db, Subject
    from backend.services.character_bible_from_refs import persist_bible_on_subject
    sid, _, _ = _written_before_photos(client, tmp_path)
    client.patch(f"/api/cast-library/subjects/{sid}", json={"training_settings": {"class_token": "robot"}})
    s = db.session.get(Subject, sid)
    persist_bible_on_subject(s, {"ok": True, "bible": "Red hair.", "class_token": "woman"}, refresh_captions=False)
    assert s.training_settings_json["class_token"] == "robot"
    data = client.patch(f"/api/cast-library/subjects/{sid}", json={"training_settings": {"class_token": ""}}).get_json()
    assert data["class_choice"] == {"value": "woman", "source": "photos"}


def test_a_finished_sample_keeps_the_prompt_it_was_made_with(client):
    from backend.models import db, Subject, SubjectSample
    sid = client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": "Alex", "trigger_word": "alxtok"}).get_json()["id"]
    db.session.get(Subject, sid).bible = "A woman with red hair."
    for i, (status, made_with) in enumerate([("done", None), ("done", "typed for this one"), ("planned", None)]):
        db.session.add(SubjectSample(subject_id=sid, index=i, angle="front", scene="reading", status=status,
                                     image_prompt="alxtok red hair", rendered_prompt=made_with))
    db.session.commit()
    client.patch(f"/api/cast-library/subjects/{sid}", json={"bible": "A woman with honey-blonde hair."})
    rows = client.get(f"/api/cast-library/subjects/{sid}/samples").get_json()["samples"]
    assert all("honey-blonde" in r["image_prompt"] for r in rows)
    assert [r["rendered_prompt"] for r in rows] == ["alxtok red hair", "typed for this one", None]


# --- upload-refs ---------------------------------------------------------

def _png_bytes() -> bytes:
    """Smallest possible valid PNG. Used so the upload path doesn't have to
    inspect contents — extension validation is enough."""
    return (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xfa\xcf"
        b"\x00\x00\x00\x02\x00\x01\xe5\x27\xde\xfc\x00\x00\x00\x00IEND\xaeB`\x82"
    )


def _create_subject(client, name="Alex"):
    return client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": name, "description": "x",
    }).get_json()


def test_upload_refs_persists_files_and_appends_paths(client, app):
    from io import BytesIO
    subj = _create_subject(client)
    resp = client.post(
        f"/api/cast-library/subjects/{subj['id']}/upload-refs",
        data={"files": [(BytesIO(_png_bytes()), "headshot.png")]},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert len(data["saved"]) == 1
    assert data["saved"][0].endswith("headshot.png")
    assert data["subject"]["ref_image_paths"] == data["saved"]
    # File actually exists on disk
    import os
    assert os.path.exists(data["saved"][0])


def test_upload_refs_skips_unsupported_extension(client):
    from io import BytesIO
    subj = _create_subject(client)
    resp = client.post(
        f"/api/cast-library/subjects/{subj['id']}/upload-refs",
        data={"files": [(BytesIO(b"not an image"), "evil.exe")]},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["saved"] == []
    assert len(data["skipped"]) == 1
    assert "unsupported" in data["skipped"][0]["reason"].lower()


def test_upload_refs_accepts_any_image_name(client):
    """No provenance guard: ANY supported image is accepted as a reference,
    including ones whose names look like generated frames. Curating a coherent
    reference pool is the user's responsibility (operator call 2026-06-25 — these
    characters are often AI-generated, so 'generated vs photo' is a false split)."""
    from io import BytesIO
    subj = _create_subject(client)
    resp = client.post(
        f"/api/cast-library/subjects/{subj['id']}/upload-refs",
        data={"files": [
            (BytesIO(_png_bytes()), "wan22_i2v_01045_.png"),
            (BytesIO(_png_bytes()), "storyboard-flux-dev_00169_.png"),
            (BytesIO(_png_bytes()), "real_headshot.jpg"),
        ]},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert len(data["saved"]) == 3
    assert data["skipped"] == []


def test_upload_refs_appends_to_existing_list(client):
    from io import BytesIO
    subj = client.post("/api/cast-library/subjects", json={
        "kind": "character", "name": "Alex", "description": "x",
        "ref_image_paths": ["/already/there.png"],
    }).get_json()
    resp = client.post(
        f"/api/cast-library/subjects/{subj['id']}/upload-refs",
        data={"files": [(BytesIO(_png_bytes()), "new.png")]},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    refs = resp.get_json()["subject"]["ref_image_paths"]
    assert len(refs) == 2
    assert refs[0] == "/already/there.png"
    assert refs[1].endswith("new.png")


def test_upload_refs_404_for_unknown_subject(client):
    from io import BytesIO
    resp = client.post(
        "/api/cast-library/subjects/9999/upload-refs",
        data={"files": [(BytesIO(_png_bytes()), "x.png")]},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 404


def test_upload_refs_resolves_filename_collisions(client):
    from io import BytesIO
    subj = _create_subject(client)
    paths = []
    for _ in range(3):
        resp = client.post(
            f"/api/cast-library/subjects/{subj['id']}/upload-refs",
            data={"files": [(BytesIO(_png_bytes()), "ref.png")]},
            content_type="multipart/form-data",
        )
        paths.append(resp.get_json()["saved"][0])
    # Same source name three times → three distinct on-disk paths.
    assert len(set(paths)) == 3
