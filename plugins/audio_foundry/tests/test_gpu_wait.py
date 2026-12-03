"""The dispatcher waits for the GPU instead of loading beside another job.

No test touches a real card: the orchestrator is a stub, free VRAM is a value
the test sets, and the backends hold no weights.
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

import service.dispatcher as dispatcher_module  # noqa: E402
from backends.base import AudioBackend, GenerationCancelled, GenerationResult  # noqa: E402
from service.dispatcher import Dispatcher, GpuBusy, Intent  # noqa: E402


class _Backend(AudioBackend):
    name = "stub"
    vram_mb_estimate = 2000

    def __init__(self, *, exclusive: bool = False, load_errors: list | None = None) -> None:
        self.requires_exclusive_vram = exclusive
        self._loaded = False
        self.load_calls = 0
        self.unload_calls = 0
        self._load_errors = list(load_errors or [])

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def load(self) -> None:
        self.load_calls += 1
        if self._load_errors:
            raise self._load_errors.pop(0)
        self._loaded = True

    def unload(self) -> None:
        self.unload_calls += 1
        self._loaded = False

    def generate(self, **params):
        return GenerationResult(path=Path("stub.wav"), duration_s=1.0, sample_rate=44100, meta={})


def _orch(verdicts=None, holders=None):
    """A stub orchestrator answering reserve_vram and gpu_holder from the lists
    given, repeating the last entry."""
    orch = MagicMock()
    verdicts = list(verdicts or [("granted", "")])
    holders = list(holders or [None])
    orch.reserve_vram.side_effect = lambda *a, **k: verdicts.pop(0) if len(verdicts) > 1 else verdicts[0]
    orch.gpu_holder.side_effect = lambda: holders.pop(0) if len(holders) > 1 else holders[0]
    return orch


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(dispatcher_module, "_GPU_WAIT_POLL_S", 0.0)
    # A granted load on a short card looks for its room before loading.
    monkeypatch.setattr(dispatcher_module, "_ROOM_WAIT_POLL_S", 0.0)


def _dispatcher(orch, backend, intent=Intent.VOICE, wait_s=3600.0):
    d = Dispatcher(orchestrator=orch)
    d.gpu_wait_s = wait_s
    d.register(intent, backend)
    return d


def test_refused_and_short_card_never_loads(monkeypatch):
    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: 900)
    orch = _orch(verdicts=[("refused", "GPU short for audio_foundry:voice: only 900MB free")])
    backend = _Backend()
    d = _dispatcher(orch, backend, wait_s=0)

    with pytest.raises(GpuBusy, match="only 900MB free"):
        d.generate(Intent.VOICE, text="hi")

    assert backend.load_calls == 0
    assert Intent.VOICE not in d._claimed
    orch.mark_loaded.assert_not_called()


def test_refused_then_granted_loads_once(monkeypatch):
    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: 900)
    orch = _orch(verdicts=[("refused", "short"), ("refused", "short"), ("granted", "")])
    backend = _Backend()
    d = _dispatcher(orch, backend)
    seen = []

    d.generate(Intent.VOICE, text="hi", progress_cb=lambda *a: seen.append(a))

    assert backend.load_calls == 1
    assert orch.reserve_vram.call_count == 3
    assert seen.count((0, 0, "waiting_for_gpu")) == 1
    orch.mark_loaded.assert_called_once_with("audio_foundry:voice")


def test_refused_but_card_has_room_loads_untracked(monkeypatch):
    """The orchestrator's margin is sized for big models; 4 GB free holds a 2 GB voice."""
    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: 4000)
    orch = _orch(verdicts=[("refused", "margin")])
    backend = _Backend()
    d = _dispatcher(orch, backend)

    d.generate(Intent.VOICE, text="hi")

    assert backend.load_calls == 1
    orch.mark_loaded.assert_not_called()
    orch.release.assert_not_called()


def test_refused_with_unknown_free_memory_waits(monkeypatch):
    orch = _orch(verdicts=[("refused", "short")])
    backend = _Backend()
    d = _dispatcher(orch, backend, wait_s=0)

    with pytest.raises(GpuBusy):
        d.generate(Intent.VOICE, text="hi")
    assert backend.load_calls == 0


def test_unreachable_orchestrator_still_loads():
    orch = _orch(verdicts=[("unreachable", "connection refused")])
    backend = _Backend()
    d = _dispatcher(orch, backend)

    d.generate(Intent.VOICE, text="hi")

    assert backend.load_calls == 1


def test_music_waits_for_the_job_holding_the_card():
    orch = _orch(holders=["video_render:VideoBatch_1", "video_render:VideoBatch_1", None])
    backend = _Backend(exclusive=True)
    d = _dispatcher(orch, backend, intent=Intent.MUSIC)
    seen = []

    d.generate(Intent.MUSIC, prompt="song", progress_cb=lambda *a: seen.append(a))

    assert backend.load_calls == 1
    assert (0, 0, "waiting_for_gpu") in seen
    # Nothing was reserved while the render held the card.
    assert orch.reserve_vram.call_count == 1


