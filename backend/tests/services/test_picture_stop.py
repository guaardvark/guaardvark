"""Stop ends the picture that is rendering, not only the ones queued behind it.

``gpu_resource_policy.stop_scope`` puts a job's Stop on the thread that renders,
where both engines look for it. The image batch runner opens one around each
picture; a tool job's own stop is heard the same way.

No GPU, no app, no database: the batch loop is the real one, the pictures and
ComfyUI are stand-ins.
"""
from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import pytest
import requests

from backend.services import batch_image_generator as big
from backend.services import comfyui_image_generator as cig
from backend.services import gpu_resource_policy as grp
from backend.services import offline_image_generator as offline
from backend.services import tool_jobs
from backend.services.gpu_resource_policy import RenderStopped, stop_asked, stop_scope


# ── the scope ──────────────────────────────────────────────────────────────

def test_a_scope_reaches_its_own_thread_and_ends_with_its_block():
    elsewhere = []
    with stop_scope(lambda: True):
        assert stop_asked()
        thread = threading.Thread(target=lambda: elsewhere.append(stop_asked()))
        thread.start()
        thread.join()
    assert elsewhere == [False]
    assert not stop_asked()


def test_an_inner_scope_does_not_hide_the_outer_ones_stop():
    with stop_scope(lambda: True), stop_scope(lambda: False):
        assert stop_asked()


def test_a_costly_check_is_asked_only_every_so_often_and_a_stop_holds():
    answers = iter([False, True])
    asked = []

    def check():
        asked.append(1)
        return next(answers)

    with stop_scope(check, every_s=0.05):
        assert [stop_asked() for _ in range(5)] == [False] * 5
        assert len(asked) == 1
        time.sleep(0.06)
        assert stop_asked() and stop_asked()
    assert len(asked) == 2


def test_the_offline_step_callback_hears_a_scope():
    gen = offline.OfflineImageGenerator.__new__(offline.OfflineImageGenerator)
    gen._ram_watchdog_callback = lambda: None
    stop = threading.Event()
    with stop_scope(stop.is_set):
        callback = gen._denoise_callback(None, 8)
        assert callback(None, 0, 999, {"latents": 1}) == {"latents": 1}
        stop.set()
        with pytest.raises(RenderStopped):
            callback(None, 1, 900, {})


def test_the_check_a_gpu_wait_was_given_goes_on_during_the_render(monkeypatch):
    """A chat edit hands its Stop to the GPU claim only; the render hears it too."""
    import contextlib
    from backend.services.job_types import JobKind
    monkeypatch.setattr(grp, "gpu_session", lambda *a, **k: contextlib.nullcontext(True))
    stop = threading.Event()
    with grp.gpu_session_when_free(JobKind.VIDEO_RENDER, "edit_1", wait_s=1, should_stop=stop.is_set):
        assert not stop_asked()
        stop.set()
        time.sleep(0.55)
        assert stop_asked()
    assert not stop_asked()


# ── ComfyUI ────────────────────────────────────────────────────────────────

def test_a_stopped_prompt_is_waited_out_of_comfyui_before_the_card_is_given_back(monkeypatch):
    posts, seen_running = [], []
    running = [[0, "ours", {}, {}, []], [1, "someone-elses", {}, {}, []]]

    def post(url, json=None, timeout=None):
        posts.append((url.rsplit("/", 1)[-1], json))
        return SimpleNamespace(status_code=200)

    def get(url, timeout=None):
        if url.endswith("/queue"):
            ours = [e for e in running if e[1] == "ours"]
            if posts and ours:
                seen_running.append(1)
                if len(seen_running) == 3:
                    running.remove(ours[0])
            return SimpleNamespace(raise_for_status=lambda: None,
                                   json=lambda: {"queue_running": list(running), "queue_pending": []})
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {})

    monkeypatch.setattr(cig, "requests", SimpleNamespace(post=post, get=get, exceptions=requests.exceptions))
    monkeypatch.setattr(cig, "time", SimpleNamespace(time=time.time, sleep=lambda s: None))
    gen = cig.ComfyUIImageGenerator(comfy_url="http://comfy.test")
    stop = threading.Event()
    stop.set()
    with stop_scope(stop.is_set), pytest.raises(RenderStopped):
        gen._wait("ours")
    assert posts == [("queue", {"delete": ["ours"]}), ("interrupt", {"prompt_id": "ours"})]
    assert [e[1] for e in running] == ["someone-elses"]


# ── a batch ────────────────────────────────────────────────────────────────

class _Progress:
    def __init__(self):
        self.ended = []

    def create_process(self, **kw):
        return kw["process_id"]

    def update_process(self, **kw):
        pass

    def complete_process(self, **kw):
        self.ended.append("complete")

    def error_process(self, **kw):
        self.ended.append("error")

    def cancel_process(self, **kw):
        self.ended.append("cancelled")


