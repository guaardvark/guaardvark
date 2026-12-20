"""What a background model call waits for: the GPU lease and ComfyUI, not VRAM."""
from unittest.mock import MagicMock, patch

import pytest

from backend.utils import gpu_check


def _lease(held: bool):
    coord = MagicMock()
    coord.lock_held.return_value = held
    return patch("backend.services.gpu_resource_coordinator.get_gpu_coordinator",
                 return_value=coord)


def test_a_held_lease_is_a_reason_to_wait():
    with _lease(True), patch.object(gpu_check, "comfyui_generating", return_value=False):
        assert "GPU lease" in gpu_check.gpu_reserved_reason()


def test_a_comfyui_job_is_a_reason_to_wait():
    with _lease(False), patch.object(gpu_check, "comfyui_generating", return_value=True):
        assert gpu_check.gpu_reserved_reason() == "ComfyUI is rendering"


def test_vram_in_use_alone_is_not_a_reason_to_wait():
    """The research run's own models in Ollama fill VRAM; it must not wait on itself."""
    with _lease(False), patch.object(gpu_check, "comfyui_generating", return_value=False), \
         patch.object(gpu_check, "vram_used_pct", return_value=95.0):
        assert gpu_check.gpu_reserved_reason() is None


def test_a_broken_lease_probe_falls_back_to_comfyui():
    with patch("backend.services.gpu_resource_coordinator.get_gpu_coordinator",
               side_effect=RuntimeError("no pids dir")), \
         patch.object(gpu_check, "comfyui_generating", return_value=False):
        assert gpu_check.gpu_reserved_reason() is None


def test_the_wait_lasts_while_the_gpu_is_held_and_reports_each_reason_once():
    reasons = iter(["a render holds it", "a render holds it", "ComfyUI is rendering", None])
    clock = {"t": 0.0}

    def sleep(s):
        clock["t"] += s
    seen = []
    with patch.object(gpu_check, "gpu_reserved_reason", side_effect=lambda: next(reasons)):
        waited = gpu_check.wait_for_gpu_turn(on_wait=seen.append, poll_s=5.0,
                                             sleep=sleep, clock=lambda: clock["t"])
    assert waited == pytest.approx(15.0)
    assert seen == ["a render holds it", "ComfyUI is rendering"]


def test_a_free_gpu_costs_no_wait():
    with patch.object(gpu_check, "gpu_reserved_reason", return_value=None):
        assert gpu_check.wait_for_gpu_turn(sleep=lambda s: pytest.fail("slept")) == pytest.approx(0.0, abs=0.5)


def test_a_stop_ends_the_wait_before_another_look():
    looks = []
    stop = iter([False, True])
    with patch.object(gpu_check, "gpu_reserved_reason",
                      side_effect=lambda: looks.append(1) or "a render holds it"):
        assert gpu_check.wait_for_gpu_turn(should_stop=lambda: next(stop),
                                           sleep=lambda s: None) is None
    assert len(looks) == 1


def test_between_experiments_a_held_lease_counts_as_busy_whatever_the_vram():
    with patch.object(gpu_check, "gpu_reserved_reason", return_value="a render holds it"), \
         patch.object(gpu_check, "vram_used_pct", return_value=5.0):
        assert gpu_check.gpu_busy() is True
    with patch.object(gpu_check, "gpu_reserved_reason", return_value=None), \
         patch.object(gpu_check, "vram_used_pct", return_value=5.0):
        assert gpu_check.gpu_busy() is False


# ---- main-worker tasks while a job holds the GPU --------------------------------

def test_a_scheduled_tick_skips_its_turn_while_the_gpu_is_held():
    with patch.object(gpu_check, "gpu_reserved_reason", return_value="ComfyUI is rendering"):
        assert gpu_check.task_gpu_turn("social_outreach.tick_reddit_outreach") == ("skip", "ComfyUI is rendering")


def test_a_started_task_waits_its_turn_while_the_gpu_is_held():
    with patch.object(gpu_check, "gpu_reserved_reason", return_value="lease"):
        assert gpu_check.task_gpu_turn("long_shot.plan") == ("wait", "lease")


def test_listed_tasks_run_when_the_gpu_is_free():
    with patch.object(gpu_check, "gpu_reserved_reason", return_value=None):
        assert gpu_check.task_gpu_turn("long_shot.plan") is None


def test_other_tasks_are_never_held_and_never_probe():
    with patch.object(gpu_check, "gpu_reserved_reason", side_effect=AssertionError("probed")):
        assert gpu_check.task_gpu_turn("backend.tasks.task_scheduler_celery.check_scheduled_tasks") is None
        assert gpu_check.task_gpu_turn("long_shot.segments") is None


def test_every_listed_task_exists_and_runs_on_the_main_worker():
    from backend.celery_app import celery

    main = {"health", "default", "indexing", "generation", "training_gpu"}
    for name in gpu_check.TASKS_THAT_SKIP_A_TURN | gpu_check.TASKS_THAT_WAIT_THEIR_TURN:
        assert name in celery.tasks, name
        queue = celery.amqp.router.route({}, name)["queue"]
        assert getattr(queue, "name", queue) in main, name


def test_a_waiting_task_is_queued_again_under_its_id_without_using_a_retry():
    from celery.exceptions import Ignore
    from backend.celery_app import celery

    task = celery.tasks["long_shot.plan"]
    sent = MagicMock()
    task.push_request(id="t-1", retries=2, args=["ls_000000000000"], kwargs={}, called_directly=False,
                      delivery_info={"exchange": "", "routing_key": "default"})
    try:
        with patch.object(gpu_check, "gpu_reserved_reason", return_value="lease"), \
             patch.object(type(task), "signature_from_request", return_value=sent):
            with pytest.raises(Ignore):
                task("ls_000000000000")
    finally:
        task.pop_request()
    sent.apply_async.assert_called_once_with(countdown=gpu_check.TASK_GPU_TURN_RETRY_S)
