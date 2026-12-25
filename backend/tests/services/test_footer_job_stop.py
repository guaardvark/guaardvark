"""Stopping work from the progress footer, and the footer's job list.

A stop has to reach the work: the renderer cancels its ComfyUI prompt and the
line closes as cancelled. The list shows each piece of work once and offers a
cancel only where one of those stops it.
"""
import threading

import pytest

from backend.api import unified_jobs_resource_api as api
from backend.services import footer_jobs, gpu_resource_policy, job_cancel
from backend.services.job_types import Job, JobKind, JobStatus
from backend.utils import unified_progress_system as ups_mod


@pytest.fixture
def progress(tmp_path, monkeypatch):
    import backend.config
    monkeypatch.setattr(backend.config, "OUTPUT_DIR", str(tmp_path))
    system = ups_mod.UnifiedProgressSystem()
    system.initialize(output_dir=str(tmp_path))
    monkeypatch.setattr(ups_mod, "get_unified_progress", lambda: system)
    from backend.utils import progress_emitter
    if hasattr(progress_emitter, "get_unified_progress"):
        monkeypatch.setattr(progress_emitter, "get_unified_progress", lambda: system)
    return system


def _status(progress, process_id):
    return progress.get_job_status(process_id)["status"]


def test_a_gpu_claim_of_a_long_take_opens_a_line_that_says_so(progress):
    with gpu_resource_policy._footer_for_session(JobKind.VIDEO_RENDER, "long_shot_ls_0b5ca81b70b1_clip_3", None) as job:
        state = progress.get_job_status(job.process_id)
        assert state["message"] == "Long take"
        assert state["process_type"] == "video_render"


def test_a_claim_no_table_names_still_opens_on_its_own_words(progress):
    with gpu_resource_policy._footer_for_session(JobKind.VIDEO_RENDER, "something_new_7", None) as job:
        state = progress.get_job_status(job.process_id)
        assert state["message"] == "GPU job"
        assert "unknown" not in state["message"]


def test_cancel_reaches_the_work_and_the_line_stays_until_it_ends(progress):
    seen = {}
    with pytest.raises(gpu_resource_policy.RenderStopped):
        with footer_jobs.footer_job("image_generation", "Picture: a red kite") as job:
            gpu_resource_policy.raise_if_stopped(None, "before the stop")
            assert job_cancel.cancel_job(JobKind.UNIFIED_PROGRESS, job.process_id) is True
            state = progress.get_job_status(job.process_id)
            seen.update(status=state["status"], stopping=state["additional_data"].get("stopping"), id=job.process_id)
            gpu_resource_policy.raise_if_stopped(None, "after the stop")
    assert seen["status"] == "processing" and seen["stopping"] is True
    assert _status(progress, seen["id"]) == "cancelled"
    assert footer_jobs.request_stop(seen["id"]) is False


def test_work_that_reports_a_failure_after_a_stop_is_cancelled_not_failed(progress):
    with footer_jobs.footer_job("image_generation", "Edit") as job:
        footer_jobs.request_stop(job.process_id)
        job.fail("The picture was stopped.")
    assert _status(progress, job.process_id) == "cancelled"


def test_a_stop_only_reaches_the_thread_doing_that_work(progress):
    with footer_jobs.footer_job("image_generation", "One") as job:
        footer_jobs.request_stop(job.process_id)
        other = []
        thread = threading.Thread(target=lambda: other.append(footer_jobs.stop_requested()))
        thread.start()
        thread.join()
        assert other == [False]
        assert footer_jobs.stop_requested() is True


def test_a_stop_from_another_process_arrives_through_the_progress_folder(progress, monkeypatch):
    monkeypatch.setattr(footer_jobs, "_STOP_FILE_POLL_S", 0)
    with footer_jobs.footer_job("image_generation", "In a worker") as job:
        assert footer_jobs.stop_requested() is False
        # The app does not hold this entry; it only sees the worker's record.
        monkeypatch.setattr(footer_jobs, "_open", {})
        assert footer_jobs.request_stop(job.process_id) is True
        assert footer_jobs.stop_requested() is True


def test_fallback_line_of_a_trainer_offers_no_stop(progress):
    with footer_jobs.ensure("training", "Training", fallback=True) as job:
        monkey = footer_jobs._open.pop(job.process_id)
        try:
            assert footer_jobs.request_stop(job.process_id) is False
        finally:
            footer_jobs._open[job.process_id] = monkey


def test_comfyui_wait_cancels_its_prompt(progress, monkeypatch):
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    generator = ComfyUIImageGenerator.__new__(ComfyUIImageGenerator)
    cancelled = []
    monkeypatch.setattr(generator, "_cancel", cancelled.append, raising=False)
    with pytest.raises(gpu_resource_policy.RenderStopped):
        with footer_jobs.footer_job("image_generation", "Picture") as job:
            footer_jobs.request_stop(job.process_id)
            generator._wait("prompt-1")
    assert cancelled == ["prompt-1"]


def test_video_wait_cancels_its_prompt(progress, monkeypatch):
    from backend.services.comfyui_video_generator import ComfyUIVideoGenerator
    generator = ComfyUIVideoGenerator.__new__(ComfyUIVideoGenerator)
    stopped = []
    monkeypatch.setattr(generator, "interrupt", stopped.append, raising=False)
    with pytest.raises(gpu_resource_policy.RenderStopped):
        with footer_jobs.footer_job("video_render", "Clip") as job:
            footer_jobs.request_stop(job.process_id)
            generator._wait_for_completion("prompt-2")
    assert stopped == ["prompt-2"]


