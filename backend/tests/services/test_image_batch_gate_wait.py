"""An image batch queued at the job gate reports that it is waiting.

The gate's own wait (``on_busy="wait"``) can last two minutes. Until it ends the
batch had only its "Starting image_generation..." message, so the progress footer
showed it as starting. ``on_wait`` reports the wait as it begins, naming the job
that holds the card.
"""

import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from backend.services import gpu_resource_policy as grp
from backend.services import job_operation_gate as jog
from backend.services.batch_image_generator import (
    BatchGenerationStatus,
    BatchImageGenerator,
    BatchImageRequest,
    BatchImageResult,
    BatchPrompt,
)
from backend.services.job_operation_gate import (
    GpuBusyError,
    GpuCapacityError,
    JobOperationGate,
)
from backend.services.job_types import JobKind

VIDEO_HOLDS = "GPU is held by video_render:VideoBatch_1 — wait for completion"


class _Progress:
    def __init__(self):
        self.calls = []

    def create_process(self, **kw):
        self.calls.append(("create", kw))
        return kw.get("process_id")

    def update_process(self, **kw):
        self.calls.append(("update", kw))
        return True

    def error_process(self, **kw):
        self.calls.append(("error", kw))
        return True

    def cancel_process(self, **kw):
        self.calls.append(("cancel", kw))
        return True


def _status(batch_id="ImageBatch_2"):
    return BatchGenerationStatus(
        batch_id=batch_id, status="running", total_images=4,
        completed_images=0, failed_images=0,
    )


def test_gate_wait_reports_the_holder_once():
    gate = JobOperationGate()
    assert gate.try_claim_gpu_exclusive(JobKind.VIDEO_RENDER, "VideoBatch_1")[0]
    seen = []

    with pytest.raises(GpuBusyError):
        with gate.gpu_exclusive(
            JobKind.VIDEO_RENDER, "ImageBatch_2",
            on_busy="wait", wait_timeout=0.3, on_wait=seen.append,
        ):
            pass

    assert seen == [VIDEO_HOLDS]


def test_cooldown_countdown_is_one_report_and_the_claim_still_lands(monkeypatch):
    monkeypatch.setattr(jog, "GPU_RELEASE_COOLDOWN_S", 1.5)
    gate = JobOperationGate()
    gate.try_claim_gpu_exclusive(JobKind.VIDEO_RENDER, "VideoBatch_1")
    gate.release_gpu_exclusive(JobKind.VIDEO_RENDER, "VideoBatch_1")
    seen = []

    with gate.gpu_exclusive(
        JobKind.VIDEO_RENDER, "ImageBatch_2",
        on_busy="wait", wait_timeout=5.0, on_wait=seen.append,
    ) as acquired:
        assert acquired is True

    assert len(seen) == 1 and seen[0].startswith("GPU cooling down")


def test_a_failing_callback_does_not_end_the_wait():
    gate = JobOperationGate()
    gate.try_claim_gpu_exclusive(JobKind.VIDEO_RENDER, "VideoBatch_1")

    def boom(_reason):
        raise RuntimeError("status line broke")

    with pytest.raises(GpuBusyError):
        with gate.gpu_exclusive(
            JobKind.VIDEO_RENDER, "ImageBatch_2",
            on_busy="wait", wait_timeout=0.2, on_wait=boom,
        ):
            pass


def test_gpu_session_passes_on_wait_to_the_gate(monkeypatch):
    gate = JobOperationGate()
    monkeypatch.setattr(jog, "_GATE_SINGLETON", gate)
    gate.try_claim_gpu_exclusive(JobKind.VIDEO_RENDER, "VideoBatch_1")
    seen = []

    with pytest.raises(GpuBusyError):
        with grp.gpu_session(
            JobKind.VIDEO_RENDER, "ImageBatch_2",
            on_busy="wait", wait_timeout=0.2, on_wait=seen.append,
        ):
            pass

    assert seen == [VIDEO_HOLDS]


def test_report_names_the_holder_and_marks_the_batch_waiting(monkeypatch):
    monkeypatch.setattr(grp, "vram_probe_snapshot", lambda **_kw: {"free_mb": 2662})
    gen = BatchImageGenerator.__new__(BatchImageGenerator)
    gen.progress_system = _Progress()
    status = _status()

    msg = gen._report_gpu_wait("ImageBatch_2", status, GpuBusyError(VIDEO_HOLDS), need_mb=11981)

    assert msg == "Queued behind Video Gen — needs ~11.7 GB, 2.6 GB free"
    assert status.gpu_wait_reason == msg
    (kind, update), = gen.progress_system.calls
    assert kind == "update"
    assert update["message"] == msg
    assert update["additional_data"]["gpu_wait_reason"] == msg


