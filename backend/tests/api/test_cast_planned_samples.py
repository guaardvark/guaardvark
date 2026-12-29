"""Cast reference sheet: planned shots are their own status (#530).

"Plan reference sheet" stores shots as ``planned``; Generate renders those rows
instead of planning again; a shot without an image cannot be approved (the API
refuses it); planned rows approved before this change go back to planned; and
Generate checks the sheet's model before the job starts.
"""
from contextlib import contextmanager
from pathlib import Path

import pytest

try:
    from flask import Flask
    from sqlalchemy import text
    from backend.models import CAST_PLANNED_SAMPLES_SQL, Subject, SubjectSample, db
    from backend.api.cast_library_api import bp as cast_library_bp
    import backend.tasks.character_generation_tasks as cg
    from backend.tasks.character_generation_tasks import sheet_model_need as real_sheet_model_need
except Exception:
    pytest.skip("Backend modules not available", allow_module_level=True)


PLAN = {
    "bible": "test bible",
    "trigger_word": "sage_harlow",
    "shots": [{"index": i, "angle": f"a{i}", "image_prompt": f"sage_harlow shot {i}"}
              for i in range(3)],
}


@pytest.fixture
def app(tmp_path):
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                       "STORAGE_DIR": str(tmp_path)})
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


def _subject(app):
    with app.app_context():
        s = Subject(name="Sage Harlow", kind="character", trigger_word="sage_harlow")
        db.session.add(s)
        db.session.commit()
        return s.id


def _no_planner_side_effects(monkeypatch):
    monkeypatch.setattr("backend.services.plugin_bridge.ensure_plugins_for_stage",
                        lambda *a, **k: None)


def test_plan_stores_planned_rows(client, app, monkeypatch):
    sid = _subject(app)
    _no_planner_side_effects(monkeypatch)
    monkeypatch.setattr("backend.services.character_generator_service.generate_character_sheet",
                        lambda **k: PLAN)
    resp = client.post(f"/api/cast-library/subjects/{sid}/plan", json={})
    assert resp.status_code == 201
    with app.app_context():
        rows = SubjectSample.query.filter_by(subject_id=sid).all()
        assert len(rows) == 3
        assert {r.status for r in rows} == {"planned"}


def _seed(app, sid, **kw):
    with app.app_context():
        row = SubjectSample(subject_id=sid, index=kw.pop("index", 0), **kw)
        db.session.add(row)
        db.session.commit()
        return row.id


def test_approve_refuses_a_sample_without_an_image(client, app):
    sid = _subject(app)
    empty = _seed(app, sid, index=0, status="planned", approved=False)
    drawn = _seed(app, sid, index=1, status="done", approved=False, image_path="/x/s1.png")
    resp = client.post(f"/api/cast-library/subjects/{sid}/samples/approve",
                       json={"sample_ids": [empty, drawn], "approved": True})
    assert resp.status_code == 409
    assert resp.get_json()["sample_ids"] == [empty]
    with app.app_context():
        # Nothing changed: the whole request was refused.
        assert not db.session.get(SubjectSample, drawn).approved


def test_approve_accepts_a_sample_with_an_image_and_unapprove_always_works(client, app):
    sid = _subject(app)
    drawn = _seed(app, sid, index=0, status="done", approved=False, image_path="/x/s0.png")
    legacy = _seed(app, sid, index=1, status="pending", approved=True)
    ok = client.post(f"/api/cast-library/subjects/{sid}/samples/approve",
                     json={"sample_ids": [drawn], "approved": True})
    assert ok.status_code == 200
    off = client.post(f"/api/cast-library/subjects/{sid}/samples/approve",
                      json={"sample_ids": [legacy], "approved": False})
    assert off.status_code == 200
    with app.app_context():
        assert db.session.get(SubjectSample, drawn).approved
        assert not db.session.get(SubjectSample, legacy).approved


FLUX_NEED = {
    "message": "FLUX.1 Dev is not installed: 4 of its files are missing (flux1-dev.safetensors).",
    "model": "flux-dev", "install": {"kind": "image", "body": {"model_path": "flux-dev"}},
}


def test_generate_is_refused_before_the_job_when_the_sheet_model_is_missing(client, app, monkeypatch):
    sid = _subject(app)
    monkeypatch.setattr(cg, "sheet_model_need", lambda subject, use_lora=False: FLUX_NEED)
    monkeypatch.setattr("backend.utils.unified_progress_system.get_unified_progress",
                        lambda: pytest.fail("no job may be created"))
    resp = client.post(f"/api/cast-library/subjects/{sid}/generate", json={})
    assert resp.status_code == 409
    assert resp.get_json() == {
        "error": "sheet_model_missing", "message": FLUX_NEED["message"],
        "install": FLUX_NEED["install"], "install_model": "flux-dev"}