def test_a_tool_jobs_own_stop_check_hears_the_footer(progress):
    from backend.services import tool_jobs
    from backend.services.agent_tools import ToolResult
    started, heard = threading.Event(), []

    def work():
        started.set()
        for _ in range(100):
            if tool_jobs.stop_requested():
                heard.append(True)
                break
            threading.Event().wait(0.02)
        return ToolResult(success=False, error="stopped")

    job = tool_jobs.submit("edit_image", work, for_mcp=False, title="Edit: hat")
    assert started.wait(5)
    [process_id] = [pid for pid, entry in footer_jobs._open.items() if entry.title == "Edit: hat"]
    assert footer_jobs.request_stop(process_id) is True
    tool_jobs.wait(job["job_id"], 5)
    assert heard == [True]


def _job(kind, native_id, status=JobStatus.RUNNING, **more):
    metadata = more.pop("metadata", {})
    more.setdefault("cancellable", True)
    return Job(id=f"{kind.value}:{native_id}", kind=kind, native_id=native_id, status=status, label="x",
               metadata=metadata, **more)


def _line(process_id, process_type, job_kind=JobKind.UNIFIED_PROGRESS, **data):
    return _job(job_kind, process_id, metadata={"process_id": process_id, "process_type": process_type,
                                            "additional_data": data})


def _ids(jobs):
    return sorted(j.id for j in api._distinct(jobs))


@pytest.mark.parametrize("owner, line", [
    (_job(JobKind.IMAGE_BATCH, "B1"), _line("B1", "image_generation")),
    (_job(JobKind.VIDEO_GEN, "V1"), _line("clip-1", "video_render", JobKind.VIDEO_RENDER, batch_id="V1")),
    (_job(JobKind.VIDEO_GEN, "V1", metadata={"current_item": "clip-2"}),
     _line("clip-2", "video_render", JobKind.VIDEO_RENDER)),
    (_job(JobKind.VIDEO_GEN, "V1"), _line("video_render_ab", "video_render", JobKind.VIDEO_RENDER, fallback=True)),
    (_job(JobKind.MUSIC_VIDEO, 4), _line("mv_4_1", "video_render", JobKind.VIDEO_RENDER, music_video_id=4)),
    (_job(JobKind.LORA_TRAIN, 7), _line("t-1", "training", kind="cast_training", subject_id=7)),
    (_job(JobKind.TRAINING, 3, metadata={"job_id": "job-3"}), _line("job-3", "training")),
    (_job(JobKind.VIDEO_ANALYSIS, "a1"), _line("video_style_a1", "analysis")),
    (_job(JobKind.TASK, 9), _line("task_9", "task_processing", task_id=9)),
    (_job(JobKind.VIDEO_GEN, "V3"), _job(JobKind.TASK, 12, metadata={"follows": "video_gen:V3"})),
])
def test_work_is_listed_once_under_its_job(progress, owner, line):
    assert _ids([owner, line]) == [owner.id]


def test_a_render_lines_own_fallback_flag_counts(progress):
    """adapt_video_render keeps the flag beside additional_data as well."""
    line = _job(JobKind.VIDEO_RENDER, "video_render_ab", metadata={"process_id": "video_render_ab", "fallback": True})
    assert _ids([_job(JobKind.VIDEO_GEN, "V1"), line]) == ["video_gen:V1"]


def test_unrelated_work_and_lines_without_a_job_stay(progress):
    picture = _line("image_generation_1", "image_generation", stoppable=True)
    fallback = _line("video_render_1", "video_render", JobKind.VIDEO_RENDER, fallback=True, stoppable=True)
    assert _ids([picture, fallback]) == [picture.id, fallback.id]


def test_only_work_under_way_is_listed(progress):
    later = _job(JobKind.TASK, 1, JobStatus.PENDING, metadata={"next_run_at": "2027-01-01T00:00:00"})
    held = _job(JobKind.TASK, 2, JobStatus.PENDING, metadata={"waiting": True})
    queued = _job(JobKind.TASK, 3, JobStatus.PENDING)
    draft = _job(JobKind.MUSIC_VIDEO, 1, JobStatus.PENDING)
    approval = _job(JobKind.PRODUCTION, 1, JobStatus.PAUSED)
    paused = _job(JobKind.VIDEO_GEN, "V2", JobStatus.PAUSED)
    assert _ids([later, held, queued, draft, approval, paused]) == [queued.id, paused.id]


def test_cancel_is_offered_only_where_it_stops_the_work(progress):
    picture = _line("p1", "image_generation", stoppable=True)
    stopping = _line("p2", "image_generation", stoppable=True, stopping=True)
    indexing = _line("p3", "indexing")
    editor = _line("p4", "video_render", JobKind.VIDEO_RENDER)
    outreach = _job(JobKind.OUTREACH, 5)
    batch = _job(JobKind.IMAGE_BATCH, "B9")
    offered = {j.id: j.cancellable for j in api._distinct([picture, stopping, indexing, editor, outreach, batch])}
    assert offered == {picture.id: True, stopping.id: False, indexing.id: False, editor.id: False,
                       outreach.id: False, batch.id: True}
