"""Job adapter registry.

Translates each native row type into the canonical `Job` shape from
`job_types.py`. Read-only — these adapters never write back to the
native tables. Mutations go through the per-kind code paths that
already exist (Task CRUD, TrainingJob lifecycle, etc.).

Each adapter is pure: it takes the native row plus optional in-memory
context and returns a Job dataclass. Consumers (the new `/api/jobs`
resource, the `jobs:*` socket emitter) call the registry with a kind
+ native id; the registry loads the row and adapts it.

See plans/2026-04-29-tasks-jobs-progress-unification.md §4.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from backend.services.job_types import (
    Job, JobKind, JobStatus, batch_failure, failure_text, map_status, wire_time,
)

logger = logging.getLogger(__name__)


# ---------- adapters ---------------------------------------------------------

def adapt_task(row, *, started_at: datetime | None = None) -> Job:
    """Task → Job. The Task row already exposes most fields directly."""
    progress = float(row.progress) if row.progress is not None else None
    status = map_status(JobKind.TASK, row.status)
    start = _local(started_at or row.created_at)
    finished = _task_finished_at(row.created_at, row.updated_at, status)

    return Job(
        id=f"task:{row.id}",
        kind=JobKind.TASK,
        native_id=row.id,
        status=status,
        label=row.name or f"Task #{row.id}",
        progress=progress,
        started_at=start,
        finished_at=finished,
        duration_s=_compute_duration(start, finished),
        cancellable=status.is_active,
        parent_id=f"task:{row.parent_task_id}" if getattr(row, "parent_task_id", None) else None,
        error_message=getattr(row, "error_message", None),
        metadata={
            "type": row.type,
            "priority": row.priority,
            "task_handler": getattr(row, "task_handler", None),
            "schedule_type": getattr(row, "schedule_type", None),
            "next_run_at": wire_time(_local(getattr(row, "next_run_at", None))),
            "celery_task_id": getattr(row, "job_id", None),  # Task.job_id is the Celery task UUID
            **_waiting_metadata(row),
            **_pause_metadata(row),
            **_followed_metadata(row),
        },
    )


# What a handed-off Task follows (job_handoff.HANDOFFS) -> the kind that lists the same work.
_FOLLOWED_KINDS = {
    "video_batch": JobKind.VIDEO_GEN, "image_batch": JobKind.IMAGE_BATCH, "infographic": JobKind.IMAGE_BATCH,
    "music": JobKind.AUDIO, "upscale": JobKind.UPSCALE, "film_crew": JobKind.PRODUCTION,
    "cast_lora": JobKind.LORA_TRAIN, "model_training": JobKind.TRAINING, "music_video": JobKind.MUSIC_VIDEO,
}


def _followed_metadata(row) -> dict:
    """The id of the job a handed-off Task row follows, which is the same work."""
    config = getattr(row, "handler_config", None)
    if not config:
        return {}
    from backend.services.job_handoff import _ref
    ref = _ref(config)
    kind = _FOLLOWED_KINDS.get((ref or {}).get("kind"))
    return {"follows": f"{kind.value}:{ref['batch_id']}"} if kind else {}


def _pause_metadata(row) -> dict:
    """Whether the row can be paused or resumed (backend/services/job_pause.py)."""
    try:
        from backend.services.job_pause import task_flags
        return {k: v for k, v in task_flags(row).items() if v}
    except Exception:  # noqa: BLE001 - a flag must not break the jobs list
        return {}


def _waiting_metadata(row) -> dict:
    """Marks a Task row held for the night shift or for a time."""
    if getattr(row, "status", None) != "waiting":
        return {}
    return {
        "waiting": True,
        "due_date": wire_time(_utc(getattr(row, "due_date", None))),
        "queue_rank": getattr(row, "queue_rank", None),
    }


def adapt_publish_task(row) -> Job:
    """Connection publish Task row → Job."""
    progress = float(row.progress) if row.progress is not None else None
    status = map_status(JobKind.PUBLISH, row.status)

    platform = None
    handler_config = getattr(row, "handler_config", None)
    if isinstance(handler_config, dict):
        platform = handler_config.get("platform")

    return Job(
        id=f"publish:{row.id}",
        kind=JobKind.PUBLISH,
        native_id=row.id,
        status=status,
        label=row.name or f"Publish #{row.id}",
        progress=progress,
        started_at=_local(row.created_at),
        finished_at=_task_finished_at(row.created_at, row.updated_at, status),
        duration_s=_compute_duration(_local(row.created_at),
                                     _task_finished_at(row.created_at, row.updated_at, status)),
        cancellable=status.is_active,
        error_message=getattr(row, "error_message", None),
        metadata={
            "type": row.type,
            "task_id": row.id,
            "task_job_id": getattr(row, "job_id", None),
            "platform": platform,
            **_waiting_metadata(row),
        },
    )


def adapt_outreach_task(row) -> Job:
    """Social Outreach Task row → Job."""
    progress = float(row.progress) if row.progress is not None else None
    status = map_status(JobKind.OUTREACH, row.status)

    return Job(
        id=f"outreach:{row.id}",
        kind=JobKind.OUTREACH,
        native_id=row.id,
        status=status,
        label=row.name or f"Outreach task #{row.id}",
        progress=progress,
        started_at=_local(row.created_at),
        finished_at=_task_finished_at(row.created_at, row.updated_at, status),
        duration_s=_compute_duration(_local(row.created_at),
                                     _task_finished_at(row.created_at, row.updated_at, status)),
        cancellable=status.is_active,
        parent_id=f"task:{row.parent_task_id}" if getattr(row, "parent_task_id", None) else None,
        error_message=getattr(row, "error_message", None),
        metadata={
            "type": row.type,
            "task_id": row.id,
            "task_job_id": getattr(row, "job_id", None),
            "workflow_config": _safe_json(getattr(row, "workflow_config", None)),
            **_waiting_metadata(row),
        },
    )


def adapt_website_task(row) -> Job:
    """Website Task row (type=website_*) → Job."""
    progress = float(row.progress) if row.progress is not None else None
    status = map_status(JobKind.WEBSITE, row.status)

    return Job(
        id=f"website:{row.id}",
        kind=JobKind.WEBSITE,
        native_id=row.id,
        status=status,
        label=row.name or f"Website task #{row.id}",
        progress=progress,
        started_at=_local(row.created_at),
        finished_at=_task_finished_at(row.created_at, row.updated_at, status),
        duration_s=_compute_duration(_local(row.created_at),
                                     _task_finished_at(row.created_at, row.updated_at, status)),
        cancellable=status.is_active,
        parent_id=f"task:{row.parent_task_id}" if getattr(row, "parent_task_id", None) else None,
        error_message=getattr(row, "error_message", None),
        metadata={
            "type": row.type,
            "task_id": row.id,
            "website_id": getattr(row, "website_id", None),
            "target_website": getattr(row, "target_website", None),
            "task_job_id": getattr(row, "job_id", None),
            "workflow_config": _safe_json(getattr(row, "workflow_config", None)),
            **_waiting_metadata(row),
        },
    )


def adapt_training_job(row) -> Job:
    """TrainingJob → Job. Pulls progress, current_step/total_steps,
    pipeline_stage, and the live PID from the dedicated training schema."""
    status = map_status(JobKind.TRAINING, row.status)
    progress = float(row.progress) if row.progress is not None else None

    label_parts = [row.name or row.output_model_name or f"Training #{row.id}"]
    if row.pipeline_stage:
        label_parts.append(f"({row.pipeline_stage})")
    label = " ".join(label_parts)

    # started_at and completed_at are written as naive UTC (training_tasks),
    # created_at as local wall time.
    start = _utc(row.started_at) or _local(row.created_at)
    finished = _utc(row.completed_at) if status.is_terminal else None

    return Job(
        id=f"training:{row.id}",
        kind=JobKind.TRAINING,
        native_id=row.id,
        status=status,
        label=label,
        progress=progress,
        started_at=start,
        finished_at=finished,
        duration_s=_compute_duration(start, finished),
        cancellable=status.is_active,
        error_message=row.error_message,
        metadata={
            "job_id": row.job_id,
            "base_model": row.base_model,
            "output_model_name": row.output_model_name,
            "pipeline_stage": row.pipeline_stage,
            "current_step": row.current_step,
            "total_steps": row.total_steps,
            "celery_task_id": row.celery_task_id,
            "pid": getattr(row, "pid", None),
            "is_resumable": bool(getattr(row, "is_resumable", False)),
            "metrics": _safe_json(row.metrics_json),
        },
    )


def adapt_self_improvement(row) -> Job:
    """SelfImprovementRun → Job.

    The run row records when it started (``timestamp``, naive local time), how
    long it took (``duration_seconds``), why it ran (``trigger``) and the fixes
    it staged (``changes_made``, a JSON list of ``{file, ...}``). The finish
    time is the start plus the duration.
    """
    status = map_status(JobKind.SELF_IMPROVEMENT, getattr(row, "status", None))
    started = _local(getattr(row, "timestamp", None))
    duration = getattr(row, "duration_seconds", None)
    finished = None
    if status.is_terminal and started is not None and duration is not None:
        finished = started + timedelta(seconds=float(duration))
    changes = _safe_json(getattr(row, "changes_made", None))
    changes = changes if isinstance(changes, list) else []
    files = []
    for change in changes:
        name = change.get("file") if isinstance(change, dict) else None
        if isinstance(name, str) and name and name != "unknown" and name not in files:
            files.append(name)
    return Job(
        id=f"self_improvement:{row.id}",
        kind=JobKind.SELF_IMPROVEMENT,
        native_id=row.id,
        status=status,
        label=getattr(row, "name", None) or f"Self-improvement #{row.id}",
        progress=None,
        started_at=started,
        finished_at=finished,
        duration_s=float(duration) if duration is not None else None,
        cancellable=status.is_active,
        error_message=getattr(row, "error_message", None),
        metadata={
            # Kept for older readers; the run row has no such column, so it is always null.
            "results_json": None,
            "trigger": getattr(row, "trigger", None),
            "native_status": getattr(row, "status", None),
            "fixes_staged": len(changes),
            "changed_files": files[:20],
        },
    )


def adapt_experiment(row) -> Job:
    status = map_status(JobKind.EXPERIMENT, getattr(row, "status", None))
    return Job(
        id=f"experiment:{row.id}",
        kind=JobKind.EXPERIMENT,
        native_id=row.id,
        status=status,
        label=getattr(row, "name", None) or f"Experiment #{row.id}",
        # ExperimentRun stores naive UTC (clock.utcnow).
        started_at=_utc(getattr(row, "started_at", None) or getattr(row, "created_at", None)),
        finished_at=_utc(getattr(row, "completed_at", None)) if status.is_terminal else None,
        cancellable=status.is_active,
        error_message=getattr(row, "error_message", None),
        metadata={"experiment_type": getattr(row, "experiment_type", None)},
    )


def adapt_demo_step(row) -> Job:
    """DemoStep → Job.

    A DemoStep row is a recorded action from learning mode: it is written
    only after the action happened (stop_learning saves every step and marks
    the demonstration complete in one commit; the replace-steps API rewrites
    edited steps). The row carries no status or timestamps of its own, so a
    stored step is a finished step. Mapping a missing status through
    map_status would read as PENDING and list every recorded step as an
    in-flight job forever.

    Times come from the parent Demonstration (created_at / updated_at),
    the closest record of when the step was recorded and saved.
    """
    native_status = getattr(row, "status", None)
    status = map_status(JobKind.DEMO, native_status) if native_status else JobStatus.COMPLETED

    parent = getattr(row, "demonstration", None)
    started_at = _local(getattr(parent, "created_at", None))
    finished_at = _local(getattr(parent, "updated_at", None)) if status.is_terminal else None

    action = getattr(row, "action_type", None)
    target = (getattr(row, "target_description", None) or "").strip()
    step_index = getattr(row, "step_index", None)
    label = f"Demo step #{step_index if step_index is not None else row.id}"
    if action:
        label += f": {action}"
    if target:
        label += f" {target[:80]}"

    return Job(
        id=f"demo:{row.id}",
        kind=JobKind.DEMO,
        native_id=row.id,
        status=status,
        label=label,
        progress=None,
        started_at=started_at,
        finished_at=finished_at,
        duration_s=_compute_duration(started_at, finished_at),
        cancellable=False,  # demo steps aren't user-cancellable
        parent_id=(
            f"demo:{row.demonstration_id}"
            if getattr(row, "demonstration_id", None) else None
        ),
        metadata={
            "step_index": step_index,
            "action_type": action,
            "is_mistake": bool(getattr(row, "is_mistake", False)),
            "demonstration_name": getattr(parent, "name", None),
            "demonstration_complete": getattr(parent, "is_complete", None),
        },
    )


# The fields a ProgressEvent carries itself; everything else in a flattened
# event dict is the producer's additional_data.
_PROGRESS_EVENT_FIELDS = frozenset({
    "job_id", "process_id", "progress", "message", "status",
    "process_type", "processType", "timestamp", "started_at", "additional_data",
})


def _event_additional(event: dict[str, Any]) -> dict[str, Any]:
    additional = event.get("additional_data")
    if isinstance(additional, dict):
        return additional
    # ProgressEvent.to_dict (the job_progress emit) spreads additional_data
    # into the top level; gather it back so batch_id and wait reasons survive.
    return {k: v for k, v in event.items() if k not in _PROGRESS_EVENT_FIELDS}


def _event_times(event: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
    """(started, last update) of a ProgressEvent, aware. ProgressEvent stamps
    aware UTC; a naive value is read as UTC as well."""
    updated = _utc(_parse_ts(event.get("timestamp")))
    started = _utc(_parse_ts(event.get("started_at"))) or updated
    return started, updated


def adapt_unified_progress(event: dict[str, Any]) -> Job:
    """Adapt a UnifiedProgress in-memory ProgressEvent dict.

    These don't have a row-style native_id — the process_id string serves
    that purpose. The dict shape matches `unified_progress_system.ProgressEvent`
    plus whatever additional_data the producer attached.
    """
    process_id = event.get("process_id") or event.get("job_id") or "unknown"
    process_type = event.get("process_type") or event.get("processType") or "processing"
    # process_type can arrive as a ProcessType enum (from unified_progress_system).
    # Coerce to its string value so the "outreach" comparison below actually matches
    # AND it stays JSON-serializable in label/metadata — a raw enum here was 500-ing
    # the whole GET /api/jobs response ("ProcessType is not JSON serializable").
    process_type = getattr(process_type, "value", process_type)
    kind = JobKind.OUTREACH if process_type == "outreach" else JobKind.UNIFIED_PROGRESS
    native_id = process_id
    if kind == JobKind.OUTREACH and str(process_id).startswith("task_"):
        native_id = str(process_id).split("_", 1)[1]
    status = map_status(kind, event.get("status"))
    progress = event.get("progress")
    if progress is not None:
        try:
            progress = float(progress)
        except (TypeError, ValueError):
            progress = None

    additional = _event_additional(event)
    started, updated = _event_times(event)
    finished = updated if status.is_terminal else None

    return Job(
        id=f"{kind.value}:{native_id}",
        kind=kind,
        native_id=native_id,
        status=status,
        label=event.get("message") or process_type,
        progress=progress,
        started_at=started,
        finished_at=finished,
        duration_s=_compute_duration(started, finished),
        cancellable=status.is_active,
        # A failed process says why in its last message; a client that reads
        # error_message, as for every other kind, finds it there too.
        error_message=_failure_text(event) if status == JobStatus.FAILED else None,
        metadata={
            "process_type": process_type,
            "process_id": process_id,
            "updated_at": wire_time(updated),
            "additional_data": additional,
        },
    )


def _failure_text(event: dict[str, Any]) -> Optional[str]:
    text = event.get("error") or event.get("message")
    return str(text) if text else None


_MUSIC_VIDEO_STAGE_STATUS = {
    "draft": JobStatus.PENDING,
    "analyzing": JobStatus.RUNNING,
    "awaiting_approval": JobStatus.PAUSED,
    "generating": JobStatus.RUNNING,
    "assembling": JobStatus.RUNNING,
    "complete": JobStatus.COMPLETED,
    "cancelled": JobStatus.CANCELLED,
    "failed": JobStatus.FAILED,
}


def _music_video_job_status(mv) -> JobStatus:
    st = (getattr(mv, "status", None) or "").lower()
    if st.startswith("cancelled") or getattr(mv, "current_stage", None) == "cancelled":
        return JobStatus.CANCELLED
    if st.startswith("failed") or getattr(mv, "current_stage", None) == "failed":
        return JobStatus.FAILED
    return _MUSIC_VIDEO_STAGE_STATUS.get(
        getattr(mv, "current_stage", None) or "draft",
        JobStatus.PENDING,
    )


def adapt_music_video(mv) -> Job:
    """MusicVideo → Job for the Jobs / Activity pages."""
    clips = mv.clips or []
    clip_count = len(clips)
    clips_done = sum(1 for c in clips if c.get("status") == "done")
    status = _music_video_job_status(mv)
    progress = None
    if clip_count > 0 and status.is_active:
        progress = round(clips_done / clip_count * 100, 1)

    label = f"MusicVideo: {mv.name or f'#{mv.id}'}"
    if mv.current_stage == "generating" and clip_count:
        label = f"MusicVideo: {mv.name} ({clips_done}/{clip_count} clips)"

    return Job(
        id=f"music_video:{mv.id}",
        kind=JobKind.MUSIC_VIDEO,
        native_id=mv.id,
        status=status,
        label=label,
        progress=progress,
        # Columns default to Postgres now(), local wall time in the server's zone.
        started_at=_local(getattr(mv, "created_at", None)),
        finished_at=_local(getattr(mv, "updated_at", None)) if status.is_terminal else None,
        duration_s=_compute_duration(
            _local(getattr(mv, "created_at", None)),
            _local(getattr(mv, "updated_at", None)) if status.is_terminal else None,
        ),
        cancellable=mv.current_stage in ("analyzing", "generating", "assembling", "awaiting_approval"),
        error_message=(mv.error_blob or {}).get("message") if isinstance(mv.error_blob, dict) else None,
        metadata={
            "music_video_id": mv.id,
            "current_stage": mv.current_stage,
            "status": mv.status,
            "clip_count": clip_count,
            "clips_done": clips_done,
            "output_document_id": mv.output_document_id,
        },
    )


def _as_status_object(data: dict):
    """A batch status dict (batch_metadata.json) read the way batch_failure reads
    a BatchVideoStatus."""
    from types import SimpleNamespace

    results = [SimpleNamespace(success=bool(r.get("success")), error=r.get("error"), error_kind=r.get("error_kind"))
               for r in data.get("results") or [] if isinstance(r, dict)]
    return SimpleNamespace(status=data.get("status"), error=data.get("error"),
                           error_kind=data.get("error_kind"), results=results)


def adapt_video_gen(status, *, render_step: float | None = None) -> Job:
    """BatchVideoStatus (or dict) → Job for the Jobs page.

    ``render_step`` is the current clip's render progress (0-100) from its
    video_render entry (live_render_step). While the batch runs it counts as
    that fraction of one clip: (finished clips + step / 100) / total * 100,
    the figure the web footer shows for the same batch.
    """
    if isinstance(status, dict):
        batch_id = status.get("batch_id") or status.get("id") or "unknown"
        native_status = status.get("status")
        total = int(status.get("total_videos") or 0)
        completed = int(status.get("completed_videos") or 0)
        failed = int(status.get("failed_videos") or 0)
        metadata = status.get("metadata") or {}
        error = status.get("error")
        start_time = _local(_parse_ts(status.get("start_time")))
        end_time = _local(_parse_ts(status.get("end_time")))
        is_running = bool(status.get("is_running"))
    else:
        batch_id = status.batch_id
        native_status = status.status
        total = status.total_videos
        completed = status.completed_videos
        failed = status.failed_videos
        metadata = status.metadata or {}
        error = status.error
        start_time = _local(status.start_time)
        end_time = _local(status.end_time)
        is_running = native_status == "running"

    status_enum = map_status(JobKind.VIDEO_GEN, native_status)
    failure = None
    if status_enum in (JobStatus.FAILED, JobStatus.CANCELLED):
        failure = batch_failure(_as_status_object(status) if isinstance(status, dict) else status)
        if failure:
            error = failure_text(failure["kind"], failure["message"])
    display = metadata.get("display_name") or batch_id
    stage = None
    progress_pct = None
    if isinstance(status, dict):
        stage = status.get("stage")
        progress_pct = status.get("progress_pct")
        current_item = status.get("current_item")
    else:
        stage = getattr(status, "stage", None)
        progress_pct = getattr(status, "progress_pct", None)
        current_item = getattr(status, "current_item", None)
    label = f"VideoGen: {display}"
    if stage and stage not in ("queued", "done"):
        label = f"VideoGen [{stage}]: {display}"
    progress = None
    if progress_pct is not None:
        try:
            progress = float(progress_pct)
        except (TypeError, ValueError):
            progress = None
    if progress is None and total > 0:
        progress = round((completed + failed) / total * 100, 1)
    if render_step is not None and status_enum == JobStatus.RUNNING and total > 0:
        step = max(0.0, min(100.0, float(render_step)))
        live = round((completed + failed + step / 100) / total * 100, 1)
        # Never above 99 until the batch itself says it is done.
        progress = min(99.0, max(progress or 0.0, live))

    return Job(
        id=f"video_gen:{batch_id}",
        kind=JobKind.VIDEO_GEN,
        native_id=batch_id,
        status=status_enum,
        label=label,
        progress=progress,
        started_at=start_time,
        finished_at=end_time if status_enum.is_terminal else None,
        duration_s=_compute_duration(start_time, end_time if status_enum.is_terminal else None),
        cancellable=status_enum.is_active,
        error_message=error,
        metadata={
            "batch_id": batch_id,
            "total_videos": total,
            "completed_videos": completed,
            "failed_videos": failed,
            "display_name": metadata.get("display_name"),
            "model": metadata.get("model"),
            "is_running": is_running,
            "queue_position": metadata.get("queue_position"),
            "stage": stage,
            # Set while the batch waits for the GPU (batch_video_generator._run_batch);
            # current_item ties a clip's video_render progress events to this batch.
            "gpu_wait_reason": metadata.get("gpu_wait_reason"),
            "current_item": current_item,
            "failure": failure,
            # Pause holds the batch and keeps its finished clips; a running
            # batch stops after the clip in progress (pause_requested until then).
            "pausable": native_status in ("queued", "pending", "running", "processing")
            and not metadata.get("pause_requested"),
            "pause_requested": bool(metadata.get("pause_requested")),
            "resumable": native_status == "paused" or bool(metadata.get("pause_requested")),
        },
    )


def live_render_step(status) -> float | None:
    """Render progress of the clip a running batch is on, from the progress map.

    The ComfyUI step relay reports a clip under the clip's id with the batch's
    batch_id (comfyui_progress_bridge); the batch names that clip in
    current_item. A finished clip counts as 100 until the batch moves on.
    """
    if isinstance(status, dict):
        batch_id = status.get("batch_id") or status.get("id")
        native_status = status.get("status")
        item_id = status.get("current_item")
    else:
        batch_id = getattr(status, "batch_id", None)
        native_status = getattr(status, "status", None)
        item_id = getattr(status, "current_item", None)
    if native_status != "running" or not item_id:
        return None
    try:
        from backend.utils.unified_progress_system import get_unified_progress
        event = get_unified_progress().get_process(str(item_id))
    except Exception:  # noqa: BLE001 - progress is decoration; the batch row still lists
        return None
    if event is None:
        return None
    additional = getattr(event, "additional_data", None) or {}
    if additional.get("batch_id") and str(additional["batch_id"]) != str(batch_id):
        return None
    if getattr(getattr(event, "status", None), "value", None) == "complete":
        return 100.0
    try:
        return float(event.progress)
    except (TypeError, ValueError):
        return None


def adapt_video_gen_live(status) -> Job:
    """adapt_video_gen with the current clip's render progress folded in."""
    return adapt_video_gen(status, render_step=live_render_step(status))


