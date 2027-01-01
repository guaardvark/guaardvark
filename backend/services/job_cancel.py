"""Per-kind cancel dispatch.

The unified Tasks/Jobs page surfaces a single Cancel button regardless
of what kind of job a user is looking at — but the actual transport to
cancel a Task is different from a TrainingJob (PID SIGTERM) or a
VideoRender (ffmpeg SIGTERM) or a UnifiedProgress in-memory event.

This module owns that dispatch. cancel_job(kind, native_id) returns
True on success, False on a clean failure (job not found, not
cancellable, transport unavailable). Exceptions don't escape; this is
called from an API endpoint that should always return JSON, never crash.

Adds a new kind = add an entry to CANCEL_DISPATCH below + a new
_cancel_<kind>() function. The API layer doesn't change.
"""
from __future__ import annotations

import logging
from typing import Callable

from backend.services.job_types import Job, JobKind

logger = logging.getLogger(__name__)


def _cancel_task(native_id: str) -> bool:
    """Cancel a Task row.

    Two cases: (a) Task ran via Celery (job_id == celery_task_id) → use
    Celery's revoke transport; (b) Task ran via the legacy threaded
    executor → mark the row cancelled and trust the executor's poll loop
    to notice on next iteration. The legacy path is best-effort; users
    on it may need to wait up to one poll cycle for the cancel to land.
    """
    try:
        from backend.models import Task as DBTask, db
    except ImportError:
        return False

    task = db.session.get(DBTask, int(native_id))
    if task is None:
        return False
    if task.status in ("completed", "failed", "cancelled"):
        # Already terminal — nothing to cancel, but caller's intent is satisfied.
        return True

    # A render batch handed to the backend's own queue is stopped there; its
    # Celery task ended when it handed the batch over.
    try:
        from backend.services import job_handoff
        if job_handoff.is_handoff(task.type):
            job_handoff.cancel(task.type, task.handler_config)
    except Exception as e:
        logger.warning("cancel_task: could not cancel the batch of Task #%s: %s", task.id, e)

    # (a) Try Celery revoke first if the Task carries a celery task id.
    celery_task_id = getattr(task, "job_id", None)
    if celery_task_id:
        try:
            from backend.celery_app import celery
            celery.control.revoke(celery_task_id, terminate=True, signal="SIGTERM")
            logger.info("cancel_task: revoked Celery task %s for Task #%s", celery_task_id, task.id)
        except Exception as e:
            logger.warning("cancel_task: Celery revoke failed for %s (%s); falling back to flag-only", celery_task_id, e)

    # (b) Always mark the row cancelled too — the legacy executor polls
    # this column to know when to bail; the Celery path also benefits as
    # a final cleanup if revoke arrived after the worker had already
    # picked up the task.
    try:
        task.status = "cancelled"
        db.session.commit()
        return True
    except Exception as e:
        logger.exception("cancel_task: DB commit failed for Task #%s: %s", task.id, e)
        try:
            db.session.rollback()
        except Exception:
            pass
        return False


def _cancel_training(native_id: str) -> bool:
    """Cancel a TrainingJob the way the Training page does (training routes'
    ``_cancel``): mark the row first, so the task reading the status ends as
    cancelled rather than failed, then stop the trainer and drop a queued task.

    The recorded pid is only signalled through ``stop_trainer``, which checks it
    still is a trainer: a row left active by a worker that died keeps a pid that
    may belong to another program by now. The task is revoked without
    terminate; a running one notices the cancel and releases the GPU itself.
    """
    try:
        from backend.models import TrainingJob, db
    except ImportError:
        return False

    job = db.session.get(TrainingJob, int(native_id))
    if job is None:
        return False
    if job.status in ("completed", "failed", "cancelled"):
        return True

    try:
        job.status = "cancelled"
        if hasattr(job, "error_message"):
            job.error_message = "Cancelled by user"
        pid, job.pid = getattr(job, "pid", None), None
        db.session.commit()
    except Exception:
        db.session.rollback()
        return False

    if pid:
        try:
            from backend.services.training_runner import stop_trainer
            if stop_trainer(pid):
                logger.info("cancel_training: stopped trainer pid %s for TrainingJob %s", pid, job.id)
            else:
                logger.info("cancel_training: pid %s is not a running trainer for TrainingJob %s", pid, job.id)
        except Exception as e:
            logger.warning("cancel_training: stopping pid %s failed (%s)", pid, e)

    if job.celery_task_id:
        try:
            from backend.celery_app import celery
            celery.control.revoke(job.celery_task_id)
        except Exception as e:
            logger.warning("cancel_training: Celery revoke failed (%s)", e)
    return True


