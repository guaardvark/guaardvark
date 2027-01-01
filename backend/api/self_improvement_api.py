"""REST API for self-improvement management and kill switch controls."""
import json
import logging
import os
from flask import Blueprint, request
from backend.services.pending_fix_review import WAITING_STATUSES
from backend.utils.response_utils import success_response, error_response
from backend.utils.clock import iso_any

logger = logging.getLogger(__name__)

self_improvement_bp = Blueprint("self_improvement", __name__, url_prefix="/api/self-improvement")


def _close_stale_runs():
    """A run whose worker died stays ``running`` until something closes it.

    The status routes are polled every few seconds during a scan, so this is
    the cheap check (no celery inspect): only rows past STALE_RUN_AFTER.
    """
    try:
        from backend.services.self_improvement_service import get_self_improvement_service
        get_self_improvement_service().recover_stale_runs(probe_workers=False)
    except Exception as e:
        logger.warning(f"Stale self-improvement run check skipped: {e}")


@self_improvement_bp.route("/status", methods=["GET"])
def get_status():
    """Get self-improvement system status."""
    from backend.models import db, SystemSetting, SelfImprovementRun
    from backend.services.self_improvement_service import map_findings_enabled

    _close_stale_runs()
    enabled_setting = db.session.query(SystemSetting).filter_by(key="self_improvement_enabled").first()
    locked_setting = db.session.query(SystemSetting).filter_by(key="codebase_locked").first()

    lock_file = os.path.join(os.environ.get("GUAARDVARK_ROOT", "."), "data", ".codebase_lock")

    last_run = db.session.query(SelfImprovementRun).order_by(
        SelfImprovementRun.timestamp.desc()
    ).first()

    from backend.models import PendingFix
    # A successful run is one whose tests passed or that staged a fix; neither
    # changes a file. Fixes change files only when a person applies them.
    successful_runs = db.session.query(SelfImprovementRun).filter_by(status="success").count()
    fixes_applied = db.session.query(PendingFix).filter_by(status="applied").count()

    return success_response(data={
        # No stored choice means on, as the scheduler reads it.
        "enabled": enabled_setting.value.lower() == "true" if enabled_setting else True,
        "codebase_locked": (
            (locked_setting and locked_setting.value.lower() == "true") or
            os.path.exists(lock_file)
        ),
        "last_run": last_run.to_dict() if last_run else None,
        "successful_runs": successful_runs,
        "fixes_applied": fixes_applied,
        "map_findings": map_findings_enabled(),
    })


@self_improvement_bp.route("/precheck", methods=["GET"])
def get_precheck():
    """Whether a directed run could start now: {"ok": bool, "reason": str}.

    The same check a dispatch makes (codebase lock, enabled flag, a run in
    progress), answered by the backend because only it has the database and
    the running service. The MCP self_improvement_status tool reads it here.
    """
    from backend.services.self_improvement_service import get_self_improvement_service
    try:
        pre = get_self_improvement_service().dispatch_precheck()
    except Exception as exc:
        logger.warning("self-improvement precheck failed: %s", exc)
        return error_response(f"self-improvement precheck failed: {exc}", 500)
    return success_response(data=pre)


@self_improvement_bp.route("/toggle", methods=["POST"])
def toggle_self_improvement():
    """Enable or disable self-improvement."""
    from backend.models import db, SystemSetting
    data = request.get_json()
    if not data or "enabled" not in data:
        return error_response("enabled field is required", 400)

    enabled = str(data["enabled"]).lower() == "true"
    setting = db.session.query(SystemSetting).filter_by(key="self_improvement_enabled").first()
    if setting:
        setting.value = str(enabled).lower()
    else:
        db.session.add(SystemSetting(key="self_improvement_enabled", value=str(enabled).lower()))
    db.session.commit()

    logger.info(f"Self-improvement {'enabled' if enabled else 'disabled'} by user")
    return success_response(data={"enabled": enabled})


