"""Background processing of uploaded Cast reference photos.

An upload saves the files and returns at once. Captioning (one vision-model
call per photo) and the vision identity sync run afterwards in the Celery
task ``character.process_refs``, one task per upload.

Each subject has a small status record, ``<STORAGE_DIR>/cast_ref_processing/
<subject_id>.json``, that the Cast Library API serves with the subject as
``ref_processing``. The card reads it after a reload, and a failure stays
visible after the footer job is gone. Counters are per subject, so a second
upload while the first is still processing adds to the same bar; each upload
still captions its own photos, so none are lost.

Record fields: status (queued, running, done, failed), phase (queued,
identity, captioning), done, total, failed (photos the vision model could not
read) with failed_reason, identity_error (the look could not be learned; the
photos were still captioned), error (why nothing was read), outstanding
(uploads not finished yet), updated_at.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

log = logging.getLogger(__name__)

ACTIVE_STATUSES = ("queued", "running")

# A record that has said "queued" or "running" this long without a change
# belongs to a task the broker lost; it is reported as failed. Same ceiling
# the progress system uses for a job that never left the queue.
try:
    from backend.utils.unified_progress_system import QUEUED_CEILING_S as STALE_AFTER_S
except Exception:  # noqa: BLE001
    STALE_AFTER_S = 24 * 3600.0

_thread_lock = threading.Lock()


def identity_marks_for_captions(subject) -> str:
    """Short vision marks for captions; never dump a long invented bible."""
    cfg = getattr(subject, "training_settings_json", None) or {}
    if cfg.get("bible_manual_override"):
        from backend.services.character_bible_from_refs import marks_from_bible
        return marks_from_bible(getattr(subject, "bible", None) or "")
    marks = (cfg.get("bible_identity_marks") or "").strip()
    if marks:
        return marks[:200]
    if cfg.get("bible_vision_grounded") and cfg.get("bible_vision_tags"):
        return ", ".join(cfg["bible_vision_tags"][:12])[:200]
    return ""


def _root() -> Path:
    base = None
    try:
        from flask import current_app
        base = current_app.config.get("STORAGE_DIR")
    except RuntimeError:
        base = None
    if not base:
        from backend.config import STORAGE_DIR
        base = STORAGE_DIR
    return Path(base) / "cast_ref_processing"


def _record_path(subject_id: int) -> Path:
    return _root() / f"{int(subject_id)}.json"


def _read_file(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_file(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


@contextmanager
def _locked(subject_id: int) -> Iterator[dict]:
    """The subject's record, writable; saved on exit. The API process and the
    worker both write it, so the read-modify-write holds a file lock."""
    path = _record_path(subject_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import fcntl
    except ImportError:  # no flock on this platform: in-process lock only
        fcntl = None
    with _thread_lock, open(path.with_suffix(".lock"), "a+") as lock_fh:
        if fcntl is not None:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        try:
            state = _read_file(path)
            state["updated_at"] = time.time()
            yield state
            _write_file(path, state)
        finally:
            if fcntl is not None:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)


def _public(state: dict) -> dict:
    out = {
        "status": state.get("status"),
        "phase": state.get("phase"),
        "done": int(state.get("done") or 0),
        "total": int(state.get("total") or 0),
        "failed": int(state.get("failed") or 0),
        "failed_reason": state.get("failed_reason"),
        "identity_error": state.get("identity_error"),
        "error": state.get("error"),
        "job_ids": list(state.get("job_ids") or []),
        "updated_at": state.get("updated_at"),
    }
    if out["status"] in ACTIVE_STATUSES:
        age = time.time() - float(state.get("updated_at") or 0)
        if age > STALE_AFTER_S:
            out["status"] = "failed"
            out["error"] = out["error"] or "Processing stopped without finishing; the background worker may have been restarted."
    return out


def read_status(subject_id: int) -> Optional[dict]:
    """The subject's processing record as the API shows it, or None if it never had one."""
    path = _record_path(subject_id)
    if not path.is_file():
        return None
    state = _read_file(path)
    return _public(state) if state else None


def forget(subject_id: int) -> None:
    """Drop a deleted subject's record."""
    path = _record_path(subject_id)
    path.unlink(missing_ok=True)
    path.with_suffix(".lock").unlink(missing_ok=True)