def _batch_counts(status):
    """Fields shared by an in-memory batch status and a metadata dict."""
    if isinstance(status, dict):
        return {
            "batch_id": status.get("batch_id") or status.get("id") or "unknown",
            "native_status": status.get("status"),
            "total": int(status.get("total_images") or 0),
            "completed": int(status.get("completed_images") or 0),
            "failed": int(status.get("failed_images") or 0),
            "display": status.get("display_name") or status.get("batch_id") or "unknown",
            "error": status.get("error"),
            "start": _local(_parse_ts(status.get("start_time"))),
            "end": _local(_parse_ts(status.get("end_time"))),
            "batch_kind": status.get("kind") or "image",
        }
    return {
        "batch_id": status.batch_id,
        "native_status": status.status,
        "total": int(status.total_images or 0),
        "completed": int(status.completed_images or 0),
        "failed": int(status.failed_images or 0),
        "display": status.display_name or status.batch_id,
        "error": status.error,
        "start": _local(status.start_time),
        "end": _local(status.end_time),
        "batch_kind": getattr(status, "kind", None) or "image",
    }


def adapt_image_batch(status) -> Job:
    """BatchGenerationStatus (or a jobs-list dict) → Job."""
    fields = _batch_counts(status)
    status_enum = map_status(JobKind.IMAGE_BATCH, fields["native_status"])
    total = fields["total"]
    progress = round((fields["completed"] + fields["failed"]) / total * 100, 1) if total else None
    prefix = "Infographic" if fields["batch_kind"] == "infographic" else "Images"
    finished = fields["end"] if status_enum.is_terminal else None
    return Job(
        id=f"image_batch:{fields['batch_id']}",
        kind=JobKind.IMAGE_BATCH,
        native_id=fields["batch_id"],
        status=status_enum,
        label=f"{prefix}: {fields['display']}",
        progress=progress,
        started_at=fields["start"],
        finished_at=finished,
        duration_s=_compute_duration(fields["start"], finished),
        cancellable=status_enum.is_active,
        error_message=fields["error"] if status_enum in (JobStatus.FAILED, JobStatus.CANCELLED) else None,
        metadata={
            "batch_id": fields["batch_id"],
            "batch_kind": fields["batch_kind"],
            "total_images": total,
            "completed_images": fields["completed"],
            "failed_images": fields["failed"],
        },
    )


