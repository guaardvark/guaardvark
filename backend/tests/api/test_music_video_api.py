from unittest.mock import MagicMock

import pytest

try:
    from flask import Flask
    from backend.models import db, MusicVideo, Document
    from backend.api.music_video_api import bp as music_video_bp
    from backend.services.music_video_service import MusicVideoService
except Exception:
    pytest.skip("Backend modules not available", allow_module_level=True)


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    app.register_blueprint(music_video_bp)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture(autouse=True)
def _no_dispatch(monkeypatch):
    # Never actually enqueue Celery work in API tests.
    monkeypatch.setattr(MusicVideoService, "dispatch_agent", lambda self, mv_id, agent: None)
    monkeypatch.setattr(
        "backend.services.video_model_registry.resolve_active_video_model",
        lambda role, explicit=None, surface=None, **kw: (explicit or "wan22-5b", None),
    )
    monkeypatch.setattr(
        "backend.api.music_video_api.get_video_generator",
        lambda: type("VG", (), {"service_available": True})(),
    )
    # The box's own Plugins page settings never decide a test's outcome.
    monkeypatch.setattr("backend.services.plugin_bridge.job_plugin_blocker", lambda plugin_id: None)
    # Finished-cut history is read fresh in every test, never from a cache.
    monkeypatch.setattr("backend.api.music_video_api.CUT_HISTORY_TTL_S", 0.0)


def _song_doc(tmp_path):
    f = tmp_path / "song.wav"
    f.write_bytes(b"RIFF")
    doc = Document(filename="song.wav", path=str(f), type="wav", size=4)
    db.session.add(doc)
    db.session.commit()
    return doc


def test_create_requires_fields(client):
    resp = client.post("/api/music-video", json={"name": "x"})
    assert resp.status_code == 400


def test_create_rejects_missing_song_document(client):
    resp = client.post("/api/music-video", json={
        "name": "x", "style_prompt": "deep blue", "song_document_id": 9999,
    })
    assert resp.status_code == 400


def test_create_rejects_unknown_i2v_model(client, app, tmp_path, monkeypatch):
    monkeypatch.setattr(
        "backend.services.video_model_registry.resolve_active_video_model",
        lambda *a, **k: (None, "Unknown video model 'nope'"),
    )
    with app.app_context():
        doc = _song_doc(tmp_path)
        resp = client.post("/api/music-video", json={
            "name": "x",
            "style_prompt": "deep blue",
            "song_document_id": doc.id,
            "settings": {"i2v_model": "nope"},
        })
    assert resp.status_code == 400
    assert "Unknown" in (resp.get_json() or {}).get("error", "")


def test_mv_dict_defaults_i2v_to_registry_default(app, tmp_path):
    from backend.api.music_video_api import _mv_dict
    from backend.services.video_model_registry import DEFAULT_I2V_MODEL
    with app.app_context():
        doc = _song_doc(tmp_path)
        svc = MusicVideoService(db.session)
        mv = svc.create(
            name="x", song_document_id=doc.id, song_path=str(tmp_path / "song.wav"),
            style_prompt="x", project_id=None, settings={},
        )
        assert _mv_dict(mv)["i2v_model"] == DEFAULT_I2V_MODEL


def test_create_advances_to_analyzing(client, app, tmp_path):
    with app.app_context():
        doc = _song_doc(tmp_path)
        resp = client.post("/api/music-video", json={
            "name": "Loss & Heartache",
            "style_prompt": "animation style, deep blue, slow movement",
            "song_document_id": doc.id,
        })
    assert resp.status_code == 201
    data = resp.get_json()
    assert data["current_stage"] == "analyzing"
    assert data["status"] == "analyzing"
    assert data["id"] > 0


def test_approve_rejects_when_not_awaiting(client, app, tmp_path):
    with app.app_context():
        doc = _song_doc(tmp_path)
        svc = MusicVideoService(db.session)
        mv = svc.create(name="x", song_document_id=doc.id, song_path=str(tmp_path / "song.wav"),
                        style_prompt="x", project_id=None)
        mv_id = mv.id
    resp = client.post(f"/api/music-video/{mv_id}/approve")
    assert resp.status_code == 409  # still in draft, not awaiting_approval