def test_regenerate_is_refused_before_the_job_when_the_sheet_model_is_missing(client, app, monkeypatch):
    sid = _subject(app)
    sample = _seed(app, sid, index=0, status="done", approved=False, image_path="/x/s0.png")
    asked = []
    monkeypatch.setattr(cg, "sheet_model_need",
                        lambda subject, use_lora=False: asked.append(use_lora) or FLUX_NEED)
    monkeypatch.setattr("backend.utils.unified_progress_system.get_unified_progress",
                        lambda: pytest.fail("no job may be created"))
    resp = client.post(f"/api/cast-library/subjects/{sid}/samples/{sample}/regenerate", json={})
    assert resp.status_code == 409
    assert resp.get_json()["install_model"] == "flux-dev"
    # The redraw uses the member's LoRA when it has one; this member has none.
    assert asked == [False]


def test_a_refusal_installing_would_not_lift_offers_no_install(client, app, monkeypatch):
    sid = _subject(app)
    monkeypatch.setattr(cg, "sheet_model_need", lambda subject, use_lora=False: {
        "message": "FLUX.1 Dev is non-commercial.", "model": "flux-dev", "install": None})
    resp = client.post(f"/api/cast-library/subjects/{sid}/generate", json={})
    assert resp.status_code == 409
    assert resp.get_json() == {"error": "sheet_model_missing", "message": "FLUX.1 Dev is non-commercial."}


def test_the_sheet_s_model_is_checked_on_the_engine_that_draws_it(app, monkeypatch):
    sid = _subject(app)
    asked = []
    monkeypatch.setattr("backend.services.character_still_pipeline.still_base_need",
                        lambda **kw: asked.append(kw) or {"message": "not installed", "model": "m", "install": None})
    monkeypatch.setattr(cg, "_resolve_cast_still_route",
                        lambda s, loras: {"engine": "offline", "model_key": "zimage-turbo"})
    with app.app_context():
        assert real_sheet_model_need(db.session.get(Subject, sid))["message"] == "not installed"
    monkeypatch.setattr(cg, "_resolve_cast_still_route",
                        lambda s, loras: {"engine": "comfy", "comfy_model": "flux-dev"})
    with app.app_context():
        assert real_sheet_model_need(db.session.get(Subject, sid))["message"] == "not installed"
    assert asked == [{"offline_key": "zimage-turbo"}, {"comfy_tag": "flux-dev"}]


class _FakeGate:
    @contextmanager
    def gpu_exclusive(self, *a, **k):
        yield


@contextmanager
def _fake_gpu_session(*a, **k):
    yield


def _fake_render(*, output_path, **k):
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_path).write_bytes(b"\x89PNG\r\n\x1a\n")
    return output_path


def test_generate_renders_the_planned_rows_without_planning_again(app, tmp_path, monkeypatch):
    sid = _subject(app)
    ids = [_seed(app, sid, index=i, status="planned", approved=False,
                 image_prompt=f"planned shot {i}") for i in range(2)]

    def _must_not_plan(**k):
        raise AssertionError("planned shots must not be planned again")

    monkeypatch.setattr("backend.services.character_generator_service.generate_character_sheet",
                        _must_not_plan)
    _no_planner_side_effects(monkeypatch)
    monkeypatch.setattr("backend.services.job_operation_gate.get_gate", lambda: _FakeGate())
    monkeypatch.setattr("backend.services.gpu_resource_policy.gpu_session", _fake_gpu_session)
    monkeypatch.setattr("backend.services.offline_image_generator.get_image_generator",
                        lambda *a, **k: object())
    monkeypatch.setattr(cg, "_render_cast_still", _fake_render)
    monkeypatch.setattr(cg, "_sample_output_dir", lambda s: Path(tmp_path) / str(s))
    with app.app_context():
        cg.generate_samples(sid, append=True)
    with app.app_context():
        rows = SubjectSample.query.filter_by(subject_id=sid).order_by(SubjectSample.index).all()
        assert [r.id for r in rows] == ids
        assert [r.image_prompt for r in rows] == ["planned shot 0", "planned shot 1"]
        assert all(r.status == "done" and r.image_path for r in rows)