@self_improvement_bp.route("/map-findings", methods=["POST"])
def toggle_map_findings():
    """Whether a clean self-check goes on to work on a System Map finding. Body: {"enabled": bool}."""
    from backend.models import db, SystemSetting
    from backend.services.self_improvement_service import MAP_FINDINGS_SETTING
    data = request.get_json(silent=True) or {}
    if not isinstance(data.get("enabled"), bool):
        return error_response("enabled must be true or false", 400)
    value = str(data["enabled"]).lower()
    setting = db.session.query(SystemSetting).filter_by(key=MAP_FINDINGS_SETTING).first()
    if setting:
        setting.value = value
    else:
        db.session.add(SystemSetting(key=MAP_FINDINGS_SETTING, value=value))
    db.session.commit()
    return success_response(data={"enabled": data["enabled"]})


@self_improvement_bp.route("/lock-codebase", methods=["POST"])
def lock_codebase():
    """Lock or unlock the codebase."""
    from backend.models import db, SystemSetting
    data = request.get_json()
    if not data or "locked" not in data:
        return error_response("locked field is required", 400)

    locked = str(data["locked"]).lower() == "true"

    setting = db.session.query(SystemSetting).filter_by(key="codebase_locked").first()
    if setting:
        setting.value = str(locked).lower()
    else:
        db.session.add(SystemSetting(key="codebase_locked", value=str(locked).lower()))
    db.session.commit()

    lock_file = os.path.join(os.environ.get("GUAARDVARK_ROOT", "."), "data", ".codebase_lock")
    if locked:
        os.makedirs(os.path.dirname(lock_file), exist_ok=True)
        with open(lock_file, "w") as f:
            f.write(f"LOCKED_BY=user\nTIMESTAMP={__import__('datetime').datetime.now().isoformat()}\n")
    else:
        if os.path.exists(lock_file):
            os.remove(lock_file)

    logger.info(f"Codebase {'locked' if locked else 'unlocked'} by user")
    return success_response(data={"locked": locked})


@self_improvement_bp.route("/runs", methods=["GET"])
def get_runs():
    """Get self-improvement run history."""
    from backend.models import db, SelfImprovementRun
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)

    _close_stale_runs()
    runs = db.session.query(SelfImprovementRun).order_by(
        SelfImprovementRun.timestamp.desc()
    ).offset(offset).limit(limit).all()

    total = db.session.query(SelfImprovementRun).count()

    return success_response(data={
        "runs": [r.to_dict() for r in runs],
        "total": total,
    })


@self_improvement_bp.route("/scans/<int:scan_id>", methods=["GET"])
def get_scan(scan_id):
    """One scan by id (a SelfImprovementRun row; the ``run_id`` on progress
    events and the ``id`` in /runs). ``status`` is ``running`` or terminal:
    success, failed, unverified, no_change, blocked_by_guardian, cancelled."""
    from backend.models import db, SelfImprovementRun
    _close_stale_runs()
    run = db.session.get(SelfImprovementRun, scan_id)
    if run is None:
        return error_response(f"Scan {scan_id} not found", 404)
    return success_response(data=run.to_dict())


@self_improvement_bp.route("/scans/<int:scan_id>/cancel", methods=["POST"])
def cancel_scan(scan_id):
    """Cancel a running scan. The row reports ``cancelled`` from this moment;
    the runner stops at its next checkpoint (the step in flight finishes).
    409 when the scan has already reached a terminal status."""
    from backend.models import db, SelfImprovementRun
    from backend.services.self_improvement_service import get_self_improvement_service
    run = db.session.get(SelfImprovementRun, scan_id)
    if run is None:
        return error_response(f"Scan {scan_id} not found", 404)
    if run.status != "running":
        return error_response(f"Scan {scan_id} already finished with status: {run.status}", 409,
                              data={"scan_id": scan_id, "status": run.status})
    get_self_improvement_service().request_cancel(scan_id)
    return success_response(data={"scan_id": scan_id, "status": "cancelled"},
                            message="Scan cancelled; the runner stops at its next step")


