"""An index request for an image says at once when no installed model reads pictures.

Without one the worker indexed the image by its file name alone and said
nothing. The routes now answer with ``vision_model_missing`` and the model an
Install brings, and queue nothing for those images; other files are indexed.
Replaced here: the check's answer (image_content_service.image_reading_need is
real, chat_utils.vision_model_need is set) and the catch-up starter.
"""
import pytest
from flask import Flask

from backend.models import Document, db

NEED = {"model": "gemma4:e4b", "message": "No installed model can read pictures."}


@pytest.fixture
def index_app(tmp_path, monkeypatch):
    import backend.api.indexing_api as api
    from backend.utils import chat_utils

    (tmp_path / "scan.png").write_bytes(b"\x89PNG")
    (tmp_path / "notes.txt").write_text("hello", encoding="utf-8")
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                       "UPLOAD_FOLDER": str(tmp_path)})
    db.init_app(app)
    if api.indexing_bp.name not in app.blueprints:
        app.register_blueprint(api.indexing_bp)
    state = {"need": NEED, "started": []}
    monkeypatch.setattr(chat_utils, "vision_model_need", lambda: state["need"])
    monkeypatch.setattr(api, "_get_indexing_paused_setting", lambda: False)

    def start(docs):
        state["started"].append(sorted(d.filename for d in docs))
        return "job-1", len(docs), None
    monkeypatch.setattr(api, "_start_catch_up", start)
    with app.app_context():
        db.create_all()
        image = Document(filename="scan.png", path="scan.png", index_status="PENDING")
        text = Document(filename="notes.txt", path="notes.txt", index_status="PENDING")
        db.session.add_all([image, text])
        db.session.commit()
        state["image"], state["text"] = image.id, text.id
        yield app.test_client(), state
        db.session.remove()
        db.drop_all()


def test_one_image_is_refused_with_the_model_to_install(index_app):
    client, state = index_app
    resp = client.post(f"/api/index/{state['image']}", json={})
    body = resp.get_json()
    assert resp.status_code == 409 and body["code"] == "vision_model_missing"
    assert body["model"] == "gemma4:e4b" and body["document_ids"] == [state["image"]]
    assert db.session.get(Document, state["image"]).index_status == "PENDING"


def test_a_mixed_selection_indexes_the_rest_and_names_the_images(index_app):
    client, state = index_app
    resp = client.post("/api/index/bulk", json={"document_ids": [state["image"], state["text"]]})
    body = resp.get_json()
    assert resp.status_code == 202 and body["total_documents"] == 1
    assert state["started"] == [["notes.txt"]]
    held = body["vision_model_missing"]
    assert held["model"] == "gemma4:e4b" and held["document_ids"] == [state["image"]]
    assert "index" in held["message"]


def test_a_selection_of_only_images_is_refused(index_app):
    client, state = index_app
    resp = client.post("/api/index/bulk", json={"document_ids": [state["image"]]})
    assert resp.status_code == 409 and resp.get_json()["code"] == "vision_model_missing"
    assert state["started"] == []


def test_with_a_model_that_sees_images_are_indexed_as_before(index_app):
    client, state = index_app
    state["need"] = None
    resp = client.post("/api/index/bulk", json={"document_ids": [state["image"], state["text"]]})
    assert resp.status_code == 202 and "vision_model_missing" not in resp.get_json()
    assert state["started"] == [["notes.txt", "scan.png"]]
