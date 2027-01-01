"""Reviewing staged fixes: does a fix still fit the code, and list housekeeping.

A PendingFix is an exact old/new text pair written against the file as it was
when the fix was proposed. The code moves on (an update, a file sync from
another machine, a hand edit) while a fix waits, so before one is applied it
is compared with the file as it is now.
"""

import json
import logging
import os
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Set

logger = logging.getLogger(__name__)

# Fixes a person still has to act on.
WAITING_STATUSES = ("proposed", "triaged", "approved")
# Fixes a person has finished with.
FINISHED_STATUSES = ("applied", "rejected")

# Freshness states. CURRENT may be applied in bulk; FILE_CHANGED only one at a
# time, by a person who has been told; OUT_OF_DATE cannot be applied; MANUAL
# never could be (an autoresearch code keep describes a run branch, with no
# exact text to replace).
CURRENT = "current"
FILE_CHANGED = "file_changed"
OUT_OF_DATE = "out_of_date"
MANUAL = "manual"

# Clock slack between a file's mtime and the row's created_at, which come from
# different clocks (filesystem, Python).
_MTIME_SLACK_S = 2.0

# SystemSetting holding the ids Clear removed from the list. The rows stay:
# staging and the belief reconciler read them to avoid proposing a change a
# person already decided on.
CLEARED_SETTING = "pending_fixes_cleared"

# SystemSetting holding, per file, the writes made by applying fixes:
# {path: [mtime after our last write, mtime before our first,
#         [[mtime after a write, the text it put in], ...]]}.
# Applying one fix must not make the next fix for the same file look out of
# step with it, unless the next fix replaces lines the first one wrote.
OWN_WRITES_SETTING = "pending_fixes_own_writes"
# Written texts kept per file; older ones drop off.
_OWN_WRITE_TEXTS_KEPT = 20


def freshness(fix) -> Dict[str, Any]:
    """How ``fix`` stands against the file as it is now.

    {"state": current | file_changed | out_of_date | manual, "reason": ...,
    "detail": a sentence for the person, "file_modified_at": iso or None}.
    ``reason`` is one of fits, file_changed, file_missing, already_in_code,
    text_changed, text_not_unique, no_exact_text.
    """
    path = _absolute(fix.file_path or "")
    old, new = fix.original_content, fix.proposed_new_content
    if old is None or new is None or old == "":
        return _state(MANUAL, "no_exact_text",
                      "This entry has no exact text to replace, so it cannot be applied from "
                      "here; it describes work to review by hand.")
    try:
        with open(path, encoding="utf-8", newline="") as handle:
            content = handle.read().replace("\r\n", "\n")
        modified = os.path.getmtime(path)
    except FileNotFoundError:
        return _state(OUT_OF_DATE, "file_missing", "The file this fix changes no longer exists.")
    except (OSError, UnicodeDecodeError) as exc:
        return _state(OUT_OF_DATE, "file_missing", f"The file this fix changes could not be read: {exc}")
    modified_iso = datetime.fromtimestamp(modified).astimezone().isoformat(timespec="seconds")
    old, new = old.replace("\r\n", "\n"), new.replace("\r\n", "\n")
    # A fix that adds to the text it replaces still finds that text once it
    # has landed, so the whole new text is the test for "already there".
    if old != new and old in new and new in content:
        return _state(OUT_OF_DATE, "already_in_code",
                      "The code already contains this change, so there is nothing left to apply.",
                      modified_iso)
    count = content.count(old)
    if count == 0:
        if new and new in content:
            return _state(OUT_OF_DATE, "already_in_code",
                          "The code already contains this change, so there is nothing left to apply.",
                          modified_iso)
        return _state(OUT_OF_DATE, "text_changed",
                      "The code this fix was written for has changed, so it no longer fits.",
                      modified_iso)
    if count > 1:
        return _state(OUT_OF_DATE, "text_not_unique",
                      "The text this fix replaces now appears more than once in the file, "
                      "so it cannot be placed safely.", modified_iso)
    created = fix.created_at
    created_ts = created.timestamp() if created is not None else None
    if _own_write_overlaps(path, modified, content, old, created_ts):
        return _state(FILE_CHANGED, "file_changed",
                      "Another fix applied to this file after this one was written changed the same "
                      "lines. Check this fix still makes sense before applying it.",
                      modified_iso)
    # When the file's last change was a fix being applied, what counts is when
    # something else last changed it.
    modified = _before_own_writes(path, modified)
    if created is not None and modified > created.timestamp() + _MTIME_SLACK_S:
        return _state(FILE_CHANGED, "file_changed",
                      "The file changed after this fix was written. The lines it replaces are "
                      "still there, but check the fix still makes sense before applying it.",
                      modified_iso)
    return _state(CURRENT, "fits", "", modified_iso)


