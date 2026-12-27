"""Unified /api/jobs resource.

The new wire-format endpoints introduced by Phase 3 of the Tasks/Jobs
unification plan. Reads through the adapter registry in
`backend.services.job_registry`; never touches native tables directly
beyond the adapter loader functions.

Existing /api/tasks/* and /api/meta/active_jobs endpoints stay live —
this file is additive. Phase 8 (deprecation sweep) will inventory their
callers, migrate where safe, and alias the rest. Until then both shapes
coexist; consumers can adopt /api/jobs/* on their own schedule.

Endpoints:
    GET  /api/jobs              List with filters: kind, status, limit, since
    GET  /api/jobs/<id>         Detail for one job (id="kind:native_id")
    GET  /api/jobs/<id>/settings  What the job was made with, as form fields
    GET  /api/jobs/active       Currently in-flight (terminal jobs excluded);
                                ?distinct=1 lists each piece of work once
    GET  /api/jobs/summary      Counts per (kind, status) for dashboard chips
    GET  /api/jobs/queue        The job arbiter's line (job order setting)
    POST /api/jobs/queue/<id>/move     Move a waiting item up or down
    POST /api/jobs/queue/<id>/run-now  Go ahead despite a swarm GPU hold

Cancel-by-id (POST /api/jobs/<id>/cancel) lands in Phase 7. History
(GET /api/jobs/history) lands in Phase 5 with the job_history table.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Iterable

from flask import Blueprint, jsonify, request

from backend.services.job_registry import (
    REGISTRY,
    adapt_task,
    adapt_outreach_task,
    adapt_publish_task,
    adapt_website_task,
    adapt_training_job,
    adapt_self_improvement,
    adapt_experiment,
    adapt_demo_step,
    adapt_unified_progress,
    adapt_video_gen_live,
    adapt_music_video,
    adapt_image_batch,
    adapt_video_render_live,
    get_job,
    parse_job_id,
)
from backend.services.job_types import Job, JobKind, JobStatus, wire_time

logger = logging.getLogger(__name__)

unified_jobs_resource_bp = Blueprint(
    "unified_jobs_resource", __name__, url_prefix="/api/jobs"
)

# Hard cap on list endpoint to prevent runaway queries from the dashboard.
# Pagination beyond this needs explicit user action (or a kind filter).
_DEFAULT_LIMIT = 100
_MAX_LIMIT = 500


# ---------- list collectors --------------------------------------------------

def _collect_tasks(*, since: datetime | None, limit: int) -> Iterable[Job]:
    from backend.models import Task as DBTask, db
    q = db.session.query(DBTask).order_by(DBTask.updated_at.desc())
    # Outreach, website and publish tasks are carved into their own kinds —
    # exclude them here so they aren't double-listed under TASK.
    q = q.filter(
        (DBTask.type.is_(None))
        | (
            ~DBTask.type.like("social_outreach_%")
            & ~DBTask.type.like("website_%")
            & (DBTask.type != "connection_publish")
        )
    )
    if since:
        q = q.filter(DBTask.updated_at >= _naive_utc(since))
    for row in q.limit(limit).all():
        yield adapt_task(row)


def _collect_website(*, since: datetime | None, limit: int) -> Iterable[Job]:
    from backend.models import Task as DBTask, db
    q = (
        db.session.query(DBTask)
        .filter(DBTask.type.like("website_%"))
        .order_by(DBTask.updated_at.desc())
    )
    if since:
        q = q.filter(DBTask.updated_at >= _naive_utc(since))
    for row in q.limit(limit).all():
        yield adapt_website_task(row)


def _collect_outreach(*, since: datetime | None, limit: int) -> Iterable[Job]:
    from backend.models import Task as DBTask, db
    q = (
        db.session.query(DBTask)
        .filter(DBTask.type.like("social_outreach_%"))
        .order_by(DBTask.updated_at.desc())
    )
    if since:
        q = q.filter(DBTask.updated_at >= _naive_utc(since))
    for row in q.limit(limit).all():
        yield adapt_outreach_task(row)


def _collect_publish(*, since: datetime | None, limit: int) -> Iterable[Job]:
    from backend.models import Task as DBTask, db
    q = (
        db.session.query(DBTask)
        .filter(DBTask.type == "connection_publish")
        .order_by(DBTask.updated_at.desc())
    )
    if since:
        q = q.filter(DBTask.updated_at >= _naive_utc(since))
    for row in q.limit(limit).all():
        yield adapt_publish_task(row)


def _collect_training(*, since: datetime | None, limit: int) -> Iterable[Job]:
    from backend.models import TrainingJob, db
    q = db.session.query(TrainingJob).order_by(TrainingJob.id.desc())
    if since:
        q = q.filter(
            (TrainingJob.completed_at >= _naive_utc(since)) |
            (TrainingJob.started_at >= _naive_utc(since)) |
            (TrainingJob.created_at >= _naive_local(since))
        )
    for row in q.limit(limit).all():
        yield adapt_training_job(row)


def _collect_self_improvement(*, since, limit) -> Iterable[Job]:
    try:
        from backend.models import SelfImprovementRun, db
    except ImportError:
        return
    try:
        # A run whose worker died would otherwise sit in this list as running.
        from backend.services.self_improvement_service import get_self_improvement_service
        get_self_improvement_service().recover_stale_runs(probe_workers=False)
    except Exception as e:
        logger.warning("Stale self-improvement run check skipped: %s", e)
    q = db.session.query(SelfImprovementRun).order_by(SelfImprovementRun.id.desc())
    if since and hasattr(SelfImprovementRun, "started_at"):
        q = q.filter(SelfImprovementRun.started_at >= since)
    for row in q.limit(limit).all():
        yield adapt_self_improvement(row)


def _collect_experiments(*, since, limit) -> Iterable[Job]:
    try:
        from backend.models import ExperimentRun, db
    except ImportError:
        return
    q = db.session.query(ExperimentRun).order_by(ExperimentRun.id.desc())
    if since and hasattr(ExperimentRun, "started_at"):
        q = q.filter(ExperimentRun.started_at >= since)
    for row in q.limit(limit).all():
        yield adapt_experiment(row)


def _collect_demo_steps(*, since, limit) -> Iterable[Job]:
    try:
        from backend.models import DemoStep, db
    except ImportError:
        return
    q = db.session.query(DemoStep).order_by(DemoStep.id.desc())
    if since and hasattr(DemoStep, "started_at"):
        q = q.filter(DemoStep.started_at >= since)
    for row in q.limit(limit).all():
        yield adapt_demo_step(row)


def _collect_unified_progress(*, since, limit) -> Iterable[Job]:
    """In-memory ProgressEvents from the singleton broadcaster.

    `since` doesn't apply here — these are by definition recent. Limit
    applies, but the in-memory map is typically small.
    """
    try:
        from backend.utils.unified_progress_system import get_unified_progress
    except ImportError:
        return
    ups = get_unified_progress()
    if not hasattr(ups, "get_active_processes"):
        return
    snapshot = ups.get_active_processes() or {}
    count = 0
    for process_id, event in snapshot.items():
        if count >= limit:
            break
        # Adapter expects a dict; some implementations return objects with
        # __dict__. Normalize.
        payload = event if isinstance(event, dict) else getattr(event, "__dict__", {})
        if not payload.get("process_id"):
            payload = {**payload, "process_id": process_id}
        # Editor renders have their own kind. Leaving them here would list the
        # same render twice, once as a generic progress row.
        if _event_process_type(payload) == "video_render":
            continue
        yield adapt_unified_progress(payload)
        count += 1


def _event_process_type(payload: dict) -> str:
    process_type = payload.get("process_type") or payload.get("processType") or ""
    return getattr(process_type, "value", process_type) or ""


def _progress_snapshot() -> dict:
    try:
        from backend.utils.unified_progress_system import get_unified_progress
    except ImportError:
        return {}
    ups = get_unified_progress()
    if not hasattr(ups, "get_active_processes"):
        return {}
    return ups.get_active_processes() or {}


def _collect_video_render(*, since, limit) -> Iterable[Job]:
    """Editor renders that are still in the progress map. Finished ones are not stored."""
    count = 0
    for process_id, event in _progress_snapshot().items():
        if count >= limit:
            break
        payload = event if isinstance(event, dict) else getattr(event, "__dict__", {})
        if not payload.get("process_id"):
            payload = {**payload, "process_id": process_id}
        if _event_process_type(payload) != "video_render":
            continue
        yield adapt_video_render_live(payload)
        count += 1


def _collect_image_batch(*, since, limit) -> Iterable[Job]:
    """Image and infographic batches, active ones and recent finished ones."""
    try:
        from backend.services.batch_image_generator import get_batch_image_generator
    except ImportError:
        return
    rows = get_batch_image_generator().list_batches_for_jobs(limit=limit)
    count = 0
    for row in rows:
        if count >= limit:
            break
        if since and _row_before(row, since):
            continue
        yield adapt_image_batch(row)
        count += 1


def _collect_music_video(*, since, limit) -> Iterable[Job]:
    """Active and recent music-video pipeline runs."""
    try:
        from backend.models import MusicVideo, db
    except ImportError:
        return
    q = db.session.query(MusicVideo).order_by(MusicVideo.updated_at.desc())
    if since and hasattr(MusicVideo, "updated_at"):
        q = q.filter(MusicVideo.updated_at >= _naive_local(since))
    count = 0
    for row in q.limit(limit).all():
        if count >= limit:
            break
        yield adapt_music_video(row)
        count += 1


def _collect_video_analysis(*, since, limit) -> Iterable[Job]:
    """Video style analyses (job records on disk)."""
    try:
        from backend.services.video_style import jobs
        from backend.services.job_registry import adapt_video_analysis, _parse_iso
    except ImportError:
        return
    count = 0
    for job in jobs.list_jobs(limit=limit):
        if count >= limit:
            break
        if since:
            ts = _parse_iso(job.get("updated_at") or job.get("created_at"))
            if ts and ts < since:
                continue
        yield adapt_video_analysis(job)
        count += 1


def _collect_video_gen(*, since, limit) -> Iterable[Job]:
    """Batch video generation jobs from BatchVideoGenerator."""
    try:
        from backend.services.batch_video_generator import get_batch_video_generator
    except ImportError:
        return
    generator = get_batch_video_generator()
    rows = generator.list_batches_for_jobs(limit=limit)
    count = 0
    for row in rows:
        if count >= limit:
            break
        if since and _row_before(row, since):
            continue
        yield adapt_video_gen_live(row)
        count += 1


# Per-kind collector dispatch. Adding a new kind = add adapter + loader to
# job_registry.py + add a collector here. The list endpoint picks it up.
_COLLECTORS = {
    JobKind.TASK: _collect_tasks,
    JobKind.OUTREACH: _collect_outreach,
    JobKind.PUBLISH: _collect_publish,
    JobKind.WEBSITE: _collect_website,
    JobKind.TRAINING: _collect_training,
    JobKind.SELF_IMPROVEMENT: _collect_self_improvement,
    JobKind.EXPERIMENT: _collect_experiments,
    JobKind.DEMO: _collect_demo_steps,
    JobKind.UNIFIED_PROGRESS: _collect_unified_progress,
    JobKind.VIDEO_GEN: _collect_video_gen,
    JobKind.MUSIC_VIDEO: _collect_music_video,
    JobKind.VIDEO_RENDER: _collect_video_render,
    JobKind.IMAGE_BATCH: _collect_image_batch,
    JobKind.VIDEO_ANALYSIS: _collect_video_analysis,
}


def _collect_audio(*, since, limit) -> Iterable[Job]:
    """Songs, voice clips and sound effects, from the records the Audio Foundry keeps on disk."""
    from backend.services.job_registry import adapt_audio
    from backend.services.job_settings import audio_jobs_dir, read_audio_job

    files = sorted(audio_jobs_dir().glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in files[:limit]:
        record = read_audio_job(path.stem)
        if record and record.get("id"):
            job = adapt_audio(record)
            if not since or _sortable_time(job.finished_at or job.started_at) >= since:
                yield job


def _collect_upscale(*, since, limit) -> Iterable[Job]:
    from backend.services.job_registry import adapt_upscale
    from backend.services.upscale_supervisor import get_supervisor

    for record in reversed(get_supervisor().merge_job_list([])[-limit:]):
        job = adapt_upscale(record)
        if not since or _sortable_time(job.finished_at or job.started_at) >= since:
            yield job


def _collect_production(*, since, limit) -> Iterable[Job]:
    from backend.models import Production, db
    from backend.services.job_registry import adapt_production

    q = db.session.query(Production).order_by(Production.updated_at.desc())
    if since:
        q = q.filter(Production.updated_at >= _naive_local(since))
    for row in q.limit(limit).all():
        yield adapt_production(row)


def _collect_lora_train(*, since, limit) -> Iterable[Job]:
    """Cast members' last training runs. A member whose LoRA was only imported has none."""
    from backend.models import Subject, db
    from backend.services.job_registry import adapt_lora_train

    q = (db.session.query(Subject)
         .filter(Subject.training_status.notin_(("untrained", "")))
         .filter((Subject.training_status != "trained") | Subject.last_trained_at.isnot(None))
         .order_by(Subject.updated_at.desc()))
    if since:
        q = q.filter(Subject.updated_at >= _naive_local(since))
    for row in q.limit(limit).all():
        yield adapt_lora_train(row)