def adapt_video_render(event: dict[str, Any], *, outcome: str | None = None) -> Job:
    """A live render from the progress map. Finished renders are not stored.

    ``outcome`` ("completed", "failed" or "cancelled") is how the video batch
    that owns the render says it ended, for an entry that was never closed
    (render_outcome); it is ignored once the entry has closed itself.

    ``metadata.fallback`` marks the entry a GPU claim opens so the work is never
    invisible (footer_jobs.ensure). It reports no progress of its own and lasts
    as long as the claim; the batch's own video_gen job is the one to follow.
    """
    process_id = event.get("process_id") or event.get("job_id") or "unknown"
    status = map_status(JobKind.VIDEO_RENDER, event.get("status"))
    reconciled = bool(outcome) and status.is_active
    if reconciled:
        status = JobStatus(outcome)
    additional = _event_additional(event)
    fallback = bool(additional.get("fallback"))
    progress = event.get("progress")
    if progress is not None:
        try:
            progress = float(progress)
        except (TypeError, ValueError):
            progress = None
    if fallback and status.is_active:
        progress = None
    elif status == JobStatus.COMPLETED:
        progress = 100.0
    started, updated = _event_times(event)
    finished = updated if status.is_terminal else None
    metadata = {
        "process_type": "video_render",
        "process_id": process_id,
        "updated_at": wire_time(updated),
        "batch_id": additional.get("batch_id") or None,
        "fallback": fallback,
        "additional_data": additional,
    }
    if reconciled:
        metadata["closed_by"] = f"video_gen:{additional.get('batch_id')}"
    return Job(
        id=f"video_render:{process_id}",
        kind=JobKind.VIDEO_RENDER,
        native_id=process_id,
        status=status,
        label=event.get("message") or "Render",
        progress=progress,
        started_at=started,
        finished_at=finished,
        duration_s=_compute_duration(started, finished),
        # The cancel transport does not stop the ffmpeg process.
        cancellable=False,
        error_message=event.get("error"),
        metadata=metadata,
    )


