"""Storyboard runs wait for the GPU (bounded) and say why on the progress record."""
from __future__ import annotations

from types import SimpleNamespace

from backend.tasks import music_video_tasks as mvt


class _Session:
    def __init__(self, mv):
        self.mv = mv

    def commit(self):
        pass

    def rollback(self):
        pass

    def refresh(self, *_a, **_k):
        pass

    def get(self, _model, _id):
        return self.mv


def test_the_wait_reason_rides_on_the_progress_record_and_clears(monkeypatch):
    mv = SimpleNamespace(settings_json={"storyboard_generating": True})
    monkeypatch.setattr(mvt, "db", SimpleNamespace(session=_Session(mv)))

    mvt._set_storyboard_progress(7, 0, 4, waiting="held by video_render:batch_1")
    assert mv.settings_json["storyboard_progress"] == {
        "done": 0, "total": 4, "waiting": "held by video_render:batch_1"}
    assert mv.settings_json["storyboard_generating"] is True

    mvt._set_storyboard_progress(7, 1, 4)
    assert mv.settings_json["storyboard_progress"] == {"done": 1, "total": 4}


def test_the_wait_limit_reads_its_setting_and_survives_a_bad_one(monkeypatch):
    monkeypatch.delenv(mvt.STORYBOARD_GPU_WAIT_ENV, raising=False)
    assert mvt._storyboard_gpu_wait_s() == mvt.STORYBOARD_GPU_WAIT_DEFAULT_S
    monkeypatch.setenv(mvt.STORYBOARD_GPU_WAIT_ENV, "45")
    assert mvt._storyboard_gpu_wait_s() == 45.0
    monkeypatch.setenv(mvt.STORYBOARD_GPU_WAIT_ENV, "soon")
    assert mvt._storyboard_gpu_wait_s() == mvt.STORYBOARD_GPU_WAIT_DEFAULT_S
    monkeypatch.setenv(mvt.STORYBOARD_GPU_WAIT_ENV, "-5")
    assert mvt._storyboard_gpu_wait_s() == 0.0