def test_approve_advances_to_generating(client, app, tmp_path):
    with app.app_context():
        doc = _song_doc(tmp_path)
        svc = MusicVideoService(db.session)
        mv = svc.create(name="x", song_document_id=doc.id, song_path=str(tmp_path / "song.wav"),
                        style_prompt="x", project_id=None)
        # Walk to the gate and give it a cut plan so the estimate surfaces.
        mv.current_stage = "awaiting_approval"
        mv.status = "awaiting_approval"
        mv.cut_plan = [{"index": 0, "start_s": 0.0, "end_s": 2.0, "energy": 1.0, "section_label": "a"}]
        db.session.commit()
        mv_id = mv.id
    resp = client.post(f"/api/music-video/{mv_id}/approve")
    assert resp.status_code == 200
    assert resp.get_json()["current_stage"] == "generating"


def test_approve_refused_while_the_video_editor_is_off(client, app, tmp_path, monkeypatch):
    # Assembly needs the Video Editor plugin; with it turned off the render
    # would run for hours and then fail, so approval says so up front.
    monkeypatch.setattr(
        "backend.services.plugin_bridge.job_plugin_blocker",
        lambda plugin_id: ("The Video Editor plugin is turned off", "Turn it on from the Plugins page"),
    )
    with app.app_context():
        doc = _song_doc(tmp_path)
        svc = MusicVideoService(db.session)
        mv = svc.create(name="x", song_document_id=doc.id, song_path=str(tmp_path / "song.wav"),
                        style_prompt="x", project_id=None)
        mv.current_stage = "awaiting_approval"
        mv.status = "awaiting_approval"
        mv.cut_plan = [{"index": 0, "start_s": 0.0, "end_s": 2.0, "energy": 1.0, "section_label": "a"}]
        db.session.commit()
        mv_id = mv.id
    resp = client.post(f"/api/music-video/{mv_id}/approve")
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["plugin_id"] == "video_editor"
    assert "Video Editor" in body["error"] and "approve again" in body["error"]
    assert client.get(f"/api/music-video/{mv_id}").get_json()["current_stage"] == "awaiting_approval"


def test_get_surfaces_estimate_at_gate(client, app, tmp_path):
    with app.app_context():
        doc = _song_doc(tmp_path)
        svc = MusicVideoService(db.session)
        mv = svc.create(name="x", song_document_id=doc.id, song_path=str(tmp_path / "song.wav"),
                        style_prompt="x", project_id=None)
        mv.cut_plan = [{"index": i, "start_s": i, "end_s": i + 1, "energy": 1.0, "section_label": "a"}
                       for i in range(40)]
        mv.clips = [{"index": i, "start": i, "end": i + 1, "clip_path": None, "status": "pending"}
                    for i in range(40)]
        db.session.commit()
        mv_id = mv.id
    data = client.get(f"/api/music-video/{mv_id}").get_json()
    assert data["cut_count"] == 40
    assert data["clip_count"] == 40
    assert data["clips_done"] == 0
    assert data["estimate"]["clips_to_generate"] == 40
    # No finished cuts yet: the default model's measured figure.
    from backend.services.video_model_registry import DEFAULT_I2V_MODEL, music_video_cut_seconds
    per_cut = music_video_cut_seconds(DEFAULT_I2V_MODEL)["seconds"]
    assert data["estimate"]["basis"] == "model"
    assert data["estimate"]["estimated_seconds"] == 40 * per_cut


def test_estimate_prefers_cuts_finished_on_this_box(client, app, tmp_path):
    with app.app_context():
        doc = _song_doc(tmp_path)
        svc = MusicVideoService(db.session)
        done = svc.create(name="done", song_document_id=doc.id, song_path=str(tmp_path / "song.wav"),
                          style_prompt="x", project_id=None, settings={"i2v_model": "wan22-14b-i2v"})
        done.clips = [{"index": i, "start": i, "end": i + 1, "status": "done", "elapsed_s": s}
                      for i, s in enumerate((600.0, 700.0, 800.0))]
        mv = svc.create(name="x", song_document_id=doc.id, song_path=str(tmp_path / "song.wav"),
                        style_prompt="x", project_id=None, settings={"i2v_model": "wan22-14b-i2v"})
        mv.cut_plan = [{"index": i, "start_s": i, "end_s": i + 1, "energy": 1.0, "section_label": "a"}
                       for i in range(10)]
        mv.clips = [{"index": i, "start": i, "end": i + 1, "clip_path": None, "status": "pending"}
                    for i in range(10)]
        db.session.commit()
        mv_id = mv.id
    est = client.get(f"/api/music-video/{mv_id}").get_json()["estimate"]
    assert est["basis"] == "history"
    assert est["seconds_per_clip"] == 700.0
    assert est["estimated_seconds"] == 10 * 700