def enqueue(subject_id: int, count: int, job_id: Optional[str]) -> dict:
    """Count an upload of ``count`` photos that a task is about to process."""
    with _locked(subject_id) as st:
        active = st.get("status") in ACTIVE_STATUSES and int(st.get("outstanding") or 0) > 0
        if not active:
            # A fresh run: the previous result (and its error) no longer describes the photos.
            st.clear()
            st.update({"status": "queued", "phase": "queued", "done": 0, "total": 0,
                       "failed": 0, "failed_reason": None, "identity_error": None,
                       "outstanding": 0, "error": None, "job_ids": [],
                       "updated_at": time.time()})
        st["outstanding"] = int(st.get("outstanding") or 0) + 1
        st["total"] = int(st.get("total") or 0) + int(count)
        if job_id:
            st["job_ids"] = (list(st.get("job_ids") or []) + [job_id])[-10:]
        return _public(st)


def not_started(subject_id: int, count: int, reason: str) -> dict:
    """Undo :func:`enqueue` for an upload whose task never reached the worker."""
    with _locked(subject_id) as st:
        st["outstanding"] = max(0, int(st.get("outstanding") or 0) - 1)
        st["total"] = max(0, int(st.get("total") or 0) - int(count))
        st["error"] = reason
        if st["outstanding"] == 0:
            st["status"] = "failed"
            st["phase"] = None
        return _public(st)


def _update(subject_id: int, **changes: Any) -> dict:
    with _locked(subject_id) as st:
        for key, value in changes.items():
            if key in ("done", "total", "failed"):
                st[key] = int(st.get(key) or 0) + int(value)
            else:
                st[key] = value
        return _public(st)


def _finish(subject_id: int, *, error: Optional[str] = None,
            failed_reason: Optional[str] = None, identity_error: Optional[str] = None) -> dict:
    with _locked(subject_id) as st:
        st["outstanding"] = max(0, int(st.get("outstanding") or 0) - 1)
        if error:
            st["error"] = error
        if failed_reason and not st.get("failed_reason"):
            st["failed_reason"] = failed_reason
        if identity_error:
            st["identity_error"] = identity_error
        if st["outstanding"] == 0:
            total = int(st.get("total") or 0)
            if not st.get("error") and total and int(st.get("failed") or 0) >= total:
                st["error"] = st.get("failed_reason")
            st["status"] = "failed" if st.get("error") else "done"
            st["phase"] = None
            # A photo deleted while it waited is never read; the bar still ends full.
            st["done"] = max(int(st.get("done") or 0), int(st.get("total") or 0))
        return _public(st)


def _job_data(subject_id: int, state: dict) -> dict:
    return {"subject_id": subject_id, "operation": "process_refs", "ref_processing": state}


def _report(job_id: Optional[str], subject_id: int, state: dict, message: str) -> None:
    """Mirror the subject's counters onto the footer job; the card reads them from there live."""
    if not job_id:
        return
    try:
        from backend.utils.unified_progress_system import get_unified_progress
        total = state.get("total") or 0
        pct = int(100 * (state.get("done") or 0) / total) if total else 0
        get_unified_progress().update_process(
            job_id, max(1, min(99, pct)), message, additional_data=_job_data(subject_id, state),
        )
    except Exception:  # noqa: BLE001 - a status line must not stop the work
        log.debug("process_refs: progress update failed for %s", job_id, exc_info=True)


def _caption_each(subject_id: int, job_id: Optional[str], paths: list[str], *,
                  trigger: str, marks: str, class_token: str, kind: str,
                  overwrite: bool, analyzer) -> tuple[int, Optional[str]]:
    """Caption ``paths`` one at a time, counting each on the record.

    Returns (failed count, first failure reason).
    """
    from backend.services.character_captioner import ensure_subject_image_captions

    failed = 0
    first_error = None
    for path in paths:
        res = ensure_subject_image_captions(
            [path], trigger=trigger, identity_marks=marks, class_token=class_token,
            kind=kind, overwrite=overwrite, analyzer=analyzer,
        )
        bad = int(res.get("failed") or 0)
        if bad:
            failed += bad
            if first_error is None:
                for r in res.get("results") or []:
                    if r.get("error"):
                        first_error = r["error"]
                        break
        state = _update(subject_id, done=1, failed=bad)
        _report(job_id, subject_id, state,
                f"Reading photos {state['done']} / {state['total']}")
    return failed, first_error