@self_improvement_bp.route("/task", methods=["POST"])
def submit_task():
    """Submit a directed improvement task (async via Celery)."""
    data = request.get_json() or {}
    description = data.get("description", "")
    if not description:
        return error_response("Task description is required", 400)
    try:
        from backend.celery_app import celery
        files = data.get("target_files") or []
        if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
            return error_response("target_files must be a list of paths", 400)
        task = celery.send_task("self_improvement.run_directed_async", args=[description], kwargs={
            "target_files": files or None, "priority": str(data.get("priority") or "medium")})
        return success_response(data={"task_id": task.id, "status": "dispatched"},
                                message="Directed task dispatched")
    except Exception as e:
        logger.error(f"Failed to dispatch directed task: {e}", exc_info=True)
        return error_response(str(e), 500)


@self_improvement_bp.route("/trigger", methods=["POST"])
def trigger_check():
    """Trigger a self-improvement check (async via Celery)."""
    try:
        from backend.celery_app import celery
        task = celery.send_task("self_improvement.run_check_async")
        return success_response(data={"task_id": task.id, "status": "dispatched"},
                                message="Self-improvement check dispatched")
    except Exception as e:
        logger.error(f"Failed to dispatch self-check: {e}", exc_info=True)
        return error_response(str(e), 500)


# Fixes a person still has to act on (FixesModal's proposed/triaged/approved groups).
WAITING_FIX_STATUSES = WAITING_STATUSES


@self_improvement_bp.route("/pending-fixes/count", methods=["GET"])
def count_pending_fixes():
    """How many fixes wait on a person, counted in the database (the list route
    returns at most 100, so a count taken from it stops at 100).

    With ``detail=1`` also ``out_of_date`` (waiting fixes that no longer fit
    the code) and ``finished`` (applied or rejected, still on the list): the
    sets Reject out of date and Clear act on.
    """
    from backend.models import db, PendingFix
    from backend.services import pending_fix_review as review
    waiting_query = review.offered(
        db.session.query(PendingFix).filter(PendingFix.status.in_(WAITING_FIX_STATUSES)))
    data = {"waiting": waiting_query.count()}
    if request.args.get("detail", "").lower() in ("1", "true"):
        data["out_of_date"] = sum(
            1 for fix in waiting_query.all() if review.freshness(fix)["state"] == review.OUT_OF_DATE)
        finished = db.session.query(PendingFix).filter(PendingFix.status.in_(review.FINISHED_STATUSES))
        cleared = review.cleared_ids()
        if cleared:
            finished = finished.filter(PendingFix.id.notin_(cleared))
        data["finished"] = finished.count()
    return success_response(data=data)


@self_improvement_bp.route("/pending-fixes", methods=["GET"])
def list_pending_fixes():
    """List pending fixes, optionally filtered by status.

    Finished fixes that Clear took off the list are left out unless
    ``include_cleared=1``. Each fix still waiting on a person carries
    ``freshness``: how it stands against the file as it is now. A fix its run
    is still checking is not listed yet.
    """
    from backend.models import db, PendingFix
    from backend.services import pending_fix_review as review
    _close_stale_runs()  # a run whose worker died would keep its fixes off the list
    status_filter = request.args.get("status")
    query = review.offered(db.session.query(PendingFix)).order_by(PendingFix.created_at.desc())
    if status_filter:
        query = query.filter_by(status=status_filter)
    if request.args.get("include_cleared", "").lower() not in ("1", "true"):
        cleared = review.cleared_ids()
        if cleared:
            query = query.filter(PendingFix.id.notin_(cleared))
    limit = min(int(request.args.get("limit", 50)), 100)
    fixes = query.limit(limit).all()
    from backend.services import inbound_guard_service

    inbound = inbound_guard_service.verdicts_for_fixes([f.id for f in fixes])
    checked = review.checks(fixes)
    return success_response(data=[
        {**f.to_dict(), "inbound": inbound.get(f.id), "checks": checked[f.id],
         "freshness": review.freshness(f) if f.status in WAITING_FIX_STATUSES else None}
        for f in fixes
    ])