def test_cancel_generating_music_video(client, app, tmp_path, monkeypatch):
    router = MagicMock()
    router.interrupt.return_value = False
    monkeypatch.setattr("backend.services.video_generation_router.get_video_router", lambda: router)
    with app.app_context():
        doc = _song_doc(tmp_path)
        svc = MusicVideoService(db.session)
        mv = svc.create(
            name="x",
            song_document_id=doc.id,
            song_path=str(tmp_path / "song.wav"),
            style_prompt="x",
            project_id=None,
        )
        mv.current_stage = "generating"
        mv.status = "generating"
        mv.clips = [
            {"index": 0, "start": 0, "end": 1, "clip_path": None, "status": "pending"},
            {"index": 1, "start": 1, "end": 2, "clip_path": "/tmp/done.mp4", "status": "done"},
        ]
        db.session.commit()
        mv_id = mv.id

    resp = client.post(f"/api/music-video/{mv_id}/cancel")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "cancelled"
    assert data["clips"][0]["status"] == "cancelled"
    assert data["clips"][1]["status"] == "done"
    # Only this video's prompts: ComfyUI may be rendering someone else's work.
    router.interrupt.assert_called_once_with(owner=f"music_video:{mv_id}")


def test_approve_rejects_without_cut_plan(client, app, tmp_path):
    with app.app_context():
        doc = _song_doc(tmp_path)
        svc = MusicVideoService(db.session)
        mv = svc.create(
            name="x",
            song_document_id=doc.id,
            song_path=str(tmp_path / "song.wav"),
            style_prompt="x",
            project_id=None,
        )
        mv.current_stage = "awaiting_approval"
        mv.status = "awaiting_approval"
        db.session.commit()
        mv_id = mv.id

    resp = client.post(f"/api/music-video/{mv_id}/approve")
    assert resp.status_code == 409


def test_analyze_restarts_orphaned_awaiting_approval(client, app, tmp_path):
    with app.app_context():
        doc = _song_doc(tmp_path)
        svc = MusicVideoService(db.session)
        mv = svc.create(
            name="x",
            song_document_id=doc.id,
            song_path=str(tmp_path / "song.wav"),
            style_prompt="x",
            project_id=None,
        )
        mv.current_stage = "awaiting_approval"
        mv.status = "awaiting_approval"
        db.session.commit()
        mv_id = mv.id

    resp = client.post(f"/api/music-video/{mv_id}/analyze")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["current_stage"] == "analyzing"
    assert data["status"] == "analyzing"


def test_cancel_rejects_non_cancellable_stage(client, app, tmp_path):
    with app.app_context():
        doc = _song_doc(tmp_path)
        svc = MusicVideoService(db.session)
        mv = svc.create(
            name="x",
            song_document_id=doc.id,
            song_path=str(tmp_path / "song.wav"),
            style_prompt="x",
            project_id=None,
        )
        mv.current_stage = "complete"
        mv.status = "complete"
        db.session.commit()
        mv_id = mv.id

    resp = client.post(f"/api/music-video/{mv_id}/cancel")
    assert resp.status_code == 409


# --- cuts a quality check held -------------------------------------------------

def _generating_with_a_held_cut(tmp_path):
    doc = _song_doc(tmp_path)
    svc = MusicVideoService(db.session)
    mv = svc.create(name="x", song_document_id=doc.id, song_path=str(tmp_path / "song.wav"),
                    style_prompt="x", project_id=None)
    mv.current_stage = "generating"
    mv.status = "generating"
    clip = tmp_path / "c1.mp4"
    clip.write_bytes(b"x")
    mv.clips = [
        {"index": 0, "status": "done", "clip_path": str(clip), "review": None},
        {"index": 1, "status": "done", "clip_path": str(clip),
         "quality": {"flagged": True, "flags": [{"code": "black_frames", "message": "black frames"}]},
         "review": {"state": "needs_review", "codes": ["black_frames"], "reasons": ["black frames"]}},
    ]
    db.session.commit()
    return mv.id