def _collect_swarm(*, since, limit) -> Iterable[Job]:
    from backend.services.job_registry import adapt_swarm, list_swarms

    for row in list_swarms(limit):
        if row.get("swarm_id"):
            job = adapt_swarm(row)
            if not since or _sortable_time(job.finished_at or job.started_at) >= since:
                yield job


# Kinds listed only when a request names them. Their running work already shows
# in the all-kinds list as a progress entry, which would count it twice there.
_NAMED_COLLECTORS = {
    JobKind.AUDIO: _collect_audio,
    JobKind.UPSCALE: _collect_upscale,
    JobKind.PRODUCTION: _collect_production,
    JobKind.LORA_TRAIN: _collect_lora_train,
    JobKind.SWARM: _collect_swarm,
}


_EARLIEST = datetime.min.replace(tzinfo=timezone.utc)


def _sortable_time(ts: datetime | None) -> datetime:
    """A time every job can be sorted on; a job with none sorts last. Adapters
    return aware times; a naive one is read as local wall time."""
    if ts is None:
        return _EARLIEST
    return ts.astimezone(timezone.utc)


def _naive_utc(since: datetime) -> datetime:
    """``since`` for a column stored as naive UTC (clock.utcnow)."""
    return since.astimezone(timezone.utc).replace(tzinfo=None)


