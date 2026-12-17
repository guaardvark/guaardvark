"""A Cast member's cover: the image its card and page show (#582).

The cover is one of the member's own reference photos or finished samples. The
setter refuses anything else, and the preview falls back to the first
reference photo when no cover is set, it is no longer the member's, or its
file is gone. In-memory SQLite and a scratch install root.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from flask import Flask

from backend import config
from backend.api import cast_library_api
from backend.models import Subject, SubjectSample, db

PNG1 = b"\x89PNG\r\n\x1a\n" + b"\x01" * 32
PNG2 = b"\x89PNG\r\n\x1a\n" + b"\x02" * 32
PNG3 = b"\x89PNG\r\n\x1a\n" + b"\x03" * 32


@pytest.fixture
def env(monkeypatch, tmp_path):
    root = tmp_path / "install"
    data = root / "data"
    uploads, outputs = data / "uploads", data / "outputs"
    for d in (data / "cast_refs" / "1", data / "cast_refs" / "2", uploads,
              outputs / "character_samples" / "1", outputs / "character_samples" / "2", data / "agent"):
        d.mkdir(parents=True)
    monkeypatch.setattr(config, "GUAARDVARK_ROOT", root)
    monkeypatch.setattr(config, "STORAGE_DIR", str(data))
    monkeypatch.setattr(config, "UPLOAD_DIR", str(uploads))
    monkeypatch.setattr(config, "OUTPUT_DIR", str(outputs))
    monkeypatch.setattr(cast_library_api, "_PROJECT_ROOT", root)
    app = Flask(__name__)
    app.config.update(TESTING=True, SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
                      STORAGE_DIR=str(data), UPLOAD_FOLDER=str(uploads))
    db.init_app(app)
    app.register_blueprint(cast_library_api.bp)
    with app.app_context():
        db.create_all()
        yield data, app.test_client()
        db.session.remove()
        db.drop_all()


def _file(path: Path, content: bytes) -> Path:
    path.write_bytes(content)
    return path


def _member(data, sid, photos, sample_bytes=None):
    refs = [str(_file(data / "cast_refs" / str(sid) / f"ref{i}.png", b)) for i, b in enumerate(photos)]
    s = Subject(id=sid, kind="character", name=f"M{sid}", ref_image_paths=refs)
    db.session.add(s)
    db.session.commit()
    row = None
    if sample_bytes is not None:
        p = _file(data / "outputs" / "character_samples" / str(sid) / "sample_0.png", sample_bytes)
        row = SubjectSample(subject_id=sid, index=0, image_path=str(p), status="done")
        db.session.add(row)
        db.session.commit()
    return s, row


def _cover(client, sid, body):
    return client.put(f"/api/cast-library/subjects/{sid}/cover", json=body)


def _preview(client, sid):
    return client.get(f"/api/cast-library/subjects/{sid}/preview").data


def test_without_a_cover_the_first_photo_is_shown(env):
    data, client = env
    _member(data, 1, [PNG1, PNG2])
    assert _preview(client, 1) == PNG1


def test_a_reference_photo_as_cover(env):
    data, client = env
    _member(data, 1, [PNG1, PNG2])
    r = _cover(client, 1, {"ref_index": 1})
    assert r.status_code == 200
    assert r.get_json()["cover"] == {"ref_index": 1}
    assert _preview(client, 1) == PNG2


def test_a_finished_sample_as_cover(env):
    data, client = env
    _, row = _member(data, 1, [PNG1], sample_bytes=PNG3)
    r = _cover(client, 1, {"sample_id": row.id})
    assert r.status_code == 200
    assert r.get_json()["cover"] == {"sample_id": row.id}
    assert _preview(client, 1) == PNG3


def test_paths_outside_the_member_are_refused(env):
    data, client = env
    _member(data, 1, [PNG1])
    _, other_sample = _member(data, 2, [PNG2], sample_bytes=PNG3)
    stray = _file(data / "agent" / "screen.png", PNG2)
    for body in (
        {"path": str(stray)},                                     # an image outside the member's folders
        {"path": str(data / "cast_refs" / "2" / "ref0.png")},     # another member's photo
        {"path": str(data / "cast_refs" / "1" / ".." / "2" / "ref0.png")},
        {"sample_id": other_sample.id},                           # another member's sample
        {"ref_index": 5},
    ):
        r = _cover(client, 1, body)
        assert r.status_code == 400, body
        assert r.get_json()["error"] == "not_member_image"
    assert db.session.get(Subject, 1).cover_image_path is None
    assert _preview(client, 1) == PNG1


def test_an_unfinished_sample_is_refused(env):
    data, client = env
    _, row = _member(data, 1, [PNG1], sample_bytes=PNG3)
    row.status = "failed"
    db.session.commit()
    assert _cover(client, 1, {"sample_id": row.id}).status_code == 400


def test_a_gone_file_falls_back_to_the_first_photo(env):
    data, client = env
    _, row = _member(data, 1, [PNG1], sample_bytes=PNG3)
    _cover(client, 1, {"sample_id": row.id})
    Path(row.image_path).unlink()
    assert _preview(client, 1) == PNG1
    assert client.get("/api/cast-library/subjects/1").get_json()["subject"]["cover"] is None


def test_removing_the_cover_photo_or_sample_clears_it(env):
    data, client = env
    _, row = _member(data, 1, [PNG1, PNG2], sample_bytes=PNG3)
    _cover(client, 1, {"ref_index": 1})
    assert client.delete("/api/cast-library/subjects/1/refs/1").status_code == 200
    assert db.session.get(Subject, 1).cover_image_path is None
    _cover(client, 1, {"sample_id": row.id})
    assert client.delete(f"/api/cast-library/subjects/1/samples/{row.id}").status_code == 204
    assert db.session.get(Subject, 1).cover_image_path is None
    assert _preview(client, 1) == PNG1


def test_clearing_goes_back_to_the_first_photo(env):
    data, client = env
    _member(data, 1, [PNG1, PNG2])
    _cover(client, 1, {"ref_index": 1})
    r = _cover(client, 1, {})
    assert r.status_code == 200 and r.get_json()["cover"] is None
    assert _preview(client, 1) == PNG1


def test_migration_adds_the_column_after_the_planned_samples_revision():
    import importlib.util
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "v3_11_1_cast_cover_image.py"
    spec = importlib.util.spec_from_file_location("v3_11_1_cast_cover_image", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.down_revision == "v3_11_0_cast_planned_samples"
    seen = []
    mod.op = type("Op", (), {"execute": staticmethod(seen.append)})
    mod.upgrade()
    assert seen == ["ALTER TABLE subjects ADD COLUMN IF NOT EXISTS cover_image_path VARCHAR(1024)"]