@self_improvement_bp.route("/pending-fixes/reject-all", methods=["POST"])
def reject_all_fixes():
    """Reject every fix still waiting on a person, approved ones included.

    Body (optional): ``only`` = "out_of_date" rejects just the fixes that no
    longer fit the code; ``reviewer``, ``notes``.
    """
    from backend.services import pending_fix_review as review
    data = request.get_json(silent=True) or {}
    only = data.get("only")
    if only not in (None, "", review.OUT_OF_DATE):
        return error_response(f"only must be '{review.OUT_OF_DATE}' when given", 400)
    rejected = review.reject_waiting(
        reviewer=data.get("reviewer", "user"), notes=data.get("notes", ""),
        states=[review.OUT_OF_DATE] if only else None)
    return success_response(data={"rejected": len(rejected), "ids": rejected},
                            message=f"{len(rejected)} fix(es) rejected")


@self_improvement_bp.route("/pending-fixes/clear", methods=["POST"])
def clear_finished_fixes():
    """Take applied and rejected fixes off the list. Waiting fixes stay, no
    applied change is undone, and a rejected change is still not proposed again."""
    from backend.services import pending_fix_review as review
    cleared = review.clear_finished()
    return success_response(data={"cleared": cleared}, message=f"{cleared} fix(es) cleared from the list")


@self_improvement_bp.route("/pending-fixes/<int:fix_id>/approve", methods=["POST"])
def approve_fix(fix_id):
    """Approve a pending fix for application."""
    from backend.models import db, PendingFix
    from datetime import datetime
    fix = db.session.get(PendingFix, fix_id)
    if not fix:
        return error_response("Fix not found", 404)
    if fix.status not in ("proposed", "triaged"):
        return error_response(f"Cannot approve fix in status: {fix.status}", 400)
    from backend.services import pending_fix_review as review
    refused = review.refusal(fix)
    if refused:
        return error_response(refused, 409, error_code="FIX_FAILED_CHECKS")
    data = request.get_json() or {}
    fix.status = "approved"
    fix.reviewed_by = data.get("reviewer", "user")
    fix.review_notes = data.get("notes", "")
    fix.reviewed_at = datetime.now()
    db.session.commit()
    # A held edit stays held until it is applied: approving it here only clears
    # it to be applied, and the guard's record settles when it lands.
    return success_response(data=fix.to_dict(), message="Fix approved")


@self_improvement_bp.route("/pending-fixes/<int:fix_id>/reject", methods=["POST"])
def reject_fix(fix_id):
    """Reject a pending fix."""
    from backend.models import db, PendingFix
    from datetime import datetime
    fix = db.session.get(PendingFix, fix_id)
    if not fix:
        return error_response("Fix not found", 404)
    if fix.status not in WAITING_FIX_STATUSES:
        # Marking an applied fix rejected would leave its change in the code
        # under a status that says it never landed.
        return error_response(f"Cannot reject fix in status: {fix.status}", 400)
    data = request.get_json() or {}
    fix.status = "rejected"
    fix.reviewed_by = data.get("reviewer", "user")
    fix.review_notes = data.get("notes", "")
    fix.reviewed_at = datetime.now()
    db.session.commit()
    from backend.services import inbound_guard_service

    inbound_guard_service.resolve_for_fix(fix.id, "reject", by=fix.reviewed_by, note=fix.review_notes)
    return success_response(data=fix.to_dict(), message="Fix rejected")