def _naive_local(since: datetime) -> datetime:
    """``since`` for a column stored as naive local wall time (datetime.now(), Postgres now())."""
    return since.astimezone().replace(tzinfo=None)


def _row_before(row: dict, since: datetime) -> bool:
    """True when a batch row (naive local start_time/end_time strings) started before ``since``."""
    raw_ts = row.get("start_time") or row.get("end_time")
    if not raw_ts:
        return False
    try:
        return datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00")).astimezone() < since
    except ValueError:
        return False


# Kinds of footer line that name the same kind of work, for a fallback line
# (footer_jobs.ensure) that says no more than what sort of job holds the GPU.
_SAME_WORK = {
    "video_gen": "video", "video_render": "video", "music_video": "video", "production": "video",
    "image_batch": "image", "image_generation": "image",
    "training": "training", "lora_train": "training",
}


def _work_kind(job: Job) -> str:
    name = job.metadata.get("process_type") or job.kind.value
    return _SAME_WORK.get(name, name)


def _is_progress_line(job: Job) -> bool:
    return bool(job.metadata.get("process_id"))


def _jobs_behind(job: Job) -> set[str]:
    """Ids the job that owns this progress line would have."""
    native_id = str(job.native_id)
    process_id = str(job.metadata.get("process_id"))
    data = job.metadata.get("additional_data") or {}
    ids = {f"{kind}:{process_id}" for kind in ("image_batch", "video_gen", "upscale", "audio")}
    if process_id.startswith("video_style_"):
        ids.add(f"video_analysis:{process_id[len('video_style_'):]}")
    for key, kinds in (
        ("batch_id", ("video_gen", "image_batch")),
        ("music_video_id", ("music_video",)),
        ("production_id", ("production",)),
        ("task_id", ("task", "website", "publish", "outreach")),
    ):
        if data.get(key):
            ids.update(f"{kind}:{data[key]}" for kind in kinds)
    if data.get("kind") == "cast_training" and data.get("subject_id"):
        ids.add(f"lora_train:{data['subject_id']}")
    if job.kind == JobKind.OUTREACH:
        ids.add(f"outreach:{native_id}")
    return ids


