"""Rank scout results for a person. Reading the inbox never calls a model."""
import hashlib
import json
import math
import re
import time

from backend.models import SocialOutreachLog as Log, SystemSetting, db
from backend.services.social_outreach import audit, platforms, post_guard, run_result

VISIBLE = ("candidate", "opportunity", "saved")
MUTE_PREFIX = "outreach.inbox.mute."
CLAIM_SECONDS = 15 * 60


def mute_key(platform, community):
    identity = f"{platform}:{community.strip().casefold()}"
    return MUTE_PREFIX + hashlib.sha256(identity.encode()).hexdigest()


def muted():
    entries = {}
    for row in SystemSetting.query.filter(SystemSetting.key.startswith(MUTE_PREFIX)):
        try:
            entry = json.loads(row.value)
            if mute_key(entry["platform"], entry["community"]) == row.key:
                entries[row.key] = entry
        except (TypeError, ValueError, KeyError, AttributeError):
            continue
    return entries


def payload_of(row):
    try:
        data = json.loads(row.draft_text or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def rank(payload, source, now):
    # Missing relevance is explicitly unchecked. A search rank or popularity
    # score on the audit row is neither a relevance verdict nor a draft grade.
    relevance = _number(payload.get("relevance_grade"))
    if payload.get("relevance_skipped") or relevance is None or not 0 <= relevance <= 1:
        relevance = None
    created = _number(payload.get("created_utc"))
    age = (now - created) / 3600 if created and 0 < created <= now else None
    text = f'{source.get("title", "")} {source.get("text", "")}'
    question = bool(re.search(r"[?？]|\b(?:need help|looking for|how (?:can|do|to)|any suggestions)\b", text, re.I))
    points = {
        "fit": round(70 * relevance) if relevance is not None else 0,
        "freshness": round(15 * max(0, 1 - age / 48)) if age is not None else 0,
        "question": 15 if question else 0,
    }
    return {
        "score": sum(points.values()), "points": points, "checked": relevance is not None,
        "published_at": created if age is not None else None,
    }


def expired(row, now):
    if row.status != "drafting":
        return False
    stamp = _number(row.abort_reason)
    return stamp is not None and now - stamp > CLAIM_SECONDS


def describe(row, now, prior=None):
    payload = payload_of(row)
    source = json.loads(audit.source_of(payload) or "{}")
    if not source:
        return None
    refusal = post_guard.candidate_refusal(row, payload, prior=prior)
    blocked = refusal.detail if refusal else platforms.refusal_for(row.platform)
    return {
        "id": row.id, "revision": run_result.revision(row), "platform": row.platform,
        "action": row.action, "target_url": row.target_url, "source": source,
        "saved": row.status == "saved", "automatic": row.status == "candidate",
        "feature": str(payload.get("feature_hint") or "")[:120],
        "found_at": row.to_dict()["created_at"], "blocked": blocked,
        **rank(payload, source, now),
    }


def inbox():
    now = time.time()
    hidden = muted()
    items = []
    prior = {}
    rows = Log.query.filter(Log.status.in_((*VISIBLE, "drafting")), Log.action.in_(("comment", "reply")))
    for row in rows:
        if row.status == "drafting" and not expired(row, now):
            continue
        if row.platform not in prior:
            prior[row.platform] = post_guard._live_rows(row.platform, None)
        item = describe(row, now, prior[row.platform])
        if not item:
            continue
        if mute_key(row.platform, item["source"]["community"]) in hidden:
            continue
        items.append(item)
    items.sort(key=lambda item: (bool(item["blocked"]), -item["score"], -item["id"]))
    return {"items": items, "muted": list(hidden.values())}


def change(event_id, action, revision):
    """Serialize decisions with a scout worker, releasing the lock before inference."""
    from backend.services.social_outreach import kill_switch
    from backend.services.social_outreach.content_agent import ContentAgent
    from backend.utils import live_changes

    row = db.session.get(Log, event_id, with_for_update=True, populate_existing=True)
    if not row:
        return {"error": "Opportunity not found."}, 404
    now = time.time()
    if (row.action not in ("comment", "reply") or run_result.revision(row) != revision
            or (row.status not in VISIBLE and not expired(row, now))):
        return {"error": "This opportunity changed. Refresh the inbox."}, 409
    item = describe(row, now)
    if not item:
        return {"error": "No conversation is available for this opportunity."}, 409
    community = item["source"]["community"]
    if action == "mute" and community:
        db.session.merge(SystemSetting(
            key=mute_key(row.platform, community),
            value=json.dumps({"platform": row.platform, "community": community}),
        ))
    elif action in ("save", "dismiss", "unsave"):
        row.status = {"save": "saved", "dismiss": "dismissed", "unsave": "opportunity"}[action]
        row.abort_reason = None
    elif action == "draft":
        if not kill_switch.is_enabled():
            return {"error": "Outreach is disabled."}, 409
        if item["blocked"]:
            return {"error": item["blocked"]}, 409
        # The timestamp distinguishes a late worker from a retry after a crash.
        claim = str(now)
        fallback = "saved" if item["saved"] else "opportunity"
        row.status, row.abort_reason = "drafting", claim
        db.session.commit()
        try:
            outcome = ContentAgent().draft_candidate(event_id, claim=claim)
        finally:
            db.session.rollback()
            Log.query.filter_by(id=event_id, status="drafting", abort_reason=claim).update(
                {"status": fallback, "abort_reason": None}, synchronize_session=False,
            )
            db.session.commit()
            live_changes.announce("outreach")
        row = db.session.get(Log, event_id, populate_existing=True)
        if not row or row.status != "drafted":
            return {"error": outcome.get("reason") or "No draft was created."}, 409
        return {"draft": run_result.presentable(row)}, 200
    else:
        return {"error": "Invalid opportunity action."}, 400
    db.session.commit()
    live_changes.announce("outreach")
    return {"ok": True}, 200
