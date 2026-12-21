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
