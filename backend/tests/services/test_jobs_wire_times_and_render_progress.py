"""Times in /api/jobs carry a UTC offset; a video batch's progress follows its
clip's render; a batch clip's render entry closes with its batch."""
import threading
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from backend.services import job_registry as jr
from backend.services.job_types import JobStatus, wire_time


def _has_offset(text):
    return text is not None and (text.endswith("+00:00") or text[-6] in "+-")


# ── times ────────────────────────────────────────────────────────────────────

def test_wire_time_reads_a_naive_value_as_local_and_keeps_the_instant():
    naive = datetime(2026, 12, 4, 22, 5, 24, 197781)
    text = wire_time(naive)
    assert _has_offset(text)
    assert datetime.fromisoformat(text) == naive.astimezone().replace(microsecond=197000)


def test_task_times_are_aware_and_finish_converts_updated_at_from_utc():
    created_local = datetime(2026, 11, 28, 15, 58, 51)
    updated_utc = created_local.astimezone(timezone.utc).replace(tzinfo=None, second=57)
    row = SimpleNamespace(id=1, name="t", progress=100, status="completed", created_at=created_local,
                          updated_at=updated_utc, type=None, priority=1)
    d = jr.adapt_task(row).to_dict()
    assert _has_offset(d["started_at"]) and _has_offset(d["finished_at"])
    assert d["duration_s"] == pytest.approx(6.0)


def test_training_reads_started_and_completed_as_utc():
    started_utc = datetime(2026, 12, 5, 3, 0, 0)
    row = SimpleNamespace(id=1, status="completed", progress=100, name="n", output_model_name=None,
                          pipeline_stage=None, created_at=datetime(2026, 12, 4, 21, 59, 0),
                          started_at=started_utc, completed_at=datetime(2026, 12, 5, 3, 10, 0),
                          error_message=None, job_id="j", base_model="b", current_step=1,
                          total_steps=1, celery_task_id=None, metrics_json=None)
    job = jr.adapt_training_job(row)
    assert job.started_at == started_utc.replace(tzinfo=timezone.utc)
    assert job.duration_s == 600.0


def test_experiment_created_at_is_utc():
    row = SimpleNamespace(id="e", status="keep", created_at=datetime(2026, 12, 3, 19, 11, 23))
    job = jr.adapt_experiment(row)
    assert job.started_at == datetime(2026, 12, 3, 19, 11, 23, tzinfo=timezone.utc)


def test_video_analysis_keeps_the_utc_offset_it_was_written_with():
    job = jr.adapt_video_analysis({"id": "a", "status": "complete", "stage": "done",
                                   "created_at": "2026-12-05T03:05:24+00:00",
                                   "finished_at": "2026-12-05T03:07:00+00:00"})
    assert job.started_at == datetime(2026, 12, 5, 3, 5, 24, tzinfo=timezone.utc)
    assert job.duration_s == 96.0


def test_video_gen_start_is_local_wall_time():
    job = jr.adapt_video_gen({"batch_id": "B", "status": "completed", "total_videos": 1,
                              "completed_videos": 1, "start_time": "2026-12-04T22:05:24.197781",
                              "end_time": "2026-12-04T22:07:28.957341"})
    assert job.started_at == datetime(2026, 12, 4, 22, 5, 24, 197781).astimezone()
    assert _has_offset(job.to_dict()["started_at"])


# ── progress events ──────────────────────────────────────────────────────────

def _render_event(progress=43, status="processing", **additional):
    from backend.utils.unified_progress_system import ProcessStatus, ProcessType, ProgressEvent
    first = ProgressEvent("clip-1", 0, "start", ProcessStatus.START, ProcessType.VIDEO_RENDER, additional)
    return ProgressEvent("clip-1", progress, "denoising", ProcessStatus(status), ProcessType.VIDEO_RENDER,
                         additional, started_at=first.started_at)


