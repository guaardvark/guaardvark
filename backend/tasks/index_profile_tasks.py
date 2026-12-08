"""The build of an index profile's projection, one batch of documents per task.

Each batch re-queues the next on the indexing queue, so documents uploaded
meanwhile are indexed between batches instead of waiting hours; every document
yields to a running chat turn (job_arbiter), and the build waits while indexing
is paused. A batch whose generation no longer matches the profile's build
record (switched off, or started again) does nothing.
"""

import logging
import time
import uuid

from celery import shared_task

logger = logging.getLogger(__name__)

BATCH = 10
PAUSED_RETRY_S = 60
GPU_RETRY_S = 120
# Stop instead of grinding on when most documents fail: the cause is then the
# machine (embedding service down, database refusing writes), not the files.
FAIL_STOP_MIN = 50
FAIL_STOP_RATIO = 0.5


def _gpu_short() -> bool:
    from backend.services.indexing_service import _under_resource_pressure
    return _under_resource_pressure()


def _current(name: str, generation: str, chain: str) -> bool:
    """This batch belongs to the profile's running build and to its live chain of
    batches (resume_profile_builds starts a new chain and retires the old one)."""
    from backend.services.index_profiles import build_state
    rec = build_state(name)
    return (rec.get("status") == "building" and rec.get("generation") == generation
            and rec.get("chain") == chain)


def _report(rec: dict, message: str) -> None:
    job_id = rec.get("job_id")
    if not job_id:
        return
    try:
        from backend.utils.unified_progress_system import get_unified_progress
        processed = int(rec.get("done") or 0) + int(rec.get("failed") or 0) + int(rec.get("skipped") or 0)
        total = max(1, int(rec.get("total") or 0))
        get_unified_progress().update_process(
            job_id, min(99, int(processed * 100 / total)), message,
            additional_data={"operation": "index_profile_build", "processed": processed,
                             "total": rec.get("total"), "failed": rec.get("failed")})
    except Exception:  # noqa: BLE001
        pass


def _finish(name: str, *, error: str = None) -> dict:
    from backend.services.index_profiles import update_build
    if not error:
        try:
            from backend.services.indexing_service import copy_text_records_into_profile
            copied = copy_text_records_into_profile(name)
            if copied:
                logger.info("Index profile %s: %d text record(s) copied from the base", name, copied)
        except Exception as e:  # noqa: BLE001 - the documents are in; the records are extra
            logger.warning("Index profile %s: text records not copied: %s", name, e)
    rec = update_build(name, status="failed" if error else "built", error=error,
                       finished_at=time.time())
    if rec.get("job_id"):
        try:
            from backend.utils.unified_progress_system import get_unified_progress
            progress = get_unified_progress()
            if error:
                progress.error_process(rec["job_id"], f"The {name} profile was not built: {error}")
            else:
                progress.complete_process(
                    rec["job_id"],
                    f"The {name} profile is built: {rec.get('done', 0)} document(s)"
                    + (f", {rec['failed']} failed" if rec.get("failed") else "")
                    + (f", {rec['skipped']} without text" if rec.get("skipped") else ""))
        except Exception:  # noqa: BLE001
            pass
    logger.info("Index profile %s: build %s", name, "failed: " + error if error else "finished")
    return rec


@shared_task(name="indexing.build_profile")
def build_profile(name: str, generation: str, after_id: int = 0, chain: str = "") -> dict:
    from backend.app import get_or_create_app
    app = get_or_create_app()
    with app.app_context():
        return _build_batch(name, generation, int(after_id or 0), chain)