def _under_way(job: Job) -> bool:
    """Running, or in line to run. False for a draft, a stage that waits for a
    person, and a task set for later, which the Tasks page keeps."""
    md = job.metadata
    if job.kind in (JobKind.MUSIC_VIDEO, JobKind.PRODUCTION):
        return job.status == JobStatus.RUNNING
    if job.status == JobStatus.PENDING and (md.get("waiting") or md.get("next_run_at")):
        return False
    return job.status.is_active


def _distinct(jobs: list[Job]) -> list[Job]:
    """Each piece of work once, under the job a person can act on.

    A batch reports as a job and again as its clip's progress line, its GPU
    claim's fallback line and the task that started it; those are dropped while
    their job is listed. A
    line with no job of its own stays. ``cancellable`` becomes whether a cancel
    stops the work (job_cancel.can_cancel).
    """
    from backend.services.job_cancel import can_cancel

    jobs = [j for j in jobs if _under_way(j)]
    owners = {j.id: j for j in jobs if not _is_progress_line(j)}
    # A task that handed its work to a batch or a trainer: that job has the progress.
    owners = {id_: j for id_, j in owners.items() if j.metadata.get("follows") not in owners}
    training_ids = {j.metadata.get("job_id") for j in owners.values() if j.kind == JobKind.TRAINING}
    clips = {j.metadata.get("current_item") for j in owners.values() if j.kind == JobKind.VIDEO_GEN}
    kept: dict[str, Job] = dict(owners)
    lines = [j for j in jobs if _is_progress_line(j)]
    for line in lines:
        process_id = line.metadata.get("process_id")
        if process_id in training_ids or process_id in clips or _jobs_behind(line) & owners.keys():
            continue
        kept.setdefault(line.id, line)

    def is_fallback(job: Job) -> bool:
        return bool(job.metadata.get("fallback") or (job.metadata.get("additional_data") or {}).get("fallback"))

    reported = {_work_kind(j) for j in kept.values() if not is_fallback(j)}
    out = [j for j in kept.values() if not is_fallback(j) or _work_kind(j) not in reported]
    for job in out:
        job.cancellable = can_cancel(job)
    return out


