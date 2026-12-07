"""Execute a queued publish.

Called from the unified task executor. Claims the record before any network
call and refuses to re-post one that already has a remote id, so a redelivered
Celery message cannot produce a duplicate post.

A record whose time is still ahead is a hand-off to the platform's own
scheduling (``provider.schedule``); it stays ``scheduled`` until the platform
publishes it (``scheduler.settle``). If the platform's minimum lead has passed
while the job waited, the record goes back to Guaardvark's timer instead.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Callable, Dict

from backend.services.connections import (
    gates,
    media as media_util,
    publish_service,
    rate_limits,
    registry,
    scheduling,
    service,
)
from backend.services.connections.base import PublishRequest

logger = logging.getLogger(__name__)


def run(task: Dict[str, Any], update_progress: Callable[[int, str], None]) -> Dict[str, Any]:
    """Publish the record referenced by *task*. Returns a result summary."""
    from backend.models import Connection, PublishRecord, db

    config = task.get("workflow_config") or {}
    if isinstance(config, str):
        try:
            config = json.loads(config)
        except (ValueError, TypeError):
            config = {}

    record_id = config.get("publish_record_id")
    if not record_id:
        return {"error": "No publish_record_id on the task."}

    record = PublishRecord.query.get(record_id)
    if record is None:
        return {"error": f"Publish record {record_id} not found."}

    if record.remote_id:
        logger.info("Publish record %s already posted; skipping.", record_id)
        return {"skipped": True, "remote_url": record.remote_url}
    # awaiting_approval: a job left over from before a hold must not send a
    # publish that now waits on a person. scheduled: the timer owns it.
    if record.status in ("cancelled", "rejected", "awaiting_approval", "scheduled", "deleted"):
        return {"skipped": True, "status": record.status}

    stopped = gates.posting_stop_reason()
    if stopped:
        publish_service.hold(record)
        return {"skipped": True, "held": True, "reason": stopped}

    connection = Connection.query.get(record.connection_id)
    if connection is None:
        return _fail(record, "The target connection no longer exists.")
    if not publish_service.approved(record, connection):
        return {"skipped": True, "status": record.status, "reason": "not approved"}

    spec = registry.spec_for(connection.provider)
    caps = spec.capabilities
    now = datetime.now()
    hand_off = record.scheduled_at is not None and record.scheduled_at > now
    if hand_off and not (
        scheduling.can_hand_off(caps, record.scheduled_at, now)
        and registry.supports(connection.provider, "schedule")
    ):
        record.status = "scheduled"
        db.session.commit()
        return {"skipped": True, "status": "scheduled", "reason": "too close for the platform's own scheduling"}

    if hand_off:
        # Nothing goes public now, so the per-platform cadence is charged when
        # the platform publishes it (scheduler.settle), not here.
        if not gates.publish_enabled():
            return _fail(record, "Publishing is disabled.")
    else:
        allowed, reason = gates.check_can_publish(connection.provider)
        if not allowed:
            return _fail(record, reason or "Blocked by a safety gate.")

    verdict = rate_limits.check(
        connection.id, caps.rate_limits, at=record.scheduled_at if hand_off else now,
        now=now, exclude_record_id=record.id,
    )
    if not verdict.allowed:
        return _fail(record, verdict.reason)

    refused = service.network_refusal(connection)
    if refused is not None:
        # Back to waiting for approval with the reason, not failed: it can go once Network Access allows.
        publish_service.hold(record, refused.message)
        return {"skipped": True, "held": True, "reason": refused.message,
                "network_access": refused.to_dict()}

    problems = publish_service.bot_label_problems(caps, connection)
    problems += publish_service.visibility_problems(
        connection, publish_service.visibility_for(caps, record.visibility)
    )
    if problems:
        return _fail(record, problems[0])

    # Claim before any network call so a concurrent worker cannot double-post.
    record.status = "processing"
    record.attempt_count = (record.attempt_count or 0) + 1
    db.session.commit()

    update_progress(10, f"{'Scheduling on' if hand_off else 'Publishing to'} {connection.provider}…")

    try:
        module = registry.get_provider(connection.provider)
        ctx = service.build_ctx(connection)
        request = PublishRequest(
            record_id=record.id,
            connection_id=connection.id,
            body=record.body or "",
            title=record.title,
            link_url=record.link_url,
            tags=_json_list(record.tags),
            visibility=publish_service.visibility_for(caps, record.visibility),
            media=media_util.media_from_refs(record.media_refs),
            config=ctx.config,
            ai_disclosure=bool(record.ai_disclosure),
            options=_json_dict(record.post_options),
            publish_at=record.scheduled_at if hand_off else None,
        )
        send = module.schedule if hand_off else module.publish
        result = send(ctx, request, update_progress)
    except Exception as e:  # noqa: BLE001 - any provider failure becomes a failed record
        logger.warning("Publish %s raised: %s", record_id, e, exc_info=True)
        return _fail(record, service.redact(str(e)))

    if not result.ok:
        return _fail(record, service.redact(result.message))

    record.remote_id = result.remote_id
    record.remote_url = result.remote_url
    record.error_message = None
    connection.last_used_at = datetime.now()

    if hand_off:
        record.status = "scheduled"
        record.scheduled_natively = True
        db.session.commit()
        update_progress(100, "Scheduled on the platform.")
        return {
            "scheduled": True,
            "platform": connection.provider,
            "remote_id": result.remote_id,
            "scheduled_at": scheduling.to_utc_iso(record.scheduled_at),
        }

    record.status = "posted"
    record.posted_at = datetime.now()
    db.session.commit()

    gates.record_publish(connection.provider)
    update_progress(100, "Published.")
    return {
        "published": True,
        "platform": connection.provider,
        "remote_id": result.remote_id,
        "remote_url": result.remote_url,
    }


def _fail(record, message: str) -> Dict[str, Any]:
    from backend.models import db

    record.status = "failed"
    record.error_message = message
    db.session.commit()
    return {"error": message}


def _json_dict(raw) -> dict:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def _json_list(raw) -> list:
    if not raw:
        return []
    try:
        value = json.loads(raw)
        return value if isinstance(value, list) else []
    except (ValueError, TypeError):
        return []