@self_improvement_bp.route("/pending-fixes/<int:fix_id>/apply", methods=["POST"])
def apply_fix(fix_id):
    """Apply an approved fix to the filesystem."""
    from backend.models import db, PendingFix
    from datetime import datetime
    fix = db.session.get(PendingFix, fix_id)
    if not fix:
        return error_response("Fix not found", 404)
    if fix.status != "approved":
        return error_response(f"Fix must be approved before applying (current: {fix.status})", 400)
    # Imported before the try: its except clauses name GuardedCodeError.
    from backend.services import pending_fix_review as review
    from backend.services import self_edit
    from backend.services.guarded_code_service import (
        GuardedCodeError, _read_for_edit, apply_exact_replacement, resolve_repo_path,
    )
    try:
        if fix.original_content is None or fix.proposed_new_content is None:
            return error_response("Fix is missing original or new content", 400)
        refused = review.refusal(fix)
        if refused:
            return error_response(refused, 409, error_code="FIX_FAILED_CHECKS")
        fresh = review.freshness(fix)
        if fresh["state"] == review.MANUAL:
            return error_response(f"Fix #{fix.id} was not applied. {fresh['detail']}", 409,
                                  error_code="FIX_NOT_APPLICABLE", data={"freshness": fresh})
        if fresh["state"] == review.OUT_OF_DATE:
            return error_response(
                f"Fix #{fix.id} was not applied. {fresh['detail']} Reject it; a new self-check "
                "proposes a fix for the code as it is now if one is still needed.",
                409, error_code="FIX_OUT_OF_DATE", data={"freshness": fresh})
        accepted = bool((request.get_json(silent=True) or {}).get("accept_changed_file"))
        if fresh["state"] == review.FILE_CHANGED and not accepted:
            return error_response(
                f"Fix #{fix.id} was not applied. {fresh['detail']} Open it and apply it on its own.",
                409, error_code="FIX_FILE_CHANGED", data={"freshness": fresh})

        # The approval above is a person's answer to an inbound-guard hold on
        # this edit; a block, or a hold that reaches off the machine, still
        # needs its own approval. The text that was approved is applied
        # exactly, or not at all.
        target, _rel = resolve_repo_path(fix.file_path)
        try:
            mtime_before = os.path.getmtime(target)
        except OSError:
            mtime_before = None
        from backend.services import inbound_guard_service

        if inbound_guard_service.is_on() and target.is_file():
            refused = inbound_guard_service.own_decision_refusal_for_fix(fix, target, _read_for_edit(target)[1])
            if refused is not None:
                return error_response(str(refused), 409, refused.code,
                                      data={"scan_id": refused.scan_id, "pending_fix_id": fix.id})
        if self_edit.is_own_code(target):
            # Same path as every other change to the install's own code: a
            # restore point, the import and test checks, and Revert.
            record = self_edit.apply_change(
                str(target), fix.original_content, fix.proposed_new_content,
                group=f"fix-{fix.id}", title=(fix.fix_description or "")[:120] or f"Fix {fix.id}",
                origin="approved_fix", human_approved=True,
            )
            checks = "; ".join(
                f"{c['check']}: {'ok' if c['ok'] and c.get('checked', True) else c['detail']}"
                for c in record["checks"])
            if record["status"] == "failed_checks":
                # The file was written and put back; both writes are ours.
                review.note_own_write(str(target), mtime_before)
                return error_response(
                    f"The fix was applied, failed its checks and was undone: {record.get('error')} ({checks})",
                    409, error_code="FIX_FAILED_CHECKS", data={"self_edit": {**record, "created_at": iso_any(record.get("created_at"))}})
            applied = {"relative_path": record["files"][0]["path"], "self_edit_id": record["id"],
                       "restart_needed": record.get("restart_needed", False),
                       "reload_needed": record.get("reload_needed", False), "checks": record["checks"]}
            summary = f"Checks: {checks}. Change {record['id']} can be reverted."
        else:
            apply_result = apply_exact_replacement(
                fix.file_path, fix.original_content, fix.proposed_new_content,
                origin="approved_fix", human_approved=True, allow_reindent=False,
            )
            applied = {"relative_path": apply_result.relative_path, "backup_path": apply_result.backup_path,
                       "verification": apply_result.verification}
            summary = f"Verification: {apply_result.verification['output_summary']}"
        fix.review_notes = ((fix.review_notes or "") + f"\n\nApplied. {summary}").strip()
        fix.status = "applied"
        fix.applied_at = datetime.now()
        db.session.commit()
        review.note_own_write(str(target), mtime_before, fix.proposed_new_content)
        from backend.services import inbound_guard_service

        inbound_guard_service.resolve_for_fix(fix.id, "approve", by=fix.reviewed_by or "user",
                                              note=fix.review_notes or "")
        return success_response(
            data={**fix.to_dict(), "apply_result": applied},
            message="Fix applied successfully",
        )
    except GuardedCodeError as e:
        return error_response(f"Failed to apply: {e}", e.status_code, e.code)
    except Exception as e:
        logger.error(f"Failed to apply fix {fix_id}: {e}", exc_info=True)
        return error_response(str(e), 500)


