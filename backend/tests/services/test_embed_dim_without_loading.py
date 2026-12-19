"""The vector width is found without loading the embedding model (#599).

A fresh Celery worker builds the index inside its first task, often a GPU
render. Step 4 of [LLM-Init] (get_or_create_index -> _make_vector_store ->
_active_embed_dim) used to embed "dimension probe" through the client, which
made Ollama load the embedding model onto the card and keep it there.
"""
import json
from types import SimpleNamespace

import pytest

import backend.services.indexing_service as isvc


class FakeClient:
    model_name = "embed-a"

    def __init__(self, width=4096):
        self.calls = 0
        self.width = width

    def get_query_embedding(self, text):
        self.calls += 1
        return [0.0] * self.width


class FakeResp:
    def __init__(self, width):
        self.width = width

    def raise_for_status(self):
        pass

    def json(self):
        return {"embeddings": [[0.0] * self.width]}


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("GUAARDVARK_INDEX_ROOT", str(tmp_path))
    monkeypatch.setenv("GUAARDVARK_VECTOR_STORE", "pgvector")
    monkeypatch.delenv("GUAARDVARK_EMBEDDING_DIM", raising=False)
    monkeypatch.delenv("CELERY_WORKER_MODE", raising=False)
    monkeypatch.setattr("backend.config.get_active_embedding_model", lambda: "embed-a")
    monkeypatch.setattr(isvc, "_sync_embed_model", lambda model=None: None)
    monkeypatch.setattr(isvc, "_embed_dim_cache", {})
    client = FakeClient()
    import llama_index.core
    monkeypatch.setattr(llama_index.core, "Settings", SimpleNamespace(embed_model=client))
    posts = []

    def fake_post(url, json=None, timeout=None):
        posts.append((url, json))
        return FakeResp(4096)

    monkeypatch.setattr("requests.post", fake_post)
    widths = {"value": set()}
    monkeypatch.setattr(isvc, "_vector_table_widths", lambda: widths["value"])
    return SimpleNamespace(client=client, posts=posts, widths=widths, meta=tmp_path / "embedding_meta.json")


def _record(env, model, dim):
    env.meta.write_text(json.dumps({"embedding_model": model, isvc.EMBED_WIDTH_KEY: {"model": model, "dim": dim}}))


def test_worker_with_a_table_loads_no_model(env, monkeypatch):
    monkeypatch.setenv("CELERY_WORKER_MODE", "true")
    _record(env, "embed-a", 4096)
    env.widths["value"] = {768, 4096}
    built = {}
    monkeypatch.setattr(isvc, "_pgvector_store", lambda table, dim: built.update(table=table, dim=dim) or "store")
    assert isvc._make_vector_store() == "store"
    assert built["dim"] == 4096 and built["table"].endswith("_4096")
    assert env.client.calls == 0 and env.posts == []


def test_a_width_recorded_for_another_model_is_not_used(env):
    # After a switch the old model's table and record are still there.
    _record(env, "embed-old", 768)
    env.widths["value"] = {768}
    assert isvc._active_embed_dim() == 4096
    assert env.client.calls == 1


def test_no_table_of_the_recorded_width_means_a_probe(env):
    _record(env, "embed-a", 4096)
    env.widths["value"] = {768}
    assert isvc._active_embed_dim() == 4096
    assert env.client.calls == 1


def test_the_worker_probe_asks_ollama_to_unload(env, monkeypatch):
    monkeypatch.setenv("CELERY_WORKER_MODE", "true")
    assert isvc._active_embed_dim() == 4096
    assert env.client.calls == 0
    (url, body), = env.posts
    assert url.endswith("/api/embed") and body["keep_alive"] == 0 and body["model"] == "embed-a"
    rec = json.loads(env.meta.read_text())[isvc.EMBED_WIDTH_KEY]
    assert rec == {"model": "embed-a", "dim": 4096}


def test_a_failed_worker_probe_falls_back_to_the_client(env, monkeypatch):
    monkeypatch.setenv("CELERY_WORKER_MODE", "true")

    def broken(*a, **k):
        raise OSError("ollama down")

    monkeypatch.setattr("requests.post", broken)
    assert isvc._active_embed_dim() == 4096
    assert env.client.calls == 1


def test_the_web_process_probe_records_the_width(env):
    assert isvc._active_embed_dim() == 4096
    assert env.client.calls == 1 and env.posts == []
    assert json.loads(env.meta.read_text())[isvc.EMBED_WIDTH_KEY] == {"model": "embed-a", "dim": 4096}
    # The next fresh process finds it once the table exists.
    env.widths["value"] = {4096}
    isvc._embed_dim_cache.clear()
    assert isvc._active_embed_dim() == 4096
    assert env.client.calls == 1


def test_the_override_still_wins(env, monkeypatch):
    monkeypatch.setenv("GUAARDVARK_EMBEDDING_DIM", "1024")
    _record(env, "embed-a", 4096)
    env.widths["value"] = {4096}
    assert isvc._active_embed_dim() == 1024
    assert env.client.calls == 0 and env.posts == []


def test_recording_keeps_the_rest_of_the_meta(env):
    env.meta.write_text(json.dumps({"embedding_model": "embed-a", "prompts": {"model": "embed-a"}}))
    isvc._remember_embed_dim("embed-a", 4096)
    data = json.loads(env.meta.read_text())
    assert data["prompts"] == {"model": "embed-a"} and data["embedding_model"] == "embed-a"
    assert data[isvc.EMBED_WIDTH_KEY] == {"model": "embed-a", "dim": 4096}