def render_outcome(event: dict[str, Any]) -> str | None:
    """How a batch clip's render ended, from the batch, for an entry still open.

    The ComfyUI step relay opens one entry per clip, named for the clip and
    tagged with its batch_id. The batch knows whether it is still on that clip
    (BatchVideoGenerator.render_outcome); None when it is, when the entry is
    not a batch clip's, or when this process does not hold the batch.
    """
    additional = _event_additional(event)
    batch_id = additional.get("batch_id")
    process_id = event.get("process_id") or event.get("job_id")
    if not batch_id or not process_id or additional.get("fallback"):
        return None
    if map_status(JobKind.VIDEO_RENDER, event.get("status")).is_terminal:
        return None
    try:
        from backend.services import batch_video_generator as bvg
        generator = bvg.existing_batch_video_generator()
        if generator is None:
            return None
        return generator.render_outcome(str(batch_id), str(process_id))
    except Exception:  # noqa: BLE001 - a lookup must not break the jobs list
        logger.debug("render_outcome: lookup failed for %s", process_id, exc_info=True)
        return None


def adapt_video_render_live(event: dict[str, Any]) -> Job:
    """adapt_video_render, closed by its batch when the batch has moved on."""
    return adapt_video_render(event, outcome=render_outcome(event))


def adapt_batch_csv(row: dict[str, Any]) -> Job:
    """batch_job_rows → Job. The bare-SQL table has no SQLAlchemy model,
    so callers pass a dict from the row's column read."""
    status = map_status(JobKind.BATCH_CSV, row.get("status"))
    return Job(
        id=f"batch_csv:{row.get('id')}",
        kind=JobKind.BATCH_CSV,
        native_id=row.get("id"),
        status=status,
        label=row.get("name") or f"CSV batch #{row.get('id')}",
        progress=row.get("progress"),
        started_at=_parse_ts(row.get("started_at")),
        finished_at=_parse_ts(row.get("completed_at")) if status.is_terminal else None,
        cancellable=status.is_active,
        error_message=row.get("error_message"),
        metadata={
            "row_count": row.get("row_count"),
            "completed_rows": row.get("completed_rows"),
        },
    )


