"""Batch Video API lifecycle: generate → status (stage fields) → cancel → retry."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional
from unittest.mock import MagicMock

import pytest

try:
    from flask import Flask
    from backend.api.batch_video_generation_api import batch_video_bp
    from backend.services.batch_video_generator import (
        BatchVideoResult,
        BatchVideoStatus,
    )
except Exception:
    pytest.skip("Backend modules not available", allow_module_level=True)


@pytest.fixture(autouse=True)
def _a_machine_with_a_card(monkeypatch):
    """These models are asked for on a machine that has a graphics card, whatever runs the tests."""
    from backend.services import video_model_registry
    monkeypatch.setattr(video_model_registry, "_no_gpu_hardware", lambda: False)


@dataclass
class _FakeStatus:
    batch_id: str
    status: str = "queued"
    total_videos: int = 1
    completed_videos: int = 0
    failed_videos: int = 0
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    results: List[BatchVideoResult] = field(default_factory=list)
    error: Optional[str] = None
    output_dir: Optional[str] = None
    metadata: Dict = field(default_factory=dict)
    retry_data: Optional[Dict] = None
    stage: str = "queued"
    current_item: Optional[str] = None
    progress_pct: Optional[int] = 0


class _FakeGenerator:
    def __init__(self):
        self.service_available = True
        self._batches: Dict[str, _FakeStatus] = {}
        self._cancelled = set()
        self._queue: List[str] = []

    def start_batch_from_prompts(self, prompts, **params):
        batch_id = params.get("batch_id") or f"VideoBatch_test_{len(self._batches) + 1:03d}"
        st = _FakeStatus(
            batch_id=batch_id,
            status="queued",
            total_videos=len(prompts),
            metadata=dict(params.get("metadata") or {}),
            stage="queued",
            progress_pct=0,
            retry_data={
                "mode": "text",
                "prompts": list(prompts),
                "params": {
                    "model": params.get("model"),
                    "duration_frames": params.get("duration_frames"),
                    "ui_config": params.get("ui_config"),
                },
            },
        )
        self._batches[batch_id] = st
        self._queue.append(batch_id)
        return st

    def start_batch_from_images(self, image_paths, **params):
        batch_id = params.get("batch_id") or f"VideoBatch_img_{len(self._batches) + 1:03d}"
        st = _FakeStatus(
            batch_id=batch_id,
            status="queued",
            total_videos=len(image_paths),
            stage="queued",
            progress_pct=0,
            retry_data={
                "mode": "image",
                "image_paths": list(image_paths),
                "prompt": params.get("prompt", ""),
                "params": {"model": params.get("model")},
            },
        )
        self._batches[batch_id] = st
        self._queue.append(batch_id)
        return st

    def get_batch_status(self, batch_id: str):
        return self._batches.get(batch_id)

    def cancel_batch(self, batch_id: str) -> bool:
        st = self._batches.get(batch_id)
        if not st:
            return False
        st.status = "cancelled"
        st.stage = "done"
        st.error = "Cancelled by user"
        st.end_time = datetime.now()
        self._cancelled.add(batch_id)
        return True

    def list_queue(self):
        out = []
        for i, bid in enumerate(self._queue, start=1):
            st = self._batches[bid]
            out.append({
                "position": i,
                "batch_id": bid,
                "status": st.status,
                "stage": st.stage,
                "progress_pct": st.progress_pct,
                "total_videos": st.total_videos,
                "completed_videos": st.completed_videos,
                "failed_videos": st.failed_videos,
            })
        return out

    def list_batches(self):
        return [
            {
                "batch_id": st.batch_id,
                "status": st.status,
                "stage": st.stage,
                "progress_pct": st.progress_pct,
                "total_videos": st.total_videos,
                "completed_videos": st.completed_videos,
                "failed_videos": st.failed_videos,
            }
            for st in self._batches.values()
        ]


@pytest.fixture
def fake_gen(monkeypatch):
    gen = _FakeGenerator()
    monkeypatch.setattr(
        "backend.api.batch_video_generation_api.get_batch_video_generator",
        lambda: gen,
    )
    monkeypatch.setattr(
        "backend.api.batch_video_generation_api.prepare_video_model",
        lambda model_id, **_kw: (True, ""),
    )
    monkeypatch.setattr(
        "backend.services.video_model_registry.preflight_video_model",
        lambda model_id: (True, ""),
    )
    monkeypatch.setattr(
        "backend.api.batch_video_generation_api._gpu_queue_hint",
        lambda: {"gpu_busy": False, "owner": None, "message": None},
    )
    return gen


@pytest.fixture
def client(fake_gen):
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(batch_video_bp)
    return app.test_client()


def test_generate_text_omitted_model_uses_resolver(client, fake_gen, monkeypatch):
    from backend.api import batch_video_generation_api as api
    monkeypatch.setattr(api, "resolve_active_video_model", lambda role, explicit=None, surface=None, comfyui_down_ok=False: ("wan22-5b", None))
    captured = {}
    orig = fake_gen.start_batch_from_prompts

    def _start(prompts, **params):
        captured.update(params)
        return orig(prompts, **params)

    fake_gen.start_batch_from_prompts = _start
    resp = client.post("/api/batch-video/generate/text", json={"prompts": ["a red cube"]})
    assert resp.status_code == 200
    assert captured.get("model") == "wan22-5b"
    assert captured.get("fps") == 24
    assert captured.get("num_inference_steps") >= 20
    assert captured.get("width", 0) * captured.get("height", 0) > 512 * 512


def test_generate_text_returns_queued_with_stage(client, fake_gen):
    resp = client.post(
        "/api/batch-video/generate/text",
        json={"prompts": ["a cat walks across a kitchen"], "model": "wan22-5b"},
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["success"] is True
    assert body["data"]["status"] == "queued"
    assert body["data"]["stage"] == "queued"
    assert body["data"]["batch_id"]
    assert "gpu" in body["data"]


def test_status_includes_stage_fields(client, fake_gen):
    create = client.post(
        "/api/batch-video/generate/text",
        json={"prompts": ["ocean waves at dusk"], "model": "wan22-5b"},
    )
    batch_id = create.get_json()["data"]["batch_id"]
    st = fake_gen._batches[batch_id]
    st.status = "running"
    st.stage = "generate"
    st.current_item = "item-1"
    st.progress_pct = 42
    st.completed_videos = 0

    resp = client.get(f"/api/batch-video/status/{batch_id}")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["stage"] == "generate"
    assert data["current_item"] == "item-1"
    assert data["progress_pct"] == 42
    assert data["status"] == "running"


def test_status_counts_finished_clips_that_were_flagged(client, fake_gen):
    create = client.post(
        "/api/batch-video/generate/text",
        json={"prompts": ["a", "b"], "model": "wan22-5b"},
    )
    batch_id = create.get_json()["data"]["batch_id"]
    st = fake_gen._batches[batch_id]
    washed = {"flagged": True, "flags": [{"code": "washed_out", "message": "washed out"}]}
    st.results = [
        BatchVideoResult(item_id="1", success=True, video_path="1/videos/a.mp4", metadata={"quality": washed}),
        BatchVideoResult(item_id="2", success=True, video_path="2/videos/b.mp4",
                         metadata={"quality": {"flagged": False, "flags": []}}),
    ]
    data = client.get(f"/api/batch-video/status/{batch_id}").get_json()["data"]
    assert data["flagged_videos"] == 1
    assert data["results"][0]["metadata"]["quality"]["flags"][0]["code"] == "washed_out"


def test_cancel_batch_lifecycle(client, fake_gen):
    create = client.post(
        "/api/batch-video/generate/text",
        json={"prompts": ["cancel me"], "model": "wan22-5b"},
    )
    batch_id = create.get_json()["data"]["batch_id"]

    # Wire cancel endpoint to fake generator
    # The real cancel route calls generator.cancel_batch
    resp = client.post(f"/api/batch-video/batch/{batch_id}/cancel")
    assert resp.status_code == 200
    assert fake_gen._batches[batch_id].status == "cancelled"
    assert fake_gen._batches[batch_id].stage == "done"


def test_retry_creates_new_batch(client, fake_gen):
    create = client.post(
        "/api/batch-video/generate/text",
        json={"prompts": ["retry me"], "model": "wan22-5b", "high_consistency": True},
    )
    batch_id = create.get_json()["data"]["batch_id"]
    st = fake_gen._batches[batch_id]
    st.status = "error"
    st.error = "boom"
    st.stage = "done"

    original = fake_gen.start_batch_from_prompts

    def retry_start(prompts, **params):
        params = dict(params)
        params.pop("batch_id", None)
        return original(prompts, **params)

    fake_gen.start_batch_from_prompts = retry_start

    resp = client.post(f"/api/batch-video/retry/{batch_id}")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body.get("success") is True
    new_id = body["data"]["batch_id"]
    assert new_id != batch_id
    assert new_id in fake_gen._batches
    assert body["data"]["retried_from"] == batch_id


def test_preflight_failure_blocks_enqueue(client, monkeypatch, fake_gen):
    monkeypatch.setattr(
        "backend.api.batch_video_generation_api.prepare_video_model",
        lambda model_id, **_kw: (False, "Wan requires ComfyUI. Start the ComfyUI plugin, then retry."),
    )
    resp = client.post(
        "/api/batch-video/generate/text",
        json={"prompts": ["should not queue"], "model": "wan22-5b"},
    )
    assert resp.status_code == 400
    body = resp.get_json()
    assert body["success"] is False
    err = body.get("error") or body.get("message") or ""
    if isinstance(err, dict):
        err = err.get("message") or str(err)
    assert "ComfyUI" in err


def test_adapt_video_gen_prefers_progress_pct_and_stage():
    from backend.services.job_registry import adapt_video_gen
    from backend.services.job_types import JobStatus

    job = adapt_video_gen({
        "batch_id": "VideoBatch_stage_001",
        "status": "running",
        "stage": "gpu_wait",
        "progress_pct": 2,
        "total_videos": 4,
        "completed_videos": 0,
        "failed_videos": 0,
        "metadata": {"display_name": "wait test"},
        "is_running": True,
    })
    assert job.status == JobStatus.RUNNING
    assert job.progress == 2.0
    assert job.metadata.get("stage") == "gpu_wait"
    assert "[gpu_wait]" in job.label


def test_attach_quality_metrics_fail_open(tmp_path):
    from backend.services.batch_video_generator import BatchVideoGenerator, BatchVideoResult

    # Minimal instance without starting the queue worker thread.
    gen = object.__new__(BatchVideoGenerator)
    br = BatchVideoResult(item_id="x", success=True, video_path=str(tmp_path / "missing.mp4"))
    gen._attach_quality_metrics(
        br,
        video_path=str(tmp_path / "missing.mp4"),
        keyframe_path=None,
        cinematic=True,
        high_consistency=True,
    )
    assert "quality" in br.metadata
    # The checkers fail open (nothing raises), but a clip that is not on disk is
    # the one thing a finished item must not be: it is flagged, not passed.
    assert br.metadata["quality"]["flagged"] is True
    assert [f["code"] for f in br.metadata["quality"]["flags"]] == ["unreadable"]


def _lip_sync_render(tmp_path, monkeypatch, sent):
    """The render request a lip-sync clip makes from what the page sent."""
    import shutil
    import subprocess
    from types import SimpleNamespace

    from backend.api import batch_video_generation_api as api
    from backend.services import comfyui_video_generator, film_talking_shots
    from backend.services.batch_video_generator import BatchVideoGenerator, BatchVideoItem, BatchVideoRequest

    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    voice = tmp_path / "voice.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", str(voice)], check=True)
    params = api._render_params(api._lip_sync_fields({"prompt": "she sings", **sent}), film_talking_shots.TALKING_MODEL)
    asked = []

    def render(request):
        asked.append(request)
        return SimpleNamespace(success=False, video_path=None, error="stopped here", error_kind=None)

    monkeypatch.setattr(comfyui_video_generator, "get_video_generator", lambda: SimpleNamespace(generate_video=render))
    monkeypatch.setattr("backend.services.video_model_registry.speed_profile_for",
                        lambda model, name: {"id": name, "lora_installed": True})
    item = BatchVideoItem(id="item0001", prompt="she sings", image_path=str(tmp_path / "still.png"),
                          guides=[{"kind": "audio", "path": str(voice), "frame_idx": 0}])
    request = BatchVideoRequest(batch_id="b", items=[item], output_dir=str(tmp_path), seed=7,
                                num_inference_steps=params["num_inference_steps"],
                                speed_profile=params["speed_profile"], metadata=params["metadata"])
    with pytest.raises(RuntimeError, match="stopped here"):
        object.__new__(BatchVideoGenerator)._render_lip_sync_item(item, request, {}, tmp_path, None)
    return asked[0]


@pytest.mark.parametrize("sent, speed, steps", [
    ({}, "lightx2v-4", None),
    ({"speed_profile": "lightx2v-4"}, "lightx2v-4", None),
    ({"speed_profile": "standard"}, "standard", None),
    ({"speed_profile": "standard", "num_inference_steps": 25, "steps_explicit": True}, "standard", 25),
    ({"num_inference_steps": 25, "steps_explicit": True}, "standard", 25),
    # A count a preset chose is for the model on the page, not the talking one.
    ({"num_inference_steps": 25}, "lightx2v-4", None),
])
def test_a_lip_sync_clip_renders_at_the_speed_and_steps_picked(tmp_path, monkeypatch, sent, speed, steps):
    req = _lip_sync_render(tmp_path, monkeypatch, sent)
    assert req.speed_profile == speed
    assert bool(req.metadata.get("steps_explicit")) is (steps is not None)
    assert req.num_inference_steps == (steps or 20)


def _lip_sync_batch(tmp_path, steps=4, **made):
    from types import SimpleNamespace

    from backend.services.batch_video_generator import BatchVideoGenerator, BatchVideoResult
    from backend.services.film_talking_shots import TALKING_MODEL

    result = BatchVideoResult(item_id="item1", success=True, video_path="item1/videos/a.mp4",
                              metadata={"seed": 77, "steps": steps, "take_frames": 77, **made})
    status = SimpleNamespace(results=[result], output_dir=str(tmp_path), retry_data={
        "mode": "image", "image_paths": ["still.png"], "item_ids": ["item1"], "prompt": "she speaks",
        "params": {"model": TALKING_MODEL, "speed_profile": "lightx2v-4", "num_inference_steps": 20, "seed": None,
                   "guides": [[{"kind": "audio", "path": "voice.wav"}]],
                   "metadata": {"lip_sync": True, "lip_sync_check": True},
                   "ui_config": {"lipSync": True, "lipSyncProfile": "", "advancedParams": {"seed": "", "adapters": []}}}})
    gen = object.__new__(BatchVideoGenerator)
    started = []
    gen._find_result = lambda batch_id, item_id: (status, result)
    gen.start_batch_from_images = lambda **kw: started.append(kw) or SimpleNamespace(batch_id="new", status="queued")
    return gen, status, started


def test_a_quick_lip_sync_clip_renders_in_full_on_its_own_seed(tmp_path):
    gen, status, started = _lip_sync_batch(tmp_path)
    assert gen.better_renders(status.retry_data["params"], status.results[0]) == ["full", "cinema"]
    assert gen.rerender_item("b", "item1", better="full").batch_id == "new"
    [sent] = started
    assert (sent["seed"], sent["speed_profile"], sent["num_inference_steps"]) == (77, "standard", 25)
    assert sent["image_paths"] == ["still.png"] and sent["guides"] == [[{"kind": "audio", "path": "voice.wav"}]]
    # The lip check stays on for the timing, on this seed and length only.
    assert sent["metadata"] == {"lip_sync": True, "lip_sync_check": True, "steps_explicit": True,
                                "lip_sync_one_take": {"frames": 77},
                                "rerender_of": {"batch_id": "b", "item_id": "item1"}}
    panel = sent["ui_config"]
    assert (panel["lipSyncProfile"], panel["lipSyncSteps"], panel["advancedParams"]["seed"]) == ("standard", "25", "77")
    # The quick clip keeps its settings and is not marked as replaced.
    assert status.retry_data["params"]["speed_profile"] == "lightx2v-4"
    assert not status.results[0].review


def test_a_quick_clip_made_into_cinema_renders_in_full_first(tmp_path):
    gen, _, started = _lip_sync_batch(tmp_path)
    gen.rerender_item("b", "item1", better="cinema")
    [sent] = started
    assert (sent["speed_profile"], sent["num_inference_steps"], sent["seed"]) == ("standard", 25, 77)
    assert sent["metadata"]["lip_sync_cinema"] is True and "lip_sync_take" not in sent["metadata"]
    assert sent["ui_config"]["lipSyncProfile"] == "cinema"


def test_a_full_clip_made_into_cinema_is_drawn_larger_as_it_is(tmp_path):
    gen, status, started = _lip_sync_batch(tmp_path, steps=25)
    assert gen.better_renders(status.retry_data["params"], status.results[0]) == ["cinema"]
    gen.rerender_item("b", "item1", better="cinema")
    [sent] = started
    assert sent["metadata"]["lip_sync_take"] == str(tmp_path / "item1/videos/a.mp4")
    assert sent["metadata"]["lip_sync_cinema"] is True and sent["seed"] == 77


def test_a_clip_from_before_steps_were_filed_is_read_from_its_settings(tmp_path):
    gen, status, _ = _lip_sync_batch(tmp_path, steps=None)
    params = status.retry_data["params"]
    assert gen.better_renders(params, status.results[0]) == ["full", "cinema"]
    params.update(speed_profile="standard", num_inference_steps=25, metadata={"lip_sync": True, "steps_explicit": True})
    assert gen.better_renders(params, status.results[0]) == ["cinema"]


@pytest.mark.parametrize("change", ["not lip sync", "already cinema"])
def test_a_clip_without_a_better_render_is_refused(tmp_path, change):
    gen, status, started = _lip_sync_batch(tmp_path)
    if change == "not lip sync":
        status.retry_data["params"]["metadata"] = {}
    else:
        status.results[0].metadata["cinema"] = {"width": 1280, "height": 720}
    with pytest.raises(ValueError, match="no such better render"):
        gen.rerender_item("b", "item1", better="cinema")
    assert not started


@pytest.mark.parametrize("picked, steps", [
    ({}, 4), ({"speed_profile": "standard"}, 20), ({"speed_profile": "standard", "steps": 25}, 25), ({"steps": 30}, 30)])
def test_a_talking_clip_knows_the_steps_it_renders_with(monkeypatch, picked, steps):
    from backend.services import film_talking_shots, video_model_registry

    monkeypatch.setattr(video_model_registry, "is_model_installed", lambda model: True)
    assert film_talking_shots.TalkingShotGenerator({}, **picked).render_steps() == steps


@pytest.mark.parametrize("frames, runs", [
    (49, [(0, 49)]), (61, [(0, 61)]), (65, [(0, 37), (28, 37)]), (73, [(0, 41), (32, 41)]),
    (113, [(0, 61), (52, 61)]), (157, [(0, 61), (48, 61), (96, 61)])])
def test_a_long_take_is_drawn_again_in_runs_that_overlap(frames, runs):
    from backend.services.film_talking_shots import redraw_runs

    assert redraw_runs(frames, 61, 9) == runs


def _clip(path, frames, size, rate=48):
    import subprocess

    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                    f"testsrc2=s={size}:r={rate}", "-frames:v", str(frames), "-c:v", "ffv1", str(path)], check=True)
    return str(path)


def _frame_count(path):
    import cv2

    reader = cv2.VideoCapture(str(path))
    return (int(reader.get(cv2.CAP_PROP_FRAME_COUNT)), int(reader.get(cv2.CAP_PROP_FRAME_WIDTH)),
            int(reader.get(cv2.CAP_PROP_FRAME_HEIGHT)))


@pytest.mark.parametrize("shown, runs", [(157, 1), (145, 1), (240, 2)])
def test_a_finished_clip_is_drawn_larger_at_its_own_length(tmp_path, monkeypatch, shown, runs):
    import shutil
    import subprocess
    from types import SimpleNamespace

    from backend.services import comfyui_video_generator, film_talking_shots, lip_sync_score

    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    from PIL import Image
    Image.new("RGB", (1344, 768), "teal").save(tmp_path / "still.png")
    voice = tmp_path / "voice.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=d=2", str(voice)], check=True)
    asked = []

    def render(request):
        asked.append(request)
        out = _clip(tmp_path / f"run{len(asked)}.mkv", (request.duration_frames - 1) * 3 + 1, "1280x720")
        return SimpleNamespace(success=True, video_path=out, error=None, error_kind=None)

    monkeypatch.setattr(comfyui_video_generator, "get_video_generator", lambda: SimpleNamespace(generate_video=render))
    monkeypatch.setattr(comfyui_video_generator, "resolve_generated_video_path", lambda result, folder: result.video_path)
    monkeypatch.setattr(lip_sync_score, "measure", lambda *a, **k: None)
    generator = film_talking_shots.TalkingShotGenerator({})
    out = generator.redraw_clip(_clip(tmp_path / "take.mkv", shown, "832x480"), image_path=str(tmp_path / "still.png"),
                                prompt="she speaks", voice_path=str(voice), output_path=str(tmp_path / "out.mp4"),
                                seed=5, work_dir=str(tmp_path / "work"))
    assert _frame_count(out) == (shown, 1280, 720)
    assert len(asked) == runs
    for request in asked:
        take = next(g for g in request.guides if g["kind"] == "take")
        voice_guide = next(g for g in request.guides if g["kind"] == "audio")
        assert (request.width, request.height, request.num_inference_steps, request.seed) == (1280, 720, 6, 5)
        assert take["every"] == 3 and take["denoise"] == 0.3
        # The voice starts where the run's first frame sits in the take.
        assert voice_guide["seek_s"] == pytest.approx(take["skip"] / 48)


def test_every_run_of_a_long_take_overlaps_and_the_last_ends_with_it():
    from backend.services.film_talking_shots import redraw_runs

    for frames in range(65, 400, 4):
        runs = redraw_runs(frames, 61, 9)
        assert runs[0][0] == 0 and sum(runs[-1]) == frames
        assert all(length <= 61 and length % 4 == 1 for _, length in runs)
        assert all(a + length - b >= 9 for (a, length), (b, _) in zip(runs, runs[1:]))


def _talking_run(tmp_path, monkeypatch, outcomes, verdict=None):
    """A talking clip whose renders end as ``outcomes`` say: None renders, else the error kind."""
    import shutil
    import subprocess
    from types import SimpleNamespace

    from PIL import Image

    from backend.services import comfyui_video_generator, film_talking_shots, lip_sync_score

    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    Image.new("RGB", (1344, 768), "teal").save(tmp_path / "still.png")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=d=2", str(tmp_path / "voice.wav")], check=True)
    asked = []

    def render(request):
        asked.append(request)
        kind = outcomes[len(asked) - 1]
        if kind:
            return SimpleNamespace(success=False, video_path=None, error="stopped", error_kind=kind)
        size = "1280x720" if any(g["kind"] == "take" for g in request.guides) else "832x480"
        out = _clip(tmp_path / f"r{len(asked)}.mkv", (request.duration_frames - 1) * 3 + 1, size)
        return SimpleNamespace(success=True, video_path=out, error=None, error_kind=None)

    monkeypatch.setattr(comfyui_video_generator, "get_video_generator", lambda: SimpleNamespace(generate_video=render))
    monkeypatch.setattr(comfyui_video_generator, "resolve_generated_video_path", lambda result, folder: result.video_path)
    monkeypatch.setattr(lip_sync_score, "measure", lambda *a, **k: verdict)
    generator = film_talking_shots.TalkingShotGenerator({"lip_sync_check": True}, speed_profile="standard", steps=25)
    monkeypatch.setattr(generator, "canvas", (832, 480))
    out = str(tmp_path / "out.mp4")
    common = dict(image_path=str(tmp_path / "still.png"), prompt="she speaks", voice_path=str(tmp_path / "voice.wav"),
                  output_path=out, duration_seconds=0.0, with_voice=True, seed=5, work_dir=str(tmp_path / "work"))
    return generator, common, asked


@pytest.mark.parametrize("kind", ["oom", "interrupted"])
def test_a_failed_larger_pass_keeps_the_full_render_and_says_why(tmp_path, monkeypatch, kind):
    generator, common, asked = _talking_run(tmp_path, monkeypatch, [None, kind])
    out = generator.talking_clip(redraw=True, **common)
    assert _frame_count(out)[1:] == (832, 480)
    assert "stopped" in generator.redraw_problems[out]
    assert [r.width for r in asked] == [832, 1280]


def test_stopping_the_larger_pass_stops_the_clip(tmp_path, monkeypatch):
    from backend.services.job_types import RenderErrorKind, failure_kind

    generator, common, _ = _talking_run(tmp_path, monkeypatch, [None, "cancelled"])
    with pytest.raises(RuntimeError) as stopped:
        generator.talking_clip(redraw=True, **common)
    assert failure_kind(stopped.value.args[0]) == RenderErrorKind.CANCELLED


def test_one_take_keeps_its_seed_and_length_and_still_moves_into_step(tmp_path, monkeypatch):
    late = {"r": 0.2, "best_r": 0.9, "offset_s": -0.25, "frames": 40, "face_frames": 40}
    weak = {**late, "best_r": 0.3}
    generator, common, asked = _talking_run(tmp_path, monkeypatch, [None], verdict=weak)
    generator.talking_clip(one_take=True, take_frames=61, **common)
    assert [(r.seed, r.duration_frames) for r in asked] == [(5, 61)]
    assert generator.rendered_frames[common["output_path"]] == 61
    whole = _frame_count(common["output_path"])[0]
    generator, common, _ = _talking_run(tmp_path, monkeypatch, [None], verdict=late)
    generator.talking_clip(one_take=True, take_frames=61, **common)
    # The voice is 0.25 s ahead of where it was cut, so a quarter second more is kept.
    assert _frame_count(common["output_path"])[0] == whole + 12


def test_a_take_guide_starts_the_sampler_and_opens_the_larger_size():
    from backend.services import video_render_limits as limits
    from backend.services.comfyui_video_generator import ComfyUIVideoGenerator
    from backend.services.film_talking_shots import TALKING_MODEL

    assert limits.redraw_canvas(TALKING_MODEL, [{"kind": "take"}]) == (1280, 720)
    assert limits.redraw_canvas(TALKING_MODEL, [{"kind": "audio"}]) is None
    assert limits.redraw_canvas("wan22-5b", [{"kind": "take"}]) is None
    graph = object.__new__(ComfyUIVideoGenerator)._create_wan22_s2v_workflow(
        "p", "n", "still.png", "voice.wav", num_frames=61, num_inference_steps=6, width=1280, height=720, seed=5,
        redraw={"filename": "take.mkv", "every": 3, "skip": 156, "denoise": 0.3})
    sampler = next(n for n in graph.values() if n["class_type"] == "KSampler")["inputs"]
    encode = graph[sampler["latent_image"][0]]
    load = graph[graph[encode["inputs"]["pixels"][0]]["inputs"]["image"][0]]
    assert sampler["denoise"] == 0.3 and encode["class_type"] == "VAEEncodeTiled"
    assert load["inputs"]["skip_first_frames"] == 156 and load["inputs"]["frame_load_cap"] == 61