def test_queued_batch_reports_the_gate_wait_before_it_is_admitted(monkeypatch, tmp_path):
    """The run path hands gpu_session a callback that reaches the progress feed."""
    monkeypatch.setattr(grp, "vram_probe_snapshot", lambda **_kw: {"free_mb": 2048})
    monkeypatch.setattr(grp, "compositor_vram_reserve_mb", lambda: 0)

    @contextmanager
    def fake_session(*_a, on_wait=None, **_kw):
        assert on_wait is not None, "the image batch must report its gate wait"
        on_wait(VIDEO_HOLDS)
        raise GpuCapacityError("end the test after the wait was reported")
        yield  # pragma: no cover

    monkeypatch.setattr(grp, "gpu_session", fake_session)

    gen = BatchImageGenerator.__new__(BatchImageGenerator)
    gen.progress_system = _Progress()
    gen.image_generator = SimpleNamespace(_device="cuda")
    gen.cancel_events = {}
    gen._kept_model_for_batch = lambda _req: None
    gen._batch_resource_estimates = lambda _req, _reuse: (8000, 4.0)
    gen._save_batch_metadata = lambda *_a, **_kw: None

    request = BatchImageRequest(
        batch_id="ImageBatch_2",
        prompts=[BatchPrompt(id="p1", prompt="a lighthouse at dusk")],
        output_dir=str(tmp_path),
        save_metadata=False,
    )
    status = _status()

    gen._run_batch_job(request, status, tmp_path)

    updates = [kw for kind, kw in gen.progress_system.calls if kind == "update"]
    assert updates, "no wait was reported"
    assert updates[0]["message"] == "Queued behind Video Gen — needs ~8.8 GB, 2.0 GB free"
    assert updates[0]["additional_data"]["gpu_wait_reason"] == updates[0]["message"]


def test_a_chat_model_still_loading_does_not_use_up_the_wait(monkeypatch, tmp_path):
    """It cannot be unloaded until its load ends, however long that takes."""
    from backend.utils import ollama_resource_manager as orm

    monkeypatch.setenv("GUAARDVARK_IMAGE_VRAM_WAIT_S", "1")
    monkeypatch.setattr(grp, "vram_probe_snapshot", lambda **_kw: {})
    monkeypatch.setattr(grp, "compositor_vram_reserve_mb", lambda: 0)
    tries = []

    @contextmanager
    def session(*_a, **_kw):
        tries.append(1)
        if len(tries) == 1:
            load.__enter__()
        elif len(tries) == 4:
            load.__exit__(None, None, None)
        raise jog.SystemLoadBusyError("system RAM too low")
        yield  # pragma: no cover

    load = orm.load_in_flight("qwen3.5:4b", 4096)
    monkeypatch.setattr(grp, "gpu_session", session)
    gen = BatchImageGenerator.__new__(BatchImageGenerator)
    gen.progress_system = _Progress()
    gen.image_generator = SimpleNamespace(_device="cpu")
    gen.cancel_events = {}
    gen._kept_model_for_batch = lambda _req: None
    gen._batch_resource_estimates = lambda _req, _reuse: (8000, 4.0)
    gen.refusal_before_start = lambda _prompts: None
    gen._save_batch_metadata = lambda *_a, **_kw: None
    request = BatchImageRequest(
        batch_id="ImageBatch_2", prompts=[BatchPrompt(id="p1", prompt="a red teapot")],
        output_dir=str(tmp_path), save_metadata=False,
    )
    status = _status()

    gen._run_batch_job(request, status, tmp_path)

    waits = [kw["message"] for kind, kw in gen.progress_system.calls if kind == "update"]
    assert len(tries) >= 4, "the load ended the wait instead of extending it"
    assert "qwen3.5:4b is still loading" in waits[0]
    assert status.status == "error"  # with nothing loading, the wait of 1 s runs out


@pytest.mark.parametrize("device", ["cpu", "mps", "cuda"])
def test_every_image_of_a_batch_renders_whatever_the_device(monkeypatch, tmp_path, device):
    """The second image must not be refused by the cooldown the first one started."""
    gate = JobOperationGate()
    monkeypatch.setattr(grp, "compositor_vram_reserve_mb", lambda: 0)
    monkeypatch.setattr(grp, "evict_ollama_models", lambda *_a, **_kw: None)

    @contextmanager
    def session(kind, op_id, *, on_busy="raise", wait_timeout=1.0, **_kw):
        if getattr(grp._session_tls, "held", False):
            yield True
            return
        with gate.gpu_exclusive(kind, op_id, on_busy=on_busy, wait_timeout=wait_timeout):
            yield True

    monkeypatch.setattr(grp, "gpu_session", session)

    gen = BatchImageGenerator.__new__(BatchImageGenerator)
    gen.progress_system = None
    gen.image_generator = SimpleNamespace(_device=device)
    gen.batch_lock = threading.Lock()
    gen.cancel_events, gen.executors = {}, {}
    gen._kept_model_for_batch = lambda _req: None
    gen._batch_resource_estimates = lambda _req, _reuse: (8000, 4.0)
    gen.refusal_before_start = lambda _prompts: None
    gen._apply_director = lambda _req: None
    gen._save_batch_metadata = lambda *_a, **_kw: None
    gen._keep_or_cleanup_gpu_memory = lambda *_a: None
    gen._cleanup_gpu_memory = lambda *_a: None
    gen._release_batch_booking = lambda *_a: None

    def render(_batch_id, prompt, _out, _status):
        try:
            with grp.gpu_session(JobKind.VIDEO_RENDER, f"gen_{prompt.id}"):
                return BatchImageResult(prompt_id=prompt.id, success=True)
        except GpuBusyError as e:
            return BatchImageResult(prompt_id=prompt.id, success=False, error=str(e))

    gen._generate_single_image = render
    request = BatchImageRequest(
        batch_id="ImageBatch_3",
        prompts=[BatchPrompt(id=f"p{i}", prompt="a red teapot") for i in range(3)],
        output_dir=str(tmp_path),
        save_metadata=False,
    )
    status = BatchGenerationStatus(
        batch_id="ImageBatch_3", status="queued", total_images=3,
        completed_images=0, failed_images=0,
    )

    gen._run_batch_job(request, status, tmp_path)

    assert (status.completed_images, status.failed_images, status.error) == (3, 0, None)