def _parse_kinds(raw: str | None) -> set[JobKind]:
    """Parse ?kind=task,training into a set of JobKind. Empty/None = all kinds."""
    if not raw:
        return set(_COLLECTORS.keys())
    selected = set()
    for piece in raw.split(","):
        piece = piece.strip()
        if not piece:
            continue
        try:
            selected.add(JobKind(piece))
        except ValueError:
            logger.warning("/api/jobs: ignoring unknown kind %r", piece)
    return selected or set(_COLLECTORS.keys())


def _parse_statuses(raw: str | None) -> set[JobStatus] | None:
    """Parse ?status=running,failed. None = no filter."""
    if not raw:
        return None
    selected = set()
    for piece in raw.split(","):
        piece = piece.strip()
        if not piece:
            continue
        try:
            selected.add(JobStatus(piece))
        except ValueError:
            logger.warning("/api/jobs: ignoring unknown status %r", piece)
    return selected or None


def _parse_since(raw: str | None) -> datetime | None:
    """?since= as an aware time; one without an offset is read as local wall time."""
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone()
    except ValueError:
        logger.warning("/api/jobs: bad since %r — ignoring", raw)
        return None


# ---------- routes -----------------------------------------------------------

@unified_jobs_resource_bp.route("", methods=["GET"])
@unified_jobs_resource_bp.route("/", methods=["GET"])
def list_jobs():
    """List jobs across every kind, with optional filters.

    Query params:
        kind     comma-separated JobKind values (default = all)
        status   comma-separated JobStatus values (default = no filter)
        since    ISO 8601 timestamp; only jobs updated/created after (default = none)
        limit    cap per-kind row pull (default 100, max 500)
        per_kind 1 keeps up to ``limit`` jobs of every kind; otherwise the
                 merged list is cut to ``limit``, where one busy kind can
                 crowd out the rest

    Returns a dict with `jobs` (list of Job dicts) and `total` (length).
    Sort order: most-recently-updated first across all kinds.
    """
    kinds = _parse_kinds(request.args.get("kind"))
    status_filter = _parse_statuses(request.args.get("status"))
    since = _parse_since(request.args.get("since"))

    try:
        limit = int(request.args.get("limit", _DEFAULT_LIMIT))
    except (TypeError, ValueError):
        limit = _DEFAULT_LIMIT
    limit = max(1, min(limit, _MAX_LIMIT))

    jobs: list[Job] = []
    for kind in kinds:
        collector = _COLLECTORS.get(kind) or _NAMED_COLLECTORS.get(kind)
        if collector is None:
            continue
        try:
            for job in collector(since=since, limit=limit):
                if status_filter is None or job.status in status_filter:
                    jobs.append(job)
        except Exception as e:
            logger.exception("/api/jobs: collector for %s failed: %s", kind.value, e)

    # Most recent activity first: finished_at if terminal, else started_at.
    jobs.sort(key=lambda j: _sortable_time(j.finished_at or j.started_at), reverse=True)
    if request.args.get("per_kind") not in ("1", "true"):
        jobs = jobs[:limit]

    return jsonify({
        "jobs": [j.to_dict() for j in jobs],
        "total": len(jobs),
        "applied_filters": {
            "kind": sorted(k.value for k in kinds),
            "status": sorted(s.value for s in status_filter) if status_filter else None,
            "since": wire_time(since),
            "limit": limit,
        },
    }), 200