def _cancel_unified_progress(native_id: str) -> bool:
    """Cancel an in-memory UnifiedProgress process via the existing transport.

    Work that shows on an entry of its own (footer_jobs) is asked to stop and
    closes that entry itself; Cast pictures go through the member's own cancel.

    False for a process nothing knows or one that already ended, so an ended
    job is not rewritten as cancelled and the caller is not told it was.
    """
    try:
        from backend.utils.unified_progress_system import get_unified_progress
    except ImportError:
        return False
    try:
        ups = get_unified_progress()
        state = ups.get_job_status(native_id)
        if state is None or state.get("is_complete"):
            return False
        from backend.services import footer_jobs
        if footer_jobs.request_stop(native_id):
            return True
        additional = state.get("additional_data") or {}
        if _production_of(additional) is not None:
            return _cancel_production(str(_production_of(additional)))
        if _is_cast_pictures(additional):
            from backend.services.character_generation_cancel import cancel_character_generation
            return bool(cancel_character_generation(int(additional["subject_id"])).get("cancelled"))
        return bool(ups.cancel_process(native_id, "CANCELLED"))
    except Exception as e:
        logger.warning("cancel_unified_progress: %s failed (%s)", native_id, e)
    return False


def _is_cast_pictures(additional: dict) -> bool:
    """A progress entry of Cast Studio drawing a member's sample pictures."""
    return bool(additional.get("subject_id")) and (
        additional.get("kind") == "cast_character_gen"
        or additional.get("operation") in ("generate_samples", "regen_sample")
    )


def _cancel_self_improvement(native_id: str) -> bool:
    """Self-improvement runs are cooperative — flag the row and let the
    runner notice. If a celery task id is on the row we revoke it too."""
    try:
        from backend.models import SelfImprovementRun, db
    except ImportError:
        return False
    row = db.session.get(SelfImprovementRun, int(native_id))
    if row is None:
        return False
    try:
        if hasattr(row, "status"):
            row.status = "cancelled"
        if hasattr(row, "celery_task_id") and row.celery_task_id:
            try:
                from backend.celery_app import celery
                celery.control.revoke(row.celery_task_id, terminate=True)
            except Exception:
                pass
        db.session.commit()
        return True
    except Exception:
        db.session.rollback()
        return False


def _cancel_experiment(native_id: str) -> bool:
    try:
        from backend.models import ExperimentRun, db
    except ImportError:
        return False
    row = db.session.get(ExperimentRun, int(native_id))
    if row is None:
        return False
    try:
        if hasattr(row, "status"):
            row.status = "cancelled"
        db.session.commit()
        return True
    except Exception:
        db.session.rollback()
        return False


def _cancel_demo(native_id: str) -> bool:
    """Demo steps aren't user-cancellable in the current product. Caller
    should not have shown the cancel button (Job.cancellable=False);
    return False so an accidental call surfaces clearly."""
    return False


def _cancel_batch_csv(native_id: str) -> bool:
    """CSV batch — bare-SQL table; no cancel column today, so this is a
    no-op stub. Wire when batch_job_db.py grows a cancel flag (Phase 8
    of the unification handles batch_job_db migration)."""
    logger.info("cancel_batch_csv: stub — batch_csv kind not yet cancellable for %s", native_id)
    return False


def _cancel_music_video(native_id: str) -> bool:
    """Cancel what a music video is doing, as its page does: storyboards being
    drawn, else the video itself."""
    try:
        from backend.models import MusicVideo, db
        from backend.services.music_video_service import MusicVideoService
    except ImportError:
        return False

    mv = db.session.get(MusicVideo, int(native_id))
    if mv is None:
        return False
    if MusicVideoService(db.session).cancel(int(native_id)):
        return True
    return mv.current_stage in ("complete", "cancelled", "failed")


def _cancel_production(native_id: str) -> bool:
    """Cancel a Film Crew production as its page does."""
    from backend.models import Production, db
    from backend.services.production_service import ProductionService
    if ProductionService(db.session).cancel(int(native_id)) is not None:
        return True
    prod = db.session.get(Production, int(native_id))
    return prod is not None and (prod.status or "").startswith("cancelled")


def _production_of(additional: dict):
    """The production a render's progress entry belongs to, or None."""
    return additional.get("production_id")


def _cancel_lora_train(native_id: str) -> bool:
    try:
        from backend.services.lora_train_dispatch import cancel_lora_train
        result = cancel_lora_train(int(native_id))
        return bool(result.get("cancelled"))
    except Exception as e:
        logger.warning("cancel_lora_train: %s failed (%s)", native_id, e)
        return False


def _cancel_video_gen(native_id: str) -> bool:
    """Cancel a batch video generation job."""
    try:
        from backend.services.batch_video_generator import get_batch_video_generator
    except ImportError:
        return False
    try:
        return bool(get_batch_video_generator().cancel_batch(str(native_id)))
    except Exception as e:
        logger.warning("cancel_video_gen: %s failed (%s)", native_id, e)
        return False


def _cancel_image_batch(native_id: str) -> bool:
    """Cancel a queued or running image batch. Files already written stay."""
    try:
        from backend.services.batch_image_generator import get_batch_image_generator
    except ImportError:
        return False
    try:
        return bool(get_batch_image_generator().cancel_batch(str(native_id)))
    except Exception as e:
        logger.warning("cancel_image_batch: %s failed (%s)", native_id, e)
        return False


