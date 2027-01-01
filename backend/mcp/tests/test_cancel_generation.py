"""cancel_generation: each id goes to the cancel route the Studio uses, and the
answer says what happened. The last tests go over real HTTP to the real routes,
with the job itself stubbed."""

import threading

import pytest
from flask import Flask
from werkzeug.serving import make_server

from backend.tools import image_tools
from backend.utils.backend_http import BackendError, BackendResponse


class _Backend:
    """Answers request_json from a {(method, path): (status, body)} table; 404 otherwise."""

    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def __call__(self, method, path, **_kwargs):
        self.calls.append((method, path))
        status, body = self.answers.get((method, path), (404, {"error": "not found"}))
        if status >= 400:
            kind = "plugin_offline" if status == 503 else "http"
            raise BackendError(kind, f"HTTP {status}", status=status, body=body)
        return BackendResponse(status=status, body=body, data=body.get("data", body))


@pytest.fixture
def backend(monkeypatch):
    def install(answers):
        fake = _Backend(answers)
        monkeypatch.setattr("backend.utils.backend_http.request_json", fake)
        return fake
    return install


def _cancel(batch_id):
    return image_tools.CancelGenerationTool().execute(batch_id=batch_id)


@pytest.mark.parametrize("batch_id,path,word", [
    ("ImageBatch_11-23-2026_210000_001", "/api/batch-image/cancel/ImageBatch_11-23-2026_210000_001", "image batch"),
    ("bulk_gen_1790556697_3fa2c1", "/api/jobs/unified:bulk_gen_1790556697_3fa2c1/cancel", "bulk CSV job"),
    ("c" * 32, f"/api/audio-foundry/jobs/{'c' * 32}/cancel", "audio job"),
    ("abcdef012345", "/api/video-style/abcdef012345/cancel", "style analysis"),
    ("music_video:12", "/api/music-video/12/cancel", "music video"),
])
def test_each_id_reaches_its_own_cancel_route(backend, batch_id, path, word):
    fake = backend({("POST", path): (200, {"cancelled": True})})
    result = _cancel(batch_id)
    assert result.success, result.error
    assert fake.calls == [("POST", path)]
    assert result.output.startswith(f"Cancelled {word} {batch_id}")


def test_an_unprefixed_batch_is_tried_as_video_after_the_image_route_does_not_know_it(backend):
    fake = backend({("POST", "/api/batch-video/batch/upload_1/cancel"): (200, {"success": True})})
    result = _cancel("upload_1")
    assert result.success and "video batch" in result.output
    assert [p for _m, p in fake.calls] == ["/api/batch-image/cancel/upload_1",
                                           "/api/batch-video/batch/upload_1/cancel"]


def test_a_video_batch_goes_straight_to_the_video_route(backend):
    fake = backend({("POST", "/api/batch-video/batch/VideoBatch_001/cancel"): (200, {"success": True})})
    assert _cancel("VideoBatch_001").success
    assert [p for _m, p in fake.calls] == ["/api/batch-video/batch/VideoBatch_001/cancel"]


def test_a_stopped_image_service_does_not_block_a_video_cancel(backend):
    backend({("POST", "/api/batch-image/cancel/upload_2"): (503, {"error": "not available"}),
             ("POST", "/api/batch-video/batch/upload_2/cancel"): (200, {"success": True})})
    assert _cancel("upload_2").success


def test_a_stopped_image_service_is_reported_when_no_route_knows_the_batch(backend):
    backend({("POST", "/api/batch-image/cancel/upload_3"): (503, {"error": "not available"})})
    result = _cancel("upload_3")
    assert not result.success and result.error.startswith("Could not cancel upload_3")


def test_a_finished_or_unknown_batch_is_an_error_that_says_so(backend):
    backend({})
    result = _cancel("ImageBatch_done")
    assert not result.success and "has ended" in result.error


def test_a_music_video_past_its_last_stage_reports_the_route_reason(backend):
    backend({("POST", "/api/music-video/7/cancel"): (409, {"error": "Cannot cancel at stage 'complete'"})})
    result = _cancel("music_video:7")
    assert not result.success and "Cannot cancel at stage 'complete'" in result.error


def test_a_production_is_cancelled_through_its_own_route(backend):
    fake = backend({("POST", "/api/production/4/cancel"): (200, {"cancelled": "storyboard_gen"})})
    result = _cancel("production:4")
    assert result.success and "at storyboard gen" in result.output
    assert fake.calls == [("POST", "/api/production/4/cancel")]
    backend({("POST", "/api/production/4/cancel"): (409, {"error": "this production has ended"})})
    ended = _cancel("production:4")
    assert not ended.success and "this production has ended" in ended.error