@unified_jobs_resource_bp.route("/active", methods=["GET"])
def active_jobs():
    """Currently in-flight jobs (status in pending/running/paused).

    Convenience wrapper over list_jobs with a fixed status filter — saves
    the dashboard from constructing the query string and saves a sort.

    ``distinct=1`` is the footer's job list: every kind unless ``kind`` names
    some, running work first, each piece of work once (``_distinct``).
    """
    distinct = request.args.get("distinct") in ("1", "true")
    kinds = _parse_kinds(request.args.get("kind"))
    if distinct and not request.args.get("kind"):
        kinds |= _NAMED_COLLECTORS.keys()
    try:
        limit = int(request.args.get("limit", _DEFAULT_LIMIT))
    except (TypeError, ValueError):
        limit = _DEFAULT_LIMIT
    limit = max(1, min(limit, _MAX_LIMIT))

    active = []
    for kind in kinds:
        collector = _COLLECTORS.get(kind) or _NAMED_COLLECTORS.get(kind)
        if collector is None:
            continue
        try:
            for job in collector(since=None, limit=limit):
                if job.status.is_active:
                    active.append(job)
        except Exception as e:
            logger.exception("/api/jobs/active: collector %s failed: %s", kind.value, e)

    active.sort(key=lambda j: _sortable_time(j.started_at), reverse=True)
    if distinct:
        active = _distinct(active)
        active.sort(key=lambda j: j.status != JobStatus.RUNNING)
    active = active[:limit]

    return jsonify({
        "jobs": [j.to_dict() for j in active],
        "total": len(active),
    }), 200


@unified_jobs_resource_bp.route("/summary", methods=["GET"])
def jobs_summary():
    """Counts per (kind, status) for the Tasks/Jobs page header chips.

    Cheap pull — runs the active collector under the hood and tallies. Not
    suitable for big-history queries; that's what /api/jobs/history will
    serve once Phase 5 lands.
    """
    counts: dict[str, dict[str, int]] = {}
    total_active = 0
    total_terminal_24h = 0
    now = datetime.now(timezone.utc)

    for kind, collector in _COLLECTORS.items():
        try:
            for job in collector(since=None, limit=_MAX_LIMIT):
                bucket = counts.setdefault(kind.value, {})
                bucket[job.status.value] = bucket.get(job.status.value, 0) + 1
                if job.status.is_active:
                    total_active += 1
                elif job.finished_at and (now - job.finished_at.astimezone(timezone.utc)).total_seconds() < 86400:
                    total_terminal_24h += 1
        except Exception as e:
            logger.exception("/api/jobs/summary: collector %s failed: %s", kind.value, e)

    return jsonify({
        "by_kind": counts,
        "total_active": total_active,
        "total_terminal_24h": total_terminal_24h,
    }), 200