def _cancel_video_render(native_id: str) -> bool:
    """A video render that shows on an entry of its own (footer_jobs) is asked
    to stop. False for an editor render: nothing here reaches its ffmpeg
    process, which is left for a render queue in the editor
    (plans/2026-04-29-video-editor.md)."""
    from backend.services import footer_jobs
    if footer_jobs.request_stop(str(native_id)):
        return True
    from backend.utils.unified_progress_system import get_unified_progress
    state = get_unified_progress().get_job_status(str(native_id)) or {}
    production = _production_of(state.get("additional_data") or {})
    return production is not None and not state.get("is_complete") and _cancel_production(str(production))


def _cancel_video_analysis(native_id: str) -> bool:
    """Video style analysis: flag the job so the next stage stops before it starts."""
    from backend.services.video_style import jobs
    return jobs.request_cancel(str(native_id))


def _cancel_audio(native_id: str) -> bool:
    """Cancel an Audio Foundry job through its plugin; a stopped plugin has none running."""
    from backend.utils.backend_http import BackendError, request_json
    try:
        request_json("POST", f"/api/audio-foundry/jobs/{native_id}/cancel", own_backend=True)
        return True
    except BackendError as e:
        logger.warning("cancel_audio: %s failed (%s)", native_id, e)
        return False


def _cancel_swarm(native_id: str) -> bool:
    """Stop a running swarm through its plugin; a stopped plugin has none running."""
    from backend.utils.backend_http import BackendError, request_json
    try:
        request_json("POST", "/api/swarm/cancel", payload={"swarm_id": str(native_id)}, own_backend=True)
        return True
    except BackendError as e:
        logger.warning("cancel_swarm: %s failed (%s)", native_id, e)
        return False


def _cancel_upscale(native_id: str) -> bool:
    from backend.services.upscale_supervisor import get_supervisor
    return get_supervisor().cancel(str(native_id)) is not None


CANCEL_DISPATCH: dict[JobKind, Callable[[str], bool]] = {
    JobKind.TASK: _cancel_task,
    JobKind.WEBSITE: _cancel_task,  # website_* runs are Task rows; native_id is the Task id
    JobKind.PUBLISH: _cancel_task,  # connection_publish runs are Task rows too
    JobKind.TRAINING: _cancel_training,
    JobKind.SELF_IMPROVEMENT: _cancel_self_improvement,
    JobKind.EXPERIMENT: _cancel_experiment,
    JobKind.DEMO: _cancel_demo,
    JobKind.BATCH_CSV: _cancel_batch_csv,
    JobKind.VIDEO_GEN: _cancel_video_gen,
    JobKind.MUSIC_VIDEO: _cancel_music_video,
    JobKind.IMAGE_BATCH: _cancel_image_batch,
    JobKind.VIDEO_ANALYSIS: _cancel_video_analysis,
    JobKind.VIDEO_RENDER: _cancel_video_render,
    JobKind.LORA_TRAIN: _cancel_lora_train,
    JobKind.PRODUCTION: _cancel_production,
    JobKind.AUDIO: _cancel_audio,
    JobKind.UPSCALE: _cancel_upscale,
    JobKind.SWARM: _cancel_swarm,
    JobKind.UNIFIED_PROGRESS: _cancel_unified_progress,
}


# Kinds whose dispatch entry is a stub that always refuses.
_NO_TRANSPORT = frozenset({JobKind.DEMO, JobKind.BATCH_CSV})


def can_cancel(job: Job) -> bool:
    """Whether cancelling this job stops its work, not only the line that shows it.

    ``Job.cancellable`` says the state allows it. A progress entry carries no
    more than that: most are only reports, and marking one cancelled leaves
    the work running. This says yes to an entry only when something listens.
    """
    if not job.status.is_active or job.kind in _NO_TRANSPORT or job.kind not in CANCEL_DISPATCH:
        return False
    if job.kind not in (JobKind.UNIFIED_PROGRESS, JobKind.VIDEO_RENDER):
        return bool(job.cancellable)
    from backend.services import footer_jobs
    additional = job.metadata.get("additional_data") or {}
    if footer_jobs.can_stop(additional) or _production_of(additional) is not None:
        return True
    if job.kind == JobKind.VIDEO_RENDER or additional.get("stopping"):
        return False
    if _is_cast_pictures(additional):
        return True
    from backend.utils.unified_progress_system import get_unified_progress
    return get_unified_progress().has_cancel_listener(str(job.native_id))


def cancel_job(kind: JobKind, native_id: str) -> bool:
    """Dispatch a cancel by kind. Returns True on success, False otherwise.

    Never raises — this is called from an HTTP handler that needs JSON
    out, never an exception. Errors are logged.
    """
    fn = CANCEL_DISPATCH.get(kind)
    if fn is None:
        logger.warning("cancel_job: no transport for kind %s", kind)
        return False
    try:
        return bool(fn(native_id))
    except Exception as e:
        logger.exception("cancel_job: transport for %s:%s raised %s", kind.value, native_id, e)
        return False