def _build_batch(name: str, generation: str, after_id: int, chain: str) -> dict:
    from backend.models import Document, db
    from backend.services import job_arbiter
    from backend.services.index_profile_builds import DISK_FLOOR_BYTES, _database_disk_free
    from backend.services.index_profiles import build_state, get_profile, update_build
    from backend.services.indexing_service import build_document_into_profile, is_indexing_paused

    if not _current(name, generation, chain):
        return {"stopped": "switched off or superseded"}
    if is_indexing_paused():
        build_profile.apply_async((name, generation, after_id, chain), queue="indexing", countdown=PAUSED_RETRY_S)
        _report(update_build(name, waiting="indexing_paused"), "Waiting: indexing is paused")
        return {"waiting": "indexing paused"}
    if _gpu_short():
        # The same rule as catch-up indexing: embed only while the card has room,
        # so a build never pushes the embedder out beside a loaded chat model.
        build_profile.apply_async((name, generation, after_id, chain), queue="indexing", countdown=GPU_RETRY_S)
        _report(update_build(name, waiting="gpu_busy"), "Waiting: the GPU is busy")
        return {"waiting": "gpu busy"}
    if _database_disk_free() < DISK_FLOOR_BYTES:
        return _finish(name, error="the disk is nearly full; the build stopped before filling it")
    profile = get_profile(name)
    if profile is None:
        return _finish(name, error="the profile no longer exists")

    docs = (Document.query.filter(Document.index_status == "INDEXED", Document.id > after_id)
            .order_by(Document.id).limit(BATCH).all())
    if not docs:
        return _finish(name)
    update_build(name, waiting=None)

    cursor = after_id
    rec = build_state(name)
    for doc in docs:
        if not _current(name, generation, chain):
            return {"stopped": "switched off or superseded"}
        if _gpu_short():
            # Stop mid-batch when a chat model or a render takes the card back.
            build_profile.apply_async((name, generation, cursor, chain), queue="indexing", countdown=GPU_RETRY_S)
            _report(update_build(name, waiting="gpu_busy"), "Waiting: the GPU is busy")
            return {"waiting": "gpu busy"}
        job_arbiter.yield_point("indexing", doc.id, label=f"Building the {name} index profile")
        # Counted per document: the record is the build's progress and its
        # heartbeat (resume_profile_builds restarts a build whose record went quiet).
        changes = {"cursor": doc.id}
        try:
            _rows, why = build_document_into_profile(profile, doc)
            changes["skipped_add" if why else "done_add"] = 1
        except Exception as e:  # noqa: BLE001 - one document never stops the build
            changes["failed_add"] = 1
            changes["last_error"] = f"{doc.filename}: {e}"[:300]
            logger.warning("Index profile %s: document %s failed: %s", name, doc.id, e)
        cursor = doc.id
        db.session.expire_all()
        rec = update_build(name, **changes)

    if not _current(name, generation, chain):
        return {"stopped": "switched off or superseded"}
    processed = int(rec.get("done") or 0) + int(rec.get("failed") or 0) + int(rec.get("skipped") or 0)
    if processed >= FAIL_STOP_MIN and int(rec.get("failed") or 0) > processed * FAIL_STOP_RATIO:
        return _finish(name, error=f"most documents failed; the last: {rec.get('last_error')}")
    _report(rec, f"Building the {name} profile: {processed} / {rec.get('total')} documents")
    build_profile.apply_async((name, generation, cursor, chain), queue="indexing")
    return {"processed": processed, "cursor": cursor}


# A build whose record has not changed for this long lost its batch chain
# (the worker restarted mid-batch) and is picked up again at its cursor. Every
# document and every paused wait updates the record, so a live build never
# looks this quiet.
STALL_S = 15 * 60


@shared_task(name="indexing.resume_profile_builds")
def resume_profile_builds() -> dict:
    from backend.app import get_or_create_app
    app = get_or_create_app()
    with app.app_context():
        from backend.services.index_profiles import builds, update_build
        resumed = []
        for name, rec in builds().items():
            if rec.get("status") != "building" or not rec.get("generation"):
                continue
            if time.time() - float(rec.get("updated_at") or 0) < STALL_S:
                continue
            chain = uuid.uuid4().hex
            update_build(name, resumed_at=time.time(), chain=chain)
            build_profile.apply_async((name, rec["generation"], int(rec.get("cursor") or 0), chain),
                                      queue="indexing")
            logger.info("Index profile %s: build picked up again after document %s", name, rec.get("cursor"))
            resumed.append(name)
        return {"resumed": resumed}