def test_music_gives_up_without_loading_when_the_holder_stays():
    orch = _orch(holders=["lora_train:subject_7"])
    backend = _Backend(exclusive=True)
    d = _dispatcher(orch, backend, intent=Intent.MUSIC, wait_s=0)

    with pytest.raises(GpuBusy, match="lora_train:subject_7"):
        d.generate(Intent.MUSIC, prompt="song")

    assert backend.load_calls == 0
    orch.reserve_vram.assert_not_called()


def test_cold_voice_loads_beside_a_holder_when_the_card_has_room(monkeypatch):
    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: 6000)
    orch = _orch(holders=["video_render:VideoBatch_1"])
    backend = _Backend()
    d = _dispatcher(orch, backend)

    d.generate(Intent.VOICE, text="hi")

    assert backend.load_calls == 1


def test_out_of_memory_on_load_waits_for_the_job_that_took_the_card():
    # Free at the first look, taken by a render while the model loaded, free again.
    orch = _orch(holders=[None, "video_render:VideoBatch_2", "video_render:VideoBatch_2", None])
    backend = _Backend(exclusive=True, load_errors=[RuntimeError("CUDA out of memory")])
    d = _dispatcher(orch, backend, intent=Intent.MUSIC)

    d.generate(Intent.MUSIC, prompt="song")

    assert backend.load_calls == 2
    assert backend.unload_calls == 1, "the half-loaded model was freed before the wait"
    assert backend.is_loaded


def test_out_of_memory_on_load_with_a_free_card_fails_and_frees():
    orch = _orch()
    backend = _Backend(exclusive=True, load_errors=[RuntimeError("CUDA out of memory")])
    d = _dispatcher(orch, backend, intent=Intent.MUSIC)

    with pytest.raises(RuntimeError, match="out of memory"):
        d.generate(Intent.MUSIC, prompt="song")

    assert backend.load_calls == 1
    assert backend.unload_calls == 1
    assert Intent.MUSIC not in d._claimed
    orch.evict.assert_called_with("audio_foundry:music")


def test_out_of_memory_on_load_is_retried_only_once():
    orch = _orch(holders=[None, "video_render:b", None, "video_render:b"])
    oom = RuntimeError("CUDA out of memory")
    backend = _Backend(exclusive=True, load_errors=[oom, oom])
    d = _dispatcher(orch, backend, intent=Intent.MUSIC)

    with pytest.raises(RuntimeError, match="out of memory"):
        d.generate(Intent.MUSIC, prompt="song")
    assert backend.load_calls == 2


def test_cancel_ends_a_wait_for_memory(monkeypatch):
    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: 100)
    orch = _orch(verdicts=[("refused", "short")])
    backend = _Backend()
    d = _dispatcher(orch, backend)
    cancel = threading.Event()
    cancel.set()

    with pytest.raises(GenerationCancelled):
        d.generate(Intent.VOICE, text="hi", progress_cb=lambda *a: None, cancel_event=cancel)
    assert backend.load_calls == 0


def test_a_waiting_load_does_not_hold_the_state_lock(monkeypatch):
    """The backend must still be able to evict this plugin's idle models while a
    request waits for memory."""
    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: 100)
    backend = _Backend()
    orch = _orch(verdicts=[("refused", "short")])
    d = _dispatcher(orch, backend)
    observed = []

    def sleep(_s):
        observed.append(d._state_lock.acquire(blocking=False))
        if observed[-1]:
            d._state_lock.release()
        d.gpu_wait_s = 0

    monkeypatch.setattr("time.sleep", sleep)
    with pytest.raises(GpuBusy):
        d.generate(Intent.VOICE, text="hi", progress_cb=lambda *a: None)
    assert observed == [True]


def test_a_whole_card_model_never_loads_on_a_refusal_even_with_free_memory(monkeypatch):
    """Free memory now says nothing about the job the orchestrator just admitted."""
    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: 16000)
    orch = _orch(verdicts=[("refused", "a render was admitted")])
    backend = _Backend(exclusive=True)
    d = _dispatcher(orch, backend, intent=Intent.MUSIC, wait_s=0)

    with pytest.raises(GpuBusy):
        d.generate(Intent.MUSIC, style_prompt="lofi")
    assert backend.load_calls == 0


def test_the_whole_wait_shares_one_limit(monkeypatch):
    """A holder that comes and goes between refusals must not restart the clock."""
    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: 100)
    clock = {"now": 0.0}
    monkeypatch.setattr("time.monotonic", lambda: clock["now"])
    monkeypatch.setattr("time.sleep", lambda s: clock.__setitem__("now", clock["now"] + 1.0))
    orch = _orch(verdicts=[("refused", "short")], holders=["video_render:x", None])
    orch.gpu_holder.side_effect = lambda: "video_render:x" if int(clock["now"]) % 2 == 0 else None
    backend = _Backend(exclusive=True)
    d = _dispatcher(orch, backend, intent=Intent.MUSIC, wait_s=10.0)

    with pytest.raises(GpuBusy):
        d.generate(Intent.MUSIC, style_prompt="lofi", progress_cb=lambda *a: None)
    assert backend.load_calls == 0
    assert clock["now"] <= 12.0
