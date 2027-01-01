"""A staged fix is compared with the code as it is now before it is applied,
and the fixes list can be cleared without forgetting what was decided."""

import os
from datetime import datetime, timedelta

import pytest
from flask import Flask

from backend.services import pending_fix_review as review


@pytest.fixture
def app():
    from backend.models import db
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _fix(path, old, new, *, status="approved", age_days=0):
    from backend.models import PendingFix, db
    fix = PendingFix(file_path=str(path), original_content=old, proposed_new_content=new,
                     proposed_diff="-", status=status,
                     created_at=datetime.now() - timedelta(days=age_days))
    db.session.add(fix)
    db.session.commit()
    return fix


def _aged(path, text, days_old):
    """Write ``path`` and date its last change ``days_old`` days back."""
    path.write_text(text)
    when = (datetime.now() - timedelta(days=days_old)).timestamp()
    os.utime(path, (when, when))
    return path


def test_a_fix_newer_than_its_file_is_current(app, tmp_path):
    target = _aged(tmp_path / "a.py", "x = 1\n", days_old=5)
    assert review.freshness(_fix(target, "x = 1", "x = 2"))["state"] == review.CURRENT


def test_a_file_changed_after_the_fix_was_written_is_flagged(app, tmp_path):
    target = _aged(tmp_path / "a.py", "x = 1\ny = 9\n", days_old=1)
    fresh = review.freshness(_fix(target, "x = 1", "x = 2", age_days=30))
    assert (fresh["state"], fresh["reason"]) == (review.FILE_CHANGED, "file_changed")


@pytest.mark.parametrize("content,reason", [
    ("x = 7\n", "text_changed"),
    ("x = 2\n", "already_in_code"),
    ("x = 1\nx = 1\n", "text_not_unique"),
])
def test_a_fix_that_no_longer_fits_is_out_of_date(app, tmp_path, content, reason):
    target = _aged(tmp_path / "a.py", content, days_old=1)
    fresh = review.freshness(_fix(target, "x = 1", "x = 2", age_days=30))
    assert (fresh["state"], fresh["reason"]) == (review.OUT_OF_DATE, reason)


def test_a_missing_file_is_out_of_date(app, tmp_path):
    fresh = review.freshness(_fix(tmp_path / "gone.py", "x = 1", "x = 2"))
    assert (fresh["state"], fresh["reason"]) == (review.OUT_OF_DATE, "file_missing")


def test_an_entry_with_no_exact_text_is_for_review_by_hand(app):
    assert review.freshness(_fix("(code-tuning arm)", "", ""))["state"] == review.MANUAL


def test_applying_one_fix_does_not_date_the_next_fix_for_that_file(app, tmp_path):
    target = _aged(tmp_path / "a.py", "x = 1\ny = 1\n", days_old=5)
    second = _fix(target, "y = 1", "y = 2")
    before = os.path.getmtime(target)
    # What applying the first fix does: rewrite the file some time later.
    target.write_text("x = 2\ny = 1\n")
    later = (datetime.now() + timedelta(minutes=5)).timestamp()
    os.utime(target, (later, later))
    assert review.freshness(second)["state"] == review.FILE_CHANGED
    review.note_own_write(str(target), before)
    assert review.freshness(second)["state"] == review.CURRENT
    # A change from anywhere else after that counts again.
    much_later = later + 600
    os.utime(target, (much_later, much_later))
    assert review.freshness(second)["state"] == review.FILE_CHANGED


def test_an_insertion_already_in_the_code_is_out_of_date(app, tmp_path):
    # The fix keeps the text it replaces, so that text is still found once.
    target = _aged(tmp_path / "a.py", "x = 1\nx += 1\n", days_old=1)
    fresh = review.freshness(_fix(target, "x = 1\n", "x = 1\nx += 1\n", age_days=30))
    assert (fresh["state"], fresh["reason"]) == (review.OUT_OF_DATE, "already_in_code")


def test_a_fix_over_lines_another_fix_just_wrote_is_flagged(app, tmp_path):
    target = _aged(tmp_path / "a.py", "x = 1\ny = 1\n", days_old=5)
    first = _fix(target, "x = 1\n", "x = 1\nlog(x)\n")
    overlapping = _fix(target, "x = 1\n", "x = 1\nassert x\n")
    elsewhere = _fix(target, "y = 1\n", "y = 2\n")
    before = os.path.getmtime(target)
    # What applying the first fix does: rewrite the file some time later.
    target.write_text("x = 1\nlog(x)\ny = 1\n")
    later = (datetime.now() + timedelta(minutes=5)).timestamp()
    os.utime(target, (later, later))
    review.note_own_write(str(target), before, first.proposed_new_content)
    fresh = review.freshness(overlapping)
    assert (fresh["state"], fresh["reason"]) == (review.FILE_CHANGED, "file_changed")
    assert review.freshness(elsewhere)["state"] == review.CURRENT