def offered(query):
    """``query`` over PendingFix without the fixes their run is still checking:
    a fix may yet be turned down, so nobody is asked about it before that."""
    from backend.models import PendingFix, SelfImprovementRun, db
    running = db.session.query(SelfImprovementRun.id).filter(SelfImprovementRun.status == "running")
    return query.filter(db.or_(PendingFix.run_id.is_(None), PendingFix.status != "proposed",
                               PendingFix.run_id.notin_(running)))


def refusal(fix) -> Optional[str]:
    """Why ``fix`` may be neither approved nor applied, or None."""
    checked = checks([fix])[fix.id]
    if checked["state"] == "failed":
        return f"Fix #{fix.id} failed its checks, so it cannot be approved: {checked['reason']}. Reject it."
    if checked["state"] == "checking":
        return f"Fix #{fix.id} is still being checked. It is listed when the run that proposed it ends."
    return None


def checks(fixes: Iterable) -> Dict[int, Dict[str, Any]]:
    """What testing each fix in a scratch copy showed: {fix id: {"state":
    passed | failed | unchecked | checking, "reason": a sentence or ""}}. A
    failed one is not offered for approval: applying it would be undone by the
    same checks. Read from the run that staged it; a fix with no run is
    unchecked, and one whose run has not ended yet is being checked."""
    from backend.models import SelfImprovementRun
    from backend.services.self_improvement_service import SelfImprovementService
    from backend.utils.display_paths import display_text

    fixes = list(fixes)
    run_ids = {f.run_id for f in fixes if f.run_id}
    found: Dict[int, Dict[str, Any]] = {}
    running = set()
    if run_ids:
        for run in SelfImprovementRun.query.filter(SelfImprovementRun.id.in_(run_ids)):
            if run.status == "running":
                running.add(run.id)
            try:
                entries = json.loads(run.test_results_after or "[]")
            except ValueError:
                continue
            for entry in entries if isinstance(entries, list) else []:
                if isinstance(entry, dict):
                    found.update({i: entry for i in entry.get("pending_fix_ids") or []})
    out = {}
    for fix in fixes:
        entry = found.get(fix.id)
        why = SelfImprovementService.why_it_fails(entry)
        state = "failed" if why else "passed" if (entry or {}).get("all_passed") else (
            "checking" if fix.status == "proposed" and fix.run_id in running else "unchecked")
        out[fix.id] = {"state": state, "reason": display_text(why) if why else ""}
    return out


def _absolute(path: str) -> str:
    """A stored path as a place on disk; relative ones are under the install."""
    if os.path.isabs(path):
        return path
    from backend import config
    return os.path.join(str(config.GUAARDVARK_ROOT), path)


def _same_time(a: float, b: float) -> bool:
    return abs(a - b) < 1e-6


def _own_writes() -> Dict[str, List[float]]:
    from backend.models import SystemSetting, db
    row = db.session.get(SystemSetting, OWN_WRITES_SETTING)
    try:
        data = json.loads(row.value) if row is not None and row.value else {}
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def _before_own_writes(path: str, modified: float) -> float:
    """``modified`` unless applying fixes is what last wrote the file; then the
    file's mtime before the first of those writes."""
    try:
        entry = _own_writes().get(os.path.realpath(path))
    except Exception:
        logger.debug("own-writes record unreadable; using the file's mtime", exc_info=True)
        return modified
    if entry and len(entry) >= 2 and _same_time(float(entry[0]), modified):
        return float(entry[1])
    return modified


def _own_write_overlaps(path: str, modified: float, content: str, old: str,
                        created_ts: Optional[float]) -> bool:
    """Whether a fix applied after ``created_ts``, in the run of fix writes
    that last changed ``path``, wrote text overlapping where ``old`` sits now."""
    try:
        entry = _own_writes().get(os.path.realpath(path))
    except Exception:
        logger.debug("own-writes record unreadable; no overlap check", exc_info=True)
        return False
    if not entry or len(entry) < 3 or not isinstance(entry[2], list):
        return False
    try:
        if not _same_time(float(entry[0]), modified):
            return False
    except (TypeError, ValueError):
        return False
    start = content.find(old)
    if start < 0:
        return False
    end = start + len(old)
    for item in entry[2]:
        try:
            written_at, text = float(item[0]), item[1]
        except (TypeError, ValueError, IndexError):
            continue
        if not isinstance(text, str) or not text:
            continue
        if created_ts is not None and written_at <= created_ts + _MTIME_SLACK_S:
            continue
        at = content.find(text)
        while at >= 0:
            if at < end and start < at + len(text):
                return True
            at = content.find(text, at + 1)
    return False