def test_render_start_is_the_first_event_not_the_latest():
    event = _render_event(batch_id="B")
    assert event.started_at <= event.timestamp
    from_dict = jr.adapt_video_render(event.to_dict())
    from_attrs = jr.adapt_video_render(dict(event.__dict__))
    assert from_dict.id == from_attrs.id == "video_render:clip-1"
    assert from_dict.started_at == event.started_at
    assert from_attrs.metadata["batch_id"] == "B"


def test_gpu_claim_fallback_entry_reports_no_progress():
    job = jr.adapt_video_render({"process_id": "video_render_abc", "status": "start", "progress": 0,
                                 "additional_data": {"fallback": True}})
    assert job.status == JobStatus.RUNNING
    assert job.progress is None
    assert job.metadata["fallback"] is True


def test_batch_outcome_closes_an_entry_left_open():
    job = jr.adapt_video_render({"process_id": "clip-1", "status": "processing", "progress": 99,
                                 "additional_data": {"batch_id": "B"}}, outcome="completed")
    assert job.status == JobStatus.COMPLETED and job.progress == 100.0
    assert job.metadata["closed_by"] == "video_gen:B"


# ── video_gen progress follows the clip render ───────────────────────────────

def test_running_batch_progress_includes_the_clip_render():
    row = {"batch_id": "B", "status": "running", "stage": "generate", "progress_pct": 1,
           "total_videos": 1, "completed_videos": 0, "current_item": "clip-1"}
    assert jr.adapt_video_gen(row).progress == 1.0
    assert jr.adapt_video_gen(row, render_step=43).progress == 43.0
    four = dict(row, total_videos=4, completed_videos=2, progress_pct=51)
    assert jr.adapt_video_gen(four, render_step=43).progress == 60.8
    assert jr.adapt_video_gen(row, render_step=100).progress == 99.0


def test_live_render_step_reads_the_current_clip(monkeypatch):
    import backend.utils.unified_progress_system as ups

    event = _render_event(progress=43, batch_id="B")
    monkeypatch.setattr(ups, "get_unified_progress",
                        lambda: SimpleNamespace(get_process=lambda pid: event if pid == "clip-1" else None))
    row = {"batch_id": "B", "status": "running", "current_item": "clip-1"}
    assert jr.live_render_step(row) == 43.0
    assert jr.live_render_step(dict(row, batch_id="other")) is None
    assert jr.live_render_step(dict(row, status="completed")) is None


def test_post_stage_reads_as_the_clip_rendered():
    from backend.services.batch_video_generator import BatchVideoGenerator, BatchVideoStatus

    one = BatchVideoStatus(batch_id="B", status="running", total_videos=1, stage="post", current_item="c")
    assert BatchVideoGenerator._compute_progress_pct(one) == 99
    four = BatchVideoStatus(batch_id="B", status="running", total_videos=4, completed_videos=1,
                            stage="post", current_item="c")
    assert BatchVideoGenerator._compute_progress_pct(four) == 49


def test_render_outcome_follows_the_batch():
    from backend.services.batch_video_generator import BatchVideoGenerator, BatchVideoResult, BatchVideoStatus

    batch = BatchVideoStatus(batch_id="B", status="running", total_videos=2, current_item="clip-2",
                             results=[BatchVideoResult(item_id="clip-1", success=True)])
    holder = SimpleNamespace(active_batches={"B": batch}, batch_lock=threading.Lock(),
                             _ACTIVE_STATUSES=BatchVideoGenerator._ACTIVE_STATUSES)
    outcome = lambda item: BatchVideoGenerator.render_outcome(holder, "B", item)  # noqa: E731
    assert outcome("clip-2") is None
    assert outcome("clip-1") == "completed"
    batch.status = "cancelled"
    assert outcome("clip-2") == "cancelled"
    assert BatchVideoGenerator.render_outcome(holder, "missing", "clip-1") is None
