"""Auxiliary models stay off a card a GPU job holds, and leave when idle.

The retrieval cross-encoder, faster-whisper and docling load themselves in the
process that uses them. A chat query during a music video put the cross-encoder
on the card mid-render (free was above its 3000 MB floor), and in a backend that
never built the GPU orchestrator nothing unloaded it again.
"""
from __future__ import annotations

import pytest

from backend.utils.idle_release import IdleRelease


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _no_timers(monkeypatch, rel):
    scheduled = []
    monkeypatch.setattr(rel, "_schedule_locked", lambda delay: scheduled.append(delay))
    return scheduled


def test_an_idle_model_is_released_after_the_timeout(monkeypatch):
    clock, released = _Clock(), []
    rel = IdleRelease("m", lambda: released.append(1) or True, timeout_s=300, clock=clock)
    scheduled = _no_timers(monkeypatch, rel)
    rel.arm()
    clock.now += 120
    rel.check()
    assert released == [] and scheduled[-1] == pytest.approx(181.0)
    clock.now += 181
    rel.check()
    assert released == [1]


def test_use_postpones_the_release(monkeypatch):
    clock, released = _Clock(), []
    rel = IdleRelease("m", lambda: released.append(1) or True, timeout_s=300, clock=clock)
    _no_timers(monkeypatch, rel)
    rel.arm()
    clock.now += 290
    rel.touch()
    clock.now += 20
    rel.check()
    assert released == []


def test_a_busy_model_is_tried_again(monkeypatch):
    clock = _Clock()
    rel = IdleRelease("m", lambda: False, timeout_s=300, clock=clock)
    scheduled = _no_timers(monkeypatch, rel)
    rel.arm()
    clock.now += 301
    rel.check()
    assert scheduled[-1] == 30.0


def test_the_idle_time_follows_the_orchestrators_setting(monkeypatch):
    from backend.utils.idle_release import idle_timeout_s

    monkeypatch.delenv("GUAARDVARK_GPU_IDLE_TIMEOUT", raising=False)
    assert idle_timeout_s() == 300
    monkeypatch.setenv("GUAARDVARK_GPU_IDLE_TIMEOUT", "600")
    assert idle_timeout_s() == 600


def test_whisper_stays_while_keep_ready_holds_it(monkeypatch):
    from backend.utils import faster_whisper_utils as fw

    monkeypatch.setattr("backend.services.chat_keep_ready.keep_ready_on", lambda: True)
    monkeypatch.setattr(fw, "unload", lambda: pytest.fail("unloaded under Keep ready"))
    assert fw._release_idle() is None


def test_whisper_loads_on_the_cpu_while_a_gpu_job_holds_the_card(monkeypatch):
    from backend.utils import faster_whisper_utils as fw

    monkeypatch.delenv("GUAARDVARK_WHISPER_DEVICE", raising=False)
    monkeypatch.setattr(fw, "_cuda_unusable", None)
    monkeypatch.setattr("backend.utils.gpu_check.gpu_reserved_reason",
                        lambda: "a render or training job holds the GPU lease")
    assert fw.pick_device() == "cpu"


def test_docling_in_a_worker_stays_off_the_card_during_a_gpu_job(monkeypatch):
    from backend.utils import docling_loader as dl

    monkeypatch.delenv("GUAARDVARK_DOCLING_WORKER_DEVICE", raising=False)
    monkeypatch.setattr(dl, "_gpu_job_reason", lambda: "ComfyUI is rendering")
    assert dl._worker_may_use_gpu() is False