def note_own_write(path: str, mtime_before: Optional[float], written: Optional[str] = None) -> None:
    """Record that applying a fix (or undoing one that failed its checks) is
    what changed ``path``. ``mtime_before`` is the file's mtime read just
    before the apply; ``written`` is the text the fix put in, when it stayed."""
    from backend.models import SystemSetting, db
    path = os.path.realpath(_absolute(path))
    try:
        after = os.path.getmtime(path)
    except OSError:
        return
    if mtime_before is None or _same_time(after, mtime_before):
        return
    writes = _own_writes()
    entry = writes.get(path)
    chained = bool(entry and len(entry) >= 2 and _same_time(float(entry[0]), mtime_before))
    origin = float(entry[1]) if chained else mtime_before
    texts = list(entry[2]) if chained and len(entry) >= 3 and isinstance(entry[2], list) else []
    if written:
        texts.append([after, written.replace("\r\n", "\n")])
    writes[path] = [after, origin, texts[-_OWN_WRITE_TEXTS_KEPT:]]
    # An entry is live only while its file still carries that mtime.
    live = {}
    for other, pair in writes.items():
        try:
            if len(pair) >= 2 and _same_time(os.path.getmtime(other), float(pair[0])):
                live[other] = pair
        except (OSError, TypeError, ValueError):
            continue
    row = db.session.get(SystemSetting, OWN_WRITES_SETTING)
    if row is None:
        db.session.add(SystemSetting(key=OWN_WRITES_SETTING, value=json.dumps(live)))
    else:
        row.value = json.dumps(live)
    db.session.commit()


def _state(state: str, reason: str, detail: str, modified: Optional[str] = None) -> Dict[str, Any]:
    return {"state": state, "reason": reason, "detail": detail, "file_modified_at": modified}


def cleared_ids() -> Set[int]:
    """Ids Clear removed from the fixes list."""
    from backend.models import SystemSetting, db
    row = db.session.get(SystemSetting, CLEARED_SETTING)
    if row is None or not row.value:
        return set()
    try:
        return {int(i) for i in json.loads(row.value)}
    except (ValueError, TypeError):
        logger.warning("%s is not a list of ids; treating it as empty", CLEARED_SETTING)
        return set()


def clear_finished() -> int:
    """Take every applied or rejected fix off the list; returns how many.

    Nothing is undone and no row is deleted: an applied change stays in the
    code (and under Revert), and a rejected one is still remembered so it is
    not proposed again.
    """
    from backend.models import PendingFix, SystemSetting, db
    already = cleared_ids()
    finished = {row.id for row in db.session.query(PendingFix.id).filter(
        PendingFix.status.in_(FINISHED_STATUSES))}
    newly = finished - already
    if not newly:
        return 0
    # Ids of rows that no longer exist are dropped as the list is rewritten.
    value = json.dumps(sorted(finished))
    row = db.session.get(SystemSetting, CLEARED_SETTING)
    if row is None:
        db.session.add(SystemSetting(key=CLEARED_SETTING, value=value))
    else:
        row.value = value
    db.session.commit()
    return len(newly)


def reject_waiting(*, reviewer: str = "user", notes: str = "",
                   states: Optional[Iterable[str]] = None) -> List[int]:
    """Reject every fix still waiting on a person (approved ones included);
    with ``states``, only those whose freshness is one of them. Returns the ids."""
    from backend.models import PendingFix, db
    from backend.services import inbound_guard_service

    wanted = set(states) if states else None
    rows = db.session.query(PendingFix).filter(
        PendingFix.status.in_(WAITING_STATUSES)).order_by(PendingFix.id).all()
    now = datetime.now()
    rejected = []
    for fix in rows:
        note = notes
        if wanted is not None:
            fresh = freshness(fix)
            if fresh["state"] not in wanted:
                continue
            note = note or fresh["detail"]
        fix.status = "rejected"
        fix.reviewed_by = reviewer
        fix.review_notes = note
        fix.reviewed_at = now
        rejected.append(fix.id)
    if rejected:
        db.session.commit()
        for fix_id in rejected:
            inbound_guard_service.resolve_for_fix(fix_id, "reject", by=reviewer, note=notes)
    return rejected