@pytest.fixture
def batch(tmp_path, monkeypatch):
    """The real batch loop over pictures the test draws. Returns start(prompts, draw)."""
    import backend.services.output_registration as registration
    registered = []
    monkeypatch.setattr(registration, "ensure_folder_for_dir", lambda *a, **k: None)
    monkeypatch.setattr(registration, "register_file", lambda **kw: registered.append(kw["physical_path"]))
    monkeypatch.setattr(offline, "post_process_refusal", lambda *a: None)
    import backend.services.media_director as director
    monkeypatch.setattr(director, "verbatim_prompts_enabled", lambda: True)

    def start(prompts, draw):
        gen = big.BatchImageGenerator.__new__(big.BatchImageGenerator)
        gen.batch_lock = threading.Lock()
        gen.active_batches, gen.cancel_events, gen.executors, gen.queue_order = {}, {}, {}, []
        gen.progress_system, gen.image_generator = _Progress(), None
        gen.refusal_before_start = lambda prompts: None
        gen._kept_model_for_batch = lambda request: None
        gen._keep_or_cleanup_gpu_memory = lambda status: None
        (tmp_path / "images").mkdir(exist_ok=True)

        def picture(batch_id, prompt, output_dir, status):
            result = big.BatchImageResult(prompt_id=prompt.id, success=True,
                                          image_path=str(output_dir / "images" / f"{prompt.id}.png"))
            try:
                draw(prompt)
            except RenderStopped as e:
                return big.BatchImageResult(prompt_id=prompt.id, success=False, error=str(e))
            (output_dir / "images" / f"{prompt.id}.png").write_bytes(b"png")
            return result

        gen._generate_single_image = picture
        request = big.BatchImageRequest(
            batch_id="b1", output_dir=str(tmp_path), max_workers=1,
            prompts=[big.BatchPrompt(id=p, prompt=p) for p in prompts])
        status = big.BatchGenerationStatus(
            batch_id="b1", status="queued", total_images=len(prompts), completed_images=0,
            failed_images=0, output_dir=str(tmp_path))
        gen.active_batches["b1"] = status
        gen.cancel_events["b1"] = threading.Event()

        def work():
            from flask import Flask
            with Flask(__name__).app_context():
                gen._run_batch_job(request, status, tmp_path)

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        return gen, status, thread, registered

    return start


def _render(seconds=20.0):
    """A picture of many short steps that looks for a stop the way the engines do."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        grp.raise_if_stopped(None, "at a step")
        time.sleep(0.02)


def test_stop_ends_the_picture_being_rendered_and_keeps_the_finished_ones(batch, tmp_path):
    rendering = threading.Event()
    drawn = []

    def draw(prompt):
        drawn.append(prompt.id)
        if prompt.id == "two":
            rendering.set()
            _render()

    gen, status, thread, registered = batch(["one", "two", "three"], draw)
    assert rendering.wait(10)
    asked = time.monotonic()
    assert gen.cancel_batch("b1")
    thread.join(10)
    assert not thread.is_alive() and time.monotonic() - asked < 5

    assert drawn == ["one", "two"]
    assert status.status == "cancelled"
    assert (status.completed_images, status.failed_images) == (1, 0)
    assert status.error == "Cancelled by user"
    assert [r.prompt_id for r in status.results] == ["one"]
    assert [p.rsplit("/", 1)[-1] for p in registered] == ["one.png"]
    assert gen.progress_system.ended == ["cancelled"]
    saved = json.loads((tmp_path / "batch_metadata.json").read_text())
    assert (saved["status"], saved["completed_images"], saved["failed_images"]) == ("cancelled", 1, 0)


def test_a_picture_that_finishes_as_stop_is_pressed_is_kept(batch):
    rendering, finish = threading.Event(), threading.Event()

    def draw(prompt):
        rendering.set()
        finish.wait(10)

    gen, status, thread, _ = batch(["one", "two"], draw)
    assert rendering.wait(10)
    assert gen.cancel_batch("b1")
    finish.set()
    thread.join(10)
    assert status.status == "cancelled"
    assert [r.prompt_id for r in status.results] == ["one"]
    assert (status.completed_images, status.failed_images) == (1, 0)


# ── a tool job (edits, animations) ─────────────────────────────────────────

def test_a_tool_job_is_stopped_mid_render_and_says_so():
    from backend.tools.image_tools import GenerationStatusTool
    rendering = threading.Event()

    def work():
        rendering.set()
        _render()

    job_id = tool_jobs.submit("edit_image", work, for_mcp=False)["job_id"]
    assert rendering.wait(5)
    assert tool_jobs.request_stop(job_id)
    snapshot = tool_jobs.wait(job_id, 10)
    assert snapshot["result"]["metadata"] == {"stopped": True}
    info = GenerationStatusTool._tool_job_info(snapshot)
    assert info["status"] == "stopped" and info["failure"] is None
    assert not tool_jobs.request_stop(job_id)