def test_a_tool_job_is_asked_to_stop(backend):
    job = "tooljob_3fa2c1_0123456789ab"
    fake = backend({("POST", f"/api/tools/jobs/{job}/stop"): (200, {"success": True})})
    assert _cancel(job).success
    assert fake.calls == [("POST", f"/api/tools/jobs/{job}/stop")]
    backend({})
    ended = _cancel(job)
    assert not ended.success and "has ended" in ended.error


def test_a_stopped_backend_or_plugin_is_reported_not_guessed(backend):
    backend({("POST", f"/api/audio-foundry/jobs/{'d' * 32}/cancel"): (503, {"plugin_running": False})})
    result = _cancel("d" * 32)
    assert not result.success and result.error.startswith(f"Could not cancel {'d' * 32}")


def test_it_declares_a_destructive_repeatable_local_write():
    tool = image_tools.CancelGenerationTool()
    assert (tool.read_only, tool.destructive, tool.idempotent, tool.open_world) == (False, True, True, False)


def test_it_is_registered_only_in_the_mcp_process(monkeypatch):
    from backend.tools import tool_registry_init

    monkeypatch.setattr(tool_registry_init, "register_tool", lambda tool: None)
    monkeypatch.setattr(tool_registry_init, "_tool_categories", {})
    monkeypatch.delenv("GUAARDVARK_MCP_PROCESS", raising=False)
    assert "cancel_generation" not in tool_registry_init.register_image_tools()
    monkeypatch.setenv("GUAARDVARK_MCP_PROCESS", "1")
    assert "cancel_generation" in tool_registry_init.register_image_tools()


# ── over real HTTP, real routes, stubbed jobs ─────────────────────────────────

@pytest.fixture
def live_backend(monkeypatch, tmp_path):
    """The real cancel blueprints served on a free loopback port."""
    from backend.api import batch_video_generation_api, unified_jobs_resource_api, video_style_api

    monkeypatch.setattr("backend.config.OUTPUT_DIR", str(tmp_path))
    app = Flask(__name__)
    app.register_blueprint(video_style_api.bp)
    app.register_blueprint(batch_video_generation_api.batch_video_bp)
    app.register_blueprint(unified_jobs_resource_api.unified_jobs_resource_bp)
    server = make_server("127.0.0.1", 0, app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("GUAARDVARK_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.delenv("GUAARDVARK_API_KEY", raising=False)
    yield batch_video_generation_api
    server.shutdown()
    thread.join(timeout=5)


def test_a_running_style_analysis_is_cancelled_through_its_route(live_backend, tmp_path):
    from backend.services.video_style import jobs

    job = jobs.new_job(tmp_path / "clip.mp4", name="clip")
    jobs.update(job["id"], status="running", stage="shots")

    result = _cancel(job["id"])
    assert result.success, result.error
    assert jobs.load_job(job["id"])["status"] == "cancelled"
    assert (tmp_path / "video_style" / job["id"] / "cancel").is_file()

    again = _cancel(job["id"])
    assert not again.success and "may have finished" in again.error


def test_a_video_batch_is_cancelled_through_its_route(live_backend, monkeypatch):
    class Generator:
        def __init__(self):
            self.cancelled = []

        def cancel_batch(self, batch_id):
            self.cancelled.append(batch_id)
            return batch_id == "VideoBatch_11-23-2026_001"

    generator = Generator()
    monkeypatch.setattr(live_backend, "get_batch_video_generator", lambda: generator)

    result = _cancel("VideoBatch_11-23-2026_001")
    assert result.success, result.error
    assert generator.cancelled == ["VideoBatch_11-23-2026_001"]

    unknown = _cancel("VideoBatch_none")
    assert not unknown.success and "has ended" in unknown.error


class _QuietSocket:
    def emit(self, *_args, **_kwargs):
        pass


def test_a_bulk_job_is_cancelled_once_and_an_ended_or_unknown_one_is_not(live_backend, monkeypatch):
    from backend.utils import unified_progress_system as progress

    ups = progress.UnifiedProgressSystem()
    ups._socketio = _QuietSocket()
    monkeypatch.setattr(progress, "get_unified_progress", lambda: ups)
    ups.create_process(progress.ProcessType.CSV_PROCESSING, "bulk", process_id="bulk_gen_1_run")
    ups.create_process(progress.ProcessType.CSV_PROCESSING, "bulk", process_id="bulk_gen_2_done")
    ups.complete_process("bulk_gen_2_done", "done")

    result = _cancel("bulk_gen_1_run")
    assert result.success, result.error
    assert ups.get_process("bulk_gen_1_run").status is progress.ProcessStatus.CANCELLED

    for ended in ("bulk_gen_1_run", "bulk_gen_2_done", "bulk_gen_nope"):
        refused = _cancel(ended)
        assert not refused.success and "has ended or the id is wrong" in refused.error, ended
    assert ups.get_process("bulk_gen_2_done").status is progress.ProcessStatus.COMPLETE