# ---------- registry ---------------------------------------------------------

# Loader is a callable that takes a native_id and returns either a row/dict
# (whatever the adapter expects) or None. Keeps the registry decoupled from
# DB session management — callers wire concrete loaders at consumer time.
LoaderFn = Callable[[Any], Any]
AdapterFn = Callable[[Any], Job]


def _load_task(native_id):
    from backend.models import Task as DBTask, db
    # A history-only job (an outreach post, "post-<id>") has no Task row.
    if not str(native_id).isdigit():
        return None
    return db.session.get(DBTask, int(native_id))


def _load_training(native_id):
    from backend.models import TrainingJob, db
    return db.session.get(TrainingJob, int(native_id))


def _load_self_improvement(native_id):
    from backend.models import SelfImprovementRun, db
    return db.session.get(SelfImprovementRun, int(native_id))


def _load_experiment(native_id):
    from backend.models import ExperimentRun, db
    return db.session.get(ExperimentRun, int(native_id))


def _load_demo_step(native_id):
    from backend.models import DemoStep, db
    return db.session.get(DemoStep, int(native_id))


def _load_unified_progress(process_id):
    """Fetch the live ProgressEvent for `process_id` as the dict
    adapt_unified_progress reads. None if unknown."""
    from backend.utils.unified_progress_system import get_unified_progress
    ups = get_unified_progress()
    snapshot = ups.get_active_processes() if hasattr(ups, "get_active_processes") else {}
    event = snapshot.get(process_id)
    if event is None:
        return None
    # The progress system holds ProgressEvent objects; the adapter calls .get().
    payload = dict(event) if isinstance(event, dict) else dict(getattr(event, "__dict__", {}))
    payload.setdefault("process_id", process_id)
    return payload