def test_reject_waiting_takes_approved_fixes_too_and_leaves_applied_ones(app, tmp_path):
    target = _aged(tmp_path / "a.py", "x = 1\n", days_old=5)
    proposed = _fix(target, "x = 1", "x = 2", status="proposed")
    approved = _fix(target, "x = 1", "x = 3", status="approved")
    applied = _fix(target, "x = 0", "x = 1", status="applied")
    assert review.reject_waiting() == [proposed.id, approved.id]
    assert (proposed.status, approved.status, applied.status) == ("rejected", "rejected", "applied")


def test_reject_waiting_can_take_only_the_out_of_date(app, tmp_path):
    target = _aged(tmp_path / "a.py", "x = 1\n", days_old=5)
    fits = _fix(target, "x = 1", "x = 2")
    stale = _fix(target, "x = 5", "x = 6")
    by_hand = _fix("(code-tuning arm)", "", "", status="proposed")
    assert review.reject_waiting(states=[review.OUT_OF_DATE]) == [stale.id]
    assert (fits.status, by_hand.status) == ("approved", "proposed")
    assert "no longer fits" in stale.review_notes


def test_clear_hides_finished_fixes_and_keeps_their_rows(app, tmp_path):
    from backend.models import PendingFix
    target = _aged(tmp_path / "a.py", "x = 1\n", days_old=5)
    waiting = _fix(target, "x = 1", "x = 2", status="proposed")
    applied = _fix(target, "x = 0", "x = 1", status="applied")
    rejected = _fix(target, "x = 1", "x = 9", status="rejected")
    assert review.clear_finished() == 2
    assert review.cleared_ids() == {applied.id, rejected.id}
    assert review.clear_finished() == 0
    assert PendingFix.query.count() == 3
    assert waiting.id not in review.cleared_ids()


@pytest.mark.parametrize("result,state", [
    ({"import_error": "backend/a.py: line 40: invalid syntax", "all_passed": False}, "failed"),
    ({"failed_tests": ["backend/tests/test_a.py"], "all_passed": False}, "failed"),
    ({"map": {"problem": "it removes GET /api/x"}, "all_passed": False}, "failed"),
    ({"tests": ["backend/tests/test_a.py"], "all_passed": True}, "passed"),
    ({"error": "no test that can run here covers a.py", "all_passed": False}, "unchecked"),
])
def test_a_fix_that_failed_its_checks_cannot_be_approved(app, tmp_path, result, state):
    import json
    from backend.api.self_improvement_api import self_improvement_bp
    from backend.models import PendingFix, SelfImprovementRun, db
    run = SelfImprovementRun(trigger="directed", status="success")
    db.session.add(run)
    db.session.commit()
    fix = PendingFix(run_id=run.id, file_path=str(tmp_path / "a.py"), proposed_diff="-a", status="proposed",
                     original_content="a", proposed_new_content="b")
    db.session.add(fix)
    db.session.commit()
    run.test_results_after = json.dumps([{"pending_fix_ids": [fix.id], **result}])
    db.session.commit()
    app.register_blueprint(self_improvement_bp)
    client = app.test_client()

    [listed] = client.get("/api/self-improvement/pending-fixes").get_json()["data"]
    assert listed["checks"]["state"] == state
    answer = client.post(f"/api/self-improvement/pending-fixes/{fix.id}/approve", json={})
    assert answer.status_code == (409 if state == "failed" else 200)
    assert db.session.get(PendingFix, fix.id).status == ("proposed" if state == "failed" else "approved")


def test_an_approved_fix_that_failed_its_checks_is_not_applied(app, tmp_path):
    """One approved before the checks stood in the way of approving."""
    import json
    from backend.api.self_improvement_api import self_improvement_bp
    from backend.models import SelfImprovementRun, db
    path = _aged(tmp_path / "a.py", "a = 1\n", 2)
    fix = _fix(path, "a = 1", "a = 2")
    run = SelfImprovementRun(trigger="scheduled", status="success", test_results_after=json.dumps(
        [{"pending_fix_ids": [fix.id], "failed_tests": ["backend/tests/test_a.py"], "all_passed": False}]))
    db.session.add(run)
    db.session.flush()
    fix.run_id = run.id
    db.session.commit()
    app.register_blueprint(self_improvement_bp)
    answer = app.test_client().post(f"/api/self-improvement/pending-fixes/{fix.id}/apply", json={})
    assert answer.status_code == 409 and answer.get_json()["error"]["code"] == "FIX_FAILED_CHECKS"
    assert path.read_text() == "a = 1\n"
