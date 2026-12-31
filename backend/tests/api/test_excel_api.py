"""The Excel routes report what the workbook holds, and a workbook that cannot be read as an error."""

import io

import openpyxl
import pytest
from flask import Flask

import backend.services.document_path_resolver as resolver
from backend.api.excel_api import excel_bp
from backend.models import Document, db


@pytest.fixture
def client(tmp_path, monkeypatch):
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    app.register_blueprint(excel_bp)

    book = openpyxl.Workbook()
    book.active.title = "Berths"
    for row in (["berth", "boat"], [1, "Kestrel"], [2, "Teal"], ["=SUM(A2:A3)", "all"]):
        book.active.append(row)
    book.create_sheet("Empty")
    book.save(tmp_path / "harbor.xlsx")
    (tmp_path / "broken.xlsx").write_bytes(b"not a workbook")
    (tmp_path / "notes.txt").write_text("plain")

    def on_disk(doc):
        path = tmp_path / doc.path
        return path if path.is_file() else None

    monkeypatch.setattr(resolver, "resolve_document_path", on_disk)
    with app.app_context():
        Document.__table__.create(db.engine)
        for n, name in enumerate(["harbor.xlsx", "broken.xlsx", "notes.txt", "gone.xlsx"], start=1):
            db.session.add(Document(id=n, filename=name, path=name, index_status="INDEXED"))
        db.session.commit()
        yield app.test_client()


def test_the_summary_says_what_the_workbook_holds(client):
    response = client.get("/api/excel/process-summary/1")
    body = response.get_json()
    assert response.status_code == 200 and body["status"] == "success"
    assert body["filename"] == "harbor.xlsx"
    assert body["indexing"]["status"] == "INDEXED"
    summary = body["extraction_summary"]
    assert summary["metadata"]["total_sheets"] == 2
    assert summary["metadata"]["has_formulas"] is True
    sheets = {sheet["name"]: sheet for sheet in summary["worksheets"]}
    assert sheets["Berths"]["has_data"] and sheets["Berths"]["columns"] == 2
    assert not sheets["Empty"]["has_data"]


@pytest.mark.parametrize("document_id, status, words", [
    (99, 404, "not found"), (3, 400, "not an Excel workbook"), (4, 404, "no longer on disk"), (2, 422, ""),
])
def test_a_summary_that_cannot_be_made_is_an_error(client, document_id, status, words):
    response = client.get(f"/api/excel/process-summary/{document_id}")
    body = response.get_json()
    assert response.status_code == status and body["status"] == "error"
    assert body["error"] and words in body["error"]


@pytest.mark.parametrize("name, status, word", [("harbor.xlsx", 200, "success"), ("broken.xlsx", 422, "error")])
def test_an_upload_that_cannot_be_read_is_an_error(client, tmp_path, name, status, word):
    data = {"excel": (io.BytesIO((tmp_path / name).read_bytes()), name)}
    response = client.post("/api/excel/extract", data=data, content_type="multipart/form-data")
    assert response.status_code == status
    assert response.get_json()["status"] == word
