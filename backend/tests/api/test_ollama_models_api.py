"""/api/ollama-models: list, normalize, pull, pull-status and delete routes."""

from __future__ import annotations

import pytest

try:
    from flask import Flask
    from backend.api.ollama_models_api import ollama_models_bp
    from backend.services import ollama_model_catalog as omc
except Exception:
    pytest.skip("Backend modules not available", allow_module_level=True)


TAGS = [{"name": "qwen3.5:4b", "digest": "d" * 64, "size": 3_324_173_934, "details": {}}]


@pytest.fixture
def client(monkeypatch):
    omc.reset_pull_state()
    state = {"online": True, "tags": list(TAGS), "started": [], "deleted": [], "in_use": {}}
    monkeypatch.setattr(omc, "read_ollama", lambda: {"online": state["online"], "version": "0.40.17", "tags": state["tags"]})
    monkeypatch.setattr(omc, "machine_info", lambda: {
        "total_ram_gb": 31.0, "ram_floor_gb": 3.1, "total_vram_mb": 12288, "gpu_reserve_mb": 2048, "wsl": False})
    monkeypatch.setattr(omc, "_models_in_use", lambda strict=False: state["in_use"])

    def fake_start(name, size_hint_gb=0.0):
        if state["started"]:
            raise omc.PullBusyError(state["started"][-1])
        state["started"].append((name, size_hint_gb))
        return {"is_downloading": True, "current_model": name, "status": "starting"}

    monkeypatch.setattr(omc, "start_pull", fake_start)

    class _Resp:
        status_code = 200

    def fake_delete(url, json=None, timeout=None):
        state["deleted"].append(json)
        return _Resp()

    monkeypatch.setattr(omc.requests, "delete", fake_delete)
    monkeypatch.setattr(omc, "_forget_cached", lambda name: None)
    app = Flask(__name__)
    app.config.update({"TESTING": True})
    app.register_blueprint(ollama_models_bp)
    c = app.test_client()
    c.state = state
    yield c
    omc.reset_pull_state()


def test_list(client):
    body = client.get("/api/ollama-models").get_json()
    assert body["success"] is True
    data = body["data"]
    assert data["ollama"]["online"] is True
    rows = {r["name"]: r for r in data["models"]}
    assert rows["qwen3.5:4b"]["installed"] is True
    assert {"need_gb", "fit", "fits_ram", "fits_vram", "size_gb", "license", "good_at"} <= set(rows["qwen3.5:4b"])
    assert data["machine"]["total_vram_mb"] == 12288


def test_normalize(client):
    ok = client.post("/api/ollama-models/normalize", json={"model": "https://ollama.com/library/gemma4:12b"})
    assert ok.status_code == 200 and ok.get_json()["data"]["model"] == "gemma4:12b"
    bad = client.post("/api/ollama-models/normalize", json={"model": "https://evil.example/x"})
    assert bad.status_code == 400 and bad.get_json()["error"]["code"] == "INVALID_MODEL"
    wrong_type = client.post("/api/ollama-models/normalize", json={"model": ["qwen3"]})
    assert wrong_type.status_code == 400


def test_pull_starts_with_the_catalog_size(client):
    res = client.post("/api/ollama-models/pull", json={"model": "qwen3.5:9b"})
    assert res.status_code == 200
    name, size = client.state["started"][0]
    assert name == "qwen3.5:9b" and 5 < size < 7


def test_pull_refuses_bad_input_and_never_starts(client):
    for text in ("", "http://127.0.0.1:11434/api/pull", "qwen3:8b && reboot", None, 42):
        res = client.post("/api/ollama-models/pull", json={"model": text})
        assert res.status_code == 400, text
    assert client.state["started"] == []


def test_pull_installed_model_is_a_no_op_unless_update(client):
    res = client.post("/api/ollama-models/pull", json={"model": "qwen3.5:4b"})
    assert res.get_json()["data"]["already_installed"] is True
    assert client.state["started"] == []
    res = client.post("/api/ollama-models/pull", json={"model": "qwen3.5:4b", "update": True})
    assert res.status_code == 200 and client.state["started"][0][0] == "qwen3.5:4b"


def test_pull_busy_is_409(client):
    assert client.post("/api/ollama-models/pull", json={"model": "qwen3.5:9b"}).status_code == 200
    res = client.post("/api/ollama-models/pull", json={"model": "gemma4:12b"})
    assert res.status_code == 409 and res.get_json()["error"]["code"] == "PULL_BUSY"


def test_pull_when_ollama_is_offline(client):
    client.state["online"] = False
    res = client.post("/api/ollama-models/pull", json={"model": "qwen3.5:9b"})
    assert res.status_code == 503 and res.get_json()["error"]["code"] == "OLLAMA_OFFLINE"
    assert client.state["started"] == []


def test_pull_status(client):
    body = client.get("/api/ollama-models/pull-status").get_json()
    assert body["success"] is True and body["data"]["is_downloading"] is False


def test_delete(client):
    res = client.post("/api/ollama-models/delete", json={"model": "qwen3.5:4b"})
    assert res.status_code == 200 and res.get_json()["data"]["model"] == "qwen3.5:4b"
    assert client.state["deleted"] == [{"model": "qwen3.5:4b"}]


def test_delete_refusals(client):
    client.state["in_use"] = {"qwen3.5:4b": "chat"}
    res = client.post("/api/ollama-models/delete", json={"model": "qwen3.5:4b"})
    assert res.status_code == 409 and res.get_json()["error"]["code"] == "MODEL_IN_USE"
    assert client.post("/api/ollama-models/delete", json={"model": "gemma4:12b"}).status_code == 404
    assert client.post("/api/ollama-models/delete", json={"model": "../x"}).status_code == 400
    client.state["online"] = False
    assert client.post("/api/ollama-models/delete", json={"model": "qwen3.5:4b"}).status_code == 503
    assert client.state["deleted"] == []
