"""A Long Take stage runs only for the task that holds the take's claim.

A worker that dies holds its message unacknowledged, and Redis hands it out
again later; by then the take may have been stopped, failed or started over.
Local projects only; no model or worker is needed.
"""
from unittest.mock import MagicMock, patch

import pytest

from backend.services import long_shot as shot


@pytest.fixture()
def take(monkeypatch, tmp_path):
    monkeypatch.setattr(shot, "root_dir", lambda: tmp_path)
    # Sending and revoking go nowhere.
    with patch("backend.celery_app.celery", MagicMock()):
        yield shot.create("a room", 10, settings={"seed": 42, "engine": "single_pass"})


def _start(take_id, stage="plan", task="long_shot.plan"):
    return shot.start_stage(take_id, stage, task, take_id)


def test_the_task_that_claimed_the_take_holds_it(take):
    task_id = _start(take["id"])
    assert shot.claimed_by(take["id"], task_id)
    assert not shot.claimed_by(take["id"], "an-older-task")


def test_a_stopped_take_is_held_by_no_task(take):
    task_id = _start(take["id"])
    shot.stop(take["id"])
    assert not shot.claimed_by(take["id"], task_id)


def test_a_restarted_stage_is_held_only_by_its_new_task(take):
    first = _start(take["id"])
    shot.stop(take["id"])
    second = _start(take["id"])
    assert not shot.claimed_by(take["id"], first)
    assert shot.claimed_by(take["id"], second)


def test_a_task_run_without_an_id_is_not_checked(take):
    assert shot.claimed_by(take["id"], None)


def test_an_unknown_take_is_held_by_no_task(take):
    assert not shot.claimed_by("ls_000000000000", "any")


# ---- a render is refused before the take is claimed when its model cannot run ----
@pytest.mark.real_render_check
def test_a_render_is_refused_with_the_reason_and_the_take_stays_free(take, monkeypatch):
    from backend.services import video_model_registry as vmr
    asked = []

    def not_ready(model_id, **kw):
        asked.append(model_id)
        return False, "Wan 2.2 is not installed. Open Manage Video Models to download it before queuing a batch."

    monkeypatch.setattr(vmr, "prepare_video_model", not_ready)
    with pytest.raises(shot.LongShotError, match="is not installed"):
        _start(take["id"], "segments", "long_shot.segments")
    assert asked == [shot.SEGMENT_MODEL]
    assert shot.load(take["id"]).get("status") != "running"


@pytest.mark.real_render_check
def test_a_ready_model_lets_the_render_start_and_other_stages_are_not_checked(take, monkeypatch):
    from backend.services import video_model_registry as vmr
    asked = []
    monkeypatch.setattr(vmr, "prepare_video_model", lambda model_id, **kw: (asked.append(model_id) or True, ""))
    _start(take["id"])
    assert asked == []
    assert shot.render_refusal(take["id"]) is None
    assert asked == [shot.SEGMENT_MODEL]
