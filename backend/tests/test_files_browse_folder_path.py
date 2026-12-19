"""Light browse rows name the Library folder a file belongs to (folder_path),
which its storage path need not: generated media sits in an images/
subdirectory of its folder. Global search opens that folder."""
from flask import Flask
import pytest


def _app():
    pytest.importorskip("sqlalchemy")
    from backend.api.files_api import files_bp
    from backend.models import db

    app = Flask(__name__)
    app.config.update(
        TESTING=True,
        UPLOAD_FOLDER="/tmp/guaardvark-test-uploads",
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
    )
    db.init_app(app)
    app.register_blueprint(files_bp)
    with app.app_context():
        db.create_all()
    return app


def _seed(app):
    from backend.models import Document, Folder, db

    with app.app_context():
        images = Folder(name="Images", path="Images")
        db.session.add(images)
        db.session.flush()
        batch = Folder(name="ImageBatch_030", path="Images/ImageBatch_030", parent_id=images.id)
        db.session.add(batch)
        db.session.flush()
        db.session.add_all([
            Document(
                filename="ImageGen_001.png",
                path="Images/ImageBatch_030/images/ImageGen_001.png",
                type=".png",
                folder_id=batch.id,
                size=10,
            ),
            Document(filename="notes.txt", path="notes.txt", type=".txt", folder_id=None, size=5),
        ])
        db.session.commit()


def test_recursive_search_rows_carry_the_folder_not_the_storage_directory():
    app = _app()
    _seed(app)
    with app.test_client() as client:
        response = client.get("/api/files/browse?path=/&recursive=1&q=ImageGen&media_only=1&fields=light&limit=20")

    assert response.status_code == 200
    documents = response.get_json()["data"]["documents"]
    assert [doc["filename"] for doc in documents] == ["ImageGen_001.png"]
    assert documents[0]["folder_path"] == "Images/ImageBatch_030"


def test_a_top_level_file_has_no_folder_path():
    app = _app()
    _seed(app)
    with app.test_client() as client:
        response = client.get("/api/files/browse?path=/&recursive=1&q=notes&kinds=other&fields=light&limit=20")

    documents = response.get_json()["data"]["documents"]
    assert documents[0]["filename"] == "notes.txt"
    assert documents[0]["folder_path"] is None


def test_a_folder_listing_names_that_folder():
    app = _app()
    _seed(app)
    with app.test_client() as client:
        response = client.get("/api/files/browse?path=Images/ImageBatch_030&fields=light")

    documents = response.get_json()["data"]["documents"]
    assert documents[0]["folder_path"] == "Images/ImageBatch_030"