def _load_video_gen(batch_id):
    from backend.services.batch_video_generator import get_batch_video_generator
    return get_batch_video_generator().get_batch_status(str(batch_id))


def _load_image_batch(batch_id):
    from backend.services.batch_image_generator import get_batch_image_generator
    return get_batch_image_generator().find_batch_status(str(batch_id))


def _load_video_render(process_id):
    return _load_unified_progress(process_id)


def _load_music_video(native_id):
    from backend.models import MusicVideo, db
    return db.session.get(MusicVideo, int(native_id))


def _load_video_analysis(native_id):
    from backend.services.video_style import jobs
    return jobs.load_job(str(native_id))


_VIDEO_ANALYSIS_STATUS = {
    "pending": JobStatus.PENDING,
    "running": JobStatus.RUNNING,
    "complete": JobStatus.COMPLETED,
    "failed": JobStatus.FAILED,
    "cancelled": JobStatus.CANCELLED,
}


def adapt_video_analysis(job: dict) -> Job:
    """Video style analysis record (backend/services/video_style/jobs.py) → Job."""
    status = _VIDEO_ANALYSIS_STATUS.get(job.get("status"), JobStatus.PENDING)
    started = _parse_iso(job.get("created_at"))
    finished = _parse_iso(job.get("finished_at")) if status.is_terminal else None
    return Job(
        id=f"video_analysis:{job['id']}",
        kind=JobKind.VIDEO_ANALYSIS,
        native_id=job["id"],
        status=status,
        label=f"Style analysis: {job.get('name') or job['id']} ({job.get('stage')})",
        progress=float(job.get("progress") or 0) if status.is_active else None,
        started_at=started,
        finished_at=finished,
        duration_s=_compute_duration(started, finished),
        cancellable=status.is_active,
        error_message=job.get("error"),
        metadata={
            "job_id": job["id"],
            "stage": job.get("stage"),
            "message": job.get("message"),
            "video_path": job.get("video_path"),
            "document_id": job.get("document_id"),
        },
    )


def _parse_iso(text):
    """An ISO 8601 string as an aware time; one without an offset is read as UTC,
    which is what video_style/jobs.py writes."""
    if not text:
        return None
    try:
        return _utc(datetime.fromisoformat(str(text).replace("Z", "+00:00")))
    except ValueError:
        return None


def _from_epoch(value) -> datetime | None:
    try:
        return datetime.fromtimestamp(float(value)).astimezone() if value else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _epoch_job(kind: JobKind, native_id: str, status: JobStatus, label: str, started, finished, **more) -> Job:
    """A Job for a record that keeps its times as epoch seconds."""
    start = _from_epoch(started)
    end = _from_epoch(finished) if status.is_terminal else None
    return Job(id=f"{kind.value}:{native_id}", kind=kind, native_id=native_id, status=status, label=label,
               started_at=start, finished_at=end, duration_s=_compute_duration(start, end), **more)


