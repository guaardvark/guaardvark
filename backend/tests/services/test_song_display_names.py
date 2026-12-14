"""Songs get a readable library name, the same rule for every engine (#528).

Name order: typed title, first sung lyric line without section tags, start of
the caption. A name a sibling holds gets the date. In-memory SQLite with a
scratch install root.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask

from backend import config
from backend.models import db
from backend.services import comfyui_music_generator as m3
from backend.services import output_registration as reg
from backend.services.song_names import first_sung_line, song_display_name


# ---- the name ---------------------------------------------------------------

def test_a_typed_title_comes_first():
    assert song_display_name("Harbour Lights", "[verse]\nWalking down", "folk", ".wav") == "Harbour Lights.wav"


def test_without_a_title_the_first_sung_line_skips_section_tags():
    lyrics = "[Intro]\n\n[verse 1]\nWalking down to the harbour\nLights on the water"
    assert song_display_name(None, lyrics, "folk, guitar", ".wav") == "Walking down to the harbour.wav"
    assert first_sung_line("(Chorus)\n[chorus] Sing it loud") == "Sing it loud"


def test_an_instrumental_falls_back_to_the_caption():
    assert song_display_name("  ", "[Instrumental]", "dreamy synthwave, 90 bpm", ".flac") == \
        "dreamy synthwave, 90 bpm.flac"


def test_nothing_at_all_is_a_song():
    assert song_display_name(None, None, None, ".wav") == "Song.wav"


def test_the_name_is_cut_at_a_word_near_60_characters_and_safe_for_a_file():
    caption = "an epic orchestral piece with choir: drums/strings and a slow build into a big finale"
    name = song_display_name(None, "", caption, ".wav")
    stem = name[:-4]
    assert len(stem) <= 60
    assert stem == "an epic orchestral piece with choir drums strings and a"
    assert not any(c in stem for c in '<>:"/\\|?*')


# ---- registering ------------------------------------------------------------

@pytest.fixture
def app(monkeypatch, tmp_path):
    uploads, outputs = tmp_path / "data" / "uploads", tmp_path / "data" / "outputs"
    (uploads / "Audio").mkdir(parents=True)
    outputs.mkdir(parents=True)
    monkeypatch.setattr(config, "GUAARDVARK_ROOT", tmp_path)
    monkeypatch.setattr(config, "UPLOAD_DIR", str(uploads))
    monkeypatch.setattr(config, "OUTPUT_DIR", str(outputs))
    monkeypatch.setattr(reg, "UPLOAD_DIR", str(uploads))
    flask_app = Flask(__name__)
    flask_app.config.update(TESTING=True, SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
                            UPLOAD_FOLDER=str(uploads))
    db.init_app(flask_app)
    with flask_app.app_context():
        db.create_all()
        reg.ensure_default_folders()
        yield flask_app
        db.session.remove()
        db.drop_all()


def _song_file(tmp_path, name):
    path = tmp_path / "data" / "uploads" / "Audio" / name
    path.write_bytes(b"RIFF song")
    return path


def test_a_second_song_with_the_same_name_gets_the_date(app, tmp_path):
    today = f"{datetime.now():%Y-%m-%d}"
    a = reg.register_file(str(_song_file(tmp_path, "a1.wav")), "Audio", filename="Harbour.wav",
                          dated_on_collision=True)
    b = reg.register_file(str(_song_file(tmp_path, "b2.wav")), "Audio", filename="Harbour.wav",
                          dated_on_collision=True)
    c = reg.register_file(str(_song_file(tmp_path, "c3.wav")), "Audio", filename="Harbour.wav",
                          dated_on_collision=True)
    assert a.filename == "Harbour.wav"
    assert b.filename == f"Harbour ({today}).wav"
    assert c.filename == f"Harbour ({today}) (2).wav"


def test_other_outputs_keep_the_plain_number_rule(app, tmp_path):
    reg.register_file(str(_song_file(tmp_path, "a1.wav")), "Audio", filename="Clip.wav")
    b = reg.register_file(str(_song_file(tmp_path, "b2.wav")), "Audio", filename="Clip.wav")
    assert b.filename == "Clip (2).wav"


def test_a_minimax_song_is_named_by_the_same_rule(app, tmp_path):
    path = _song_file(tmp_path, "minimax_music3_ab12cd34_00001_.flac")
    result = {"success": True, "path": str(path), "model": "minimax-music3-int8", "seconds": 30}
    doc_id = m3._register(app, result, {"caption": "folk", "lyrics": "[verse]\nOver the hills", "title": None})
    named = m3._register(app, {**result, "path": str(_song_file(tmp_path, "minimax_2.flac"))},
                         {"caption": "folk", "lyrics": "", "title": "Hill Song"})

    from backend.models import Document
    assert db.session.get(Document, doc_id).filename == "Over the hills.flac"
    titled = db.session.get(Document, named)
    assert titled.filename == "Hill Song.flac"
    assert '"title": "Hill Song"' in titled.file_metadata


def test_minimax_generation_is_not_handed_the_title(monkeypatch):
    seen = {}

    class FakeGenerator:
        def generate(self, **kwargs):
            seen.update(kwargs)
            return {"success": False, "error": "stop here"}

    monkeypatch.setattr(m3, "ComfyUIMusicGenerator", FakeGenerator)
    monkeypatch.setattr(m3.threading, "Thread", lambda target, **_: SimpleNamespace(start=target))
    m3.start_job(caption="folk", lyrics="", seconds=30, title="Hill Song")
    assert seen["caption"] == "folk"
    assert "title" not in seen


# ---- the /api/outputs/register route ------------------------------------------

@pytest.fixture
def register_client(monkeypatch):
    from backend.api import outputs_api
    calls = []

    def fake_register_file(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(to_dict=lambda: {"id": 1})

    monkeypatch.setattr(outputs_api.auth_guard, "request_is_from_this_machine", lambda: True)
    monkeypatch.setattr(outputs_api, "registrable_path", lambda p: Path(p))
    monkeypatch.setattr(outputs_api, "output_location_problem", lambda p: None)
    monkeypatch.setattr(outputs_api, "with_key_fields", lambda meta, path: meta)
    monkeypatch.setattr(outputs_api, "register_file", fake_register_file)
    flask_app = Flask(__name__)
    flask_app.register_blueprint(outputs_api.outputs_bp)
    return flask_app.test_client(), calls


def test_the_route_names_a_song_from_its_title_and_dates_collisions(register_client, tmp_path):
    client, calls = register_client
    wav = tmp_path / "3f2a.wav"
    wav.write_bytes(b"RIFF")
    resp = client.post("/api/outputs/register", json={
        "physical_path": str(wav), "folder_name": "Audio", "name_as": "song", "title": "Harbour Lights",
        "file_metadata": {"style_prompt": "folk", "lyrics": "[verse]\nWalking down"}})
    assert resp.status_code == 201
    assert calls[0]["filename"] == "Harbour Lights.wav"
    assert calls[0]["dated_on_collision"] is True
    assert calls[0]["file_metadata"]["title"] == "Harbour Lights"


def test_the_route_names_an_untitled_song_from_its_lyrics(register_client, tmp_path):
    client, calls = register_client
    wav = tmp_path / "3f2a.wav"
    wav.write_bytes(b"RIFF")
    client.post("/api/outputs/register", json={
        "physical_path": str(wav), "folder_name": "Audio", "name_as": "song",
        "file_metadata": {"style_prompt": "folk", "lyrics": "[verse]\nWalking down"}})
    assert calls[0]["filename"] == "Walking down.wav"
    assert "title" not in calls[0]["file_metadata"]


def test_the_route_leaves_other_outputs_alone(register_client, tmp_path):
    client, calls = register_client
    wav = tmp_path / "3f2a.wav"
    wav.write_bytes(b"RIFF")
    client.post("/api/outputs/register", json={
        "physical_path": str(wav), "folder_name": "Audio", "filename": "Hello there.wav",
        "file_metadata": {"text": "Hello there"}})
    assert calls[0]["filename"] == "Hello there.wav"
    assert calls[0]["dated_on_collision"] is False
