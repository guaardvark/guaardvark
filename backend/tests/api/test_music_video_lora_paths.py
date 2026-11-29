"""A music video's explicit ``loras`` / ``lora_paths`` must name LoRA files in
Guaardvark's model and Cast Library folders (or bare names ComfyUI looks up);
anything else is refused when the video is created, copied or restored, and by
the keyframe stage for a row saved before that check."""
import pytest

try:
    from flask import Flask
    from backend.models import db, Document, MusicVideo, MusicVideoRevision
    from backend.api.music_video_api import bp as music_video_bp
    from backend.services import comfyui_zimage_lora as z
    from backend.services.music_video_service import MusicVideoService, explicit_lora_problem
    from backend.tasks import music_video_tasks as mvt
except Exception:
    pytest.skip("Backend modules not available", allow_module_level=True)

OUTSIDE_SENTENCE = "outside Guaardvark's model and Cast Library folders"


@pytest.fixture
def library(tmp_path, monkeypatch):
    lib = tmp_path / "library"
    (lib / "training" / "loras").mkdir(parents=True)
    monkeypatch.setattr(z, "_library_roots", lambda loras_dir: [str(lib)])
    monkeypatch.setattr(
        "backend.services.lora_library_paths._default_loras_dir", lambda: None,
    )
    return lib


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
    monkeypatch.setattr(MusicVideoService, "dispatch_agent", lambda self, mv_id, agent: None)
    monkeypatch.setattr(
        "backend.services.video_model_registry.resolve_active_video_model",
        lambda role, explicit=None, surface=None, **kw: (explicit or "wan22-5b", None),
    )
    monkeypatch.setattr("backend.services.plugin_bridge.job_plugin_blocker", lambda plugin_id: None)


def _refused(tmp_path, lib):
    outside = tmp_path / "elsewhere" / "Sage_v1.safetensors"
    outside.parent.mkdir(parents=True, exist_ok=True)
    outside.write_bytes(b"x")
    link_out = lib / "training" / "loras" / "linked.safetensors"
    if not link_out.is_symlink():
        link_out.symlink_to(outside)
    return [
        str(outside),
        str(lib / "training" / ".." / ".." / "elsewhere" / "Sage_v1.safetensors"),
        "/etc/hostname",
        str(link_out),
    ]


def _song_doc(tmp_path):
    f = tmp_path / "song.wav"
    f.write_bytes(b"RIFF")
    doc = Document(filename="song.wav", path=str(f), type="wav", size=4)
    db.session.add(doc)
    db.session.commit()
    return doc


def _body(doc_id, settings):
    return {"name": "n", "style_prompt": "s", "song_document_id": doc_id, "settings": settings}


# ── the settings check ──────────────────────────────────────────────────────

def test_settings_check_refuses_outside_paths_under_either_key(tmp_path, library):
    for path in _refused(tmp_path, library):
        for key in ("loras", "lora_paths"):
            problem = explicit_lora_problem({key: [path]})
            assert problem and OUTSIDE_SENTENCE in problem, (key, path)
    assert "must be a list" in explicit_lora_problem({"loras": "/etc/hostname"})


def test_settings_check_allows_library_files_and_bare_names(library):
    inside = library / "training" / "loras" / "subject_3_v2.safetensors"
    inside.write_bytes(b"x")
    assert explicit_lora_problem({"loras": [str(inside), "in_comfy.safetensors", " "]}) is None
    assert explicit_lora_problem({"subject_ids": [3]}) is None
    assert explicit_lora_problem(None) is None


# ── create / duplicate / restore ────────────────────────────────────────────

def test_create_refuses_an_outside_lora_with_a_plain_message(client, app, tmp_path, library):
    with app.app_context():
        doc = _song_doc(tmp_path)
        for path in _refused(tmp_path, library):
            resp = client.post("/api/music-video", json=_body(doc.id, {"loras": [path]}))
            assert resp.status_code == 400, path
            assert OUTSIDE_SENTENCE in resp.get_json()["error"]
            assert "Manage Image Models or the Cast Library" in resp.get_json()["error"]
        assert MusicVideo.query.count() == 0


def test_create_accepts_a_library_lora(client, app, tmp_path, library):
    inside = library / "training" / "loras" / "subject_3_v2.safetensors"
    inside.write_bytes(b"x")
    with app.app_context():
        doc = _song_doc(tmp_path)
        resp = client.post("/api/music-video", json=_body(
            doc.id, {"use_lora_consistency": True, "lora_paths": [str(inside), "in_comfy.safetensors"]},
        ))
    assert resp.status_code == 201


def test_service_create_refuses_too(app, tmp_path, library):
    with app.app_context():
        doc = _song_doc(tmp_path)
        with pytest.raises(ValueError, match="outside Guaardvark"):
            MusicVideoService(db.session).create(
                name="x", song_document_id=doc.id, song_path=doc.path, style_prompt="x",
                project_id=None, settings={"loras": ["/etc/hostname"]},
            )


def _saved_row(tmp_path, settings):
    """A row as one saved before the check would have left it."""
    doc = _song_doc(tmp_path)
    mv = MusicVideo(
        name="old", song_document_id=doc.id, song_path=doc.path, style_prompt="s",
        status="awaiting_approval", current_stage="awaiting_approval", settings_json=settings,
        cut_plan=[{"index": 0, "start": 0, "end": 1}], clips=[],
    )
    db.session.add(mv)
    db.session.commit()
    return mv


def test_duplicate_and_restore_refuse_an_outside_lora(client, app, tmp_path, library):
    with app.app_context():
        mv = _saved_row(tmp_path, {"loras": ["/etc/hostname"]})
        resp = client.post(f"/api/music-video/{mv.id}/duplicate", json={})
        assert resp.status_code == 400
        assert OUTSIDE_SENTENCE in resp.get_json()["error"]
        assert MusicVideo.query.count() == 1

        mv.settings_json = {}
        db.session.commit()
        rev = MusicVideoRevision(
            music_video_id=mv.id, reason="manual", label="old",
            snapshot={"cut_plan": [{"index": 0}], "clips": [], "settings": {"lora_paths": ["/etc/hostname"]}},
        )
        db.session.add(rev)
        db.session.commit()
        before = MusicVideoRevision.query.count()
        resp = client.post(f"/api/music-video/{mv.id}/revisions/{rev.id}/restore")
        assert resp.status_code == 400
        assert OUTSIDE_SENTENCE in resp.get_json()["error"]
        assert MusicVideoRevision.query.count() == before
        assert db.session.get(MusicVideo, mv.id).settings_json == {}


# ── the keyframe stage, for rows saved before the check ─────────────────────

def test_keyframe_cast_context_refuses_an_outside_lora(app, tmp_path, library):
    with app.app_context():
        mv = _saved_row(tmp_path, {})
        for path in _refused(tmp_path, library):
            s = {"use_lora_consistency": True, "loras": [path]}
            with pytest.raises(ValueError, match="outside Guaardvark"):
                mvt._keyframe_cast_context(mv, s, "a scene")


def test_keyframe_cast_context_keeps_library_and_bare_loras(app, tmp_path, library):
    inside = library / "training" / "loras" / "subject_3_v2.safetensors"
    inside.write_bytes(b"x")
    with app.app_context():
        mv = _saved_row(tmp_path, {})
        s = {"use_lora_consistency": True, "lora_paths": [f" {inside} ", "in_comfy.safetensors"]}
        paths, sids, prompt = mvt._keyframe_cast_context(mv, s, "a scene")
    assert paths == [str(inside), "in_comfy.safetensors"]
    assert sids == [] and prompt == "a scene"
