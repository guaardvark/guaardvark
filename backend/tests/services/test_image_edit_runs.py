"""The Image Edit page's run store: what a restart leaves, taking a run out of line, deleting and clearing."""
import json
import os

import pytest

try:
    from backend.services import image_edit_runs as runs
except Exception:  # pragma: no cover - import guard mirrors sibling tests
    pytest.skip("Backend modules not available", allow_module_level=True)


@pytest.fixture()
def store(tmp_path, monkeypatch):
    """An empty store in a temp folder whose worker never starts, so runs stay in line."""
    monkeypatch.setattr(runs, "_dir", lambda: str(tmp_path))
    monkeypatch.setattr(runs, "_start_worker", lambda app: None)
    monkeypatch.setattr(runs, "_loaded", False)
    runs._runs.clear()
    runs._waiting.clear()
    runs._work.clear()
    yield tmp_path
    runs._runs.clear()
    runs._waiting.clear()
    runs._work.clear()


def _queue(app, prompt="x"):
    with app.app_context():
        return runs.create(mode="edit", request={"mode": "edit", "prompt": prompt}, sources=["/api/outputs/edit_inputs/a.png"],
                           title="Image Edit: edit the photo", tool="edit_image", work=lambda: None)


@pytest.fixture()
def app():
    from flask import Flask
    return Flask(__name__)


def test_runs_wait_in_the_order_they_were_added(store, app):
    first, second = _queue(app, "one"), _queue(app, "two")
    listed = runs.list_runs()
    assert [r["request"]["prompt"] for r in listed] == ["two", "one"]
    assert {r["id"]: r["position"] for r in listed} == {first["id"]: 1, second["id"]: 2}
    assert os.path.isfile(store / f"{first['id']}.json")


def test_runs_added_in_one_millisecond_keep_their_order(store, app, monkeypatch):
    # Several takes are added in one request, usually within one millisecond.
    monkeypatch.setattr(runs.time, "time", lambda: 1_700_000_000.0)
    added = [_queue(app, f"take {i}")["id"] for i in range(5)]
    assert len(set(added)) == 5
    assert [r["id"] for r in runs.list_runs()] == added[::-1]


def test_a_waiting_run_is_taken_out_of_line(store, app):
    first, second = _queue(app), _queue(app)
    assert runs.cancel(first["id"])["status"] == "cancelled"
    assert list(runs._waiting) == [second["id"]] and first["id"] not in runs._work
    assert runs.get(second["id"])["position"] == 1
    assert runs.cancel("nope") is None


def test_a_run_cut_short_by_a_restart_is_marked_and_can_be_cleared(store):
    record = {"id": "0000000000001_aaaaaa", "status": "running", "created": 1.0, "mode": "edit",
              "request": {"prompt": "x"}, "sources": []}
    (store / "0000000000001_aaaaaa.json").write_text(json.dumps(record))
    listed = runs.list_runs()
    assert listed[0]["status"] == "failed" and listed[0]["error"] == runs.INTERRUPTED
    assert json.loads((store / "0000000000001_aaaaaa.json").read_text())["status"] == "failed"
    assert runs.clear_unfinished() == 1 and runs.list_runs() == []
    assert not os.listdir(store)


def test_deleting_removes_the_record_and_hands_the_picture_to_the_caller(store, app):
    waiting = _queue(app)
    assert runs.delete(waiting["id"], lambda r: None) == "active"
    done = runs.add_finished(mode="edit", request={"prompt": "x"}, sources=[],
                             result={"image_url": "/api/outputs/generated_images/a.png", "seed": 4}, created=5.0)
    removed = []
    assert runs.delete(done["id"], removed.append) is None
    assert removed[0]["result"]["image_url"].endswith("a.png")
    assert runs.get(done["id"]) is None and runs.delete(done["id"], removed.append) == "unknown"
