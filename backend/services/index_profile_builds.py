"""Starting, stopping and sizing the build of an index profile's projection.

A build reads every INDEXED document of the registry into the profile's own
table (indexing_service.build_document_into_profile), a batch at a time on the
indexing queue (backend/tasks/index_profile_tasks.py), so ordinary indexing
interleaves with it. Its record (index_profiles.update_build) carries a
generation id: switching the profile off, or starting the build again, retires
every batch of the previous run.
"""

import logging
import os
import shutil
import time
import uuid
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# Space left free after the projection's estimated size, and the floor below
# which a running build stops rather than fill the disk.
DISK_MARGIN_BYTES = 2 * 1024 ** 3
DISK_FLOOR_BYTES = int(1.5 * 1024 ** 3)


class BuildRefused(RuntimeError):
    """The build cannot start; the message is for the person who asked."""


def _gb(n: float) -> str:
    return f"{n / 1024 ** 3:.1f} GB"


def _database_disk_free() -> int:
    """Free bytes where the database keeps its tables (this checkout's disk if that is unreadable)."""
    path = None
    try:
        from backend.services.indexing_service import _pg_connect
        conn = _pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT setting FROM pg_settings WHERE name = 'data_directory'")
                row = cur.fetchone()
                path = row[0] if row and row[0] else None
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        logger.debug("data_directory unreadable: %s", e)
    for candidate in (path, os.environ.get("GUAARDVARK_ROOT"), os.getcwd()):
        if candidate and os.path.exists(candidate):
            try:
                return shutil.disk_usage(candidate).free
            except OSError:
                continue
    return shutil.disk_usage("/").free


def estimate_bytes(profile) -> Optional[int]:
    """Disk the profile's projection will take, scaled from the base table.

    Passages scale inversely with their size, and a row's size is dominated by
    its vector and metadata, not its text, so the base table's bytes per row
    carry over. The base table also holds rows of documents no longer in the
    registry, which makes this an over-estimate, the safe side for a disk check.
    """
    from backend.services.index_profiles import BASE_CHUNK_CHARS
    from backend.services.indexing_service import _pg_connect, _pg_table_name
    table = _pg_table_name(None, None)
    if not table:
        return None
    try:
        conn = _pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_total_relation_size(%s::regclass)", (f'"data_{table}"',))
                base_bytes = int(cur.fetchone()[0] or 0)
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not size the base index: %s", e)
        return None
    return int(base_bytes * BASE_CHUNK_CHARS / max(100, int(profile.chunk_chars or BASE_CHUNK_CHARS)))


def check_disk(profile) -> Dict[str, Any]:
    """Refuse a build that would not fit, with the numbers."""
    need = estimate_bytes(profile)
    free = _database_disk_free()
    if need is not None and free < need + DISK_MARGIN_BYTES:
        raise BuildRefused(
            f"Building the {profile.name} profile needs about {_gb(need)} of disk, and "
            f"{_gb(free)} is free (it keeps {_gb(DISK_MARGIN_BYTES)} spare). "
            f"Free some space, or give the profile larger passages, which take less."
        )
    return {"estimate_bytes": need, "free_bytes": free}


def _registry_total() -> int:
    from backend.models import Document
    return Document.query.filter(Document.index_status == "INDEXED").count()


def start_build(name: str) -> Dict[str, Any]:
    """Drop the profile's old table and build it again from the registry. Raises BuildRefused."""
    from backend.services import index_profiles as ip
    from backend.services.indexing_service import (
        _profile_indexes, _profile_lock, _vector_backend, drop_vector_store,
    )
    profile = ip.get_profile(name)
    if profile is None:
        raise BuildRefused(f"There is no index profile named {name}.")
    if name == ip.BASE_PROFILE:
        raise BuildRefused("The default profile is the base index; it is kept by indexing itself.")
    if _vector_backend() != "pgvector":
        raise BuildRefused("Index profiles need the pgvector store; this install uses the file-backed one.")
    sizing = check_disk(profile)

    previous = ip.build_state(name)
    if previous.get("job_id"):
        _close_job(previous["job_id"], "Replaced by a new build")
    drop_vector_store(profile=name)
    with _profile_lock:
        for key in [k for k in _profile_indexes if f"_{name}_" in k.split("|", 1)[0]]:
            _profile_indexes.pop(key, None)

    total = _registry_total()
    job_id = None
    try:
        from backend.utils.unified_progress_system import ProcessType, get_unified_progress
        job_id = get_unified_progress().create_process(
            ProcessType.INDEXING,
            f"Building the {name} index profile",
            additional_data={"operation": "index_profile_build", "profile": name, "total": total},
        )
    except Exception:  # noqa: BLE001 - the build still runs without a footer row
        logger.warning("Could not open a progress row for the %s build", name, exc_info=True)

    generation = uuid.uuid4().hex
    chain = uuid.uuid4().hex
    rec = ip.update_build(
        name, status="building", generation=generation, chain=chain, done=0, failed=0, skipped=0,
        total=total, cursor=0, started_at=time.time(), finished_at=None, error=None,
        last_error=None, job_id=job_id, estimate_bytes=sizing.get("estimate_bytes"),
        chunk_chars=profile.chunk_chars,
    )
    from backend.tasks.index_profile_tasks import build_profile
    build_profile.apply_async((name, generation, 0, chain), queue="indexing")
    logger.info("Index profile %s: build started over %d document(s)", name, total)
    return rec


def stop_build(name: str, reason: str = "Switched off") -> Dict[str, Any]:
    """Stop keeping the profile: its batches stop, its table stays unread until a rebuild."""
    from backend.services import index_profiles as ip
    rec = ip.build_state(name)
    if rec.get("job_id") and rec.get("status") == "building":
        _close_job(rec["job_id"], reason)
    return ip.update_build(name, status="off", generation=None, stopped_at=time.time())


def _close_job(job_id: str, message: str) -> None:
    try:
        from backend.utils.unified_progress_system import get_unified_progress
        get_unified_progress().cancel_process(job_id, message)
    except Exception:  # noqa: BLE001
        pass