_AUDIO_STATUS = {"queued": JobStatus.PENDING, "running": JobStatus.RUNNING, "done": JobStatus.COMPLETED,
                 "error": JobStatus.FAILED, "cancelled": JobStatus.CANCELLED}


def adapt_audio(record: dict) -> Job:
    """An Audio Foundry job record (its own file, so it reads with the plugin stopped) → Job."""
    status = _AUDIO_STATUS.get(record.get("status"), JobStatus.PENDING)
    params = record.get("params") if isinstance(record.get("params"), dict) else {}
    said = params.get("title") or params.get("style_prompt") or params.get("text") or params.get("prompt")
    done = record.get("progress") if isinstance(record.get("progress"), dict) else {}
    total = done.get("total") or 0
    result = record.get("result") if isinstance(record.get("result"), dict) else {}
    return _epoch_job(
        JobKind.AUDIO, str(record["id"]), status, " ".join(str(said or record.get("intent") or "Audio").split())[:120],
        record.get("started_at") or record.get("created_at"), record.get("finished_at"),
        progress=round(100 * (done.get("current") or 0) / total, 1) if total and status.is_active else None,
        cancellable=status.is_active, error_message=record.get("error"),
        metadata={"intent": record.get("intent"), "model": params.get("model") or params.get("backend"),
                  "document_id": result.get("document_id")},
    )


def _load_audio(native_id):
    from backend.services.job_settings import read_audio_job
    return read_audio_job(str(native_id))


def adapt_upscale(job: dict) -> Job:
    """An upscale (upscale_supervisor.UpscaleJob.to_dict) → Job."""
    status = map_status(JobKind.UPSCALE, job.get("status"))
    try:
        progress = round(100 * float(job.get("progress") or 0), 1) if status.is_active else None
    except (TypeError, ValueError):
        progress = None
    name = str(job.get("input_path") or "").replace("\\", "/").rsplit("/", 1)[-1]
    return _epoch_job(
        JobKind.UPSCALE, str(job["job_id"]), status, name or "Upscale",
        job.get("started_at") or job.get("created_at"), job.get("completed_at"),
        progress=progress, cancellable=status.is_active, error_message=job.get("error"),
        metadata={"model": job.get("model"), "item_count": job.get("item_count")},
    )


def _load_upscale(native_id):
    from backend.services.upscale_supervisor import get_supervisor
    return get_supervisor().get_job(str(native_id))


# A production waits for a person at casting and at approval.
_PRODUCTION_WAITS = ("casting", "awaiting_approval")


def adapt_production(row) -> Job:
    """A Film Crew production → Job."""
    from backend.services.production_service import ProductionService
    stage = str(row.current_stage or "")
    word = str(row.status or "").lower()
    if word.startswith("failed") or stage == "failed":
        status = JobStatus.FAILED
    elif word.startswith("cancelled") or stage == "cancelled":
        status = JobStatus.CANCELLED
    elif stage == "complete" or word == "complete":
        status = JobStatus.COMPLETED
    elif stage in _PRODUCTION_WAITS:
        status = JobStatus.PAUSED
    else:
        status = JobStatus.PENDING if stage == "draft" else JobStatus.RUNNING
    started = _local(row.created_at)
    finished = _local(row.updated_at) if status.is_terminal else None
    blob = row.error_blob if isinstance(row.error_blob, dict) else {}
    return Job(
        id=f"production:{row.id}", kind=JobKind.PRODUCTION, native_id=row.id, status=status, label=row.name,
        started_at=started, finished_at=finished, duration_s=_compute_duration(started, finished),
        cancellable=ProductionService.can_cancel(row), error_message=blob.get("message") or blob.get("error"),
        metadata={"current_stage": stage, "project_id": row.project_id},
    )


def _load_production(native_id):
    from backend.models import Production, db
    return db.session.get(Production, int(native_id))


_LORA_STATUS = {"trained": JobStatus.COMPLETED, "failed": JobStatus.FAILED, "queued": JobStatus.PENDING,
                "training": JobStatus.RUNNING}


def adapt_lora_train(subject) -> Job:
    """A Cast member's last training run → Job. The member keeps one run, so
    an earlier one is not listed."""
    status = _LORA_STATUS.get(subject.training_status, JobStatus.PENDING)
    finished = None
    if status == JobStatus.COMPLETED:
        finished = _utc(subject.last_trained_at)
    elif status.is_terminal:
        finished = _local(subject.updated_at)
    return Job(
        id=f"lora_train:{subject.id}", kind=JobKind.LORA_TRAIN, native_id=subject.id, status=status,
        label=subject.name, started_at=None if status.is_terminal else _local(subject.updated_at),
        finished_at=finished, cancellable=status == JobStatus.RUNNING,
        error_message=subject.training_error if status == JobStatus.FAILED else None,
        metadata={"subject_id": subject.id, "lora_version": subject.lora_version},
    )


def _load_lora_train(native_id):
    from backend.models import Subject, db
    return db.session.get(Subject, int(native_id))


def list_swarms(limit: int = 50) -> list[dict]:
    """Swarm runs: the ones the service is tracking, then finished ones from
    their result files, which read with the service stopped."""
    from backend.api.swarm_api import _proxy_get
    from backend.services.guarded_code_service import default_repo_root

    saved = {}
    for path in sorted((default_repo_root() / ".swarm-worktrees").glob("*/result.json"), reverse=True)[:limit]:
        try:
            data = json.loads(path.read_text())
            saved[str(data.get("swarm_id") or path.parent.name)] = data
        except (OSError, ValueError, AttributeError):
            continue
    data, code = _proxy_get("/swarm/status", timeout=2, params={})
    live = data.get("swarms") if code == 200 and isinstance(data, dict) else None
    out = {}
    for row in live or []:
        if isinstance(row, dict) and row.get("swarm_id"):
            out[str(row["swarm_id"])] = {**saved.get(str(row["swarm_id"]), {}), **row, "live": True}
    return list({**saved, **out}.values())[:limit]