def process_refs(subject_id: int, paths: list[str], job_id: Optional[str] = None) -> dict:
    """Caption one upload's photos and, when the subject has enough photos and no
    vision-grounded identity yet, sync its identity from them.

    With an identity sync, every reference photo is captioned afterwards with the
    new identity marks (what the sync's own caption refresh did), so the upload's
    photos are not captioned twice.
    """
    from backend.models import db, Subject
    from backend.utils.unified_progress_system import get_unified_progress

    progress = get_unified_progress()
    subject = db.session.get(Subject, subject_id)
    if subject is None:
        msg = "The cast member was deleted before its photos were read."
        state = _finish(subject_id, error=msg)
        if job_id:
            progress.error_process(job_id, msg, additional_data=_job_data(subject_id, state))
        return {"subject_id": subject_id, "ref_processing": state}

    state = _update(subject_id, status="running", phase="captioning")
    _report(job_id, subject_id, state, f"Reading photos {state['done']} / {state['total']}")

    try:
        from backend.services.plugin_bridge import ensure_plugins_for_stage
        ensure_plugins_for_stage("cast", "planning", job_critical=True)
    except Exception as e:  # noqa: BLE001 - PluginUnavailable or import
        msg = f"Ollama could not be started: {e}"[:300]
        _update(subject_id, done=len(paths), failed=len(paths))
        state = _finish(subject_id, error=msg)
        if job_id:
            progress.error_process(job_id, msg, additional_data=_job_data(subject_id, state))
        return {"subject_id": subject_id, "ref_processing": state}

    from backend.services.character_captioner import _analyzer
    from backend.services.character_identity_prompt import resolve_class_token
    from backend.services.cast_identity_manager import (
        has_own_description,
        subject_is_vision_grounded,
        sync_identity_from_refs,
    )

    try:
        analyzer = _analyzer()
        kind = subject.kind or "character"
        identity_error = None
        failed = 0
        first_error = None
        captioned = False
        attempted = list(paths)

        refs = [p for p in (subject.ref_image_paths or []) if p]
        if len(refs) >= 3 and not (subject_is_vision_grounded(subject) or has_own_description(subject)):
            state = _update(subject_id, phase="identity")
            _report(job_id, subject_id, state, "Learning the look from the photos")
            sync = sync_identity_from_refs(subject_id, refresh_captions=False)
            db.session.refresh(subject)
            if sync.get("ok"):
                from backend.services.character_bible_from_refs import _kind
                all_refs = [p for p in (subject.ref_image_paths or []) if p]
                # The upload's own photos are already counted; the rest are re-captioned too.
                mine = set(paths)
                extra = [p for p in all_refs if p not in mine]
                attempted = [p for p in all_refs if p in mine] + extra
                state = _update(subject_id, phase="captioning", total=len(extra))
                failed, first_error = _caption_each(
                    subject_id, job_id, attempted,
                    trigger=(subject.trigger_word or subject.name or "").strip(),
                    marks=sync.get("marks") or "",
                    class_token=sync.get("class_token") or resolve_class_token(subject),
                    kind=_kind(kind), overwrite=True, analyzer=analyzer,
                )
                captioned = True
            else:
                identity_error = str(sync.get("message") or sync.get("error") or "identity sync failed")[:300]
                _update(subject_id, phase="captioning")

        if not captioned:
            failed, first_error = _caption_each(
                subject_id, job_id, paths,
                trigger=(subject.trigger_word or "").strip() or subject.name,
                marks=identity_marks_for_captions(subject),
                class_token=resolve_class_token(subject),
                kind=kind, overwrite=False, analyzer=analyzer,
            )
    except Exception as e:  # noqa: BLE001
        log.exception("process_refs: subject %s failed", subject_id)
        msg = str(e)[:300] or type(e).__name__
        state = _finish(subject_id, error=msg)
        if job_id:
            progress.error_process(job_id, msg, additional_data=_job_data(subject_id, state))
        return {"subject_id": subject_id, "ref_processing": state}

    reason = str(first_error or "the vision model gave no caption")[:300]
    # A photo that could not be read is a note on the card; the subject fails
    # only when none of its photos could be read (decided in _finish).
    state = _finish(subject_id, failed_reason=reason if failed else None,
                    identity_error=identity_error)
    if job_id:
        extra = _job_data(subject_id, state)
        if failed and failed >= len(attempted):
            progress.error_process(job_id, f"No photo could be read: {reason}", additional_data=extra)
        elif failed:
            progress.complete_process(job_id, f"{failed} photo(s) could not be read: {reason}",
                                      additional_data=extra)
        else:
            progress.complete_process(job_id, "Photos read", additional_data=extra)
    return {"subject_id": subject_id, "ref_processing": state}
