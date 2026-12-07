"""Applying an approved pending fix while the guard enforces: what the fix's approval answers.

An ordinary hold is answered by approving the fix. A hold that reaches off the
machine is not: it is approved on its own in the review, with a note, and that
approval applies the fix. The database is in-memory sqlite, the repository a
scratch directory and the git ledger a scratch file.
"""
import json
from pathlib import Path

import pytest
from flask import Flask

from backend.models import InboundScan, PendingFix, db
from backend.services import guarded_code_service as gcs
from backend.services import inbound_guard_service as guard
from backend.services import self_edit

CASES = {c["name"]: c for c in json.loads((Path(__file__).with_name("cases.json")).read_text())["cases"]}
OUTBOUND = CASES["new outside host"]["new"]
ORDINARY = CASES["shell through subprocess"]["new"]
BEFORE = "VALUE = None\n"


@pytest.fixture
def app(tmp_path, tmp_path_factory, monkeypatch):
    from backend.api.inbound_guard_api import inbound_guard_bp
    from backend.api.self_improvement_api import self_improvement_bp

    # Outside the per-test directory: its name starts with "test_", which the rules read as a test file.
    root = tmp_path_factory.mktemp("repo")
    (root / "svc").mkdir()
    monkeypatch.setenv("GUAARDVARK_ROOT", str(root))
    monkeypatch.setattr(guard, "get_mode", lambda: "enforce")
    monkeypatch.setattr(guard, "_git_ledger_path", lambda: tmp_path / "ledger.jsonl")
    monkeypatch.setattr(guard, "_emit", lambda event: None)
    monkeypatch.setattr(self_edit, "store_dir", lambda: tmp_path / "self_edits")
    monkeypatch.setattr(self_edit, "tests_enabled", lambda: False)
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    app.register_blueprint(inbound_guard_bp)
    app.register_blueprint(self_improvement_bp)
    app.root = root
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _held_fix(app, name, new_text):
    """A direct edit the guard holds; it waits as a pending fix, which the person then approves."""
    target = app.root / "svc" / f"{name}.py"
    target.write_text(BEFORE)
    with pytest.raises(gcs.GuardedCodeError) as held:
        gcs.apply_exact_replacement(str(target), BEFORE, new_text, origin="self_edit")
    assert held.value.code == "INBOUND_HELD"
    fix = db.session.query(PendingFix).order_by(PendingFix.id.desc()).first()
    assert app.test_client().post(f"/api/self-improvement/pending-fixes/{fix.id}/approve", json={}).status_code == 200
    return target, fix


def _scans_for(fix_id):
    return db.session.query(InboundScan).filter_by(pending_fix_id=fix_id).all()


def test_an_outbound_edit_is_not_applied_by_approving_the_fix(app):
    target, fix = _held_fix(app, "outbound", OUTBOUND)
    res = app.test_client().post(f"/api/self-improvement/pending-fixes/{fix.id}/apply")
    body = res.get_json()
    assert res.status_code == 409
    assert body["error"]["code"] == "INBOUND_OWN_DECISION"
    message = body["error"]["message"]
    assert "net.new-destination" in message and "Inbound guard" in message and "note" in message
    (held,) = _scans_for(fix.id)
    assert f"#{held.id}" in message and body["error"]["context"]["scan_id"] == held.id
    assert target.read_text() == BEFORE
    assert db.session.get(PendingFix, fix.id).status == "approved"
    assert held.status == "open"
    assert db.session.query(PendingFix).count() == 1


def test_the_same_edit_lands_when_approved_in_the_review_with_a_note(app):
    target, fix = _held_fix(app, "outbound", OUTBOUND)
    client = app.test_client()
    client.post(f"/api/self-improvement/pending-fixes/{fix.id}/apply")
    (held,) = _scans_for(fix.id)
    url = f"/api/settings/inbound_guard/scans/{held.id}/approve"
    assert client.post(url, json={"note": " "}).status_code == 409
    assert target.read_text() == BEFORE
    res = client.post(url, json={"note": "our own collector"})
    assert res.status_code == 200 and res.get_json()["data"]["effect"] == "apply"
    assert target.read_text() == OUTBOUND
    assert db.session.get(PendingFix, fix.id).status == "applied"
    assert db.session.get(InboundScan, held.id).decision_note == "our own collector"


def test_an_ordinary_hold_is_still_applied_by_approving_the_fix(app):
    target, fix = _held_fix(app, "ordinary", ORDINARY)
    res = app.test_client().post(f"/api/self-improvement/pending-fixes/{fix.id}/apply")
    assert res.status_code == 200, res.get_json()
    assert target.read_text() == ORDINARY
    assert all(row.status == "approved" for row in _scans_for(fix.id))


def test_a_fix_with_no_open_item_gets_one_to_approve(app):
    target = app.root / "svc" / "unseen.py"
    target.write_text(BEFORE)
    fix = PendingFix(file_path=str(target), original_content=BEFORE, proposed_new_content=OUTBOUND,
                     proposed_diff="", fix_description="proposed while the guard was off", status="approved")
    db.session.add(fix)
    db.session.commit()
    res = app.test_client().post(f"/api/self-improvement/pending-fixes/{fix.id}/apply")
    assert res.status_code == 409
    (item,) = _scans_for(fix.id)
    assert item.status == "open" and res.get_json()["error"]["context"]["scan_id"] == item.id
    assert guard.scan_effect(item, "approved") == "apply"
    assert target.read_text() == BEFORE


def test_the_gate_refuses_a_fix_approval_for_an_outbound_hold_without_staging_another_fix(app):
    target = app.root / "svc" / "direct.py"
    target.write_text(BEFORE)
    with pytest.raises(gcs.GuardedCodeError) as refused:
        gcs.apply_exact_replacement(str(target), BEFORE, OUTBOUND, origin="approved_fix",
                                    human_approved=True, allow_reindent=False)
    assert refused.value.code == "INBOUND_OWN_DECISION"
    assert target.read_text() == BEFORE
    assert db.session.query(PendingFix).count() == 0


def test_approving_the_fix_leaves_outbound_items_open(app):
    plain = InboundScan(source="proposal", subject="s", mode="enforce", verdict="hold", top_severity="high",
                        digest="a" * 20, findings=json.dumps([{"rule": "exec.shell-true", "pack": "execution"}]),
                        status="open", pending_fix_id=7)
    outbound = InboundScan(source="proposal", subject="s", mode="enforce", verdict="hold", top_severity="high",
                           digest="b" * 20, status="open", pending_fix_id=7,
                           findings=json.dumps([{"rule": "net.new-destination", "pack": "outbound-network"}]))
    db.session.add_all([plain, outbound])
    db.session.commit()
    guard.resolve_for_fix(7, "approve", by="user", note="Applied.")
    assert (plain.status, outbound.status) == ("approved", "open")
    guard.resolve_for_fix(7, "reject", by="user")
    assert outbound.status == "rejected"