def test_generate_writes_the_caption_beside_each_image(app, tmp_path, monkeypatch):
    # The caption step needs the class token and identity marks; since planning
    # moved into _plan_new_batch they were not defined in generate_samples, the
    # NameError was caught, and no .txt was written.
    sid = _subject(app)
    for i in range(2):
        _seed(app, sid, index=i, status="planned", approved=False, image_prompt=f"planned shot {i}")
    _no_planner_side_effects(monkeypatch)
    monkeypatch.setattr("backend.services.job_operation_gate.get_gate", lambda: _FakeGate())
    monkeypatch.setattr("backend.services.gpu_resource_policy.gpu_session", _fake_gpu_session)
    monkeypatch.setattr("backend.services.offline_image_generator.get_image_generator",
                        lambda *a, **k: object())
    monkeypatch.setattr(cg, "_render_cast_still", _fake_render)
    monkeypatch.setattr(cg, "_verify_angle_relabel_regen", lambda **k: {})
    monkeypatch.setattr(cg, "_sample_output_dir", lambda s: Path(tmp_path) / str(s))
    warnings = []
    monkeypatch.setattr(cg.log, "warning", lambda msg, *a: warnings.append(msg % a))
    with app.app_context():
        cg.generate_samples(sid, append=True)
    with app.app_context():
        rows = SubjectSample.query.filter_by(subject_id=sid).order_by(SubjectSample.index).all()
        captions = [Path(r.image_path).with_suffix(".txt") for r in rows]
    assert all(c.is_file() and "sage_harlow" in c.read_text() for c in captions), warnings
    assert not [w for w in warnings if "caption sidecar failed" in w]


def test_reconcile_puts_approved_image_less_rows_back_to_planned(app):
    sid = _subject(app)
    stray = _seed(app, sid, index=0, status="pending", approved=True)
    drawn = _seed(app, sid, index=1, status="done", approved=True, image_path="/x/s1.png")
    with app.app_context():
        db.session.execute(text(CAST_PLANNED_SAMPLES_SQL))
        db.session.commit()
        db.session.execute(text(CAST_PLANNED_SAMPLES_SQL))  # idempotent
        db.session.commit()
        a, b = db.session.get(SubjectSample, stray), db.session.get(SubjectSample, drawn)
        assert (a.status, a.approved) == ("planned", False)
        assert (b.status, b.approved) == ("done", True)


def test_migration_runs_the_same_statement():
    import importlib.util
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "v3_11_0_cast_planned_samples.py"
    spec = importlib.util.spec_from_file_location("v3_11_0_cast_planned_samples", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.SQL == CAST_PLANNED_SAMPLES_SQL
    assert mod.down_revision == "v3_7_0_night_shift"


def _comfy_sheet_without_comfyui(monkeypatch, engine="comfy"):
    """The sheet's model is on disk, its route is ``engine``, and ComfyUI is not installed."""
    from backend.services import comfyui_update_service as cus
    monkeypatch.setattr(cg, "sheet_model_need", lambda subject, use_lora=False: None)
    monkeypatch.setattr(cg, "_resolve_cast_still_route",
                        lambda subject, loras=None: {"engine": engine, "comfy_model": "flux-dev", "model_key": "zimage-turbo"})
    monkeypatch.setattr(cus, "not_installed", lambda **kw: {
        "code": cus.NOT_INSTALLED_CODE, "message": cus.NOT_INSTALLED_MESSAGE,
        "installable": True, "installing": False})
    return cus


def test_a_comfyui_sheet_is_refused_before_the_job_when_comfyui_is_not_installed(client, app, monkeypatch):
    """A model's files can be on disk before ComfyUI is: no progress row, no task, no GPU session."""
    sid = _subject(app)
    sample = _seed(app, sid, index=0, status="done", approved=False, image_path="/x/s0.png")
    cus = _comfy_sheet_without_comfyui(monkeypatch)
    monkeypatch.setattr("backend.utils.unified_progress_system.get_unified_progress",
                        lambda: pytest.fail("no job may be created"))
    for url in (f"/api/cast-library/subjects/{sid}/generate",
                f"/api/cast-library/subjects/{sid}/samples/{sample}/regenerate"):
        resp = client.post(url, json={})
        assert resp.status_code == 409
        assert resp.get_json() == {"error": cus.NOT_INSTALLED_MESSAGE, "error_code": cus.NOT_INSTALLED_CODE,
                                   "error_kind": "comfyui_down", "installable": True, "missing": "comfyui"}


def test_a_sheet_drawn_in_the_backend_does_not_ask_for_comfyui(app, monkeypatch):
    sid = _subject(app)
    _comfy_sheet_without_comfyui(monkeypatch, engine="offline")
    with app.app_context():
        assert cg.sheet_needs_comfyui(db.session.get(Subject, sid)) is None