@unified_jobs_resource_bp.route("/history", methods=["GET"])
def job_history():
    """Paginated terminal-job history from the job_history table.

    Persists across backend restart (unlike the in-memory active list).
    Default retention is keep-forever per the data retention plan; opt-in
    pruners are wired separately under a Settings → Data Retention surface.

    Query params:
        kind     filter to one kind (single value, not multi)
        status   filter to one terminal status (completed/failed/cancelled)
        limit    page size (default 100, max 500)
        offset   pagination offset
    """
    from backend.services.job_history_service import list_history

    kind = request.args.get("kind")
    status = request.args.get("status")
    try:
        limit = int(request.args.get("limit", _DEFAULT_LIMIT))
    except (TypeError, ValueError):
        limit = _DEFAULT_LIMIT
    limit = max(1, min(limit, _MAX_LIMIT))

    try:
        offset = int(request.args.get("offset", 0))
    except (TypeError, ValueError):
        offset = 0
    offset = max(0, offset)

    rows = list_history(kind=kind, status=status, limit=limit, offset=offset)
    return jsonify({
        "history": rows,
        "total": len(rows),
        "applied_filters": {
            "kind": kind,
            "status": status,
            "limit": limit,
            "offset": offset,
        },
    }), 200


@unified_jobs_resource_bp.route("/history", methods=["DELETE"])
def clear_job_history():
    """Clear terminal-job history from the job_history table for specific kinds.

    Query params:
        kind     comma-separated list of JobKind values or custom strings to clear
    """
    from backend.services.job_history_service import clear_history

    kind_raw = request.args.get("kind")
    if not kind_raw:
        return jsonify({"error": "kind parameter is required"}), 400

    kinds = [k.strip() for k in kind_raw.split(",") if k.strip()]
    if not kinds:
        return jsonify({"error": "kind parameter cannot be empty"}), 400

    deleted_count = clear_history(kinds)
    return jsonify({
        "deleted": deleted_count,
        "kinds": kinds,
    }), 200


@unified_jobs_resource_bp.route("/gate", methods=["GET"])
def gate_snapshot():
    """Cross-surface traffic-light snapshot.

    Returns the JobOperationGate state — which kinds are in-progress,
    which one (if any) currently holds GPU exclusivity, the cooldown
    remaining after a recent GPU release. The Jobs and Activity pages
    poll this to surface "GPU busy — try again later" banners; the
    Video Editor's Render button reads it before submitting.

    See backend/services/job_operation_gate.py for the gate semantics.
    """
    from backend.services.job_operation_gate import get_gate
    return jsonify(get_gate().snapshot()), 200


@unified_jobs_resource_bp.route("/queue", methods=["GET"])
def queue_snapshot():
    """The job arbiter's line: what waits for the GPU in order, what is paused
    for interactive work, what runs, and any swarm GPU hold.

    ``enabled`` is the job order setting; with it off the lists are empty and
    the Activity page shows nothing extra. See backend/services/job_arbiter.py.
    """
    from backend.services import job_arbiter
    return jsonify(job_arbiter.snapshot()), 200


@unified_jobs_resource_bp.route("/queue/<ticket_id>/move", methods=["POST"])
def queue_move(ticket_id: str):
    """Move a waiting item one place: body {"direction": "up" | "down"}.

    409 with the reason when job order is off or the item no longer waits.
    """
    from backend.services import job_arbiter
    direction = str((request.get_json(silent=True) or {}).get("direction") or "")
    try:
        return jsonify(job_arbiter.move(ticket_id, direction)), 200
    except job_arbiter.QueueError as e:
        return jsonify({"error": str(e)}), 409