@self_improvement_bp.route("/servo/rotate-archive", methods=["POST"])
def rotate_servo_archive():
    """Rotate the servo archive — move poisoned data to backup, start clean."""
    try:
        from backend.services.servo_knowledge_store import get_servo_archive
        archive = get_servo_archive()
        data = request.get_json() or {}
        reason = data.get("reason", "manual_cleanup")
        backup_path = archive.rotate_archive(reason=reason)
        if backup_path:
            return success_response(
                data={"backup_path": backup_path},
                message="Archive rotated — fresh start. Go click some stuff."
            )
        return success_response(data={}, message="No archive to rotate (already clean)")
    except Exception as e:
        logger.error(f"Archive rotation failed: {e}")
        return error_response(str(e), 500)


@self_improvement_bp.route("/servo/optimize", methods=["POST"])
def trigger_servo_optimization():
    """Trigger servo optimization — analyze archive and propose scale corrections."""
    try:
        from backend.services.self_improvement_service import get_self_improvement_service
        service = get_self_improvement_service()
        result = service.optimize_servo()
        return success_response(data=result)
    except Exception as e:
        logger.error(f"Servo optimization failed: {e}")
        return error_response(str(e), 500)


@self_improvement_bp.route("/metrics", methods=["GET"])
@self_improvement_bp.route("/servo/metrics", methods=["GET"])
def servo_metrics():
    """Return aggregate servo run metrics from the telemetry archive."""
    try:
        from backend.services.servo_knowledge_store import get_servo_archive
        archive = get_servo_archive()
        return success_response(data=archive.get_run_metrics(since=request.args.get("since")))
    except Exception as e:
        logger.error(f"Servo metrics failed: {e}")
        return error_response(str(e), 500)


@self_improvement_bp.route("/distill", methods=["POST"])
def trigger_distillation():
    """Manually trigger learning distillation.

    Body (optional):
        task: str — task description to distill
        steps: list — step dicts [{action_type, target, text, keys, failed, ...}]

    If no body provided, distills the most recent successful agent task.
    """
    try:
        data = request.get_json(silent=True) or {}
        task = data.get("task", "")
        steps = data.get("steps", [])

        if not task or not steps:
            # Pull from the most recent agent task
            from backend.services.agent_control_service import get_agent_control_service
            service = get_agent_control_service()
            last_result = getattr(service, '_last_result', None)
            if not last_result or not last_result.success:
                return error_response("No recent successful task to distill", 404)
            task = getattr(service, '_current_task', '') or "unknown task"
            steps = [
                {
                    "iteration": s.iteration,
                    "action_type": s.action.action_type,
                    "target": s.action.target_description,
                    "text": s.action.text,
                    "keys": s.action.keys,
                    "failed": s.failed,
                    "result_success": s.result.get("success", False),
                }
                for s in last_result.steps
            ]

        from backend.services.self_improvement_service import get_self_improvement_service
        service = get_self_improvement_service()
        service.distill_task_learning(task, steps, data.get("model_name", ""))
        return success_response(message="Distillation complete", data={"task": task, "steps_count": len(steps)})
    except Exception as e:
        logger.error(f"Manual distillation failed: {e}", exc_info=True)
        return error_response(str(e), 500)
