import pytest
from sqlalchemy import event

try:
    from flask import Flask
    from backend.models import db, Folder, Document as DBDocument
    from backend.api.video_overlay_api import video_overlay_bp
except Exception:
    pytest.skip("Backend modules not available", allow_module_level=True)

@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    app.register_blueprint(video_overlay_bp)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()

@pytest.fixture
def client(app):
    return app.test_client()

def test_video_overlay_folder_data_videos(client, app):
    with app.app_context():
        folder = Folder(name="DoomBatch", path="Videos/DoomBatch")
        db.session.add(folder)
        db.session.commit()
        
        doc_video = DBDocument(filename="doom_001.mp4", path="Videos/DoomBatch/doom_001.mp4", folder_id=folder.id, type="video")
        db.session.add(doc_video)
        db.session.commit()

    res = client.get("/api/video-overlay/videos")
    assert res.status_code == 200
    data = res.json["data"]
    assert len(data["videos"]) == 1
    assert data["videos"][0]["folder"] == {"id": 1, "name": "DoomBatch", "path": "Videos/DoomBatch"}

def test_video_overlay_folder_data_audio(client, app):
    with app.app_context():
        folder = Folder(name="DoomBatch", path="Videos/DoomBatch")
        db.session.add(folder)
        db.session.commit()
        
        doc_audio = DBDocument(filename="doom_001.wav", path="Videos/DoomBatch/doom_001.wav", folder_id=folder.id, type="audio")
        db.session.add(doc_audio)
        db.session.commit()

    res = client.get("/api/video-overlay/audio-library")
    assert res.status_code == 200
    data = res.json["data"]
    assert len(data["audio"]) == 1
    assert data["audio"][0]["folder"] == {"id": 1, "name": "DoomBatch", "path": "Videos/DoomBatch"}

def test_video_overlay_folder_data_image(client, app):
    with app.app_context():
        folder = Folder(name="DoomBatch", path="Videos/DoomBatch")
        db.session.add(folder)
        db.session.commit()
        
        doc_image = DBDocument(filename="doom_001.png", path="Videos/DoomBatch/doom_001.png", folder_id=folder.id, type="image")
        db.session.add(doc_image)
        db.session.commit()

    res = client.get("/api/video-overlay/image-library")
    assert res.status_code == 200
    data = res.json["data"]
    assert len(data["images"]) == 1
    assert data["images"][0]["folder"] == {"id": 1, "name": "DoomBatch", "path": "Videos/DoomBatch"}

def test_video_overlay_folder_data_n_plus_1(client, app):
    with app.app_context():
        folder = Folder(name="DoomBatch", path="Videos/DoomBatch")
        db.session.add(folder)
        db.session.commit()
        
        docs = [
            DBDocument(filename=f"doom_{i:03d}.mp4", path=f"Videos/DoomBatch/doom_{i:03d}.mp4", folder_id=folder.id, type="video")
            for i in range(5)
        ]
        db.session.add_all(docs)
        db.session.commit()

    query_count = 0
    def count_queries(conn, cursor, statement, parameters, context, executemany):
        nonlocal query_count
        query_count += 1

    with app.app_context():
        event.listen(db.engine, "before_cursor_execute", count_queries)
        try:
            res = client.get("/api/video-overlay/videos")
            assert res.status_code == 200
            data = res.json["data"]
            assert len(data["videos"]) == 5
        finally:
            event.remove(db.engine, "before_cursor_execute", count_queries)

    # One query counts the matches and one lists the page (with joinedload).
    # If N+1, the five folders would add five more.
    assert query_count == 2, f"Expected 2 queries, got {query_count}"


def _videos(app, names):
    with app.app_context():
        for name in names:
            db.session.add(DBDocument(filename=name, path=f"Videos/{name}", type="video"))
        db.session.commit()


def test_the_library_is_read_a_page_at_a_time(client, app):
    _videos(app, [f"clip_{n:03d}.mp4" for n in range(5)])
    first = client.get("/api/video-overlay/videos?limit=2").json["data"]
    assert [v["filename"] for v in first["videos"]] == ["clip_004.mp4", "clip_003.mp4"]
    assert first["total"] == 5 and first["has_more"] is True
    last = client.get("/api/video-overlay/videos?limit=2&offset=4").json["data"]
    assert [v["filename"] for v in last["videos"]] == ["clip_000.mp4"]
    assert last["total"] == 5 and last["has_more"] is False


def test_the_library_is_searched_by_name(client, app):
    _videos(app, ["Hill clip 01.mp4", "hill_clip 02.mp4", "beach.mp4", "100% done.mp4"])
    found = client.get("/api/video-overlay/videos?q=hill").json["data"]
    assert sorted(v["filename"] for v in found["videos"]) == ["Hill clip 01.mp4", "hill_clip 02.mp4"]
    assert found["total"] == 2
    # % and _ in what was typed are letters, not wildcards.
    assert [v["filename"] for v in client.get("/api/video-overlay/videos?q=hill_").json["data"]["videos"]] == ["hill_clip 02.mp4"]
    assert [v["filename"] for v in client.get("/api/video-overlay/videos?q=%25").json["data"]["videos"]] == ["100% done.mp4"]
