"""/api/enhanced-chat/sessions: counts, last activity, size and the first user
and assistant lines come back right, and the whole page costs a fixed number
of queries, not five per session. In-memory SQLite, no live database."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import event


@pytest.fixture
def app_db():
    from flask import Flask

    from backend.api import enhanced_chat_api as eca
    from backend.models import db

    app = Flask(__name__)
    app.config.update(TESTING=True, SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
                      SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(app)
    app.register_blueprint(eca.enhanced_chat_bp)
    with app.app_context():
        db.create_all()
        yield app, db
        db.session.remove()
        db.drop_all()


def _seed(db, sessions):
    from backend.models import LLMMessage, LLMSession

    t0 = datetime(2026, 1, 1, 12, 0, 0)
    for i in range(sessions):
        sid = f"s{i}"
        db.session.add(LLMSession(id=sid, user="default", created_at=t0 + timedelta(minutes=i)))
        db.session.flush()
        db.session.add_all([
            # Saved out of order on purpose: the earliest by time is the preview.
            LLMMessage(session_id=sid, role="user", content=f"second question {i}", timestamp=t0 + timedelta(minutes=i, seconds=30)),
            LLMMessage(session_id=sid, role="user", content="x" * 150, timestamp=t0 + timedelta(minutes=i, seconds=1)),
            LLMMessage(session_id=sid, role="assistant", content=f"answer {i}", timestamp=t0 + timedelta(minutes=i, seconds=2)),
        ])
    db.session.add(LLMSession(id="empty", user="default", created_at=t0 - timedelta(days=1)))
    db.session.commit()


def test_counts_and_previews(app_db):
    app, db = app_db
    _seed(db, 2)
    body = app.test_client().get("/api/enhanced-chat/sessions").get_json()
    assert body["total"] == 3
    by_id = {s["session_id"]: s for s in body["sessions"]}

    s0 = by_id["s0"]
    assert s0["message_count"] == 3
    assert s0["preview"] == "x" * 100 + "..."
    assert s0["response_preview"] == "answer 0"
    assert s0["total_chars"] == len("second question 0") + 150 + len("answer 0")
    assert s0["last_activity"] is not None

    empty = by_id["empty"]
    assert empty["message_count"] == 0
    assert empty["preview"] == ""
    assert empty["response_preview"] == ""
    assert empty["total_chars"] == 0
    assert empty["last_activity"] is None


def test_query_count_does_not_grow_with_the_page(app_db):
    app, db = app_db
    _seed(db, 12)
    statements = []

    def count(*_args, **_kwargs):
        statements.append(1)

    engine = db.engine
    event.listen(engine, "before_cursor_execute", count)
    try:
        body = app.test_client().get("/api/enhanced-chat/sessions?limit=50").get_json()
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert len(body["sessions"]) == 13
    # total, the page, the stats and the first lines.
    assert len(statements) <= 5, f"{len(statements)} statements for one page"