def test_a_held_cut_is_counted_and_approving_it_continues_the_video(client, app, tmp_path, monkeypatch):
    dispatched = []
    monkeypatch.setattr(MusicVideoService, "dispatch_agent",
                        lambda self, mv_id, agent: dispatched.append((mv_id, agent)))
    with app.app_context():
        mv_id = _generating_with_a_held_cut(tmp_path)

    assert client.get(f"/api/music-video/{mv_id}").get_json()["clips_needing_review"] == 1
    resp = client.post(f"/api/music-video/{mv_id}/cut/1/approve")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["clips_needing_review"] == 0
    cut = next(c for c in data["clips"] if c["index"] == 1)
    assert cut["review"]["state"] == "approved" and cut["review"]["reasons"] == ["black frames"]
    assert dispatched == [(mv_id, "clip_generator")]


def test_re_rendering_a_held_cut_queues_it_again(client, app, tmp_path, monkeypatch):
    dispatched = []
    monkeypatch.setattr(MusicVideoService, "dispatch_agent",
                        lambda self, mv_id, agent: dispatched.append((mv_id, agent)))
    with app.app_context():
        mv_id = _generating_with_a_held_cut(tmp_path)

    resp = client.post(f"/api/music-video/{mv_id}/cut/1/rerender")
    assert resp.status_code == 200
    cut = next(c for c in resp.get_json()["clips"] if c["index"] == 1)
    assert cut["status"] == "pending" and cut["clip_path"] is None
    assert cut["review"] is None and cut["rerenders"] == 1
    assert dispatched == [(mv_id, "clip_generator")]


def test_only_a_held_cut_can_be_approved_or_re_rendered(client, app, tmp_path):
    with app.app_context():
        mv_id = _generating_with_a_held_cut(tmp_path)
    assert client.post(f"/api/music-video/{mv_id}/cut/0/approve").status_code == 409
    assert client.post(f"/api/music-video/{mv_id}/cut/0/rerender").status_code == 409
    assert client.post(f"/api/music-video/{mv_id}/cut/9/approve").status_code == 404


def _gate_with_two_cuts(tmp_path):
    from backend.models import Subject
    doc = _song_doc(tmp_path)
    mv = MusicVideoService(db.session).create(
        name="x", song_document_id=doc.id, song_path=str(tmp_path / "song.wav"),
        style_prompt="x", project_id=None,
    )
    mv.current_stage = "awaiting_approval"
    mv.status = "awaiting_approval"
    mv.clips = [
        {"index": 0, "start": 0.0, "end": 2.0, "prompt": "a studio", "storyboard_path": "/sb0.png"},
        {"index": 1, "start": 2.0, "end": 4.0, "prompt": "a street"},
    ]
    singer = Subject(kind="character", name="Singer")
    db.session.add(singer)
    db.session.commit()
    return mv.id, singer.id


def test_a_cut_takes_its_own_cast_and_drops_its_storyboard(client, app, tmp_path):
    with app.app_context():
        mv_id, singer = _gate_with_two_cuts(tmp_path)

    resp = client.post(f"/api/music-video/{mv_id}/cut/0", json={"subject_ids": [singer]})

    assert resp.status_code == 200
    with app.app_context():
        cut = db.session.get(MusicVideo, mv_id).clips[0]
        assert cut["subject_ids"] == [singer]
        assert cut["storyboard_path"] is None


def test_a_cut_cast_is_refused_for_an_unknown_subject(client, app, tmp_path):
    with app.app_context():
        mv_id, _singer = _gate_with_two_cuts(tmp_path)

    assert client.post(f"/api/music-video/{mv_id}/cut/0", json={"subject_ids": [999]}).status_code == 400
    assert client.post(f"/api/music-video/{mv_id}/cut/0", json={"subject_ids": "1"}).status_code == 400


