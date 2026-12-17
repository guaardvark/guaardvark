"""Folder.to_dict counts in SQL instead of loading every document of the folder."""
import pytest
from sqlalchemy import event


@pytest.fixture
def app_db():
    from flask import Flask

    from backend.models import db

    app = Flask(__name__)
    app.config.update(TESTING=True, SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
                      SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(app)
    with app.app_context():
        db.create_all()
        yield db
        db.session.remove()
        db.drop_all()


def test_counts_without_loading_documents(app_db):
    from backend.models import Document, Folder

    db = app_db
    root = Folder(name="root", path="/root")
    db.session.add(root)
    db.session.flush()
    db.session.add(Folder(name="sub", path="/root/sub", parent_id=root.id))
    for i, status in enumerate(["INDEXED", "INDEXED", "PENDING"]):
        db.session.add(Document(filename=f"f{i}.txt", path=f"/root/f{i}.txt", folder_id=root.id,
                                index_status=status, content="x" * 1000))
    db.session.commit()
    db.session.expire_all()

    selects = []

    def record(_conn, _cursor, statement, *_args):
        selects.append(statement)

    event.listen(db.engine, "before_cursor_execute", record)
    try:
        data = db.session.get(Folder, root.id).to_dict()
    finally:
        event.remove(db.engine, "before_cursor_execute", record)

    assert data["subfolder_count"] == 1
    assert data["document_count"] == 3
    assert data["indexed_document_count"] == 2
    # count() wraps its query in SELECT count(*); a bare SELECT of documents
    # columns is rows coming back to Python.
    loaded_rows = [s for s in selects if s.lstrip().startswith("SELECT documents.")]
    assert not loaded_rows, "to_dict loaded whole document rows to count them"
