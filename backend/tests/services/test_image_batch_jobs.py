"""Image batches and live editor renders on the unified /api/jobs surface."""
from datetime import datetime

import backend.services.batch_image_generator as big
from backend.api import unified_jobs_resource_api as api
from backend.services.job_cancel import cancel_job
from backend.services.job_registry import adapt_image_batch, adapt_video_render, get_job
from backend.services.job_types import JobKind, JobStatus


def _row(**over):
    row = {
        "batch_id": "batch_1",
        "status": "running",
        "total_images": 4,
        "completed_images": 1,
        "failed_images": 1,
        "display_name": "Posters",
        "error": None,
        "kind": "image",
        "start_time": datetime(2026, 11, 20, 12, 0, 0).isoformat(),
        "end_time": None,
    }
    row.update(over)
    return row


def test_running_image_batch_is_cancellable_with_progress():
    job = adapt_image_batch(_row())
    assert job.id == "image_batch:batch_1"
    assert job.kind == JobKind.IMAGE_BATCH
    assert job.status == JobStatus.RUNNING
    assert job.cancellable is True
    assert job.progress == 50.0
    assert job.label == "Images: Posters"
    assert job.finished_at is None


def test_finished_infographic_batch_keeps_its_end_time_and_error():
    job = adapt_image_batch(_row(status="failed", kind="infographic", error="out of memory",
                                 end_time=datetime(2026, 11, 20, 12, 5, 0).isoformat()))
    assert job.status == JobStatus.FAILED
    assert job.cancellable is False
    assert job.label == "Infographic: Posters"
    assert job.finished_at == datetime(2026, 11, 20, 12, 5, 0).astimezone()
    assert job.error_message == "out of memory"


def test_image_batch_cancel_and_lookup_go_to_the_image_generator(monkeypatch):
    calls = []

    class _FakeGen:
        def cancel_batch(self, batch_id):
            calls.append(("cancel", batch_id))
            return True

        def find_batch_status(self, batch_id):
            calls.append(("find", batch_id))
            return None

        def list_batches_for_jobs(self, *, limit):
            calls.append(("list", limit))
            return [_row(), _row(batch_id="batch_2", status="completed")]

    monkeypatch.setattr(big, "get_batch_image_generator", lambda: _FakeGen())

    assert cancel_job(JobKind.IMAGE_BATCH, "batch_1") is True
    assert get_job(JobKind.IMAGE_BATCH, "batch_9") is None
    jobs = list(api._collect_image_batch(since=None, limit=5))
    assert [job.native_id for job in jobs] == ["batch_1", "batch_2"]
    assert calls == [("cancel", "batch_1"), ("find", "batch_9"), ("list", 5)]


def test_editor_render_is_listed_once_under_its_own_kind(monkeypatch):
    events = {
        "render_1": {"process_type": "video_render", "status": "processing", "progress": "30",
                     "message": "Exporting timeline"},
        "index_1": {"process_type": "indexing", "status": "processing", "progress": 10, "message": "Indexing"},
    }

    class _FakeProgress:
        def get_active_processes(self):
            return events

    import backend.utils.unified_progress_system as ups
    monkeypatch.setattr(ups, "get_unified_progress", lambda: _FakeProgress())

    renders = list(api._collect_video_render(since=None, limit=10))
    generic = list(api._collect_unified_progress(since=None, limit=10))
    assert [job.id for job in renders] == ["video_render:render_1"]
    assert renders[0].progress == 30.0
    assert renders[0].cancellable is False
    assert [job.native_id for job in generic] == ["index_1"]


def test_adapt_video_render_tolerates_a_bad_progress_value():
    job = adapt_video_render({"process_id": "r", "status": "processing", "progress": "n/a"})
    assert job.progress is None
    assert job.label == "Render"


def test_a_copied_batch_folder_is_not_a_second_batch(tmp_path):
    """A folder copied while its batch ran keeps "running" for good; the folder written last is the batch."""
    import json
    import os
    import threading

    def folder(path, status, written):
        path.mkdir(parents=True)
        (path / "batch_metadata.json").write_text(json.dumps({
            "batch_id": "InfographicBatch_1", "status": status, "total_images": 3,
            "completed_images": 3 if status == "completed" else 1, "start_time": "2026-12-25T15:44:59"}))
        os.utime(path / "batch_metadata.json", (written, written))

    folder(tmp_path / "test" / "InfographicBatch_1", "running", 1000)
    folder(tmp_path / "InfographicBatch_1", "completed", 2000)
    generator = big.BatchImageGenerator.__new__(big.BatchImageGenerator)
    generator.base_output_dir, generator.active_batches, generator.batch_lock = tmp_path, {}, threading.Lock()
    rows = generator.list_batches_for_jobs()
    assert [(row["batch_id"], row["status"], row["completed_images"]) for row in rows] == [("InfographicBatch_1", "completed", 3)]
    # Whichever folder holds the later record wins, wherever it sits.
    os.utime(tmp_path / "test" / "InfographicBatch_1" / "batch_metadata.json", (3000, 3000))
    assert [row["status"] for row in generator.list_batches_for_jobs()] == ["running"]