def test_keyframe_cast_follows_the_cut_list_over_the_video_list(app, monkeypatch):
    from types import SimpleNamespace
    from backend.models import Subject
    from backend.tasks.music_video_tasks import _keyframe_cast_context

    def no_selection(subjects):
        raise RuntimeError("selection not under test")

    monkeypatch.setattr("backend.services.cast_lora_selection.select_cast_loras", no_selection)
    monkeypatch.setattr(
        "backend.services.cast_lock.subjects_to_lock",
        lambda subjects, include_bible=False: ([f"/loras/{x.id}.safetensors" for x in subjects], None),
    )
    singer, car = Subject(kind="character", name="Singer"), Subject(kind="prop", name="Car")
    db.session.add_all([singer, car])
    db.session.commit()
    mv = SimpleNamespace(id=1)
    s = {"use_lora_consistency": True, "subject_ids": [singer.id, car.id]}

    paths, sids, _ = _keyframe_cast_context(mv, s, "a studio", cut={"subject_ids": [singer.id]})
    assert sids == [singer.id] and paths == [f"/loras/{singer.id}.safetensors"]
    # Without a cut list the video's list decides, as before.
    _, sids, _ = _keyframe_cast_context(mv, s, "a street", cut={})
    assert sids == [singer.id, car.id]
    assert _keyframe_cast_context(mv, s, "a skyline", cut={"subject_ids": []}) == ([], [], "a skyline")


def test_clip_digest_is_unchanged_for_a_cut_without_its_own_cast():
    from backend.services.music_video_service import clip_input_hash

    plain = {"index": 0, "start": 0.0, "end": 2.0, "prompt": "a street"}
    assert clip_input_hash(plain, {}) == clip_input_hash(dict(plain), {})
    assert clip_input_hash({**plain, "subject_ids": [3]}, {}) != clip_input_hash(plain, {})


def test_keyframe_models_name_the_first_installed_as_default(client, monkeypatch):
    rows = [{"id": "zimage-turbo", "installed": False}, {"id": "flux-schnell", "installed": False},
            {"id": "flux-dev-lora", "installed": True}, {"id": "sdxl", "installed": None}]
    monkeypatch.setattr("backend.api.music_video_api.keyframe_model_rows", lambda: rows)
    data = client.get("/api/music-video/keyframe-models").get_json()
    assert data["models"] == rows
    assert data["default"] == "flux-dev-lora"


def test_redoing_one_storyboard_on_moss_renders_an_images_page_still(client, app, tmp_path, monkeypatch):
    import contextlib
    import backend.services.comfyui_image_generator as cig

    renders, booked = [], []

    class _Still:
        def __init__(self, **kw):
            pass

        def generate_image(self, **kw):
            renders.append(kw)
            open(kw["output_path"], "wb").write(b"x")
            return kw["output_path"]

    monkeypatch.setattr(cig, "ComfyUIImageGenerator", _Still)
    monkeypatch.setattr("backend.services.plugin_bridge.ensure_plugins_for_stage", lambda *a, **k: None)
    monkeypatch.setattr("backend.services.plugin_bridge.prepare_plugins_for_route", lambda *a, **k: None)
    monkeypatch.setattr("backend.api.music_video_api.gpu_session_when_free",
                        lambda *a, **k: booked.append(k) or contextlib.nullcontext())
    monkeypatch.setattr("backend.api.music_video_api.free_comfyui_vram", lambda: None)
    monkeypatch.setattr("backend.tasks.music_video_tasks._clip_dir", lambda mv_id: tmp_path)
    monkeypatch.setattr("backend.tasks.music_video_tasks._keyframe_vram_mb",
                        lambda s, ceiling: 8200 if s.get("keyframe_model") == "moss-image" else ceiling)

    doc = _song_doc(tmp_path)
    mv = MusicVideoService(db.session).create(
        name="M", song_document_id=doc.id, song_path=doc.path, style_prompt="neon rain",
        project_id=None, settings={"keyframe_model": "moss-image"})
    mv.current_stage = "awaiting_approval"
    mv.clips = [{"index": 0, "start": 0.0, "end": 2.0, "prompt": "a rooftop at dusk, rain on the lens"}]
    db.session.commit()

    r = client.post(f"/api/music-video/{mv.id}/regen-storyboard/0", json={"variation": 2})
    assert r.status_code == 200, r.get_json()
    (call,) = renders
    assert call["model"] == "moss-image"
    assert (call["steps"], call["cfg"]) == (25, 2.5)
    # The video's still size, as the storyboard batch and clip render use, not
    # this route's older 1024x576 fallback.
    assert (call["width"], call["height"]) == (1344, 768)
    assert call["seed"] == 3002
    assert booked[0]["vram_estimate_mb"] == 8200
    assert r.get_json()["clips"][0]["storyboard_path"] == str(tmp_path / "storyboard_0.png")


# ── refused where the request is taken: keyframe model and melt ──────────────

