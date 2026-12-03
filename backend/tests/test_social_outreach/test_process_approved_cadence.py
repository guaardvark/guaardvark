"""Cadence + status guards for a watched post and the approve/reject/claim APIs."""
from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True)
def _posting_needs_web_access(web_access_on):
    """These tests post; posting is gated on web access being on."""



def _use_test_app_context(monkeypatch, app):
    """Celery tasks call backend.app — bind them to the pytest app/db instead."""
    from backend.tasks import social_outreach_tasks

    def _ctx(fn, *args, **kwargs):
        with app.app_context():
            return fn(*args, **kwargs)

    monkeypatch.setattr(social_outreach_tasks, "_with_app_context", _ctx)


def _youtube_row(db, SocialOutreachLog):
    row = SocialOutreachLog(
        platform="youtube",
        action="comment",
        status="approved",
        draft_text="hello",
        target_url="https://www.youtube.com/watch?v=test123",
        target_thread_id="test123",
    )
    db.session.add(row)
    db.session.commit()
    return row.id


def test_a_watched_post_respects_cadence(app, monkeypatch, fake_redis, watching):
    import time

    from backend.models import SocialOutreachLog, db
    from backend.tasks.social_outreach_tasks import post_watched_draft

    _use_test_app_context(monkeypatch, app)

    with app.app_context(), \
         patch("backend.services.social_outreach.kill_switch.is_enabled", return_value=True), \
         patch(
             "backend.services.social_outreach.kill_switch.cadence_allows_post",
             return_value=(False, "daily cap hit"),
         ), \
         patch(
             "backend.services.social_outreach.youtube_outreach.post_youtube_comment_via_servo"
         ) as mock_post:
        rid = _youtube_row(db, SocialOutreachLog)

        result = post_watched_draft.run(rid, time.time())
        assert result["posted"] is False
        assert "daily cap hit" in result["message"]
        assert mock_post.call_count == 0
        db.session.expire_all()
        assert SocialOutreachLog.query.get(rid).status == "approved"


def test_approve_only_from_drafted(app, client):
    from backend.api import social_outreach_api
    from backend.models import SocialOutreachLog, db

    app.register_blueprint(social_outreach_api.social_outreach_bp)

    with app.app_context():
        posted = SocialOutreachLog(
            platform="reddit",
            action="comment",
            status="posted",
            draft_text="already out",
        )
        drafted = SocialOutreachLog(
            platform="reddit",
            action="comment",
            status="drafted",
            draft_text="pending",
        )
        db.session.add_all([posted, drafted])
        db.session.commit()
        posted_id, drafted_id = posted.id, drafted.id

    r = client.post(f"/api/social-outreach/approve/{posted_id}")
    assert r.status_code == 409

    r = client.post(f"/api/social-outreach/approve/{drafted_id}")
    assert r.status_code == 200
    assert r.get_json()["status"] == "approved"


def test_reject_illegal_status_409(app, client):
    from backend.api import social_outreach_api
    from backend.models import SocialOutreachLog, db

    app.register_blueprint(social_outreach_api.social_outreach_bp)

    with app.app_context():
        row = SocialOutreachLog(
            platform="reddit",
            action="comment",
            status="posted",
            draft_text="done",
        )
        db.session.add(row)
        db.session.commit()
        rid = row.id

    r = client.post(f"/api/social-outreach/reject/{rid}")
    assert r.status_code == 409


def test_claim_approved_to_processing(app, client):
    from backend.api import social_outreach_api
    from backend.models import SocialOutreachLog, db

    app.register_blueprint(social_outreach_api.social_outreach_bp)

    with app.app_context():
        row = SocialOutreachLog(
            platform="discord",
            action="comment",
            status="approved",
            draft_text="hi",
        )
        db.session.add(row)
        db.session.commit()
        rid = row.id

    r = client.post(f"/api/social-outreach/claim/{rid}")
    assert r.status_code == 200
    assert r.get_json()["status"] == "processing"

    r2 = client.post(f"/api/social-outreach/claim/{rid}")
    assert r2.status_code == 409


def test_nothing_posts_with_web_access_off(app, monkeypatch, fake_redis, watching):
    import time

    from backend.models import Setting, SocialOutreachLog, db
    from backend.tasks.social_outreach_tasks import post_watched_draft

    _use_test_app_context(monkeypatch, app)
    with app.app_context():
        db.session.get(Setting, "allow_web_search").value = "false"
        db.session.commit()
        rid = _youtube_row(db, SocialOutreachLog)
    with patch("backend.services.social_outreach.kill_switch.is_enabled", return_value=True), \
         patch("backend.services.social_outreach.kill_switch.cadence_allows_post", return_value=(True, None)), \
         patch("backend.services.social_outreach.youtube_outreach.post_youtube_comment_via_servo") as mock_post:
        out = post_watched_draft.run(rid, time.time())
    assert out["posted"] is False
    assert "Web search is off" in out["message"]
    mock_post.assert_not_called()
    with app.app_context():
        assert SocialOutreachLog.query.one().status == "approved"
