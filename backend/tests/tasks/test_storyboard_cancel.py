"""Cancelling a music video while its storyboard pictures are drawn.

The picture in progress and the ones waiting end, the finished ones stay on
their cuts, and the video stays at the approval gate.
"""
from __future__ import annotations

import contextlib
from pathlib import Path

import pytest

try:
    from flask import Flask
    from backend.models import db, MusicVideo, MusicVideoRevision
    from backend.api.music_video_api import bp as music_video_bp
    from backend.services import footer_jobs, gpu_resource_policy as grp, job_cancel
    from backend.services.job_types import JobKind
    from backend.services.music_video_service import (
        STORYBOARD_FLAG_TTL_S, snapshot_of, start_storyboard_run, storyboard_file_name, storyboards_rendering,
    )
    from backend.tasks import music_video_tasks as mvt
    from backend.utils import unified_progress_system as ups_mod
except Exception:
    pytest.skip("Backend modules not available", allow_module_level=True)


@pytest.fixture
def app(tmp_path, monkeypatch):
    import backend.config
    import backend.services.comfyui_video_generator as cvg
    monkeypatch.setattr(backend.config, "OUTPUT_DIR", str(tmp_path))
    system = ups_mod.UnifiedProgressSystem()
    system.initialize(output_dir=str(tmp_path))
    monkeypatch.setattr(ups_mod, "get_unified_progress", lambda: system)
    from backend.utils import progress_emitter
    if hasattr(progress_emitter, "get_unified_progress"):
        monkeypatch.setattr(progress_emitter, "get_unified_progress", lambda: system)
    monkeypatch.setattr("backend.services.plugin_bridge.ensure_plugins_for_stage", lambda *a, **k: None)
    monkeypatch.setattr("backend.services.plugin_bridge.prepare_plugins_for_route", lambda *a, **k: None)
    monkeypatch.setattr("backend.services.music_video_service.keyframe_install_problem", lambda s: None)
    monkeypatch.setattr("backend.api.music_video_api._comfyui_blocked", lambda: None)
    monkeypatch.setattr(cvg, "get_video_generator", lambda: type("VG", (), {"service_available": True})())
    monkeypatch.setattr(grp, "gpu_session", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(grp, "free_comfyui_vram", lambda: None)
    monkeypatch.setattr("backend.api.music_video_api.free_comfyui_vram", lambda: None)
    monkeypatch.setattr(mvt, "_clip_dir", lambda mv_id: tmp_path)
    monkeypatch.setattr(mvt, "_keyframe_vram_mb", lambda s, ceiling: ceiling)

    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    app.register_blueprint(music_video_bp)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _video(**settings):
    mv = MusicVideo(
        name="x", style_prompt="x", status="awaiting_approval", current_stage="awaiting_approval",
        cut_plan=[{"index": i, "start_s": i * 2.0, "end_s": i * 2.0 + 2, "energy": 1, "section_label": "a"}
                  for i in range(4)],
        clips=[{"index": i, "start": i * 2.0, "end": i * 2.0 + 2, "status": "pending", "prompt": f"shot {i}"}
               for i in range(4)],
        settings_json={"keyframe_model": "moss-image", **settings})
    db.session.add(mv)
    db.session.commit()
    return mv


def _painter(monkeypatch, during):
    """A renderer that asks for a stop where the real ones do. ``during(n)`` runs
    while picture ``n`` (from 1) is drawn. Returns the prompts asked for."""
    import backend.services.comfyui_image_generator as cig
    drawn = []

    class Painter:
        def __init__(self, **kw):
            pass

        def generate_image(self, **kw):
            drawn.append(kw["prompt"])
            during(len(drawn))
            grp.raise_if_stopped(None, "while it was drawn")
            Path(kw["output_path"]).write_bytes(kw["prompt"].encode())
            return kw["output_path"]

    monkeypatch.setattr(cig, "ComfyUIImageGenerator", Painter)
    return drawn


def _pictures(mv):
    db.session.refresh(mv)
    return [Path(c["storyboard_path"]).name if c.get("storyboard_path") else None for c in mv.clips]


def _start(client, mv, monkeypatch):
    sent = []
    monkeypatch.setattr("backend.celery_app.celery.send_task",
                        lambda name, args=None, **k: sent.append(args) or type("T", (), {"id": "t"})())
    assert client.post(f"/api/music-video/{mv.id}/generate-storyboards").status_code == 202
    return sent[0]


@pytest.mark.parametrize("another_process", [False, True])
def test_cancel_ends_the_picture_in_progress_and_keeps_the_finished_ones(app, tmp_path, monkeypatch, another_process):
    client, mv, answers = app.test_client(), _video(), []
    monkeypatch.setattr(footer_jobs, "_STOP_FILE_POLL_S", 0)

    def during(n):
        if n == 3:
            held = dict(footer_jobs._open)
            if another_process:  # the web app does not hold the worker's entry
                footer_jobs._open.clear()
            answers.append(client.post(f"/api/music-video/{mv.id}/cancel"))
            footer_jobs._open.update(held)

    drawn = _painter(monkeypatch, during)
    mvt.run_storyboard_generator(*_start(client, mv, monkeypatch))

    assert drawn == ["shot 0", "shot 1", "shot 2"]
    assert _pictures(mv) == ["storyboard_0.png", "storyboard_1.png", None, None]
    body = answers[0].get_json()
    assert answers[0].status_code == 200 and body["cancelled"] == "storyboards"
    assert (mv.current_stage, mv.status) == ("awaiting_approval", "awaiting_approval")
    assert {c["status"] for c in mv.clips} == {"pending"}
    assert mv.settings_json["storyboard_generating"] is False
    assert "storyboard_error" not in mv.settings_json and "storyboard_run" not in mv.settings_json
    row = next(r for r in client.get(f"/api/music-video/{mv.id}").get_json()["progress"]["stages"]
               if r["key"] == "storyboards")
    assert (row["state"], row["detail"]) == ("stopped", {"done": 2, "total": 4})
    assert not list(tmp_path.glob("*.drawing.png"))

    # Going on draws only the ones that are missing.
    drawn = _painter(monkeypatch, lambda n: None)
    mvt.run_storyboard_generator(*_start(client, mv, monkeypatch))
    assert drawn == ["shot 2", "shot 3"]
    assert None not in _pictures(mv)


def test_a_run_cancelled_while_it_waits_in_the_queue_draws_nothing(app, monkeypatch):
    client, mv = app.test_client(), _video()
    drawn = _painter(monkeypatch, lambda n: None)
    args = _start(client, mv, monkeypatch)
    assert client.post(f"/api/music-video/{mv.id}/cancel").get_json()["cancelled"] == "storyboards"
    mvt.run_storyboard_generator(*args)
    assert drawn == [] and mv.current_stage == "awaiting_approval"


def test_a_cancel_while_waiting_for_the_gpu_ends_the_wait(app, monkeypatch):
    from backend.services.job_operation_gate import GpuBusyError
    client, mv = app.test_client(), _video()
    drawn = _painter(monkeypatch, lambda n: None)
    claims = []

    def busy(*a, **k):
        claims.append(1)
        client.post(f"/api/music-video/{mv.id}/cancel")
        raise GpuBusyError("held by another job")

    monkeypatch.setattr(grp, "gpu_session", busy)
    mvt.run_storyboard_generator(*_start(client, mv, monkeypatch))
    db.session.refresh(mv)
    assert drawn == [] and len(claims) == 1
    assert "storyboard_error" not in mv.settings_json


def test_an_old_run_leaves_the_new_one_alone(app, monkeypatch):
    client, mv = app.test_client(), _video()
    _painter(monkeypatch, lambda n: None)
    old = _start(client, mv, monkeypatch)
    client.post(f"/api/music-video/{mv.id}/cancel")
    new = _start(client, mv, monkeypatch)
    mvt.run_storyboard_generator(*old)
    db.session.refresh(mv)
    assert mv.settings_json["storyboard_run"]["id"] == new[2]
    assert mv.settings_json["storyboard_generating"] is True


def test_a_stop_from_the_progress_footer_ends_the_run_the_same_way(app, monkeypatch):
    client, mv = app.test_client(), _video()

    def during(n):
        if n == 2:
            (process_id,) = footer_jobs._open
            assert job_cancel.cancel_job(JobKind.UNIFIED_PROGRESS, process_id)

    drawn = _painter(monkeypatch, during)
    mvt.run_storyboard_generator(*_start(client, mv, monkeypatch))
    assert len(drawn) == 2 and _pictures(mv) == ["storyboard_0.png", None, None, None]
    assert mv.settings_json["storyboard_generating"] is False and "storyboard_error" not in mv.settings_json


def test_the_activity_page_cancel_stops_storyboards_before_the_video(app):
    mv = _video(storyboard_generating=True)
    assert job_cancel.cancel_job(JobKind.MUSIC_VIDEO, str(mv.id)) is True
    db.session.refresh(mv)
    assert mv.current_stage == "awaiting_approval" and mv.settings_json["storyboard_generating"] is False
    assert job_cancel.cancel_job(JobKind.MUSIC_VIDEO, str(mv.id)) is True
    db.session.refresh(mv)
    assert (mv.current_stage, mv.status) == ("cancelled", "cancelled")


def test_a_cancelled_redraw_keeps_the_picture_the_cut_had(app, tmp_path, monkeypatch):
    client, mv = app.test_client(), _video()
    before = tmp_path / "storyboard_1.png"
    before.write_bytes(b"before")
    clips = [dict(c) for c in mv.clips]
    clips[1]["storyboard_path"] = str(before)
    mv.clips = clips
    db.session.commit()
    seen = []

    def during(n):
        seen.append(client.get(f"/api/music-video/{mv.id}").get_json()["storyboard_redrawing"])
        client.post(f"/api/music-video/{mv.id}/cancel")

    _painter(monkeypatch, during)
    answer = client.post(f"/api/music-video/{mv.id}/regen-storyboard/1", json={})
    assert answer.status_code == 200 and answer.get_json()["stopped"] is True
    assert seen == [1]
    assert _pictures(mv)[1] == "storyboard_1.png" and before.read_bytes() == b"before"
    assert "storyboard_run" not in mv.settings_json

    _painter(monkeypatch, lambda n: None)
    answer = client.post(f"/api/music-video/{mv.id}/regen-storyboard/1", json={})
    assert answer.status_code == 200 and answer.get_json()["stopped"] is False
    assert before.read_bytes() == b"shot 1"


def test_a_new_picture_leaves_the_one_a_saved_version_shows(app, tmp_path, monkeypatch):
    client, mv = app.test_client(), _video()
    _painter(monkeypatch, lambda n: None)
    mvt.run_storyboard_generator(*_start(client, mv, monkeypatch))
    db.session.refresh(mv)
    db.session.add(MusicVideoRevision(music_video_id=mv.id, reason="manual", snapshot=snapshot_of(mv)))
    db.session.commit()
    client.post(f"/api/music-video/{mv.id}/regen-storyboard/0", json={"prompt": "another shot"})
    assert _pictures(mv)[0] == "storyboard_0_v2.png"
    assert (tmp_path / "storyboard_0.png").read_bytes() == b"shot 0"


@pytest.mark.parametrize("stop_at", [None, 2])
def test_the_model_kept_between_pictures_is_unloaded_after_them(app, monkeypatch, stop_at):
    import backend.services.offline_image_generator as oig
    client, mv, unloaded = app.test_client(), _video(), []
    monkeypatch.setattr(oig, "_generator_instance", type("Kept", (), {
        "_pipeline": object(), "_unload_pipeline": lambda self, **k: unloaded.append(len(drawn))})())
    drawn = _painter(monkeypatch, lambda n: client.post(f"/api/music-video/{mv.id}/cancel") if n == stop_at else None)
    mvt.run_storyboard_generator(*_start(client, mv, monkeypatch))
    assert unloaded == [stop_at or 4]


def test_file_names_and_a_run_a_dead_worker_left(app):
    assert storyboard_file_name(3, []) == "storyboard_3.png"
    assert storyboard_file_name(3, ["/a/storyboard_3.png", "/a/storyboard_3_v2.png"]) == "storyboard_3_v3.png"
    settings = {}
    start_storyboard_run(settings)
    assert storyboards_rendering(settings)
    settings["storyboard_started_at"] -= STORYBOARD_FLAG_TTL_S + 1
    assert not storyboards_rendering(settings)
    # A long run that still reports is not one of those.
    settings["storyboard_progress"] = {"done": 9, "total": 40, "at": settings["storyboard_started_at"] + STORYBOARD_FLAG_TTL_S}
    assert storyboards_rendering(settings)