def load_swarm(native_id: str) -> Optional[dict]:
    return next((row for row in list_swarms() if str(row.get("swarm_id")) == str(native_id)), None)


_SWARM_STATUS = {"completed": JobStatus.COMPLETED, "complete": JobStatus.COMPLETED, "merged": JobStatus.COMPLETED,
                 "failed": JobStatus.FAILED, "cancelled": JobStatus.CANCELLED, "not_started": JobStatus.PENDING,
                 "pending": JobStatus.PENDING}


def adapt_swarm(row: dict) -> Job:
    word = str(row.get("status") or "").lower()
    tasks = [t for t in row.get("tasks") or [] if isinstance(t, dict)]
    if row.get("live"):
        status = _SWARM_STATUS.get(word, JobStatus.RUNNING)
    else:
        # A result file is written when the run ends; it names no overall state.
        ended = {str(t.get("status") or "") for t in tasks}
        status = JobStatus.FAILED if tasks and ended <= {"failed", "cancelled"} else JobStatus.COMPLETED
    plan = str(row.get("plan_path") or "").replace("\\", "/").rsplit("/", 1)[-1]
    return _epoch_job(
        JobKind.SWARM, str(row["swarm_id"]), status, plan or str(row["swarm_id"]),
        row.get("started_at"), row.get("completed_at"), error_message=row.get("error"),
        cancellable=status.is_active, metadata={"tasks": len(tasks)},
    )


# Per-kind (loader, adapter) pairs. Add a new kind here + a single adapter
# function and the rest of the system (API resource, socket emitter,
# Tasks/Jobs page) picks it up automatically.
REGISTRY: dict[JobKind, tuple[LoaderFn, AdapterFn]] = {
    JobKind.TASK: (_load_task, adapt_task),
    JobKind.OUTREACH: (_load_task, adapt_outreach_task),
    JobKind.PUBLISH: (_load_task, adapt_publish_task),
    JobKind.WEBSITE: (_load_task, adapt_website_task),
    JobKind.TRAINING: (_load_training, adapt_training_job),
    JobKind.SELF_IMPROVEMENT: (_load_self_improvement, adapt_self_improvement),
    JobKind.EXPERIMENT: (_load_experiment, adapt_experiment),
    JobKind.DEMO: (_load_demo_step, adapt_demo_step),
    JobKind.UNIFIED_PROGRESS: (_load_unified_progress, adapt_unified_progress),
    JobKind.VIDEO_GEN: (_load_video_gen, adapt_video_gen_live),
    JobKind.MUSIC_VIDEO: (_load_music_video, adapt_music_video),
    JobKind.VIDEO_RENDER: (_load_video_render, adapt_video_render_live),
    JobKind.IMAGE_BATCH: (_load_image_batch, adapt_image_batch),
    JobKind.VIDEO_ANALYSIS: (_load_video_analysis, adapt_video_analysis),
    JobKind.AUDIO: (_load_audio, adapt_audio),
    JobKind.UPSCALE: (_load_upscale, adapt_upscale),
    JobKind.PRODUCTION: (_load_production, adapt_production),
    JobKind.LORA_TRAIN: (_load_lora_train, adapt_lora_train),
    JobKind.SWARM: (load_swarm, adapt_swarm),
}


def get_job(kind: JobKind, native_id: Any) -> Optional[Job]:
    """Resolve a single Job by (kind, native_id). Returns None if not found."""
    pair = REGISTRY.get(kind)
    if pair is None:
        logger.warning("get_job: unsupported kind %s", kind)
        return None
    loader, adapter = pair
    row = loader(native_id)
    if row is None:
        return None
    try:
        return adapter(row)
    except Exception as e:
        logger.exception("get_job: adapter failed for %s:%s — %s", kind.value, native_id, e)
        return None


def parse_job_id(job_id: str) -> tuple[JobKind, str]:
    """Split a wire-format id ("{kind}:{native_id}") into a kind+native_id pair.

    Raises ValueError on malformed input. Native id is returned as a string;
    callers cast to int for kinds whose primary key is integer.
    """
    if ":" not in job_id:
        raise ValueError(f"Bad job id {job_id!r}: missing kind prefix")
    kind_str, native_id = job_id.split(":", 1)
    try:
        kind = JobKind(kind_str)
    except ValueError as e:
        raise ValueError(f"Bad job id {job_id!r}: unknown kind {kind_str!r}") from e
    if not native_id:
        raise ValueError(f"Bad job id {job_id!r}: empty native id")
    return kind, native_id


# ---------- helpers ----------------------------------------------------------

def _compute_duration(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    try:
        return (end - start).total_seconds()
    except Exception:
        return None


def _task_finished_at(created_at: datetime | None, updated_at: datetime | None, status) -> datetime | None:
    """A terminal Task row's finish time, aware.

    tasks.created_at is local wall time and tasks.updated_at is naive UTC, so
    updated_at is converted before it is shown or subtracted. A row whose
    updated_at was stored as local time (the ORM default did that before it
    was made UTC) converts to a moment before its own start; that row's value
    is already local and is read as such.
    """
    if updated_at is None or not status.is_terminal:
        return None
    try:
        local = updated_at.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
    except Exception:
        return _local(updated_at)
    if created_at is not None and local < created_at <= updated_at:
        return _local(updated_at)
    return _local(local)


def _local(dt: datetime | None) -> datetime | None:
    """A time stored as naive local wall time (datetime.now(), Postgres now()), made aware."""
    return dt.astimezone() if dt is not None else None


def _utc(dt: datetime | None) -> datetime | None:
    """A time stored as naive UTC (clock.utcnow), made aware in local time."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone()


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _parse_ts(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value if value < 1e12 else value / 1000, tz=timezone.utc)
        except Exception:
            return None
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except Exception:
            return None
    return None


def _safe_json(value: str | None) -> Any:
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None