_NOT_INSTALLED = {
    "error": "The keyframe model FLUX.1 Schnell is not installed, so no keyframe can be drawn.",
    "keyframe_model": "flux-schnell",
    "install": {"kind": "video", "body": {"model_id": "flux-schnell"}},
}
_NO_MELT = "The finished music video is assembled with melt, which is not installed on this machine. Install it"


def _keyframe_model_missing(monkeypatch, missing="flux-schnell"):
    monkeypatch.setattr(
        "backend.services.music_video_service.keyframe_install_problem",
        lambda settings, rows=None: _NOT_INSTALLED if (settings or {}).get("keyframe_model") == missing else None)


def _at_the_gate(tmp_path, clips=None, keyframe_model="flux-schnell"):
    doc = _song_doc(tmp_path)
    mv = MusicVideoService(db.session).create(
        name="x", song_document_id=doc.id, song_path=str(tmp_path / "song.wav"), style_prompt="x",
        project_id=None, settings={"keyframe_model": keyframe_model}, check_keyframe_model=False)
    mv.current_stage = "awaiting_approval"
    mv.status = "awaiting_approval"
    mv.cut_plan = [{"index": 0, "start_s": 0.0, "end_s": 2.0, "energy": 1.0, "section_label": "a"}]
    mv.clips = clips if clips is not None else [{"index": 0, "start": 0.0, "end": 2.0, "status": "pending"}]
    db.session.commit()
    return mv.id


def test_create_refuses_a_keyframe_model_that_is_not_installed(client, app, tmp_path, monkeypatch):
    _keyframe_model_missing(monkeypatch)
    with app.app_context():
        doc = _song_doc(tmp_path)
        resp = client.post("/api/music-video", json={
            "name": "x", "style_prompt": "deep blue", "song_document_id": doc.id,
            "settings": {"keyframe_model": "flux-schnell"}})
        assert resp.status_code == 400
        assert resp.get_json() == _NOT_INSTALLED
        assert MusicVideo.query.count() == 0


def test_create_refuses_the_default_keyframe_model_when_nothing_is_installed(client, app, tmp_path, monkeypatch):
    _keyframe_model_missing(monkeypatch)
    monkeypatch.setattr("backend.api.music_video_api.default_keyframe_model", lambda: "flux-schnell")
    with app.app_context():
        doc = _song_doc(tmp_path)
        resp = client.post("/api/music-video", json={
            "name": "x", "style_prompt": "deep blue", "song_document_id": doc.id})
        assert resp.status_code == 400 and resp.get_json()["keyframe_model"] == "flux-schnell"


def test_create_refuses_when_melt_is_not_installed(client, app, tmp_path, monkeypatch):
    monkeypatch.setattr("backend.services.music_video_service.melt_problem", lambda: _NO_MELT)
    with app.app_context():
        doc = _song_doc(tmp_path)
        resp = client.post("/api/music-video", json={
            "name": "x", "style_prompt": "deep blue", "song_document_id": doc.id,
            "settings": {"keyframe_model": "zimage-turbo"}})
        assert resp.status_code == 409
        body = resp.get_json()
        assert body["missing"] == "melt"
        assert body["error"] == f"{_NO_MELT}, then create the video again."
        assert MusicVideo.query.count() == 0


def test_approve_refuses_when_melt_is_not_installed(client, app, tmp_path, monkeypatch):
    monkeypatch.setattr("backend.services.music_video_service.melt_problem", lambda: _NO_MELT)
    with app.app_context():
        mv_id = _at_the_gate(tmp_path)
    resp = client.post(f"/api/music-video/{mv_id}/approve")
    assert resp.status_code == 409
    assert resp.get_json()["error"] == f"{_NO_MELT}, then approve again."
    assert client.get(f"/api/music-video/{mv_id}").get_json()["current_stage"] == "awaiting_approval"


def test_approve_refuses_cuts_that_still_need_a_keyframe_from_a_missing_model(client, app, tmp_path, monkeypatch):
    _keyframe_model_missing(monkeypatch)
    with app.app_context():
        mv_id = _at_the_gate(tmp_path)
    resp = client.post(f"/api/music-video/{mv_id}/approve")
    assert resp.status_code == 409 and resp.get_json() == _NOT_INSTALLED
    assert client.get(f"/api/music-video/{mv_id}").get_json()["current_stage"] == "awaiting_approval"