@unified_jobs_resource_bp.route("/queue/<ticket_id>/run-now", methods=["POST"])
def queue_run_now(ticket_id: str):
    """Let an item waiting on a swarm agent's GPU hold go ahead (it unloads the agent's model)."""
    from backend.services import job_arbiter
    try:
        return jsonify(job_arbiter.run_now(ticket_id)), 200
    except job_arbiter.QueueError as e:
        return jsonify({"error": str(e)}), 409


@unified_jobs_resource_bp.route("/<path:job_id>/cancel", methods=["POST"])
def cancel_job_route(job_id: str):
    """Cancel a job by id, dispatched per-kind.

    Returns 200 with `{cancelled: true, id}` on success, 200 with
    `{cancelled: false, id, reason}` if the kind doesn't support cancel
    or the underlying transport refused. 4xx only on malformed input.
    """
    try:
        kind, native_id = parse_job_id(job_id)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    from backend.services.job_cancel import cancel_job
    ok = cancel_job(kind, native_id)
    return jsonify({
        "id": job_id,
        "cancelled": ok,
        "reason": None if ok else "Cancel transport refused or kind not cancellable",
    }), 200


def _set_paused(job_id: str, paused: bool):
    try:
        kind, native_id = parse_job_id(job_id)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    from backend.services.job_pause import resume_refusal, set_paused
    refused = None if paused else resume_refusal(kind, native_id)
    if refused:
        return jsonify({"id": job_id, "resumed": False, "reason": refused}), 200
    ok = set_paused(kind, native_id, paused)
    word = "paused" if paused else "resumed"
    return jsonify({
        "id": job_id,
        word: ok,
        "reason": None if ok else f"This job cannot be {word} in its current state",
    }), 200


@unified_jobs_resource_bp.route("/<path:job_id>/pause", methods=["POST"])
def pause_job_route(job_id: str):
    """Hold a job without losing it: a video batch (it finishes the clip in
    progress first) or a scheduled job. ``{paused: false, reason}`` for a
    kind that cannot be paused."""
    return _set_paused(job_id, True)


@unified_jobs_resource_bp.route("/<path:job_id>/resume", methods=["POST"])
def resume_job_route(job_id: str):
    """Let a paused video batch run again; it goes to the back of the line and
    renders the clips it has not finished."""
    return _set_paused(job_id, False)


@unified_jobs_resource_bp.route("/<path:job_id>/settings", methods=["GET"])
def job_settings_route(job_id: str):
    """What a job was made with, for the Jobs page's editor: ``fields`` with
    their values, ``job`` to save it again as a new one, ``adjust`` for the
    page that opens with it filled in (backend/services/job_settings.py)."""
    from backend.services.job_settings import settings_for

    try:
        kind, native_id = parse_job_id(job_id)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    try:
        found = settings_for(kind, native_id)
    except (TypeError, ValueError):
        found = None
    if found is None:
        return jsonify({"error": f"Job not found: {job_id}"}), 404
    return jsonify({"id": job_id, **found}), 200


@unified_jobs_resource_bp.route("/<path:job_id>", methods=["GET"])
def job_detail(job_id: str):
    """Fetch one job by wire-format id ('kind:native_id').

    `<path:job_id>` rather than `<string:>` because some kinds (UNIFIED_PROGRESS)
    use process_ids that legitimately contain slashes.
    """
    try:
        kind, native_id = parse_job_id(job_id)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    job = get_job(kind, native_id)
    if job is None:
        # A progress-map job is dropped a minute after it ends; its terminal
        # record stays in job_history, under unified:<id> for a render.
        if kind in (JobKind.VIDEO_RENDER, JobKind.UNIFIED_PROGRESS):
            from backend.services.job_history_service import history_job
            record = history_job(f"{JobKind.UNIFIED_PROGRESS.value}:{native_id}", as_kind=kind)
            is_render = (record or {}).get("metadata", {}).get("process_type") == "video_render"
            if record is not None and is_render == (kind == JobKind.VIDEO_RENDER):
                return jsonify(record), 200
        return jsonify({"error": f"Job not found: {job_id}"}), 404

    return jsonify(job.to_dict()), 200
