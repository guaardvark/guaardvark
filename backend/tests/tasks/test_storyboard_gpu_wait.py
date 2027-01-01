"""Storyboard runs wait for the GPU (bounded) and say why on the progress record."""
from __future__ import annotations

import pytest

try:
    from flask import Flask
    from backend.models import db, MusicVideo
    from backend.tasks import music_video_tasks as mvt
except Exception:
    pytest.skip("Backend modules not available", allow_module_level=True)


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def test_the_wait_reason_rides_on_the_progress_record_and_clears(app):
    mv = MusicVideo(name="x", style_prompt="x", status="awaiting_approval", current_stage="awaiting_approval",
                    settings_json={"storyboard_generating": True, "storyboard_run": {"id": "r1"}})
    db.session.add(mv)
    db.session.commit()

    def shown():
        progress = dict(mv.settings_json["storyboard_progress"])
        assert progress.pop("at") > 0
        return progress

    mvt._set_storyboard_progress(mv.id, "r1", 0, 4, waiting="held by video_render:batch_1")
    assert shown() == {"done": 0, "total": 4, "waiting": "held by video_render:batch_1"}
    assert mv.settings_json["storyboard_generating"] is True

    mvt._set_storyboard_progress(mv.id, "r1", 1, 4)
    assert shown() == {"done": 1, "total": 4}

    # A run that was cancelled or replaced writes nothing more.
    mvt._set_storyboard_progress(mv.id, "an earlier run", 3, 4)
    assert shown() == {"done": 1, "total": 4}


def test_the_wait_limit_reads_its_setting_and_survives_a_bad_one(monkeypatch):
    monkeypatch.delenv(mvt.STORYBOARD_GPU_WAIT_ENV, raising=False)
    assert mvt._storyboard_gpu_wait_s() == mvt.STORYBOARD_GPU_WAIT_DEFAULT_S
    monkeypatch.setenv(mvt.STORYBOARD_GPU_WAIT_ENV, "45")
    assert mvt._storyboard_gpu_wait_s() == 45.0
    monkeypatch.setenv(mvt.STORYBOARD_GPU_WAIT_ENV, "soon")
    assert mvt._storyboard_gpu_wait_s() == mvt.STORYBOARD_GPU_WAIT_DEFAULT_S
    monkeypatch.setenv(mvt.STORYBOARD_GPU_WAIT_ENV, "-5")
    assert mvt._storyboard_gpu_wait_s() == 0.0
