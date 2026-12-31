import time

import pytest

from backend.api.social_outreach_api import social_outreach_bp
from backend.models import SocialOutreachLog, db
from backend.services.social_outreach import audit, kill_switch, opportunities, persona, external_grader
from backend.services.social_outreach.content_agent import ContentAgent

BASE = "/api/social-outreach/opportunities"


@pytest.fixture
def api(app, client, monkeypatch, outreach_profile):
    app.register_blueprint(social_outreach_bp)
    monkeypatch.setattr(kill_switch, "is_enabled", lambda: True)
    return client


def add(key="topic", inbox=True, **details):
    return audit.log_candidate(
        "reddit", "comment", f"https://www.reddit.com/r/tools/comments/{key}/x/", key, "rag",
        score=0.99, inbox_only=inbox,
        extras={"subreddit": "tools", "title": "How do I index documents?", "author": "someone",
                "relevance_grade": 0.8, **details},
    )


def items(api):
    return api.get(BASE).get_json()["items"]


def change(api, item, action):
    return api.post(f"{BASE}/{item['id']}/{action}", json={"revision": item["revision"]})


def test_rank_is_explainable_and_does_not_use_audit_score(api):
    fresh = add(created_utc=time.time() - 60)
    old = add("old", created_utc=time.time() - 200000)
    unknown = add("unknown", relevance_skipped=True)
    rows = items(api)
    assert [r["id"] for r in rows] == [fresh, old, unknown]
    assert rows[0]["points"] == {"fit": 56, "freshness": 15, "question": 15}
    assert rows[0]["score"] == 86
    assert rows[-1]["checked"] is False and rows[-1]["points"]["fit"] == 0
    assert rows[-1]["published_at"] is None
    assert ContentAgent().draft_batch()["considered"] == 0


def test_save_dismiss_and_mute_are_distinct(api):
    row_id = add(inbox=False)
    original = items(api)[0]
    assert original["automatic"]
    assert change(api, original, "save").status_code == 200
    assert change(api, original, "dismiss").status_code == 409
    assert ContentAgent().draft_batch()["considered"] == 0
    saved = items(api)[0]
    assert saved["saved"]
    assert change(api, saved, "mute").status_code == 200
    assert items(api) == []
    mute = api.get(BASE).get_json()["muted"][0]
    assert api.post(BASE + "/unmute", json=mute).status_code == 200
    assert items(api)[0]["saved"]
    assert change(api, saved, "unsave").status_code == 200
    assert change(api, items(api)[0], "dismiss").status_code == 200
    assert items(api) == []
    assert db.session.get(SocialOutreachLog, row_id).status == "dismissed"


def test_draft_promotes_only_selected_opportunity_and_waits_for_approval(api, monkeypatch):
    selected = add()
    other = add("other")
    item = next(r for r in items(api) if r["id"] == selected)
    monkeypatch.setattr(persona, "draft_outreach_text", lambda **kw: {"draft": "Try local indexing.", "grade": 0.93})
    monkeypatch.setattr(external_grader, "grade_draft_externally", lambda *a, **kw: {"checked": False, "skipped": True})
    response = change(api, item, "draft")
    assert response.status_code == 200, response.get_json()
    draft = response.get_json()["draft"]
    assert draft["id"] == selected and draft["status"] == "drafted"
    assert draft["source"]["title"] == item["source"]["title"]
    assert draft["grade_score"] == 0.93
    assert change(api, item, "draft").status_code == 409
    assert [r["id"] for r in items(api)] == [other]


def test_blocked_and_disabled_opportunities_do_not_draft(api, monkeypatch):
    add()
    item = items(api)[0]
    monkeypatch.setattr(kill_switch, "is_enabled", lambda: False)
    assert change(api, item, "draft").status_code == 409
    monkeypatch.setattr(kill_switch, "is_enabled", lambda: True)
    db.session.add(SocialOutreachLog(platform="reddit", status="posted", action="comment", target_thread_id="topic"))
    db.session.commit()
    assert items(api)[0]["blocked"]
    assert change(api, item, "draft").status_code == 409


def test_expired_claim_is_recoverable_and_late_worker_cannot_overwrite(api):
    key = add()
    row = db.session.get(SocialOutreachLog, key)
    row.status = "drafting"
    row.abort_reason = str(time.time())
    db.session.commit()
    assert not items(api)
    old = str(time.time() - opportunities.CLAIM_SECONDS - 1)
    row.abort_reason = old
    db.session.commit()
    assert change(api, items(api)[0], "save").status_code == 200
    assert not audit.mark_drafted_from_candidate(key, "stale", claim=old)
    assert not audit.mark_rejected(key, "stale", candidate_only=True)
    assert items(api)[0]["saved"]


def test_scout_request_uses_inbox_mode(api, monkeypatch):
    from backend.services.social_outreach import job_service
    seen = {}
    def queue(platform, **kwargs):
        seen.update(kwargs)
        return {"task_id": 19}
    monkeypatch.setattr(job_service, "queue_outreach_run", queue)
    result = api.post("/api/social-outreach/run-pass", json={"platform": "recon", "inbox_only": True})
    assert result.status_code == 202
    assert seen["inbox_only"] and not seen["chain_draft"]


def test_failed_drafting_call_restores_saved_item(api, monkeypatch):
    add()
    assert change(api, items(api)[0], "save").status_code == 200

    def unavailable(**kwargs):
        raise RuntimeError("Offline")

    monkeypatch.setattr(persona, "draft_outreach_text", unavailable)
    assert change(api, items(api)[0], "draft").status_code == 409
    assert items(api)[0]["saved"]


def test_old_saved_threads_are_not_scouted_twice(api):
    from datetime import datetime, timedelta
    from backend.services.social_outreach.recon import CANDIDATE_DEDUPE_STATUSES

    key = add()
    row = db.session.get(SocialOutreachLog, key)
    row.created_at = datetime.now() - timedelta(days=30)
    row.status = "saved"
    db.session.commit()
    assert "topic" in audit.recent_thread_ids("reddit", statuses=CANDIDATE_DEDUPE_STATUSES)
    assert "topic" not in audit.recent_thread_ids("reddit")


def test_scout_progress_and_reason_for_empty_results(api):
    from backend.models import Task

    task = Task(name="Scout", status="running", type="social_outreach_recon", progress=35)
    db.session.add(task)
    db.session.commit()
    url = f"{BASE}?task_id={task.id}"
    assert api.get(url).get_json()["search"] == {"progress": 35, "done": False, "notes": []}
    task.status = "completed"
    task.result = repr({"skipped": True, "reason": "no_targets"})
    db.session.commit()
    search = api.get(url).get_json()["search"]
    assert search["done"] and "No community" in search["notes"][0]
