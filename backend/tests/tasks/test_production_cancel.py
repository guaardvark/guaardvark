"""Cancelling a Film Crew production at each stage that runs.

The cancel is made the way the web process makes it (ProductionService.cancel),
in the middle of the stage. Stubbed seams: the model's reply, the picture and
clip renders, and the request to ComfyUI. The database is in-memory SQLite.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from backend.models import Production, ProductionShot, db
from backend.services.production_service import STAGE_RUN_KEY, STILLS_DONE_KEY, ProductionService
from backend.tasks import production_swarm_tasks as tasks
from backend.tests.tasks.test_production_swarm_tasks import _fresh_gpu_gate, app, production  # noqa: F401

STILL = "backend.services.character_still_pipeline.render_character_still"


@pytest.fixture(autouse=True)
def interrupts(monkeypatch):
    """What a cancel asks ComfyUI to stop, by owner."""
    asked = []
    monkeypatch.setattr("backend.services.comfyui_video_generator.get_video_generator",
                        lambda: SimpleNamespace(interrupt=lambda owner=None: asked.append(owner) or True))
    return asked


@pytest.fixture(autouse=True)
def quick_cooldown(monkeypatch):
    """A Retry right after a cancel meets the gate's cooldown; keep it short, not absent."""
    monkeypatch.setattr("backend.services.job_operation_gate.GPU_RELEASE_COOLDOWN_S", 1.0)


def _at(production, stage, shots=0, tmp_path=None):
    production.current_stage = production.status = stage
    rows = [ProductionShot(production_id=production.id, scene_number=1, shot_number=n + 1, description=f"Shot {n + 1}",
                           duration_seconds=3.0, approved=stage == "rendering",
                           storyboard_image_path=str(tmp_path / f"still_{n + 1}.png") if stage == "rendering" else None)
            for n in range(shots)]
    db.session.add_all(rows)
    db.session.commit()
    return rows


def _cancel(production):
    return ProductionService(db.session).cancel(production.id)


def _now(production):
    db.session.expire_all()
    return db.session.get(Production, production.id)


def test_a_reply_that_arrives_after_the_cancel_is_dropped(app, production):
    _at(production, "screenwriting")

    def answers_late(*, system, user, **kw):
        assert _cancel(production) == "screenwriting"
        return '{"scenes": [], "characters": []}'

    tasks.run_screenwriter(production.id, llm=answers_late)
    now = _now(production)
    assert (now.status, now.current_stage) == ("cancelled", "screenwriting")
    assert now.error_blob is None and STAGE_RUN_KEY not in now.settings_json
    assert ProductionShot.query.count() == 0


def test_a_cancelled_production_waiting_in_the_queue_does_not_start(app, production):
    _at(production, "screenwriting")
    assert _cancel(production) == "screenwriting"
    llm = MagicMock()
    tasks.run_screenwriter(production.id, llm=llm)
    llm.assert_not_called()
    assert _now(production).status == "cancelled"


def _draws(production, tmp_path, drawn, cancel_at=None):
    def still(prompt, *, output_path, **kw):
        drawn.append(output_path)
        if len(drawn) == cancel_at:
            _cancel(production)
            return SimpleNamespace(success=False, image_path=None, error="stopped")
        path = tmp_path / f"drawn_{len(drawn)}.png"
        path.write_bytes(b"png")
        return SimpleNamespace(success=True, image_path=str(path), error=None)
    return still


def test_storyboards_stop_and_a_retry_draws_only_the_rest(app, production, tmp_path):
    shots = _at(production, "storyboard_gen", shots=4)
    drawn = []
    with patch(STILL, side_effect=_draws(production, tmp_path, drawn, cancel_at=3)):
        tasks.run_storyboard_artist(production.id)
    now = _now(production)
    assert (now.status, now.current_stage) == ("cancelled", "storyboard_gen") and now.error_blob is None
    assert len(drawn) == 3
    assert now.settings_json[STILLS_DONE_KEY] == [shots[0].id, shots[1].id]
    kept = [s.storyboard_image_path for s in shots]
    assert kept[0] and kept[1] and not kept[2] and not kept[3]

    now.status = now.current_stage  # what Retry does before it queues the stage
    db.session.commit()
    drawn.clear()
    with patch(STILL, side_effect=_draws(production, tmp_path, drawn)):
        tasks.run_storyboard_artist(production.id)
    now = _now(production)
    assert now.current_stage == now.status == "awaiting_approval"
    assert len(drawn) == 2 and STILLS_DONE_KEY not in now.settings_json and STAGE_RUN_KEY not in now.settings_json
    assert [s.storyboard_image_path for s in shots][:2] == kept[:2]


def test_the_picture_being_drawn_is_asked_to_stop(app, production, tmp_path):
    from backend.services import footer_jobs
    _at(production, "storyboard_gen", shots=2)
    seen = []

    def still(prompt, **kw):
        job = footer_jobs.current()
        assert _now(production).settings_json[STAGE_RUN_KEY]["job"] == job.process_id
        _cancel(production)
        seen.append(footer_jobs.stop_requested())
        from backend.services.gpu_resource_policy import RenderStopped
        raise RenderStopped("stopped")

    with patch(STILL, side_effect=still):
        tasks.run_storyboard_artist(production.id)
    assert seen == [True] and _now(production).status == "cancelled"