def test_approve_goes_ahead_when_every_cut_already_has_its_keyframe(client, app, tmp_path, monkeypatch):
    _keyframe_model_missing(monkeypatch)
    still = tmp_path / "sb0.png"
    still.write_bytes(b"x")
    with app.app_context():
        mv_id = _at_the_gate(tmp_path, clips=[
            {"index": 0, "start": 0.0, "end": 2.0, "status": "pending", "storyboard_path": str(still)}])
    resp = client.post(f"/api/music-video/{mv_id}/approve")
    assert resp.status_code == 200 and resp.get_json()["current_stage"] == "generating"


def test_storyboards_are_refused_for_a_keyframe_model_that_is_not_installed(client, app, tmp_path, monkeypatch):
    _keyframe_model_missing(monkeypatch)
    with app.app_context():
        mv_id = _at_the_gate(tmp_path)
    for url in (f"/api/music-video/{mv_id}/generate-storyboards", f"/api/music-video/{mv_id}/regen-storyboard/0"):
        resp = client.post(url, json={})
        assert resp.status_code == 409 and resp.get_json() == _NOT_INSTALLED
    with app.app_context():
        assert not (db.session.get(MusicVideo, mv_id).settings_json or {}).get("storyboard_generating")


def test_a_copy_is_made_even_when_its_keyframe_model_is_gone(client, app, tmp_path, monkeypatch):
    _keyframe_model_missing(monkeypatch)
    with app.app_context():
        mv_id = _at_the_gate(tmp_path)
    resp = client.post(f"/api/music-video/{mv_id}/duplicate", json={})
    assert resp.status_code == 201


# ── the Install melt button ──────────────────────────────────────────────────

@pytest.fixture
def apt(monkeypatch):
    """A Linux machine with apt, no melt, and Network Access on. ``result`` is
    what the privileged install returns; ``installs`` records what it was asked
    for, and a successful one puts melt on the machine."""
    state = {"melt": False, "installs": [], "result": {"ok": True, "method": "sudo", "returncode": 0, "stderr": ""}}
    monkeypatch.setattr("backend.services.music_video_service.melt_problem",
                        lambda: None if state["melt"] else _NO_MELT)
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr("backend.utils.network_access.require_mode", lambda *a, **k: None)

    def run(packages, *, allowed, **kw):
        assert set(packages) <= allowed
        state["installs"].append(list(packages))
        state["melt"] = bool(state["result"]["ok"])
        return state["result"]
    monkeypatch.setattr("backend.utils.privileged_apt.run_privileged_apt", run)
    return state


def test_install_melt_installs_melt_and_its_effects(client, apt):
    resp = client.post("/api/music-video/install-melt")
    assert resp.status_code == 200 and resp.get_json() == {"success": True, "method": "sudo"}
    assert apt["installs"] == [["frei0r-plugins", "melt"]]


def test_install_melt_with_melt_present_installs_nothing(client, apt):
    apt["melt"] = True
    assert client.post("/api/music-video/install-melt").get_json() == {"success": True, "already_installed": True}
    assert apt["installs"] == []


def test_install_melt_without_a_way_to_ask_for_the_password_gives_the_command(client, apt):
    apt["result"] = {"ok": False, "method": "none", "returncode": None, "stderr": ""}
    resp = client.post("/api/music-video/install-melt")
    body = resp.get_json()
    assert resp.status_code == 409 and body["needs_manual_install"] is True
    assert body["manual_command"] == "sudo apt-get update && sudo apt-get install -y frei0r-plugins melt"
    assert body["manual_command"] in body["error"]


def test_install_melt_reports_a_dismissed_prompt_and_apt_s_own_error(client, apt):
    apt["result"] = {"ok": False, "method": "pkexec", "returncode": 126, "stderr": ""}
    resp = client.post("/api/music-video/install-melt")
    assert resp.status_code == 403 and "prompt was dismissed" in resp.get_json()["error"]
    apt["result"] = {"ok": False, "method": "sudo", "returncode": 100, "stderr": "E: Unable to locate package melt"}
    resp = client.post("/api/music-video/install-melt")
    assert resp.status_code == 500 and "Unable to locate package melt" in resp.get_json()["error"]


def test_install_melt_off_apt_says_what_to_run(client, apt, monkeypatch):
    monkeypatch.setattr("sys.platform", "darwin")
    resp = client.post("/api/music-video/install-melt")
    body = resp.get_json()
    assert resp.status_code == 409 and body["manual_command"] == "brew install mlt"
    assert apt["installs"] == []
