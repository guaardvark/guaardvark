"""PUT /api/tasks keeps workflow_config keys an editor did not send, and owns prompt_rule_id."""

import json

import pytest

try:
    from flask import Flask

    from backend.api.tasks_api import merged_workflow_config, tasks_bp, with_prompt_rule
    from backend.models import Task, db
except Exception:
    pytest.skip("Flask or backend modules not available", allow_module_level=True)


@pytest.fixture
def client():
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    if tasks_bp.name not in app.blueprints:
        app.register_blueprint(tasks_bp)
    with app.app_context():
        db.create_all()
        yield app.test_client()
        db.session.remove()
        db.drop_all()


def _config(task_id):
    return json.loads(db.session.get(Task, task_id).workflow_config or "null")


def _tool_job(client):
    resp = client.post("/api/tasks", json={
        "name": "Chat request", "type": "tool_call", "status": "waiting",
        "workflow_config": {"request": {"tool": "generate_image"}, "variant": "a"},
    })
    assert resp.status_code == 201
    return resp.get_json()["id"]


def test_setting_a_rule_keeps_the_rest_of_the_config(client):
    tid = _tool_job(client)
    assert client.put(f"/api/tasks/{tid}", json={"prompt_rule_id": 12}).status_code == 200
    assert _config(tid) == {"request": {"tool": "generate_image"}, "variant": "a", "prompt_rule_id": 12}


def test_a_partial_config_is_merged_not_replacing(client):
    tid = _tool_job(client)
    assert client.put(f"/api/tasks/{tid}", json={"workflow_config": '{"prompt_rule_id": 3}'}).status_code == 200
    assert _config(tid) == {"request": {"tool": "generate_image"}, "variant": "a", "prompt_rule_id": 3}
    assert client.put(f"/api/tasks/{tid}", json={"workflow_config": None}).status_code == 200
    assert _config(tid)["request"] == {"tool": "generate_image"}


def test_clearing_the_rule_removes_only_the_rule(client):
    tid = _tool_job(client)
    client.put(f"/api/tasks/{tid}", json={"prompt_rule_id": 12})
    assert client.put(f"/api/tasks/{tid}", json={"prompt_rule_id": None}).status_code == 200
    assert _config(tid) == {"request": {"tool": "generate_image"}, "variant": "a"}


def test_create_folds_the_rule_into_the_config(client):
    resp = client.post("/api/tasks", json={"name": "Poem", "type": "content_generation", "prompt_rule_id": 12})
    assert resp.status_code == 201
    assert _config(resp.get_json()["id"]) == {"prompt_rule_id": 12}
    assert resp.get_json()["prompt_rule_id"] == 12


def test_a_bad_rule_id_is_refused(client):
    tid = _tool_job(client)
    assert client.put(f"/api/tasks/{tid}", json={"prompt_rule_id": "abc"}).status_code == 400
    assert client.post("/api/tasks", json={"name": "x", "prompt_rule_id": "abc"}).status_code == 400


def test_helpers_leave_a_non_object_config_alone():
    assert with_prompt_rule("not json", 5) == "not json"
    assert with_prompt_rule(None, None) is None
    assert with_prompt_rule('{"prompt_rule_id": 2}', None) is None
    assert merged_workflow_config('{"a": 1}', {"b": 2}) == '{"a": 1, "b": 2}'
    assert merged_workflow_config("legacy text", {"b": 2}) == '{"b": 2}'