def test_stopping_the_pictures_from_the_progress_footer_cancels_the_production(app, production):
    from backend.services import footer_jobs
    from backend.services.gpu_resource_policy import RenderStopped
    _at(production, "storyboard_gen", shots=2)

    def still(prompt, **kw):
        footer_jobs.current().stop()
        raise RenderStopped("stopped")

    with patch(STILL, side_effect=still):
        tasks.run_storyboard_artist(production.id)
    now = _now(production)
    assert now.status == "cancelled" and now.error_blob is None


def test_a_picture_that_fails_is_still_a_failure(app, production):
    _at(production, "storyboard_gen", shots=1)
    with patch(STILL, return_value=SimpleNamespace(success=False, image_path=None, error="no LoRA file")):
        tasks.run_storyboard_artist(production.id)
    now = _now(production)
    assert now.status == "failed_storyboard_gen" and "no LoRA file" in now.error_blob["error"]
    assert STAGE_RUN_KEY not in now.settings_json


class _Clips:
    """Writes a clip per shot; cancels the production while the nth renders."""
    def __init__(self, production=None, cancel_at=None):
        self.production, self.cancel_at, self.made = production, cancel_at, []

    def i2v_from_image(self, *, output_path, **kw):
        self.made.append(output_path)
        if len(self.made) == self.cancel_at:
            _cancel(self.production)
            raise RuntimeError("Wan 2.2 I2V: interrupted")
        with open(output_path, "wb") as f:
            f.write(b"mp4")
        return output_path


def _ffmpeg():
    ffmpeg = MagicMock()
    ffmpeg.probe_duration.return_value = 3.0
    return ffmpeg


def _render(production, clips):
    with patch("backend.services.swarm.clients.VideoEditorComposeClient") as composer, \
         patch("backend.services.plugin_bridge.job_service_start_enabled", return_value=False):
        composer.return_value.compose_arrangement.return_value = None
        foundry = MagicMock()
        foundry.generate_music.return_value = None
        tasks.run_editor(production.id, i2v=clips, audio_foundry=foundry, ffmpeg=_ffmpeg())


def test_a_render_stops_and_a_retry_renders_only_the_rest(app, production, tmp_path, monkeypatch, interrupts):
    monkeypatch.setattr("backend.config.STORAGE_DIR", str(tmp_path))
    shots = _at(production, "rendering", shots=3, tmp_path=tmp_path)
    clips = _Clips(production, cancel_at=2)
    _render(production, clips)
    now = _now(production)
    assert (now.status, now.current_stage) == ("cancelled", "rendering") and now.error_blob is None
    assert len(clips.made) == 2
    assert interrupts == ["production:%s" % production.id]
    assert list(now.settings_json["shot_renders"]) == [str(shots[0].id)]

    now.status = now.current_stage
    db.session.commit()
    again = _Clips()
    _render(production, again)
    now = _now(production)
    assert now.current_stage == "complete", now.error_blob
    assert [p.rsplit("/", 1)[1] for p in again.made] == ["shot_1_2.mp4", "shot_1_3.mp4"]


@pytest.mark.parametrize("stage,status", [
    ("casting", "casting"), ("awaiting_approval", "awaiting_approval"), ("complete", "complete"),
    ("rendering", "failed_rendering"), ("rendering", "cancelled")])
def test_nothing_is_cancelled_when_nothing_runs(app, production, stage, status, interrupts):
    production.current_stage, production.status = stage, status
    db.session.commit()
    assert _cancel(production) is None
    assert _now(production).status == status and interrupts == []


def test_an_old_run_cannot_finish_a_production_that_was_cancelled_and_retried(app, production):
    """The first run's reply comes back after Cancel and Retry: the second run owns the stage."""
    _at(production, "screenwriting")
    second = []

    def slow(*, system, user, **kw):
        _cancel(production)
        row = _now(production)
        row.status = "screenwriting"
        db.session.commit()
        second.append(ProductionService(db.session).begin_run(production.id))
        return '{"scenes": [], "characters": []}'

    tasks.run_screenwriter(production.id, llm=slow)
    now = _now(production)
    assert now.status == now.current_stage == "screenwriting"
    assert now.settings_json[STAGE_RUN_KEY]["id"] == second[0]


def test_the_render_has_let_go_of_the_card_when_the_score_is_made(app, production, tmp_path, monkeypatch):
    from backend.services.gpu_resource_policy import gpu_holder_now
    monkeypatch.setattr("backend.config.STORAGE_DIR", str(tmp_path))
    _at(production, "rendering", shots=1, tmp_path=tmp_path)
    held = {}

    class Clips(_Clips):
        def i2v_from_image(self, **kw):
            held["clip"] = gpu_holder_now()
            return super().i2v_from_image(**kw)

    foundry = MagicMock()
    foundry.generate_music.side_effect = lambda **kw: held.update(score=gpu_holder_now())
    with patch("backend.services.swarm.clients.VideoEditorComposeClient") as composer, \
         patch("backend.services.plugin_bridge.job_service_start_enabled", return_value=False):
        composer.return_value.compose_arrangement.return_value = None
        tasks.run_editor(production.id, i2v=Clips(), audio_foundry=foundry, ffmpeg=_ffmpeg())
    assert held == {"clip": f"video_render:prod_{production.id}", "score": None}
    assert _now(production).current_stage == "complete"
